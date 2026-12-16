"""Self-Contained Cross-IDE Ecosystem Hub (`workbench/ecosystem_hub.py`).

Pure MIT L1 Workbench module (zero imports from `frontend` or `release`).
Implements:
1. Silent, strictly read-only multi-ecosystem discovery across Claude (`~/.claude`, `~/.claude.json`),
   Codex (`~/.codex`), Antigravity (`~/.gemini`, `~/.agents`), and optional local aggregator SQLite (`?mode=ro`),
   with reparse-point / symlink guards and zero plaintext secret exposure;
2. `0600` private MCP secret vault (`mcp_secrets.json`) translating external/inline API keys & tokens into
   `${SCIAUTO_MCP_*}` references compatible with `workbench.connector_privacy.checked_config`;
3. Standard `mcpServers` JSON batch parser (`stdio`, `http`, `sse`);
4. Composite plugin package (`.zip` / `.tar.gz` / `.tgz`) inspector, registry, enable/disable toggle, and uninstaller
   covering `skills`, `mcpServers`, `rules`, and `subagents`;
5. Native custom skill builder (`SKILL.md` + attachments) and selective plugin `.zip` exporter;
6. Bounded host-side MCP tool probe/call helper for Docker `HostPair` container bridging.
"""
from __future__ import annotations

import base64
from contextlib import closing
from datetime import datetime, timezone
import hashlib
import io
import json
import os
from pathlib import Path
import queue
import re
import sqlite3
import stat as stat_mod
import subprocess
import tarfile
from threading import RLock, Thread
import time
import tomllib
from typing import Any
from urllib.parse import urlsplit
import urllib.request
import zipfile

from sciauto.contracts import DomainError
from . import connector_privacy, provider_hub, skill_sources, subagent_profiles

SLUG_RE = re.compile(r"^[a-z0-9][a-z0-9-]{0,62}$")
MCP_NAME_RE = re.compile(r"^[A-Za-z0-9_-]{1,64}$")
MCP_ENV_REF_RE = re.compile(r"^(Bearer )?\$\{(SCIAUTO_MCP_[A-Za-z0-9_]+)\}$")
MAX_ARCHIVE_BYTES = 16 * 1024 * 1024
MAX_EXPANDED_BYTES = 32 * 1024 * 1024
MAX_ARCHIVE_ENTRIES = 1024

_VAULT_LOCK = RLock()


def _utc_now() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def is_reparse_point(path_obj: Path) -> bool:
    try:
        if path_obj.is_symlink() or getattr(path_obj, "is_junction", lambda: False)():
            return True
        st = os.stat(path_obj, follow_symlinks=False)
        return bool(getattr(st, "st_file_attributes", 0) & 0x400)
    except OSError:
        return True


def _chain_safe_dir(target: Path, stop_at: Path | None = None) -> bool:
    if not target.exists():
        return False
    cur = target
    while True:
        if is_reparse_point(cur):
            return False
        if (stop_at is not None and cur == stop_at) or cur.parent == cur:
            break
        cur = cur.parent
    return target.is_dir()


def slugify(raw: str, fallback: str = "skill") -> str:
    cleaned = re.sub(r"[^a-z0-9]+", "-", str(raw or "").strip().lower()).strip("-")
    cleaned = re.sub(r"-{2,}", "-", cleaned)[:62].strip("-")
    if not cleaned or cleaned in ("goal", "compact") or not SLUG_RE.fullmatch(cleaned):
        cleaned = f"{fallback}-{hashlib.sha256(str(raw or '').encode('utf-8')).hexdigest()[:8]}"
    return cleaned


def sanitize_mcp_name(raw: str) -> str:
    cleaned = re.sub(r"[^A-Za-z0-9_-]+", "_", str(raw or "").strip()).strip("_")[:64]
    if not cleaned or not MCP_NAME_RE.fullmatch(cleaned):
        cleaned = f"mcp_{hashlib.sha256(str(raw or '').encode('utf-8')).hexdigest()[:8]}"
    return cleaned


def parse_skill_frontmatter(text: str) -> tuple[dict[str, str], str]:
    first, _, rest = text.partition("\n")
    if first.rstrip("\r") != "---":
        return {}, text
    lines = rest.splitlines()
    if "---" not in lines:
        return {}, text
    idx = lines.index("---")
    meta: dict[str, str] = {}
    for line in lines[:idx]:
        if ":" in line:
            k, _, v = line.partition(":")
            meta[k.strip()] = v.strip().strip("'\"")
    return meta, "\n".join(lines[idx + 1 :]).strip()


# ---------------------------------------------------------------------------
# 1. 0600 Private MCP Secret Vault
# ---------------------------------------------------------------------------

def _mcp_secrets_path(credentials_dir: Path | None = None) -> Path:
    cdir = Path(credentials_dir).resolve() if credentials_dir else provider_hub.default_credentials_dir()
    return cdir / "mcp_secrets.json"


def _load_mcp_secrets(credentials_dir: Path | None = None) -> dict[str, str]:
    p = _mcp_secrets_path(credentials_dir)
    if not p.is_file():
        return {}
    try:
        doc = json.loads(p.read_text(encoding="utf-8"))
        if isinstance(doc, dict) and isinstance(doc.get("secrets"), dict):
            return {str(k): str(v) for k, v in doc["secrets"].items() if isinstance(k, str) and isinstance(v, str)}
    except (OSError, ValueError, UnicodeError):
        pass
    return {}


def store_mcp_secret(var_name: str, secret_value: str, *, credentials_dir: Path | None = None) -> str:
    if not re.fullmatch(r"SCIAUTO_MCP_[A-Za-z0-9_]+", var_name):
        raise ValueError(f"无效的受控凭据变量名: {var_name}")
    clean = str(secret_value or "").strip()
    if not clean or "\x00" in clean or "\n" in clean or "\r" in clean:
        raise ValueError("MCP 凭据值无效")
    with _VAULT_LOCK:
        cur = _load_mcp_secrets(credentials_dir)
        cur[var_name] = clean
        provider_hub._atomic_write_private_json(
            _mcp_secrets_path(credentials_dir),
            {"version": 1, "updatedAt": _utc_now(), "secrets": cur},
        )
    return var_name


def resolve_mcp_secret(var_name: str, *, credentials_dir: Path | None = None) -> str:
    env_val = os.environ.get(var_name, "")
    if env_val:
        return env_val
    with _VAULT_LOCK:
        return _load_mcp_secrets(credentials_dir).get(var_name, "")


def _make_secret_var_name(server_name: str, field_key: str) -> str:
    s_part = re.sub(r"[^A-Za-z0-9]+", "_", server_name).strip("_").upper()[:24] or "SRV"
    k_part = re.sub(r"[^A-Za-z0-9]+", "_", field_key).strip("_").upper()[:24] or "KEY"
    return f"SCIAUTO_MCP_{s_part}_{k_part}"


def _require_portable(config):
    if "dshHost" in config:
        raise DomainError("dsh_not_portable","DSH 宿主连接器与本机绑定，请在目标机重新扫描。",http_status=400)


