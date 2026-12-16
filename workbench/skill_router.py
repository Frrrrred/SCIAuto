"""Magpie & Anthropic Single-Loop Progressive Skill Router (`workbench/skill_router.py`).

Consolidates built-in MIT skills (`sciauto/builtin_skills/*`), project-scoped skills (`.agents/skills/*`),
and optional host skills behind:
1) A compact `<1500 char` router index (preventing 80KB system-prompt bloat and KV-cache churn),
2) `sciauto_activate_skill(slug, section?)` for progressive on-demand loading in both main turns and `/goal`,
3) `sciauto_find_tools` & `sciauto_call_tool` for cache-stable specialist & built-in MCP tool invocation.
"""
from __future__ import annotations

from pathlib import Path
import json
import re

from sciauto.builtin_skills import BUILTIN_SKILLS_DIR

ACTIVATE_SKILL_NAME = "sciauto_activate_skill"
ACTIVATE_SKILL_LABEL = "按需装载科研方法论与工程技能包"
ACTIVATE_SKILL_SCHEMA = {
    "name": ACTIVATE_SKILL_NAME,
    "description": (
        "Progressively load the full instructions (or a specific section) of a SCIAuto scientific or engineering skill "
        "by slug without bloating the session system prompt."
    ),
    "input_schema": {
        "type": "object",
        "properties": {
            "slug": {"type": "string", "description": "Skill slug (e.g. 'sciauto-idea-mve', 'sciauto-office-hours-gate')."},
            "section": {"type": "string", "description": "Optional heading filter to load only a specific section."},
        },
        "required": ["slug"],
        "additionalProperties": False,
    },
}

FIND_TOOLS_NAME = "sciauto_find_tools"
FIND_TOOLS_LABEL = "按需检索专业科研与学术MCP工具"
FIND_TOOLS_SCHEMA = {
    "name": FIND_TOOLS_NAME,
    "description": (
        "Search all specialist SCIAuto toolpacks and the built-in 20-source sciauto-research-mcp server by keyword "
        "without mutating the session Prompt-Cache tool header."
    ),
    "input_schema": {
        "type": "object",
        "properties": {
            "query": {"type": "string", "description": "Keyword or capability (e.g. 'arxiv tex', 'citation', 'blind', 'dag')."},
            "limit": {"type": "integer", "default": 10},
        },
        "required": ["query"],
        "additionalProperties": False,
    },
}

CALL_TOOL_NAME = "sciauto_call_tool"
CALL_TOOL_LABEL = "缓存稳定调用专业工具或内置学术MCP"
CALL_TOOL_SCHEMA = {
    "name": CALL_TOOL_NAME,
    "description": (
        "Invoke a specialist SCIAuto tool or a built-in `sciauto-research-mcp` tool (`paper_search`, "
        "`paper_fetch_arxiv_tex`, `paper_download_verified_pdf`, `paper_extract_sections`, `paper_citation_graph`, "
        "`dataset_verify`, `citation_verify`) discovered via `sciauto_find_tools`."
    ),
    "input_schema": {
        "type": "object",
        "properties": {
            "tool_name": {"type": "string", "description": "Target tool name."},
            "arguments": {"type": "object", "description": "JSON arguments for the target tool."},
        },
        "required": ["tool_name"],
        "additionalProperties": False,
    },
}


def _parse_frontmatter(raw_md: str) -> tuple[dict[str, str], str]:
    text = str(raw_md or "")
    if not text.startswith("---\n"):
        return {}, text
    end = text.find("\n---", 4)
    if end < 0:
        return {}, text
    header = text[4:end]
    body = text[end + 4 :].lstrip("\r\n")
    meta: dict[str, str] = {}
    for line in header.splitlines():
        if ":" not in line:
            continue
        k, v = line.split(":", 1)
        meta[k.strip().lower()] = v.strip().strip('"').strip("'")
    return meta, body


