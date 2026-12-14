"""A4 Declarative Scientific Subagent Profiles (`.sciauto/agents/*.md`)
and Evidence Citation Policy Enforcement.
"""
from __future__ import annotations
from dataclasses import dataclass
import hashlib
import json
from pathlib import Path
import re
import sqlite3

from . import models
from .event_log import host_control_write_scope, record_host_file_digest, is_reparse_or_link

DEFAULT_RO_TOOLS: tuple[str, ...] = (
    "sciauto_list_files",
    "sciauto_read_file",
    "sciauto_literature_search",
    "sciauto_literature_read",
    "sciauto_inspect_table_precision",
)

_CITATION_EVIDENCE_RE = re.compile(
    r"(?:@turn:[0-9a-f]{8,64}"
    r"|\b10\.\d{4,9}/[^\s,;)\]]+"
    r"|[A-Za-z0-9_./\-]+\.[A-Za-z0-9]{1,8}:L?\d+"
    r"|\bL\d+(?:\s*[-–]\s*L?\d+)?\b"
    r"|第\s*\d+\s*[行页段节表图])",
    re.I,
)


@dataclass(frozen=True)
class SubagentProfile:
    name: str
    model: str
    tools: tuple[str, ...]
    max_rounds: int
    max_tokens: int
    write_scope: str
    network: str
    evidence_policy: str
    output_schema: str
    system_prompt: str
    profile_sha256: str
    source: str = "builtin"
    label: str = ""