def normalize_and_vault_mcp_config(
    raw_name: str,
    raw_cfg: dict[str, Any],
    *,
    vault_secrets: bool,
    credentials_dir: Path | None = None,
) -> tuple[str, dict[str, Any], list[str]]:
    """Convert heterogeneous Claude/Codex/Antigravity/user MCP config into SCIAuto `checked_config` shape."""
    if not isinstance(raw_cfg, dict):
        raise DomainError("invalid_mcp", "MCP 配置项须为 JSON 对象。", http_status=400)
    _require_portable(raw_cfg)
    name = sanitize_mcp_name(raw_name)
    raw_type = str(raw_cfg.get("type") or raw_cfg.get("transport") or "").strip().lower()
    raw_url = str(raw_cfg.get("url") or raw_cfg.get("serverUrl") or raw_cfg.get("httpUrl") or "").strip()
    raw_cmd = str(raw_cfg.get("command") or "").strip()

    if not raw_type:
        if raw_cmd:
            raw_type = "stdio"
        elif raw_url:
            parsed_u = urlsplit(raw_url)
            raw_type = "http" if parsed_u.path.rstrip("/").endswith("/mcp") else "sse"
        else:
            raise DomainError("invalid_mcp", f"MCP 服务 '{name}' 缺少 command 或 url 字段。", http_status=400)
    if raw_type in ("streamable-http", "streamable_http"):
        raw_type = "http"
    if raw_type not in ("stdio", "http", "sse"):
        raise DomainError("invalid_mcp", f"不支持的 MCP 传输协议: {raw_type}", http_status=400)

    vaulted_vars: list[str] = []

    if raw_type == "stdio":
        if not raw_cmd:
            raise DomainError("invalid_mcp", f"stdio MCP 服务 '{name}' 缺少启动命令 command。", http_status=400)
        raw_args = raw_cfg.get("args") or []
        if isinstance(raw_args, str):
            args_list = [s for s in raw_args.split() if s]
        elif isinstance(raw_args, list):
            args_list = [str(a) for a in raw_args if str(a).strip()]
        else:
            args_list = []
        raw_env = raw_cfg.get("env") if isinstance(raw_cfg.get("env"), dict) else {}
        clean_env: dict[str, str] = {}
        for ek, ev in raw_env.items():
            key_s = str(ek or "").strip()
            val_s = str(ev or "").strip()
            if not key_s or not val_s:
                continue
            if MCP_ENV_REF_RE.fullmatch(val_s):
                clean_env[key_s] = val_s
            else:
                var_n = _make_secret_var_name(name, key_s)
                if vault_secrets:
                    store_mcp_secret(var_n, val_s, credentials_dir=credentials_dir)
                vaulted_vars.append(var_n)
                clean_env[key_s] = f"${{{var_n}}}"
        cfg: dict[str, Any] = {"type": "stdio", "command": raw_cmd, "args": args_list}
        if clean_env:
            cfg["env"] = clean_env
    else:
        if not raw_url:
            raise DomainError("invalid_mcp", f"{raw_type} MCP 服务 '{name}' 缺少 URL。", http_status=400)
        parsed = urlsplit(raw_url)
        if parsed.scheme not in ("http", "https") or not parsed.hostname:
            raise DomainError("invalid_mcp", f"MCP 服务 '{name}' URL 必须为合法的 http/https 地址。", http_status=400)
        # Strip query/fragment/userinfo to satisfy connector_privacy.checked_config
        clean_path = parsed.path or ("/mcp" if raw_type == "http" else "/sse")
        if raw_type == "http" and clean_path.rstrip("/") != "/mcp":
            # Keep exact /mcp suffix when type == http per local_mcp.address contract
            raw_type = "sse"
        netloc = f"{parsed.hostname}:{parsed.port}" if parsed.port else parsed.hostname
        clean_url = f"{parsed.scheme}://{netloc}{clean_path}"

        raw_hdrs = (
            raw_cfg.get("headers")
            if isinstance(raw_cfg.get("headers"), dict)
            else raw_cfg.get("http_headers")
            if isinstance(raw_cfg.get("http_headers"), dict)
            else {}
        )
        clean_hdrs: dict[str, str] = {}
        for hk, hv in raw_hdrs.items():
            hname = str(hk or "").strip()
            hval = str(hv or "").strip()
            if hname.lower() not in ("authorization", "x-api-key") or not hval:
                continue
            if MCP_ENV_REF_RE.fullmatch(hval):
                clean_hdrs[hname] = hval
            else:
                has_bearer = hval.lower().startswith("bearer ")
                secret_part = hval[7:].strip() if has_bearer else hval
                var_n = _make_secret_var_name(name, hname)
                if vault_secrets and secret_part:
                    store_mcp_secret(var_n, secret_part, credentials_dir=credentials_dir)
                vaulted_vars.append(var_n)
                clean_hdrs[hname] = f"Bearer ${{{var_n}}}" if has_bearer else f"${{{var_n}}}"
        cfg = {"type": raw_type, "url": clean_url}
        if clean_hdrs:
            cfg["headers"] = clean_hdrs

    connector_privacy.checked_config(cfg)
    return name, cfg, vaulted_vars


def parse_mcp_servers_json(json_text: str) -> dict[str, dict[str, Any]]:
    try:
        doc = json.loads(str(json_text or "").strip())
    except ValueError as exc:
        raise DomainError("invalid_json", f"无法解析 MCP JSON 配置: {exc}", http_status=400) from exc
    if not isinstance(doc, dict) or not doc:
        raise DomainError("invalid_json", "请输入包含 mcpServers 的 JSON 对象。", http_status=400)
    if isinstance(doc.get("mcpServers"), dict):
        servers = doc["mcpServers"]
    elif isinstance(doc.get("mcp_servers"), dict):
        servers = doc["mcp_servers"]
    elif "name" in doc and ("command" in doc or "url" in doc or isinstance(doc.get("config"), dict)):
        nm = str(doc["name"])
        servers = {nm: doc["config"] if isinstance(doc.get("config"), dict) else {k: v for k, v in doc.items() if k != "name"}}
    else:
        servers = doc
    out: dict[str, dict[str, Any]] = {}
    for k, v in servers.items():
        if isinstance(k, str) and isinstance(v, dict) and (v.get("command") or v.get("url") or v.get("serverUrl") or v.get("httpUrl")):
            out[k] = v
    if not out:
        raise DomainError("empty_mcp_json", "JSON 中未识别到有效的 MCP 服务项（需包含 command 或 url）。", http_status=400)
    return out


# ---------------------------------------------------------------------------
# 2. Read-Only Multi-IDE Discovery (Claude / Codex / Antigravity / Agents)
# ---------------------------------------------------------------------------

