"""Self-contained Cross-IDE Ecosystem RPC Controller (`frontend/local_ecosystem_rpc.py`).

Bridges `workbench.ecosystem_hub` (pure MIT L1 discovery, secret vaulting, `mcpServers` JSON batch parser,
composite plugin parser/exporter, and `PluginRegistry`) with `Library`'s project/host skill stores,
MCP connectors (enforcing two-tier host+project trust and `${SCIAUTO_MCP_*}` secret isolation),
subagents, project/host instruction rules, and Docker `HostPair` container bridging.
"""
from __future__ import annotations

import base64
from collections import Counter
import json
from pathlib import Path
import re
from typing import Any
import urllib.request

from sciauto import route_policy
from sciauto.contracts import DomainError
from workbench import ecosystem_hub, provider_hub


_GH_REPO_RE = re.compile(r"^https://github\.com/([A-Za-z0-9_.-]+)/([A-Za-z0-9_.-]+)(?:/tree/([A-Za-z0-9_./-]+))?/?$")


def _fetch_github_zip_base64(git_url: str) -> tuple[str, str]:
    m = _GH_REPO_RE.match(str(git_url or "").strip())
    if not m:
        raise DomainError("invalid_git_url", "请输入合法的公开 GitHub 仓库地址（https://github.com/owner/repo）。", http_status=400)
    owner, repo, ref = m.group(1), m.group(2).removesuffix(".git"), m.group(3) or "HEAD"
    dl_url = f"https://codeload.github.com/{owner}/{repo}/zip/{ref}"
    req = urllib.request.Request(dl_url, headers={"User-Agent": "SCIAuto-EcosystemHub/1.0"})
    with urllib.request.urlopen(req, timeout=20.0) as resp:
        data = resp.read(ecosystem_hub.MAX_ARCHIVE_BYTES + 1)
    if len(data) > ecosystem_hub.MAX_ARCHIVE_BYTES:
        raise DomainError("archive_too_large", "远端 Git 仓库归档超过 16 MiB 上限。", http_status=400)
    return base64.b64encode(data).decode("ascii"), f"{repo}.zip"


def _resolve_pid(lib, project_key: str) -> str | None:
    clean = str(project_key or "").strip()
    if not clean:
        return None
    if clean == "default":
        return lib.ensure_default_project()["id"]
    return clean


def _upsert_skill_zip(lib, pid: str | None, zip_bytes: bytes, *, scope: str = "project") -> dict[str, Any]:
    import local_skill_package
    import local_skill_updates

    archive_b64 = base64.b64encode(zip_bytes).decode("ascii")
    pkg = local_skill_package.parse(archive_b64)
    use_host = (scope == "host") or not pid
    if use_host:
        anchor_pid = pid or lib.ensure_default_project()["id"]
        prev = lib.inspect_host_skill(anchor_pid, archive_b64)
        saved = lib.install_host_skill(anchor_pid, archive_b64, prev["ticket"])
        return {"slug": pkg.slug, "scope": "host", "revision": saved.get("revision")}

    proj_dir = Path(lib.project_path(pid))
    if (proj_dir / ".agents" / "skills" / pkg.slug).exists():
        with lib.selected(pid) as (proj, lease, _):
            proj.check(lease, "write")
            local_skill_updates.swap(proj, lease, pkg.slug, pkg.files, pkg)
        return {"slug": pkg.slug, "scope": "project", "updated": True}

    prev = lib.inspect_skill(pid, archive_b64)
    lib.install_skill(pid, archive_b64, prev["ticket"])
    return {"slug": pkg.slug, "scope": "project", "updated": False}


def _remove_skill_slug(lib, pid: str | None, slug: str, *, scope: str = "project") -> bool:
    import local_host_skills
    import local_sidebar
    import local_skill_updates

    clean_slug = ecosystem_hub.slugify(slug)
    removed = False
    if scope in ("project", "both") and pid:
        with lib.selected(pid) as (proj, lease, _):
            if (proj.path / ".agents" / "skills" / clean_slug).exists():
                proj.check(lease, "write")
                local_skill_updates.swap(proj, lease, clean_slug, {})
                removed = True
    if scope in ("host", "both") or not pid:
        anchor_pid = pid or lib.ensure_default_project()["id"]
        with local_sidebar.preferences(lib) as db:
            rev, digest, _ = local_host_skills.current(db, clean_slug)
        if digest is not None:
            lib.remove_host_skill(anchor_pid, clean_slug, rev)
            removed = True
    return removed