def _sha256_text(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def _parse_frontmatter_md(raw_text: str) -> tuple[dict[str, object], str]:
    text = raw_text.lstrip("\ufeff")
    if not text.startswith("---\n") and not text.startswith("---\r\n"):
        return {}, text.strip()
    lines = text.splitlines()
    end_idx = None
    for idx in range(1, len(lines)):
        if lines[idx].strip() == "---":
            end_idx = idx
            break
    if end_idx is None:
        return {}, text.strip()
    meta: dict[str, object] = {}
    for ln in lines[1:end_idx]:
        s = ln.strip()
        if not s or s.startswith("#") or ":" not in s:
            continue
        k, v = s.split(":", 1)
        key = k.strip()
        val = v.strip()
        if val.startswith(("[",'"',"{")):
            try:
                meta[key] = json.loads(val)
                continue
            except ValueError:
                pass
        if val.startswith("[") and val.endswith("]"):
            items = [x.strip().strip("'\"") for x in val[1:-1].split(",") if x.strip()]
            meta[key] = items
        elif val.isdigit():
            meta[key] = int(val)
        else:
            meta[key] = val.strip("'\"")
    body = "\n".join(lines[end_idx + 1 :]).strip()
    return meta, body


def builtin_profiles() -> dict[str, SubagentProfile]:
    specs = (
        ("stats-reviewer", "统计与实验设计", "你是统计方法与实验设计独立审稿专家，严格核验独立实验单元、自由度、方差齐性与多重比较校正。"),
        ("literature-reviewer", "文献与创新性", "你是近邻文献与首创性核查专家，交叉比对原始论文全文、DOI 与同义等价解法。"),
        ("figure-reviewer", "图表与误差棒", "你是科学图表与误差棒视觉一致性审稿专家，逐项核对坐标轴量纲、色盲安全与正文数值对齐。"),
        ("manuscript-reviewer", "文稿论证", "你是学术手稿论证链与声称边界审稿专家，定位过度外推、孤立手抄数值与逻辑跳步。"),
        ("repro-reviewer", "数据与可复现性", "你是计算可复现性与数据血缘审计专家，核查随机种子、环境锁定、原始数据只读性与脚本闭合性。"),
    )
    out: dict[str, SubagentProfile] = {}
    for slug, label, prompt in specs:
        digest = _sha256_text(f"{slug}|final_review|{prompt}")
        out[slug] = SubagentProfile(
            name=slug, label=label,
            model="",
            tools=DEFAULT_RO_TOOLS,
            max_rounds=6,
            max_tokens=4096,
            write_scope="none",
            network="none",
            evidence_policy="cite_turn_or_line",
            output_schema="",
            system_prompt=prompt,
            profile_sha256=digest,
            source="builtin",
        )
    return out


def export_profile_markdown(
    workspace_path: str | Path | None,
    *,
    filename: str,
    name: str,
    description: str = "",
    prompt: str = "",
    skills: list[str] | tuple[str, ...] = (),
    mcp_servers: list[dict] | tuple[dict, ...] = (),
) -> Path | None:
    if workspace_path is None:
        return None
    root = Path(workspace_path).resolve()
    if not (root / ".sciauto" / "project.sqlite3").is_file():
        return None
    agents_dir = root / ".sciauto" / "agents"
    agents_dir.mkdir(parents=True, exist_ok=True)
    target = agents_dir / f"{filename}.md"
    clean_desc = re.sub(r"[\r\n]+", " ", str(description or "")).strip()
    front = [
        "---",
        "name: "+json.dumps(name,ensure_ascii=False),
        "description: "+json.dumps(clean_desc,ensure_ascii=False),
        "skills: "+json.dumps(list(skills),ensure_ascii=False),
        "mcpServers: "+json.dumps(list(mcp_servers),ensure_ascii=False),
        "evidence_policy: cite_turn_or_line",
        "---",
        str(prompt or "").strip(),
        "",
    ]
    raw_bytes = "\n".join(front).encode("utf-8")
    with host_control_write_scope(target):
        target.write_bytes(raw_bytes)
        record_host_file_digest(target, hashlib.sha256(raw_bytes).hexdigest(), raw_bytes)
    return target


def remove_profile_markdown(workspace_path: str | Path | None, *, filename: str) -> bool:
    if workspace_path is None or not filename:
        return False
    target = Path(workspace_path).resolve() / ".sciauto" / "agents" / f"{filename}.md"
    if not target.is_file():
        return False
    with host_control_write_scope(target):
        target.unlink(missing_ok=True)
        record_host_file_digest(target, None, None)
    return True


def _load_sqlite_profiles(root: Path, registry: dict[str, SubagentProfile]) -> None:
    db_file = root / ".sciauto" / "project.sqlite3"
    if not db_file.is_file():
        return
    try:
        conn = sqlite3.connect(db_file.as_uri() + "?mode=ro", uri=True, timeout=3.0)
        try:
            has_tbl = conn.execute(
                "SELECT 1 FROM sqlite_master WHERE type='table' AND name='subagent_profiles'"
            ).fetchone()
            if not has_tbl:
                return
            rows = conn.execute("SELECT filename, fields FROM subagent_profiles ORDER BY name_key").fetchall()
        finally:
            conn.close()
    except (OSError, sqlite3.Error):
        return
    for fname, raw_fields in rows:
        try:
            data = json.loads(raw_fields)
        except (TypeError, ValueError):
            continue
        name = str(data.get("name") or fname).strip()
        if not name:
            continue
        prompt = str(data.get("prompt") or "").strip() or f"你是科研专家角色 {name}。"
        registry[name] = SubagentProfile(
            name=name,
            model="",
            tools=DEFAULT_RO_TOOLS,
            max_rounds=6,
            max_tokens=4096,
            write_scope="none",
            network="none",
            evidence_policy="cite_turn_or_line",
            output_schema="",
            system_prompt=prompt,
            profile_sha256=_sha256_text(raw_fields),
            source=f"sqlite:subagent_profiles/{fname}",
        )


def load_profiles(workspace_path: str | Path | None = None) -> dict[str, SubagentProfile]:
    registry = builtin_profiles()
    if workspace_path is None:
        return registry
    root = Path(workspace_path).resolve()
    _load_sqlite_profiles(root, registry)
    agents_dir = root / ".sciauto" / "agents"
    if not agents_dir.is_dir() or is_reparse_or_link(agents_dir):
        return registry
    for md_file in sorted(agents_dir.glob("*.md")):
        if is_reparse_or_link(md_file) or md_file.stat().st_nlink != 1:
            continue
        try:
            raw = md_file.read_text(encoding="utf-8")
        except OSError:
            continue
        meta, body = _parse_frontmatter_md(raw)
        name = str(meta.get("name") or md_file.stem).strip()
        model_id = str(meta.get("model") or "").strip()
        if models.is_paid_relay_model(model_id):
            raise PermissionError(f"子智能体档案 `{name}` 禁止绑定付费中转模型: {model_id}")
        raw_tools = meta.get("tools")
        tools = tuple(str(t) for t in raw_tools) if isinstance(raw_tools, list) and raw_tools else DEFAULT_RO_TOOLS
        max_rounds = max(1, min(int(meta.get("max_rounds") or 6), 12))
        max_tokens = max(256, min(int(meta.get("max_tokens") or 4096), 16384))
        registry[name] = SubagentProfile(
            name=name,
            model=model_id,
            tools=tools,
            max_rounds=max_rounds,
            max_tokens=max_tokens,
            write_scope=str(meta.get("write_scope") or "none"),
            network=str(meta.get("network") or "none"),
            evidence_policy=str(meta.get("evidence_policy") or "none"),
            output_schema=str(meta.get("output_schema") or ""),
            system_prompt=body or f"你是科研专家角色 {name}。",
            profile_sha256=_sha256_text(raw),
            source=f".sciauto/agents/{md_file.name}",
        )
    return registry


def builtin_summaries(workspace):
    """Show only built-ins still active after resolving project profile overrides."""
    return [
        {"name": p.name, "label": p.label, "model": p.model, "maxRounds": p.max_rounds,
         "writeScope": p.write_scope, "evidencePolicy": p.evidence_policy}
        for p in load_profiles(workspace).values() if p.source == "builtin"
    ]


def check_evidence_policy(profile: SubagentProfile, summary_text: str) -> tuple[bool, str]:
    text = str(summary_text or "").strip()
    if not text:
        return False, "子智能体返回内容为空"
    if profile.evidence_policy != "cite_turn_or_line":
        return True, ""
    if _CITATION_EVIDENCE_RE.search(text):
        return True, ""
    return False, f"档案 `{profile.name}` 要求 `cite_turn_or_line`，但结论缺少文件行号（如 file.py:L10）、@turn 或 DOI 证据锚点"