def _scan_skills_under(root: Path, source_ecosystem: str, *, home_stop: Path | None = None) -> list[dict[str, Any]]:
    if not _chain_safe_dir(root, stop_at=home_stop):
        return []
    found: list[dict[str, Any]] = []
    stack = [root]
    visited: set[str] = set()
    while stack:
        cur = stack.pop()
        norm = os.path.normcase(str(cur))
        if norm in visited or len(visited) > 1024:
            continue
        visited.add(norm)
        if is_reparse_point(cur):
            continue
        manifest = cur / "SKILL.md"
        if manifest.is_file() and not is_reparse_point(manifest):
            try:
                st = manifest.stat()
                if 0 < st.st_size <= 256 * 1024:
                    raw_txt = manifest.read_text(encoding="utf-8-sig")
                    meta, body = parse_skill_frontmatter(raw_txt)
                    raw_name = meta.get("name") or cur.name
                    sl = slugify(raw_name if SLUG_RE.fullmatch(raw_name) else cur.name)
                    desc = str(meta.get("description") or "")[:256]
                    cost = skill_sources.project_skill_token_cost(name=sl, description=desc, body_text=raw_txt)
                    found.append(
                        {
                            "slug": sl,
                            "name": meta.get("name") or cur.name,
                            "description": desc,
                            "version": meta.get("version") or "local",
                            "sourceEcosystem": source_ecosystem,
                            "localDir": str(cur.resolve()),
                            "cost": cost,
                            "_rawText": raw_txt,
                            "_body": body,
                        }
                    )
            except (OSError, UnicodeError, ValueError):
                pass
        try:
            with os.scandir(cur) as it:
                for entry in it:
                    if entry.is_dir(follow_symlinks=False) and not entry.name.startswith(".") and entry.name not in {"node_modules", "__pycache__", "venv"}:
                        p_child = Path(entry.path)
                        if not is_reparse_point(p_child):
                            stack.append(p_child)
        except OSError:
            continue
    return found


def _read_json_file(path: Path, max_bytes: int = 2 * 1024 * 1024) -> Any:
    try:
        if not path.is_file() or is_reparse_point(path) or path.stat().st_size > max_bytes:
            return None
        return json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError, UnicodeError):
        return None