def _upsert_mcp_connector(
    lib,
    pid: str | None,
    raw_name: str,
    raw_cfg: dict[str, Any],
    *,
    credentials_dir: Path,
) -> dict[str, Any]:
    norm_name, clean_cfg, vaulted_vars = ecosystem_hub.normalize_and_vault_mcp_config(
        raw_name, raw_cfg, vault_secrets=True, credentials_dir=credentials_dir
    )
    # 1. Always upsert into Host Personal Trust registry (key=None) so stdio/authenticated HTTP MCPs pass connector_trust!
    host_items = lib.connectors(None).get("items", [])
    host_existing = next((c for c in host_items if c.get("name") == norm_name), None)
    host_saved = lib.put_connector(
        None,
        host_existing["version"] if host_existing else None,
        {"name": norm_name, "config": clean_cfg},
    )
    out_version = host_saved.get("version")

    # 2. Also upsert into active project connector registry when a project is selected
    if pid:
        proj_items = lib.connectors(pid).get("items", [])
        proj_existing = next((c for c in proj_items if c.get("name") == norm_name), None)
        proj_saved = lib.put_connector(
            pid,
            proj_existing["version"] if proj_existing else None,
            {"name": norm_name, "config": clean_cfg},
        )
        out_version = proj_saved.get("version")

    return {
        "name": norm_name,
        "transport": clean_cfg["type"],
        "config": clean_cfg,
        "vaultedVars": vaulted_vars,
        "version": out_version,
    }


def _remove_mcp_connector(lib, pid: str | None, name: str) -> bool:
    clean_name = ecosystem_hub.sanitize_mcp_name(name)
    removed = False
    if pid:
        proj_c = next((c for c in lib.connectors(pid).get("items", []) if c.get("name") == clean_name), None)
        if proj_c:
            lib.drop_connector(pid, proj_c["version"], clean_name)
            removed = True
    host_c = next((c for c in lib.connectors(None).get("items", []) if c.get("name") == clean_name), None)
    if host_c:
        lib.drop_connector(None, host_c["version"], clean_name)
        removed = True
    return removed


def _upsert_subagent_profile(
    lib,
    pid: str | None,
    *,
    name: str,
    description: str,
    prompt: str,
    skills: list[str] | None = None,
) -> dict[str, Any]:
    clean_name = re.sub(r"[:\r\n/\\]+", "-", str(name or "expert").strip()).lstrip("-")[:64] or "expert"
    clean_desc = str(description or f"科研子智能体 ({clean_name})").strip()[:900] or f"科研子智能体 ({clean_name})"
    clean_prompt = str(prompt or f"你是科研专家 {clean_name}。").strip()[:48000] or f"你是科研专家 {clean_name}。"
    clean_skills = [s for s in (skills or []) if ecosystem_hub.SLUG_RE.fullmatch(str(s))][:50]
    scope_key = pid if pid else None
    existing = next(
        (a for a in lib.subagents(scope_key).get("items", []) if str(a.get("name") or "").casefold() == clean_name.casefold()),
        None,
    )
    saved = lib.save_subagent(
        scope_key,
        existing["filename"] if existing else None,
        existing["version"] if existing else None,
        {
            "name": clean_name,
            "description": clean_desc,
            "prompt": clean_prompt,
            "skills": clean_skills,
            "mcpServers": existing.get("mcpServers", []) if existing else [],
        },
    )
    return {"name": clean_name, "filename": saved.get("filename"), "version": saved.get("version")}