def _read_skill_dir(skill_dir: Path, source_kind: str) -> dict | None:
    from .identity import is_reparse_or_link
    md_path = skill_dir / "SKILL.md"
    if is_reparse_or_link(skill_dir) or is_reparse_or_link(md_path) or not md_path.is_file():
        return None
    raw = md_path.read_text(encoding="utf-8-sig", errors="replace")
    meta, body = _parse_frontmatter(raw)
    slug = re.sub(r"[^a-z0-9\-]+", "-", (meta.get("name") or skill_dir.name).lower()).strip("-")
    if not slug:
        return None
    return {
        "slug": slug,
        "name": meta.get("name") or slug,
        "description": meta.get("description") or "",
        "license": meta.get("license") or ("MIT" if source_kind == "builtin" else "unspecified"),
        "domain": meta.get("domain") or "research",
        "version": meta.get("version") or "2.0.0",
        "source": source_kind,
        "allowAutomatic": (meta.get("user-invocable","true").lower() != "false"
                           and meta.get("disable-model-invocation","false").lower() != "true"
                           and meta.get("scope","").lower() != "team"),
        "aliases": [s.strip() for s in str(meta.get("aliases") or "").split(",") if re.fullmatch(r"[a-z0-9][a-z0-9-]*",s.strip())],
        "dir": str(skill_dir),
        "body": body,
        "raw": raw,
    }


def discover_builtin_skills() -> list[dict]:
    if not BUILTIN_SKILLS_DIR.is_dir():
        return []
    out = []
    for child in sorted(BUILTIN_SKILLS_DIR.iterdir()):
        if child.is_dir() and not child.name.startswith((".", "_")):
            parsed = _read_skill_dir(child, "builtin")
            if parsed:
                out.append(parsed)
    return out


def discover_all_available_skills(project_path: str | Path | None = None, *, include_host: bool = False) -> list[dict]:
    seen: set[str] = set()
    items: list[dict] = []
    if project_path:
        from .identity import is_reparse_or_link
        proj_skills = Path(project_path) / ".agents" / "skills"
        if not any(is_reparse_or_link(p) for p in (proj_skills.parent,proj_skills)) and proj_skills.is_dir():
            for child in sorted(proj_skills.iterdir()):
                if is_reparse_or_link(child) or is_reparse_or_link(child / "SKILL.md"):
                    seen.add(child.name.lower())
                    continue
                if child.is_dir() and not child.name.startswith("."):
                    item = _read_skill_dir(child, "project")
                    if item and item["slug"] not in seen:
                        seen.add(item["slug"])
                        items.append(item)
    for item in discover_builtin_skills():
        if item["slug"] not in seen:
            seen.add(item["slug"])
            items.append(item)
    if include_host:
        host_dir = Path.home() / ".agents" / "skills"
        if host_dir.is_dir():
            for child in sorted(host_dir.iterdir())[:80]:
                if child.is_dir() and not child.name.startswith("."):
                    item = _read_skill_dir(child, "host")
                    if item and item["slug"] not in seen:
                        seen.add(item["slug"])
                        items.append(item)
    # Apply model eligibility after shadowing so a disabled override cannot unveil a builtin.
    return items if include_host else [item for item in items if item.get("allowAutomatic", True)]


def resolve_skill_markdown(project_path: str | Path | None, slug: str) -> tuple[dict, str] | None:
    if not str(slug or "").strip():
        return None
    return _match_skill(discover_all_available_skills(project_path, include_host=True), slug)


def _match_skill(items, slug):
    target = str(slug or "").strip().lower()
    if not target:
        return None
    for item in items:
        if item["slug"]==target or item["name"].lower()==target:return item,item["body"]
    matches=[item for item in items if target in item.get("aliases",[])]
    if len(matches)>1:raise ValueError("技能别名对应多个来源，请使用具体名称")
    return (matches[0],matches[0]["body"]) if matches else None