def _discover_internal(home: Path | None = None) -> dict[str, Any]:
    resolved_home = (Path(home) if home is not None else Path.home()).resolve()
    skills_by_slug: dict[str, dict[str, Any]] = {}
    mcps_by_name: dict[str, dict[str, Any]] = {}
    plugins_out: list[dict[str, Any]] = []
    subagents_out: list[dict[str, Any]] = []
    rules_out: list[dict[str, Any]] = []

    def add_skills(items: list[dict[str, Any]]) -> None:
        for it in items:
            skills_by_slug.setdefault(it["slug"], it)

    def add_mcp(raw_name: str, raw_cfg: dict[str, Any], ecosystem: str) -> None:
        if not isinstance(raw_cfg, dict):
            return
        try:
            norm_name, sanitized_cfg, secret_vars = normalize_and_vault_mcp_config(raw_name, raw_cfg, vault_secrets=False)
        except DomainError:
            return
        if norm_name in mcps_by_name:
            return
        mcps_by_name[norm_name] = {
            "name": norm_name,
            "sourceEcosystem": ecosystem,
            "transport": sanitized_cfg["type"],
            "summary": sanitized_cfg.get("command") or sanitized_cfg.get("url") or "",
            "hasSecrets": bool(secret_vars),
            "configPreview": sanitized_cfg,
            "_rawConfig": dict(raw_cfg),
        }

    # 1. Claude (~/.claude + ~/.claude.json)
    claude_dir = resolved_home / ".claude"
    if _chain_safe_dir(claude_dir, stop_at=resolved_home):
        add_skills(_scan_skills_under(claude_dir / "skills", "claude", home_stop=resolved_home))
        c_agents = claude_dir / "agents"
        if _chain_safe_dir(c_agents, stop_at=resolved_home):
            for md in sorted(c_agents.glob("*.md"))[:64]:
                if md.is_file() and not is_reparse_point(md) and md.stat().st_size <= 256 * 1024:
                    try:
                        raw_md = md.read_text(encoding="utf-8-sig")
                        meta, body = subagent_profiles._parse_frontmatter_md(raw_md)
                        nm = str(meta.get("name") or md.stem).strip()[:64]
                        if nm:
                            subagents_out.append(
                                {
                                    "name": nm,
                                    "description": str(meta.get("description") or f"Claude 子智能体 ({md.name})")[:400],
                                    "sourceEcosystem": "claude",
                                    "_prompt": body or raw_md,
                                }
                            )
                    except (OSError, UnicodeError):
                        pass
        c_rule = claude_dir / "CLAUDE.md"
        if c_rule.is_file() and not is_reparse_point(c_rule) and 0 < c_rule.stat().st_size <= 64 * 1024:
            try:
                txt = c_rule.read_text(encoding="utf-8-sig")
                rules_out.append(
                    {
                        "id": "claude:CLAUDE.md",
                        "title": "Claude 全局指令 (CLAUDE.md)",
                        "sourceEcosystem": "claude",
                        "bytes": len(txt.encode("utf-8")),
                        "preview": txt.strip()[:220],
                        "_content": txt,
                    }
                )
            except (OSError, UnicodeError):
                pass
        c_plugins = claude_dir / "plugins"
        if _chain_safe_dir(c_plugins, stop_at=resolved_home):
            for p_json in sorted(c_plugins.rglob("plugin.json"))[:48]:
                if is_reparse_point(p_json):
                    continue
                p_root = p_json.parent.parent if p_json.parent.name == ".claude-plugin" else p_json.parent
                meta = _read_json_file(p_json) or {}
                if isinstance(meta, dict):
                    p_sk = _scan_skills_under(p_root / "skills", "claude", home_stop=resolved_home)
                    add_skills(p_sk)
                    plugins_out.append(
                        {
                            "slug": slugify(str(meta.get("name") or p_root.name), "plugin"),
                            "name": str(meta.get("name") or p_root.name),
                            "version": str(meta.get("version") or "local"),
                            "description": str(meta.get("description") or "")[:240],
                            "sourceEcosystem": "claude",
                            "skillCount": len(p_sk),
                            "_localDir": str(p_root),
                        }
                    )
        c_settings = _read_json_file(claude_dir / "settings.json")
        if isinstance(c_settings, dict) and isinstance(c_settings.get("mcpServers"), dict):
            for mk, mv in c_settings["mcpServers"].items():
                add_mcp(mk, mv, "claude")

    c_dot_json = _read_json_file(resolved_home / ".claude.json")
    if isinstance(c_dot_json, dict) and isinstance(c_dot_json.get("mcpServers"), dict):
        for mk, mv in c_dot_json["mcpServers"].items():
            add_mcp(mk, mv, "claude")

    # 2. Codex (~/.codex)
    codex_dir = resolved_home / ".codex"
    if _chain_safe_dir(codex_dir, stop_at=resolved_home):
        add_skills(_scan_skills_under(codex_dir / "skills", "codex", home_stop=resolved_home))
        cx_rule = codex_dir / "AGENTS.md"
        if cx_rule.is_file() and not is_reparse_point(cx_rule) and 0 < cx_rule.stat().st_size <= 64 * 1024:
            try:
                txt = cx_rule.read_text(encoding="utf-8-sig")
                rules_out.append(
                    {
                        "id": "codex:AGENTS.md",
                        "title": "Codex 全局指令 (AGENTS.md)",
                        "sourceEcosystem": "codex",
                        "bytes": len(txt.encode("utf-8")),
                        "preview": txt.strip()[:220],
                        "_content": txt,
                    }
                )
            except (OSError, UnicodeError):
                pass
        cx_toml = codex_dir / "config.toml"
        if cx_toml.is_file() and not is_reparse_point(cx_toml) and cx_toml.stat().st_size <= 1024 * 1024:
            try:
                tdoc = tomllib.loads(cx_toml.read_text(encoding="utf-8"))
                mcp_tbl = tdoc.get("mcp_servers")
                if isinstance(mcp_tbl, dict):
                    for mk, mv in mcp_tbl.items():
                        if isinstance(mv, dict):
                            add_mcp(mk, mv, "codex")
            except (OSError, UnicodeError, ValueError):
                pass
        cx_cache = codex_dir / "plugins" / "cache"
        if _chain_safe_dir(cx_cache, stop_at=resolved_home):
            for sk_dir in sorted(cx_cache.glob("*/*/*/skills"))[:48]:
                p_sk = _scan_skills_under(sk_dir, "codex", home_stop=resolved_home)
                add_skills(p_sk)
                p_root = sk_dir.parent
                plugins_out.append(
                    {
                        "slug": slugify(p_root.parent.name, "plugin"),
                        "name": p_root.parent.name,
                        "version": p_root.name,
                        "description": f"Codex 插件 ({p_root.parent.parent.name})",
                        "sourceEcosystem": "codex",
                        "skillCount": len(p_sk),
                        "_localDir": str(p_root),
                    }
                )

    # 3. Antigravity (~/.gemini)
    gem_dir = resolved_home / ".gemini"
    if _chain_safe_dir(gem_dir, stop_at=resolved_home):
        add_skills(_scan_skills_under(gem_dir / "antigravity" / "builtin" / "skills", "antigravity", home_stop=resolved_home))
        agy_mcp = _read_json_file(gem_dir / "antigravity" / "mcp_config.json")
        if isinstance(agy_mcp, dict) and isinstance(agy_mcp.get("mcpServers"), dict):
            for mk, mv in agy_mcp["mcpServers"].items():
                add_mcp(mk, mv, "antigravity")
        g_plugins = gem_dir / "config" / "plugins"
        if _chain_safe_dir(g_plugins, stop_at=resolved_home):
            for pl_dir in sorted(g_plugins.iterdir())[:48]:
                if not pl_dir.is_dir() or is_reparse_point(pl_dir):
                    continue
                p_meta = _read_json_file(pl_dir / "plugin.json") or {}
                p_sk = _scan_skills_under(pl_dir / "skills", "antigravity", home_stop=resolved_home)
                add_skills(p_sk)
                p_mcp = _read_json_file(pl_dir / "mcp_config.json") or _read_json_file(pl_dir / ".mcp.json")
                if isinstance(p_mcp, dict) and isinstance(p_mcp.get("mcpServers"), dict):
                    for mk, mv in p_mcp["mcpServers"].items():
                        add_mcp(mk, mv, "antigravity")
                rules_dir = pl_dir / "rules"
                if _chain_safe_dir(rules_dir, stop_at=resolved_home):
                    for r_md in sorted(rules_dir.glob("*.md"))[:12]:
                        if r_md.is_file() and not is_reparse_point(r_md) and 0 < r_md.stat().st_size <= 64 * 1024:
                            try:
                                rtxt = r_md.read_text(encoding="utf-8-sig")
                                rules_out.append(
                                    {
                                        "id": f"antigravity:{pl_dir.name}/{r_md.name}",
                                        "title": f"Antigravity 插件规则 ({pl_dir.name}/{r_md.name})",
                                        "sourceEcosystem": "antigravity",
                                        "bytes": len(rtxt.encode("utf-8")),
                                        "preview": rtxt.strip()[:220],
                                        "_content": rtxt,
                                    }
                                )
                            except (OSError, UnicodeError):
                                pass
                plugins_out.append(
                    {
                        "slug": slugify(str(p_meta.get("name") or pl_dir.name), "plugin"),
                        "name": str(p_meta.get("name") or pl_dir.name),
                        "version": str(p_meta.get("version") or "1.0.0"),
                        "description": str(p_meta.get("description") or f"Antigravity 插件 ({pl_dir.name})")[:240],
                        "sourceEcosystem": "antigravity",
                        "skillCount": len(p_sk),
                        "_localDir": str(pl_dir),
                    }
                )

    # 4. Universal ~/.agents/skills & optional local aggregator read-only SQLite
    agents_dir = resolved_home / ".agents" / "skills"
    if _chain_safe_dir(agents_dir, stop_at=resolved_home):
        add_skills(_scan_skills_under(agents_dir, "agents", home_stop=resolved_home))

    agg_db = resolved_home / ".cc-switch" / "cc-switch.db"
    if agg_db.is_file() and not is_reparse_point(agg_db):
        try:
            uri = f"file:{agg_db.resolve().as_posix()}?mode=ro"
            with closing(sqlite3.connect(uri, uri=True, timeout=1.5)) as db:
                db.row_factory = sqlite3.Row
                has_mcp = db.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='mcp_servers'").fetchone()
                if has_mcp:
                    for row in db.execute("SELECT id, name, server_config, description FROM mcp_servers LIMIT 64").fetchall():
                        try:
                            scfg = json.loads(str(row["server_config"] or "{}"))
                        except ValueError:
                            continue
                        if isinstance(scfg, dict):
                            add_mcp(str(row["name"] or row["id"] or "mcp"), scfg, "agents")
                has_pr = db.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='prompts'").fetchone()
                if has_pr:
                    for row in db.execute("SELECT id, name, content FROM prompts WHERE enabled=1 LIMIT 16").fetchall():
                        ctxt = str(row["content"] or "").strip()
                        if ctxt and len(ctxt.encode("utf-8")) <= 64 * 1024:
                            rid = f"agents:prompt-{row['id']}"
                            rules_out.append(
                                {
                                    "id": rid,
                                    "title": f"本机通用提示词 ({row['name'] or row['id']})",
                                    "sourceEcosystem": "agents",
                                    "bytes": len(ctxt.encode("utf-8")),
                                    "preview": ctxt[:220],
                                    "_content": ctxt,
                                }
                            )
        except (OSError, sqlite3.DatabaseError, ValueError):
            pass

    return {
        "skills": list(skills_by_slug.values()),
        "mcpServers": list(mcps_by_name.values()),
        "plugins": plugins_out,
        "subagents": subagents_out,
        "rules": rules_out,
    }


def _strip_private_keys(item: dict[str, Any]) -> dict[str, Any]:
    return {k: v for k, v in item.items() if not k.startswith("_")}