def _remove_subagent_profile(lib, pid: str | None, name: str) -> bool:
    scope_key = pid if pid else None
    existing = next(
        (a for a in lib.subagents(scope_key).get("items", []) if str(a.get("name") or "").casefold() == str(name or "").strip().casefold()),
        None,
    )
    if existing and existing.get("filename") and existing.get("version"):
        lib.delete_subagent(scope_key, existing["filename"], existing["version"])
        return True
    return False


def _append_rule_snippet(lib, pid: str | None, title: str, rule_markdown: str, *, scope: str = "project") -> dict[str, Any]:
    snippet = str(rule_markdown or "").strip()
    if not snippet:
        return {"updated": False}
    marker = f"<!-- sciauto-imported-rule:{title} -->"
    block = f"{marker}\n{snippet}\n<!-- /sciauto-imported-rule:{title} -->"
    if scope == "project" and pid:
        cur = lib.project_instructions(pid)
        cur_txt = str(cur.get("content") or "")
        if marker in cur_txt:
            return {"updated": False, "scope": "project"}
        merged = (cur_txt.rstrip() + "\n\n" + block + "\n").lstrip()
        if len(merged.encode("utf-8")) > 48 * 1024:
            raise DomainError("rules_too_large", "工程指令总长度超过安全上限，请精简后再导入。", http_status=400)
        lib.save_project_instructions(pid, cur.get("version"), merged)
        return {"updated": True, "scope": "project"}

    cur_h = lib.agent_file()
    cur_txt = str(cur_h.get("content") or "")
    if marker in cur_txt:
        return {"updated": False, "scope": "host"}
    merged = (cur_txt.rstrip() + "\n\n" + block + "\n").lstrip()
    if len(merged.encode("utf-8")) > 48 * 1024:
        raise DomainError("rules_too_large", "全局主机指令总长度超过安全上限。", http_status=400)
    lib.save_agent_file(cur_h.get("version"), merged)
    return {"updated": True, "scope": "host"}


_DISCOVERY_KEYS = {"skills": "slug", "mcpServers": "name", "plugins": "slug", "subagents": "name", "rules": "id"}


def _host_discovery(pair):
    if pair is None or not hasattr(pair, "host_ecosystem"):
        return None, {}
    try:
        snapshot = pair.host_ecosystem()
    except Exception as exc:
        return None, {"hostPairNotice": str(exc)[:200]}
    return snapshot if isinstance(snapshot, dict) else None, {}


def _merge_items(local, remote, key):
    items = {row[key]: row for row in local}
    for row in remote:
        if isinstance(row, dict) and row.get(key) and row[key] not in items:
            items[row[key]] = {**row, "viaHostPair": True}
    return list(items.values())


def _merge_discovery_with_host_pair(local_snap: dict[str, Any], pair) -> dict[str, Any]:
    host, notice = _host_discovery(pair)
    if host is None:
        return {**local_snap, "hostPairBridged": False, **notice}
    merged = {
        field: _merge_items(local_snap.get(field, []), host.get(field, []), key)
        for field, key in _DISCOVERY_KEYS.items()
    }
    counts = Counter(str(row.get("sourceEcosystem") or "agents") for rows in merged.values() for row in rows)
    return {
        "ok": True, "hostPairBridged": True, "ecosystemsDetected": sorted(counts),
        "countsByEcosystem": dict(counts), **merged,
    }


def _values(data, key):
    """Both optional request lists and older plugin records may contain null."""
    return data.get(key) or ()


def _scope(args):
    return "host" if str(args.get("scope") or "project") == "host" else "project"


def _required_name(name, code, message):
    clean = str(name or "").strip()
    if not clean:
        raise DomainError(code, message, http_status=400)
    return clean


def _skill_archive(args):
    name = _required_name(args.get("name") or args.get("slug"), "missing_skill_name", "请输入自定义技能名称。")
    return ecosystem_hub.build_skill_zip_bytes(
        slug=ecosystem_hub.slugify(str(args.get("slug") or name)),
        name=name,
        description=str(args.get("description") or f"{name} 科研技能"),
        body=str(args.get("body") or f"# {name}\n"),
        domain=str(args.get("domain") or "computing"),
        version=str(args.get("version") or "1.0.0"),
        extra_files=args.get("extraFiles") if isinstance(args.get("extraFiles"), list) else None,
    )