def build_compact_skill_index(
    project_path: str | Path | None = None,
    *,
    max_chars: int = 1500,
    include_toolpacks: bool = True,
) -> str:
    """Build the cache-stable router block: toolpack catalog first, then as many skills as fit the budget."""
    skills = discover_all_available_skills(project_path, include_host=False)
    catalog = ""
    if include_toolpacks:
        from . import toolpack_router

        catalog = toolpack_router.build_toolpack_catalog()
    if not skills:
        return catalog
    header = "【可用科研技能（需要时调用 `sciauto_activate_skill` 加载，勿凭猜测跳步）】\n"
    lines: list[str] = []
    used = len(catalog) + len(header)
    omitted = 0
    for idx, s in enumerate(skills):
        short_desc = s["description"]
        if len(short_desc) > 44:
            short_desc = short_desc[:41].rsplit(" ", 1)[0] + "..."
        entry = f"- `{s['slug']}`: {short_desc}\n"
        if used + len(entry) + 48 > max_chars:
            omitted = len(skills) - idx
            break
        lines.append(entry)
        used += len(entry)
    if omitted > 0:
        lines.append(f"- …另有 {omitted} 项技能可通过 `sciauto_activate_skill` 加载。\n")
    return catalog + header + "".join(lines)


def _managed_skills(ctx):
    from contextlib import nullcontext
    from sciauto.sqlite_utils import table_exists

    db = getattr(ctx, "bound_db", None)
    project = getattr(ctx, "host_project", None)
    if db is None and project is None:
        return set()
    with (nullcontext(db) if db is not None else project.transaction()) as conn:
        if not table_exists(conn, "team_skill_policy"):
            return set()
        return {row[0] for row in conn.execute("SELECT slug FROM team_skill_policy")}


def activate_skill(ctx, args: dict | None) -> dict:
    payload = args if isinstance(args, dict) else {}
    slug = str(payload.get("slug") or "").strip()
    section = str(payload.get("section") or "").strip().lower()
    proj = getattr(ctx, "project_path", None)
    # Model tool arguments never confer access to host roots. Explicit choices use the turn resolver.
    items = discover_all_available_skills(proj, include_host=False)
    if any(item["source"] == "project" for item in items):
        managed = _managed_skills(ctx)
        items = [item for item in items if item["source"] != "project" or item["slug"] not in managed]
    found = _match_skill(items, slug)
    if found is None:
        avail = [s["slug"] for s in items]
        return {"ok": False, "error": f"未找到技能 `{slug}`", "availableSlugs": avail}
    info, body = found
    selected_text = body
    if section:
        chunks = re.split(r"(?m)^(?=##+\s+)", body)
        matched = [c for c in chunks if section in c.partition("\n")[0].lower()]
        if matched:
            selected_text = "\n\n".join(matched)
    return {
        "ok": True,
        "slug": info["slug"],
        "domain": info["domain"],
        "license": info["license"],
        "source": info["source"],
        "content": selected_text,
    }


def _specialists(modules):
    """Share the declared specialist set between search and dispatch."""
    from . import agent_tools, toolpack_router

    for spec in agent_tools.native_pack_specs(toolpack_router.NATIVE_PACK_IDS):
        yield spec.schema, spec.pack_id
    for mod in modules:
        handlers = getattr(mod, "HANDLERS", {})
        for schema in getattr(mod, "SCHEMAS", ()):
            if callable(handlers.get(schema["name"])):
                toolpack_router.check_native_names((schema["name"],))
                yield schema, None


def _searchable_tools(ctx, query):
    from . import models, process_monitor, research_mcp_server, toolpack_router

    if process_monitor.project_safe_mode(getattr(ctx, "project_path", None)):
        return
    toolpack_router.check_native_names(s["name"] for s in research_mcp_server.MCP_TOOLS)
    toolpack_router.check_native_names(research_mcp_server._TOOL_ALIASES)
    matched = toolpack_router.match_intent_packs(query)
    for schema, pack_id in _specialists(toolpack_router.iter_loaded_optional_modules()):
        if getattr(ctx, "plan_mode", False) and not models.is_plan_mode_safe_tool(schema["name"]):
            continue
        yield schema, "specialist", pack_id in matched
    for schema in research_mcp_server.MCP_TOOLS:
        yield schema, "research_mcp", False