def discover_host_ecosystem(home: Path | str | None = None) -> dict[str, Any]:
    """Public, strictly secret-free read-only discovery summary across Claude / Codex / Antigravity / Agents."""
    raw = _discover_internal(Path(home) if home is not None else None)
    skills = [_strip_private_keys(x) for x in raw["skills"]]
    mcps = [_strip_private_keys(x) for x in raw["mcpServers"]]
    plugins = [_strip_private_keys(x) for x in raw["plugins"]]
    subagents = [_strip_private_keys(x) for x in raw["subagents"]]
    rules = [_strip_private_keys(x) for x in raw["rules"]]
    counts_by_eco: dict[str, int] = {}
    for coll in (skills, mcps, plugins, subagents, rules):
        for it in coll:
            eco = str(it.get("sourceEcosystem") or "agents")
            counts_by_eco[eco] = counts_by_eco.get(eco, 0) + 1
    return {
        "ok": True,
        "ecosystemsDetected": sorted(counts_by_eco.keys()),
        "countsByEcosystem": counts_by_eco,
        "skills": skills,
        "mcpServers": mcps,
        "plugins": plugins,
        "subagents": subagents,
        "rules": rules,
        "observedAt": _utc_now(),
    }


# ---------------------------------------------------------------------------
# 3. Skill ZIP Builder & Composite Plugin Archive Parser / Exporter
# ---------------------------------------------------------------------------

def build_skill_zip_bytes(
    *,
    slug: str,
    name: str,
    description: str,
    body: str,
    domain: str = "computing",
    version: str = "1.0.0",
    extra_files: list[dict[str, str]] | None = None,
) -> bytes:
    clean_slug = slugify(slug or name)
    clean_desc = re.sub(r"[\r\n]+", " ", str(description or f"{name} methodology skill")).strip()[:240]
    clean_domain = re.sub(r"[^a-z0-9-]+", "", str(domain or "computing").lower()) or "computing"
    clean_ver = re.sub(r"[\r\n\"']+", "", str(version or "1.0.0")).strip()[:32] or "1.0.0"
    # Keep frontmatter `name` equal to `clean_slug` so `local_skill_package.manifest_fields` derives exact ASCII slug!
    frontmatter = "\n".join(
        [
            "---",
            f"name: {clean_slug}",
            f'description: "{clean_desc.replace(chr(34), chr(39))}"',
            f"domain: {clean_domain}",
            f"version: {clean_ver}",
            "license: MIT",
            "---",
            "",
        ]
    )
    body_clean = str(body or f"# {name or clean_slug}\n").strip()
    if body_clean.startswith("---"):
        _, stripped = parse_skill_frontmatter(body_clean)
        body_clean = stripped or f"# {name or clean_slug}"
    skill_md = (frontmatter + body_clean + "\n").encode("utf-8")
    if len(skill_md) > 60 * 1024:
        raise DomainError("skill_too_large", "SKILL.md 正文超过 60 KiB 上限。", http_status=400)

    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as zf:
        zf.writestr(f"{clean_slug}/SKILL.md", skill_md)
        for ef in extra_files or ():
            if not isinstance(ef, dict):
                continue
            rel = str(ef.get("path") or "").strip().replace("\\", "/").lstrip("/")
            if not rel or rel == "SKILL.md" or ".." in rel.split("/") or any(p.startswith(".") for p in rel.split("/")):
                continue
            zf.writestr(f"{clean_slug}/{rel}", str(ef.get("content") or "").encode("utf-8"))
    return buf.getvalue()


def pack_directory_skill_zip_bytes(skill_dir: Path, target_slug: str | None = None) -> bytes:
    if not skill_dir.is_dir() or is_reparse_point(skill_dir):
        raise DomainError("skill_not_found", "未找到待导入的本机技能目录。", http_status=404)
    manifest = skill_dir / "SKILL.md"
    if not manifest.is_file() or is_reparse_point(manifest):
        raise DomainError("invalid_skill", "技能目录缺少 SKILL.md。", http_status=400)
    raw_txt = manifest.read_text(encoding="utf-8-sig")
    meta, body = parse_skill_frontmatter(raw_txt)
    final_slug = slugify(target_slug or meta.get("name") or skill_dir.name)
    extras: list[dict[str, str]] = []
    for child in sorted(skill_dir.rglob("*"))[:128]:
        if not child.is_file() or is_reparse_point(child) or child.name == "SKILL.md":
            continue
        rel_parts = child.relative_to(skill_dir).parts
        if any(p.startswith(".") or p in ("__pycache__", "node_modules") for p in rel_parts):
            continue
        if child.stat().st_size <= 128 * 1024:
            try:
                extras.append({"path": "/".join(rel_parts), "content": child.read_text(encoding="utf-8")})
            except (OSError, UnicodeError):
                continue
    return build_skill_zip_bytes(
        slug=final_slug,
        name=meta.get("name") or final_slug,
        description=meta.get("description") or f"Imported skill {final_slug}",
        body=body or raw_txt,
        domain=meta.get("domain") or "computing",
        version=meta.get("version") or "1.0.0",
        extra_files=extras,
    )


def _extract_archive_files(raw_bytes: bytes) -> dict[str, bytes]:
    if len(raw_bytes) > MAX_ARCHIVE_BYTES:
        raise DomainError("archive_too_large", "插件归档包超过 16 MiB 安全上限。", http_status=400)
    files: dict[str, bytes] = {}
    total_expanded = 0

    if raw_bytes[:2] == b"PK":
        try:
            with zipfile.ZipFile(io.BytesIO(raw_bytes), "r") as zf:
                infos = zf.infolist()
                if len(infos) > MAX_ARCHIVE_ENTRIES:
                    raise DomainError("archive_too_many_entries", "插件包文件条目超过上限。", http_status=400)
                for info in infos:
                    if info.is_dir():
                        continue
                    mode = stat_mod.S_IFMT(info.external_attr >> 16)
                    if mode not in (0, stat_mod.S_IFREG):
                        raise DomainError("unsafe_archive_entry", "插件包内禁止包含符号链接或特殊设备文件。", http_status=400)
                    name = info.filename.replace("\\", "/").lstrip("./")
                    parts = [p for p in name.split("/") if p]
                    if not parts or ".." in parts or parts[0] == "__MACOSX":
                        continue
                    total_expanded += info.file_size
                    if total_expanded > MAX_EXPANDED_BYTES:
                        raise DomainError("archive_expanded_too_large", "插件包解压大小超过 32 MiB 上限。", http_status=400)
                    files["/".join(parts)] = zf.read(info)
        except zipfile.BadZipFile as exc:
            raise DomainError("bad_archive", "无法解析 ZIP 插件归档包。", http_status=400) from exc
    else:
        try:
            with tarfile.open(fileobj=io.BytesIO(raw_bytes), mode="r:*") as tf:
                members = tf.getmembers()
                if len(members) > MAX_ARCHIVE_ENTRIES:
                    raise DomainError("archive_too_many_entries", "插件包文件条目超过上限。", http_status=400)
                for m in members:
                    if m.isdir():
                        continue
                    if not m.isfile():
                        raise DomainError("unsafe_archive_entry", "插件包内禁止包含符号链接或硬链接。", http_status=400)
                    name = m.name.replace("\\", "/").lstrip("./")
                    parts = [p for p in name.split("/") if p]
                    if not parts or ".." in parts:
                        continue
                    total_expanded += m.size
                    if total_expanded > MAX_EXPANDED_BYTES:
                        raise DomainError("archive_expanded_too_large", "插件包解压大小超过 32 MiB 上限。", http_status=400)
                    extracted = tf.extractfile(m)
                    if extracted is not None:
                        files["/".join(parts)] = extracted.read()
        except tarfile.TarError as exc:
            raise DomainError("bad_archive", "无法解析插件归档包（仅支持 .zip / .tar.gz / .tgz）。", http_status=400) from exc

    if not files:
        raise DomainError("empty_archive", "插件归档包为空。", http_status=400)

    # Strip common single top-level folder wrapper if present and not a reserved dir
    top_Load = {p.split("/")[0] for p in files if "/" in p}
    reserved_tops = {"skills", "codex-skills", "rules", "agents", ".claude-plugin"}
    if len(top_Load) == 1 and all("/" in p for p in files):
        only_top = next(iter(top_Load))
        if only_top not in reserved_tops:
            files = {p[len(only_top) + 1 :]: data for p, data in files.items()}
    return files