def _connector_config(args):
    transport = str(args.get("type") or args.get("transport") or "stdio").strip().lower()
    config: dict[str, Any] = {"type": transport}
    if transport == "stdio":
        config["command"] = str(args.get("command") or "").strip()
        config["args"] = args.get("args") or []
        extra = "env"
    else:
        config["url"] = str(args.get("url") or "").strip()
        extra = "headers"
    if isinstance(args.get(extra), dict):
        config[extra] = args[extra]
    return config


def _parse_plugin(args):
    archive = str(args.get("archive") or "").strip()
    file_name = str(args.get("fileName") or "plugin.zip").strip()
    git_url = str(args.get("gitUrl") or "").strip()
    if not archive and git_url:
        archive, file_name = _fetch_github_zip_base64(git_url)
    if not archive:
        raise DomainError("missing_archive", "请上传插件归档包 (.zip/.tar.gz) 或输入公开 GitHub 仓库地址。", http_status=400)
    return ecosystem_hub.parse_composite_plugin_archive(archive, file_name=file_name)


def _plugin_metadata(parsed):
    return {key: parsed[key] for key in ("slug", "name", "version", "description", "sha256")}


def _public_items(rows):
    return [{key: value for key, value in row.items() if not key.startswith("_")} for row in rows]


class _Ecosystem:
    """Request-scoped dependencies. Only operations in _OPERATIONS can be dispatched."""

    def __init__(self, lib, pid):
        self.lib, self.pid = lib, pid
        server = route_policy.registered_server(lib.endpoint) if lib.endpoint is not None else None
        hub = getattr(lib, "_provider_hub", None) or getattr(server, "provider_hub", None)
        self.creds_dir = getattr(hub, "credentials_dir", None) or provider_hub.default_credentials_dir()
        self.pair = getattr(lib, "_host_pair", None) or getattr(server, "host_pair", None)
        self.registry = ecosystem_hub.PluginRegistry(self.creds_dir)

    def authorize(self, mode):
        if self.pid:
            with self.lib.selected(self.pid) as (project, lease, _):
                project.check(lease, mode)
        elif mode != "read":
            self.lib.personal_id()
            with self.lib.profile_scope(None) as (profile, lease):
                profile.check(lease, "write")

    def _publish(self):
        self.lib._publish_event("rail", project=str(self.pid or ""))

    def _save_mcp(self, name, config):
        return _upsert_mcp_connector(self.lib, self.pid, name, config, credentials_dir=self.creds_dir)

    def _save_agent(self, agent):
        fields = {"name": agent["name"], "description": agent["description"], "prompt": agent["_prompt"]}
        _upsert_subagent_profile(self.lib, self.pid, **fields)
        return fields

    def discover(self, args):
        merged = _merge_discovery_with_host_pair(ecosystem_hub.discover_host_ecosystem(), self.pair)
        if args.get("includeDsh") is True:
            import local_dsh
            local_dsh.extend(self.lib,self.pid,self.pair,merged)
        merged["installedPlugins"] = self.registry.list_plugins()
        merged["skillRepos"] = self.registry.list_skill_repos()
        return merged

    def _import_skills(self, slugs, local, scope):
        imported = []
        for item in slugs:
            slug = ecosystem_hub.slugify(str(item))
            directory = Path(local[slug]["localDir"]) if slug in local else None
            if directory and directory.is_dir():
                data = ecosystem_hub.pack_directory_skill_zip_bytes(directory, slug)
            elif hasattr(self.pair, "fetch_host_skill_archive"):
                package = self.pair.fetch_host_skill_archive(slug)
                data = base64.b64decode(str(package.get("archiveBase64") or ""))
                if not data:
                    continue
            else:
                continue
            _upsert_skill_zip(self.lib, self.pid, data, scope=scope)
            imported.append(slug)
        return imported

    def _import_mcps(self, names, local, host):
        imported = []
        for item in names:
            name = ecosystem_hub.sanitize_mcp_name(str(item))
            if name in local:
                config = local[name]["_rawConfig"]
            else:
                match = next((row for row in host.get("mcpServers", []) if row.get("name") == name), None)
                if not match or not isinstance(match.get("configPreview"), dict):
                    continue
                config = match["configPreview"]
            self._save_mcp(name, config)
            imported.append(name)
        return imported

    def import_discovered(self, args):
        scope = _scope(args)
        raw = ecosystem_hub._discover_internal()
        local = {field: {row[_DISCOVERY_KEYS[field]]: row for row in raw[field]}
                 for field in ("skills", "mcpServers", "subagents", "rules")}
        host, _ = _host_discovery(self.pair)
        skills, mcps = [], []
        if "dshSelections" in args:
            import local_dsh
            view = {key:_merge_items(list(local[key].values()), (host or {}).get(key,[]), field)
                    for key,field in _DISCOVERY_KEYS.items() if key in local}
            skills, mcps = local_dsh.install(self,args,scope,view)
        remaining = [v for v in _values(args,"skillSlugs") if v not in skills]
        skills.extend(self._import_skills(remaining, local["skills"], scope))
        others = [v for v in _values(args,"mcpNames") if v not in mcps]
        mcps.extend(self._import_mcps(others, local["mcpServers"], host or {}))
        agents, rules = [], []
        for name in _values(args, "subagentNames"):
            if agent := local["subagents"].get(str(name)):
                agents.append(self._save_agent(agent)["name"])
        for key in _values(args, "ruleIds"):
            if rule := local["rules"].get(str(key)):
                _append_rule_snippet(self.lib, self.pid, rule["id"], rule["_content"], scope=scope)
                rules.append(rule["id"])
        self._publish()
        return {"ok": True, "imported": {"skills": skills, "mcpServers": mcps, "subagents": agents, "rules": rules}}

    def import_mcp_json(self, args):
        parsed = ecosystem_hub.parse_mcp_servers_json(str(args.get("jsonText") or ""))
        if args.get("previewOnly"):
            previews = []
            for key, raw in parsed.items():
                name, cfg, secrets = ecosystem_hub.normalize_and_vault_mcp_config(key, raw, vault_secrets=False)
                previews.append({"name": name, "transport": cfg["type"], "configPreview": cfg, "hasSecrets": bool(secrets)})
            return {"ok": True, "preview": previews}
        details = []
        for name, raw in parsed.items():
            saved = self._save_mcp(name, raw)
            details.append({key: saved[key] for key in ("name", "transport", "version")})
        self._publish()
        return {"ok": True, "imported": [row["name"] for row in details], "connectors": details}

    def create_skill(self, args):
        saved = _upsert_skill_zip(self.lib, self.pid, _skill_archive(args), scope=_scope(args))
        self._publish()
        return {"ok": True, **saved}

    def create_mcp(self, args):
        name = _required_name(args.get("name"), "missing_mcp_name", "请输入 MCP 服务名称。")
        saved = self._save_mcp(name, _connector_config(args))
        probe = None
        if args.get("probe"):
            try:
                probe = self.lib.probe_connector(self.pid, saved["name"], saved["version"])
            except Exception as exc:
                probe = {"error": str(exc)[:240]}
        self._publish()
        return {"ok": True, "connector": saved, "probe": probe}

    def inspect_plugin(self, args):
        parsed = _parse_plugin(args)
        preview = _plugin_metadata(parsed)
        for field in ("skills", "mcpServers", "rules", "subagents"):
            preview[field] = _public_items(parsed[field])
        preview["alreadyInstalled"] = self.registry.get_plugin(parsed["slug"]) is not None
        return {"ok": True, "preview": preview}

    def install_plugin(self, args):
        parsed = _parse_plugin(args)
        scope = _scope(args) if self.pid else "host"
        record = _plugin_metadata(parsed)
        skills, mcps = [], []
        for skill in parsed["skills"]:
            data = skill["_zipBytes"]
            _upsert_skill_zip(self.lib, self.pid, data, scope=scope)
            skills.append({"slug": skill["slug"], "name": skill["name"], "zipBase64": base64.b64encode(data).decode("ascii")})
        for item in parsed["mcpServers"]:
            saved = self._save_mcp(item["name"], item["_rawConfig"])
            mcps.append({"name": saved["name"], "config": saved["config"]})
        agents = [self._save_agent(agent) for agent in parsed["subagents"]]
        for rule in parsed["rules"]:
            _append_rule_snippet(self.lib, self.pid, f"{parsed['slug']}:{rule['path']}", rule["_content"], scope=scope)
        record.update(
            scope=scope, enabled=True, skillSlugs=[s["slug"] for s in skills],
            mcpNames=[m["name"] for m in mcps], subagentNames=[a["name"] for a in agents],
            ruleCount=len(parsed["rules"]), installedAt=ecosystem_hub._utc_now(),
            _storedSkills=skills, _storedMcps=mcps, _storedSubagents=agents,
        )
        saved = self.registry.upsert_plugin(record)
        self._publish()
        return {"ok": True, "plugin": saved}

    def list_plugins(self, args):
        return {"ok": True, "plugins": self.registry.list_plugins()}

    def _plugin(self, args):
        slug = ecosystem_hub.slugify(str(args.get("slug") or ""), "plugin")
        record = self.registry.get_plugin(slug)
        if record is None:
            raise DomainError("plugin_not_found", f"未找到已安装插件 '{slug}'。", http_status=404)
        return slug, record, str(record.get("scope") or "project")

    def _deactivate(self, record, scope):
        for slug in _values(record, "skillSlugs"):
            _remove_skill_slug(self.lib, self.pid, slug, scope=scope)
        for name in _values(record, "mcpNames"):
            _remove_mcp_connector(self.lib, self.pid, name)
        for name in _values(record, "subagentNames"):
            _remove_subagent_profile(self.lib, self.pid, name)

    def _restore(self, record, scope):
        for item in _values(record, "_storedSkills"):
            if item.get("zipBase64"):
                _upsert_skill_zip(self.lib, self.pid, base64.b64decode(item["zipBase64"]), scope=scope)
        for item in _values(record, "_storedMcps"):
            if item.get("name") and isinstance(item.get("config"), dict):
                self._save_mcp(item["name"], item["config"])
        for item in _values(record, "_storedSubagents"):
            if item.get("name"):
                _upsert_subagent_profile(self.lib, self.pid, name=item["name"],
                                         description=item.get("description", ""), prompt=item.get("prompt", ""))

    def toggle_plugin(self, args):
        _, record, scope = self._plugin(args)
        enabled = bool(args.get("enabled", True))
        if enabled:
            self._restore(record, scope)
        else:
            self._deactivate(record, scope)
        record["enabled"] = enabled
        updated = self.registry.upsert_plugin(record)
        self._publish()
        return {"ok": True, "plugin": updated}

    def uninstall_plugin(self, args):
        slug, record, scope = self._plugin(args)
        self._deactivate(record, "both" if scope == "project" else "host")
        self.registry.remove_plugin(slug)
        self._publish()
        return {"ok": True, "removed": slug}

    def _export_skills(self, slugs):
        import local_host_skills

        skills = []
        if self.pid and slugs:
            with self.lib.selected(self.pid) as (project, lease, _):
                for slug in sorted(slugs):
                    try:
                        row, body = local_host_skills.resolved(self.lib, project, lease, slug)
                        skills.append({"slug": slug, "description": row.get("description", ""), "body": body})
                    except Exception:
                        continue
        return skills

    def _export_rules(self, args):
        if args.get("includeProjectRules") and self.pid:
            return str(self.lib.project_instructions(self.pid).get("content") or "")
        if args.get("includeHostRules"):
            return str(self.lib.agent_file().get("content") or "")
        return ""

    def export_plugin(self, args):
        wanted = {ecosystem_hub.slugify(str(s)) for s in _values(args, "skillSlugs")}
        names = {ecosystem_hub.sanitize_mcp_name(str(m)) for m in _values(args, "mcpNames")}
        agents = {str(a).strip().casefold() for a in _values(args, "subagentNames")}
        skills = self._export_skills(wanted)
        connectors = self.lib.connectors(self.pid or None).get("items", [])
        profiles = self.lib.subagents(self.pid or None).get("items", [])
        slug, data = ecosystem_hub.build_export_plugin_zip_bytes(
            name=str(args.get("name") or "sciauto-plugin-pack").strip(),
            description=str(args.get("description") or "").strip(),
            version=str(args.get("version") or "1.0.0"),
            skills=skills,
            mcp_connectors=[c for c in connectors if c.get("name") in names],
            rules_markdown=self._export_rules(args),
            subagents=[a for a in profiles if str(a.get("name") or "").casefold() in agents],
        )
        return {
            "ok": True, "slug": slug, "fileName": f"{slug}.zip", "sizeBytes": len(data),
            "archiveBase64": base64.b64encode(data).decode("ascii"),
        }

    def list_skill_repos(self, args):
        return {"ok": True, "repos": self.registry.list_skill_repos()}

    def add_skill_repo(self, args):
        repo = self.registry.add_skill_repo(str(args.get("url") or ""), label=str(args.get("label") or ""))
        return {"ok": True, "repo": repo, "repos": self.registry.list_skill_repos()}

    def remove_skill_repo(self, args):
        removed = self.registry.remove_skill_repo(str(args.get("url") or ""))
        return {"ok": True, "removed": removed, "repos": self.registry.list_skill_repos()}

    def proxy_host_mcp(self, args):
        if self.pair is None or not hasattr(self.pair, "call_host_mcp"):
            raise DomainError("host_pair_unavailable", "当前未处于容器 HostPair 配对模式。", http_status=400)
        name = ecosystem_hub.sanitize_mcp_name(str(args.get("server") or ""))
        trusted_names = {c.get("name") for c in self.lib.connectors(None).get("items", [])}
        if name not in trusted_names:
            raise DomainError("untrusted_host_mcp", f"请先在扩展中心显式导入并授信宿主 MCP 服务 '{name}'。", http_status=403)
        return self.pair.call_host_mcp(
            name,
            action=str(args.get("action") or "list_tools"),
            tool_name=str(args.get("tool") or ""),
            arguments=args.get("arguments") if isinstance(args.get("arguments"), dict) else None,
        )