def _search_score(name, description, tokens):
    if not tokens:
        return 1
    return sum(3 if t in name else int(t in description) for t in tokens)


def _search_result(ctx, item):
    """Discovery reports prerequisites without starting a runtime or opening credentials."""
    from copy import deepcopy
    from .tools_pkg import GLOBAL_TOOL_REGISTRY
    item["inputSchema"] = deepcopy(item["inputSchema"])
    spec = GLOBAL_TOOL_REGISTRY.get(item["name"])
    if spec and spec.requirements:
        status = "unverified" if getattr(ctx, "project_path", None) else "project_required"
        item.update(label=spec.label, packId=spec.pack_id,
                    runtime={"status": status, "requires": spec.requirements})
    return item


def find_tools(ctx, args: dict | None) -> dict:
    payload = args if isinstance(args, dict) else {}
    q = str(payload.get("query") or "").strip().lower()
    limit = max(1, min(int(payload.get("limit") or 10), 25))
    tokens = [t for t in re.split(r"[\s,;/|_-]+", q) if t]

    candidates: list[tuple[bool, int, dict]] = []
    for schema, kind, matched in _searchable_tools(ctx, q):
        name, description = schema["name"], schema.get("description", "")
        score = _search_score(name.lower(), description.lower(), tokens)
        if matched or score:
            item = {"name": name, "kind": kind, "description": description,
                    "inputSchema": schema.get("input_schema", schema.get("inputSchema", {}))}
            candidates.append((matched, score, item))

    candidates.sort(key=lambda row: (not row[0], -row[1], row[2]["name"]))
    return {"ok": True, "query": q, "matches": [_search_result(ctx, item) for _, _, item in candidates[:limit]]}


def _call_specialist(ctx, name, arguments):
    from . import agent_tools

    modules = agent_tools.ensure_registered()
    if not any(schema["name"] == name for schema, _ in _specialists(modules.values())):
        raise ValueError(f"Unknown tool: {name!r}")
    # The target tool still requires its own permission checks and approval ticket.
    output = agent_tools.execute_tool(ctx, name, arguments)
    return json.loads(output) if isinstance(output, str) else output


def _call_bound_cli(ctx, arguments):
    action = arguments.get("action", "schemas")
    if action == "build":
        raise ValueError("MCP 不提供包装器写入")
    if action == "execute" and getattr(ctx, "plan_mode", False):
        raise PermissionError("当前会话处于只读规划模式")
    return _call_specialist(ctx, "sciauto_cli_factory", dict(arguments, action=action))


def call_discovered_tool(ctx, args: dict | None) -> dict:
    from . import research_mcp_server, toolpack_router

    payload = args if isinstance(args, dict) else {}
    tname = str(payload.get("tool_name") or "").strip()
    targs = payload.get("arguments") if isinstance(payload.get("arguments"), dict) else {}
    if not tname:
        raise ValueError("tool_name is required")

    mcp_names = {t["name"] for t in research_mcp_server.MCP_TOOLS} | set(research_mcp_server._TOOL_ALIASES.keys())
    if tname in mcp_names:
        toolpack_router.check_native_names((tname,))
        eff_targs = dict(targs)
        if getattr(ctx, "project_path", None) is not None and "project_path" not in eff_targs:
            eff_targs["project_path"] = str(ctx.project_path)
        if tname == "bound_scientific_cli":
            return _call_bound_cli(ctx, eff_targs)
        return research_mcp_server.dispatch_research_mcp_tool(tname, eff_targs)

    return _call_specialist(ctx, tname, targs)