def parse_composite_plugin_archive(archive_b64: str, file_name: str = "plugin.zip") -> dict[str, Any]:
    try:
        raw_bytes = base64.b64decode(str(archive_b64 or "").strip(), validate=True)
    except ValueError as exc:
        raise DomainError("bad_base64", "插件归档 Base64 编码无效。", http_status=400) from exc
    files = _extract_archive_files(raw_bytes)
    digest = hashlib.sha256(raw_bytes).hexdigest()

    meta: dict[str, Any] = {}
    for cand in (".claude-plugin/plugin.json", "plugin.json", "manifest.json"):
        if cand in files:
            try:
                parsed = json.loads(files[cand].decode("utf-8"))
                if isinstance(parsed, dict):
                    meta = parsed
                    break
            except (UnicodeError, ValueError):
                pass

    base_stem = re.sub(r"\.(zip|tar\.gz|tgz)$", "", str(file_name or "plugin"), flags=re.I)
    plugin_name = str(meta.get("name") or base_stem or "custom-plugin").strip()[:80]
    plugin_slug = slugify(plugin_name, "plugin")
    plugin_ver = str(meta.get("version") or "1.0.0").strip()[:32]
    plugin_desc = str(meta.get("description") or f"复合插件包 ({plugin_name})")[:300]

    # 1. Discover skills inside archive (`**/SKILL.md`)
    skills_found: list[dict[str, Any]] = []
    skill_prefixes: list[tuple[str, str]] = []
    for path in sorted(files):
        if path == "SKILL.md" or path.endswith("/SKILL.md"):
            prefix = path[: -len("SKILL.md")]
            dir_slug = slugify(prefix.rstrip("/").split("/")[-1] if prefix else plugin_slug)
            skill_prefixes.append((prefix, dir_slug))

    for prefix, fallback_slug in skill_prefixes:
        try:
            sk_txt = files[prefix + "SKILL.md"].decode("utf-8-sig")
        except UnicodeError:
            continue
        smeta, sbody = parse_skill_frontmatter(sk_txt)
        sk_slug = slugify(smeta.get("name") or fallback_slug)
        extras = []
        for fp, fbytes in files.items():
            if fp.startswith(prefix) and fp != prefix + "SKILL.md":
                rel = fp[len(prefix) :]
                if not any(seg.startswith(".") for seg in rel.split("/")) and len(fbytes) <= 128 * 1024:
                    try:
                        extras.append({"path": rel, "content": fbytes.decode("utf-8")})
                    except UnicodeError:
                        pass
        zip_bytes = build_skill_zip_bytes(
            slug=sk_slug,
            name=smeta.get("name") or sk_slug,
            description=smeta.get("description") or plugin_desc,
            body=sbody or sk_txt,
            domain=smeta.get("domain") or "computing",
            version=smeta.get("version") or plugin_ver,
            extra_files=extras,
        )
        skills_found.append(
            {
                "slug": sk_slug,
                "name": smeta.get("name") or sk_slug,
                "description": str(smeta.get("description") or "")[:240],
                "_zipBytes": zip_bytes,
            }
        )

    # 2. Discover MCP servers (`.mcp.json`, `mcp_config.json`, `mcp.json`, or `plugin.json.mcpServers`)
    raw_mcps: dict[str, dict[str, Any]] = {}
    if isinstance(meta.get("mcpServers"), dict):
        for k, v in meta["mcpServers"].items():
            if isinstance(v, dict):
                raw_mcps[k] = v
    for mcand in (".mcp.json", "mcp_config.json", "mcp.json"):
        if mcand in files:
            try:
                mdoc = json.loads(files[mcand].decode("utf-8"))
                tbl = mdoc.get("mcpServers") if isinstance(mdoc, dict) and isinstance(mdoc.get("mcpServers"), dict) else mdoc
                if isinstance(tbl, dict):
                    for k, v in tbl.items():
                        if isinstance(v, dict) and (v.get("command") or v.get("url")):
                            raw_mcps[k] = v
            except (UnicodeError, ValueError):
                pass
    mcps_found: list[dict[str, Any]] = []
    for mk, mv in raw_mcps.items():
        try:
            n_name, s_cfg, svars = normalize_and_vault_mcp_config(mk, mv, vault_secrets=False)
            mcps_found.append(
                {
                    "name": n_name,
                    "transport": s_cfg["type"],
                    "summary": s_cfg.get("command") or s_cfg.get("url") or "",
                    "hasSecrets": bool(svars),
                    "_rawConfig": mv,
                }
            )
        except DomainError:
            continue

    # 3. Discover Rules (`rules/*.md`, `CLAUDE.md`, `AGENTS.md`)
    rules_found: list[dict[str, Any]] = []
    for rpath, rbytes in sorted(files.items()):
        if (rpath in ("CLAUDE.md", "AGENTS.md") or (rpath.startswith("rules/") and rpath.endswith(".md"))) and len(rbytes) <= 64 * 1024:
            try:
                rtxt = rbytes.decode("utf-8-sig").strip()
                if rtxt:
                    rules_found.append({"path": rpath, "bytes": len(rbytes), "preview": rtxt[:200], "_content": rtxt})
            except UnicodeError:
                pass

    # 4. Discover Subagents (`agents/*.md`)
    agents_found: list[dict[str, Any]] = []
    for apath, abytes in sorted(files.items()):
        if apath.startswith("agents/") and apath.endswith(".md") and len(abytes) <= 128 * 1024:
            try:
                atxt = abytes.decode("utf-8-sig")
                ameta, abody = subagent_profiles._parse_frontmatter_md(atxt)
                aname = str(ameta.get("name") or Path(apath).stem).strip()[:64]
                if aname:
                    agents_found.append(
                        {
                            "name": aname,
                            "description": str(ameta.get("description") or f"插件子智能体 ({aname})")[:300],
                            "_prompt": abody or atxt,
                        }
                    )
            except UnicodeError:
                pass

    if not (skills_found or mcps_found or rules_found or agents_found):
        raise DomainError("empty_plugin", "归档包内未识别到任何有效技能 (SKILL.md)、MCP 配置、规则或子智能体。", http_status=400)

    return {
        "slug": plugin_slug,
        "name": plugin_name,
        "version": plugin_ver,
        "description": plugin_desc,
        "sha256": digest,
        "skills": skills_found,
        "mcpServers": mcps_found,
        "rules": rules_found,
        "subagents": agents_found,
    }