# Each public operation declares its permission next to its handler. Never resolve client input via getattr.
_OPERATIONS = {
    "discover": ("read", _Ecosystem.discover),
    "list_plugins": ("read", _Ecosystem.list_plugins),
    "list_skill_repos": ("read", _Ecosystem.list_skill_repos),
    "inspect_plugin": ("read", _Ecosystem.inspect_plugin),
    "export_plugin": ("read", _Ecosystem.export_plugin),
    "import_discovered": ("write", _Ecosystem.import_discovered),
    "import_mcp_json": ("write", _Ecosystem.import_mcp_json),
    "create_skill": ("write", _Ecosystem.create_skill),
    "create_mcp": ("write", _Ecosystem.create_mcp),
    "install_plugin": ("write", _Ecosystem.install_plugin),
    "toggle_plugin": ("write", _Ecosystem.toggle_plugin),
    "uninstall_plugin": ("write", _Ecosystem.uninstall_plugin),
    "add_skill_repo": ("write", _Ecosystem.add_skill_repo),
    "remove_skill_repo": ("write", _Ecosystem.remove_skill_repo),
    "proxy_host_mcp": ("write", _Ecosystem.proxy_host_mcp),
}


def handle_ecosystem_rpc(lib, project: str = "", op: str = "discover", args: dict[str, Any] | None = None) -> dict[str, Any]:
    safe_args = args if isinstance(args, dict) else {}
    safe_op = str(op or safe_args.get("op") or "discover").strip()
    request = _Ecosystem(lib, _resolve_pid(lib, project))
    # Preserve the write check even when an unknown operation will be rejected.
    mode, handler = _OPERATIONS.get(safe_op, ("write", None))
    request.authorize(mode)
    if handler is None:
        raise DomainError("unsupported_ecosystem_op", f"不支持的扩展中心操作: {safe_op}", http_status=400)
    return handler(request, safe_args)