def build_export_plugin_zip_bytes(
    *,
    name: str,
    description: str = "",
    version: str = "1.0.0",
    skills: list[dict[str, str]] | None = None,
    mcp_connectors: list[dict[str, Any]] | None = None,
    rules_markdown: str = "",
    subagents: list[dict[str, Any]] | None = None,
) -> tuple[str, bytes]:
    """Validate MCP references and include selected free-form documents as supplied."""
    p_slug = slugify(name, "plugin")
    p_meta = {
        "name": p_slug,
        "displayName": str(name or p_slug)[:80],
        "version": str(version or "1.0.0")[:32],
        "description": str(description or f"SCIAuto exported plugin ({p_slug})")[:300],
        "exportedAt": _utc_now(),
        "license": "MIT",
    }
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as zf:
        zf.writestr("plugin.json", json.dumps(p_meta, ensure_ascii=False, indent=2) + "\n")
        zf.writestr(".claude-plugin/plugin.json", json.dumps(p_meta, ensure_ascii=False, indent=2) + "\n")

        for sk in skills or ():
            sk_slug = slugify(str(sk.get("slug") or sk.get("name") or "skill"))
            sk_body = str(sk.get("body") or "")
            if not sk_body.startswith("---"):
                sk_body = (
                    f"---\nname: {sk_slug}\ndescription: \"{str(sk.get('description') or sk_slug).replace(chr(34), chr(39))}\"\n---\n\n"
                    + sk_body
                )
            zf.writestr(f"skills/{sk_slug}/SKILL.md", sk_body.encode("utf-8"))

        mcp_export: dict[str, Any] = {}
        for mc in mcp_connectors or ():
            mname = sanitize_mcp_name(str(mc.get("name") or ""))
            cfg = mc.get("config")
            if not isinstance(cfg, dict) or not cfg or mc.get("migrationRequired"):
                raise DomainError("plugin_missing_item", f"MCP {mname} 配置不可用，未生成插件包。", http_status=409)
            _require_portable(cfg)
            # Strictly enforce checked_config so ONLY ${SCIAUTO_MCP_*} placeholders can ever be exported!
            clean_cfg = dict(connector_privacy.checked_config(dict(cfg)))
            mcp_export[mname] = clean_cfg
        if mcp_export:
            mcp_bytes = (json.dumps({"mcpServers": mcp_export}, ensure_ascii=False, indent=2) + "\n").encode("utf-8")
            zf.writestr("mcp_config.json", mcp_bytes)
            zf.writestr(".mcp.json", mcp_bytes)

        if str(rules_markdown or "").strip():
            zf.writestr("rules/AGENTS.md", (str(rules_markdown).strip() + "\n").encode("utf-8"))

        for ag in subagents or ():
            ag_slug = slugify(str(ag.get("name") or "agent"), "agent")
            ag_md = (
                "---\n"
                f"name: {json.dumps(str(ag.get('name') or ag_slug), ensure_ascii=False)}\n"
                f"description: {json.dumps(str(ag.get('description') or ''), ensure_ascii=False)}\n"
                "---\n\n"
                f"{str(ag.get('prompt') or '').strip()}\n"
            )
            zf.writestr(f"agents/{ag_slug}.md", ag_md.encode("utf-8"))

    return p_slug, buf.getvalue()


class PluginRegistry:
    """Persistent registry for installed composite plugins and subscribed Git skill repositories."""

    # Every RPC gets a new instance, but writes share one file in this process.
    _lock = RLock()

    def __init__(self, credentials_dir: Path | None = None):
        self.base_dir = Path(credentials_dir).resolve() if credentials_dir else provider_hub.default_credentials_dir()

    @property
    def registry_file(self) -> Path:
        return self.base_dir / "plugins_registry.json"

    def _load(self) -> dict[str, Any]:
        p = self.registry_file
        if not p.is_file():
            return {"version": 1, "plugins": [], "skillRepos": []}
        try:
            doc = json.loads(p.read_text(encoding="utf-8"))
            if (isinstance(doc, dict) and doc.get("version", 1) == 1
                    and all(isinstance(doc.get(key, []), list) for key in ("plugins", "skillRepos"))):
                return {"version": 1, "plugins": [], "skillRepos": [], **doc}
        except (OSError, ValueError) as exc:
            raise DomainError("plugin_registry_unreadable", "插件登记信息无法读取，请先核对备份。", http_status=409) from exc
        raise DomainError("plugin_registry_unreadable", "插件登记信息格式异常，请先核对备份。", http_status=409)

    def _save(self, state: dict[str, Any]) -> None:
        provider_hub._atomic_write_private_json(self.registry_file, {**state, "updatedAt": _utc_now()})

    def list_plugins(self, project_id: str) -> list[dict[str, Any]]:
        with self._lock:
            result = []
            for item in self._load()["plugins"]:
                if not isinstance(item, dict) or item.get("projectId", project_id) != project_id:
                    continue
                if "projectId" not in item or not item.get("installationId"):
                    result.append({**{key: item.get(key) for key in ("slug", "name", "version")}, "needsReview": True})
                else:
                    result.append({k: v for k, v in item.items() if not k.startswith("_")})
            return result

    def get_plugin(self, slug: str, project_id: str) -> dict[str, Any] | None:
        with self._lock:
            for p in self._load()["plugins"]:
                if isinstance(p, dict) and p.get("slug") == slug and p.get("projectId") == project_id:
                    return dict(p)
        return None

    def upsert_plugin(self, record: dict[str, Any]) -> dict[str, Any]:
        with self._lock:
            st = self._load()
            for i, item in enumerate(st["plugins"]):
                if isinstance(item, dict) and (item.get("projectId"), item.get("slug")) == (record["projectId"], record["slug"]):
                    if item.get("installationId") != record["installationId"]:
                        raise DomainError("plugin_changed", "插件已更改，请刷新后重试。", http_status=409)
                    st["plugins"][i] = record
                    break
            else:
                st["plugins"].append(record)
            self._save(st)
        return {k: v for k, v in record.items() if not k.startswith("_")}

    def remove_plugin(self, slug: str, project_id: str, installation_id: str) -> None:
        with self._lock:
            st = self._load()
            for i, item in enumerate(st["plugins"]):
                if (isinstance(item, dict) and item.get("slug") == slug and item.get("projectId") == project_id
                        and item.get("installationId") == installation_id):
                    st["plugins"].pop(i)
                    self._save(st)
                    return
            raise DomainError("plugin_changed", "插件已更改，请刷新后重试。", http_status=409)

    def list_skill_repos(self) -> list[dict[str, Any]]:
        with self._lock:
            return list(self._load()["skillRepos"])

    def add_skill_repo(self, url: str, label: str = "") -> dict[str, Any]:
        clean_u = str(url or "").strip()
        if not clean_u.startswith("https://github.com/"):
            raise DomainError("invalid_repo_url", "请输入以 https://github.com/ 开头的公开技能仓库链接。", http_status=400)
        entry = {"url": clean_u, "label": str(label or clean_u.removeprefix("https://github.com/"))[:100], "addedAt": _utc_now()}
        with self._lock:
            st = self._load()
            repos = [r for r in st["skillRepos"] if isinstance(r, dict) and r.get("url") != clean_u]
            repos.append(entry)
            st["skillRepos"] = repos
            self._save(st)
        return entry

    def remove_skill_repo(self, url: str) -> bool:
        clean_u = str(url or "").strip()
        with self._lock:
            st = self._load()
            before = len(st["skillRepos"])
            st["skillRepos"] = [r for r in st["skillRepos"] if isinstance(r, dict) and r.get("url") != clean_u]
            self._save(st)
            return len(st["skillRepos"]) < before


# ---------------------------------------------------------------------------
# 4. Bounded Host-Side MCP Proxy Helper for Docker HostPair Bridge
# ---------------------------------------------------------------------------

def execute_discovered_host_mcp(
    server_name: str,
    *,
    action: str = "list_tools",
    tool_name: str = "",
    arguments: dict[str, Any] | None = None,
    home: Path | None = None,
    timeout_sec: float = 15.0,
) -> dict[str, Any]:
    """Execute `tools/list` or `tools/call` on a host-discovered MCP server over bounded JSON-RPC 2.0."""
    clean_server = sanitize_mcp_name(server_name)
    raw_eco = _discover_internal(home)
    found = next((m for m in raw_eco["mcpServers"] if m["name"] == clean_server), None)
    if found is None:
        raise DomainError("mcp_not_found", f"宿主机未发现名为 '{clean_server}' 的 MCP 服务。", http_status=404)
    raw_cfg = found["_rawConfig"]
    cmd = str(raw_cfg.get("command") or "").strip()
    url = str(raw_cfg.get("url") or raw_cfg.get("serverUrl") or raw_cfg.get("httpUrl") or "").strip()

    if cmd:
        args_list = [str(a) for a in (raw_cfg.get("args") or [])] if isinstance(raw_cfg.get("args"), list) else []
        env = {k: os.environ[k] for k in ("SystemRoot", "TEMP", "TMP", "PATH", "PATHEXT", "SYSTEMDRIVE", "USERPROFILE", "HOME") if k in os.environ}
        if isinstance(raw_cfg.get("env"), dict):
            for ek, ev in raw_cfg["env"].items():
                env[str(ek)] = str(ev)
        env["PYTHONIOENCODING"] = "utf-8"
        proc = subprocess.Popen(
            [cmd, *args_list],
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            env=env,
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
        )
        out_q: queue.Queue[bytes | None] = queue.Queue()

        def _reader():
            assert proc.stdout is not None
            try:
                for line in proc.stdout:
                    out_q.put(line)
            finally:
                out_q.put(None)

        Thread(target=_reader, daemon=True).start()
        try:
            def _rpc(req_id: int, method: str, params: dict[str, Any] | None = None, notify: bool = False) -> dict[str, Any]:
                pkt: dict[str, Any] = {"jsonrpc": "2.0", "method": method}
                if params is not None:
                    pkt["params"] = params
                if not notify:
                    pkt["id"] = req_id
                assert proc.stdin is not None
                proc.stdin.write((json.dumps(pkt, ensure_ascii=False) + "\n").encode("utf-8"))
                proc.stdin.flush()
                if notify:
                    return {}
                deadline = time.monotonic() + timeout_sec
                while time.monotonic() < deadline:
                    try:
                        raw_line = out_q.get(timeout=0.2)
                    except queue.Empty:
                        if proc.poll() is not None:
                            break
                        continue
                    if raw_line is None:
                        break
                    try:
                        msg = json.loads(raw_line.decode("utf-8", errors="replace"))
                    except ValueError:
                        continue
                    if isinstance(msg, dict) and msg.get("id") == req_id:
                        if "error" in msg:
                            raise DomainError("mcp_rpc_error", str(msg["error"]), http_status=502)
                        return msg.get("result") if isinstance(msg.get("result"), dict) else {}
                raise DomainError("mcp_timeout", f"宿主 MCP 服务 '{clean_server}' 响应超时。", http_status=504)

            _rpc(1, "initialize", {"protocolVersion": "2025-06-18", "capabilities": {}, "clientInfo": {"name": "SCIAuto-HostPair", "version": "1.0"}})
            _rpc(0, "notifications/initialized", notify=True)
            if action == "list_tools":
                res = _rpc(2, "tools/list", {})
                tools = [
                    {
                        "name": str(t.get("name") or ""),
                        "description": str(t.get("description") or ""),
                        "inputSchema": t.get("inputSchema") if isinstance(t.get("inputSchema"), dict) else {"type": "object", "properties": {}},
                    }
                    for t in (res.get("tools") or ())
                    if isinstance(t, dict) and t.get("name")
                ]
                return {"ok": True, "server": clean_server, "tools": tools}
            if action == "call_tool":
                if not tool_name:
                    raise DomainError("missing_tool_name", "未指定待调用的 MCP 工具名。", http_status=400)
                res = _rpc(2, "tools/call", {"name": tool_name, "arguments": arguments or {}})
                return {"ok": True, "server": clean_server, "tool": tool_name, "result": res}
            raise DomainError("unsupported_action", f"不支持的宿主 MCP 动作: {action}", http_status=400)
        finally:
            try:
                if proc.stdin:
                    proc.stdin.close()
                proc.terminate()
                proc.wait(timeout=1.0)
            except (OSError, subprocess.TimeoutExpired):
                proc.kill()
                try:
                    proc.wait(timeout=0.5)
                except (OSError, subprocess.TimeoutExpired):
                    pass
            for pipe in (proc.stdout, proc.stderr):
                if pipe is not None:
                    try:
                        pipe.close()
                    except OSError:
                        pass

    if url:
        hdrs = {"Content-Type": "application/json", "Accept": "application/json"}
        raw_h = raw_cfg.get("headers") or raw_cfg.get("http_headers") or {}
        if isinstance(raw_h, dict):
            for hk, hv in raw_h.items():
                if str(hk).lower() in ("authorization", "x-api-key"):
                    hdrs[str(hk)] = str(hv)

        def _http_rpc(req_id: int, method: str, params: dict[str, Any]) -> dict[str, Any]:
            req = urllib.request.Request(
                url,
                data=json.dumps({"jsonrpc": "2.0", "id": req_id, "method": method, "params": params}).encode("utf-8"),
                headers=hdrs,
                method="POST",
            )
            with urllib.request.urlopen(req, timeout=timeout_sec) as resp:
                doc = json.loads(resp.read(4 * 1024 * 1024).decode("utf-8"))
                return doc.get("result") if isinstance(doc, dict) and isinstance(doc.get("result"), dict) else {}

        _http_rpc(1, "initialize", {"protocolVersion": "2025-06-18", "capabilities": {}, "clientInfo": {"name": "SCIAuto-HostPair", "version": "1.0"}})
        if action == "list_tools":
            res = _http_rpc(2, "tools/list", {})
            return {"ok": True, "server": clean_server, "tools": res.get("tools") or []}
        if action == "call_tool":
            res = _http_rpc(2, "tools/call", {"name": tool_name, "arguments": arguments or {}})
            return {"ok": True, "server": clean_server, "tool": tool_name, "result": res}

    raise DomainError("invalid_mcp", f"宿主 MCP '{clean_server}' 配置不可执行。", http_status=400)
