"""Magpie & Anthropic Single-Loop Progressive Skill Router (`workbench/skill_router.py`).

Consolidates built-in MIT skills (`sciauto/builtin_skills/*`), project-scoped skills (`.agents/skills/*`),
and optional host skills behind:
1) A compact `<1500 char` router index (preventing 80KB system-prompt bloat and KV-cache churn),
2) `sciauto_activate_skill(slug, section?)` for progressive on-demand loading in both main turns and `/goal`,
3) `sciauto_find_tools` & `sciauto_call_tool` for cache-stable specialist & built-in MCP tool invocation.
"""
from __future__ import annotations

from hashlib import sha256
from itertools import islice
from pathlib import Path
import json
import re

from sciauto.builtin_skills import BUILTIN_SKILLS_DIR

MAX_SKILL_BYTES = 8 << 20

ACTIVATE_SKILL_NAME = "sciauto_activate_skill"
ACTIVATE_SKILL_LABEL = "按需装载科研方法论与工程技能包"
ACTIVATE_SKILL_SCHEMA = {
    "name": ACTIVATE_SKILL_NAME,
    "description": "Read one skill section. Set outline=true for headings first. Slug alone requests full instructions.",
    "input_schema": {
        "type": "object",
        "properties": {
            "slug": {"type": "string", "description": "Skill slug (e.g. 'sciauto-idea-mve', 'sciauto-office-hours-gate')."},
            "section": {"type": "string", "description": "Heading title, or #number from the outline with sourceSha256."},
            "outline": {"type": "boolean"},
            "sourceSha256": {"type": "string", "description": "Require this skill file revision."},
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
        "Find specialist SCIAuto and built-in research MCP tools by name or keyword. "
        "Use paper_search for multi-source literature, then sciauto_call_tool with the returned name and arguments."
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
        "Invoke a specialist or built-in research MCP tool discovered via sciauto_find_tools."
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
    try:
        with md_path.open("rb") as stream:
            data = stream.read(MAX_SKILL_BYTES+1)
        if len(data)>MAX_SKILL_BYTES or b"\x00" in data:
            return None
        raw = data.decode("utf-8-sig").replace("\r\n","\n").replace("\r","\n")
    except (OSError,UnicodeDecodeError):
        return None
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
        "version": meta.get("version") or "unspecified",
        "sourceSha256": sha256(data).hexdigest(),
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
                    if item is None and (child/"SKILL.md").exists():
                        # An unreadable override must not expose the same-named builtin.
                        seen.add(child.name.lower())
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

    db = getattr(ctx, "bound_db", None) or getattr(ctx, "readonly_db", None)
    project = getattr(ctx, "host_project", None)
    if db is None and project is None:
        return set()
    with (nullcontext(db) if db is not None else project.transaction()) as conn:
        if not table_exists(conn, "team_skill_policy"):
            return set()
        return {row[0] for row in conn.execute("SELECT slug FROM team_skill_policy")}


_HEADING = re.compile(r" {0,3}(#{1,6})(?:[ \t]+(.*)|$)")
_FENCE = re.compile(r" {0,3}(`{3,}|~{3,})(.*)")
_OUTLINE_LIMIT = 32
_HEADING_LIMIT = 4096


def _headings(body):
    """ATX heading offsets, ignoring fenced examples and indented code."""
    closing = None
    for line in re.finditer(r"(?m)^.+",body):
        text = line[0]
        if closing:
            if closing.fullmatch(text):
                closing = None
            continue
        fence = _FENCE.fullmatch(text)
        if fence and (fence[1][0] == "~" or "`" not in fence[2]):
            closing = re.compile(r" {0,3}" + fence[1][0] + "{%d,}[ \t]*" % len(fence[1]))
            continue
        heading = _HEADING.fullmatch(text)
        if heading:
            title = re.sub(r"[ \t]+#+$", "", (heading[2] or "").rstrip()).strip()
            yield line.start(), len(heading[1]), title


def _outline(headings):
    sections = []
    for i, (_, level, title) in enumerate(headings[:_OUTLINE_LIMIT],1):
        safe = "".join(c for c in title[:96] if c.isprintable())
        sections.append(dict(id=f"#{i}", level=level, title=safe))
    return dict(sections=sections, truncated=len(headings)>len(sections) or any(
        len(h[2])>96 for h in headings[:_OUTLINE_LIMIT]))


def _select(headings, section, pinned):
    if not isinstance(section,str) or not section.strip():
        return None
    query = section.strip().casefold()
    if re.fullmatch(r"#[1-9][0-9]{0,7}",query):
        index = int(query[1:])-1
        return index if pinned and index<len(headings) else None
    return _match_title(headings, re.sub(r"^#{1,6}[ \t]+", "", query))


def _match_title(headings, query):
    exact, partial = [], []
    for i, (_, _, title) in enumerate(headings):
        if query in title.casefold():
            (exact if query == title.casefold() else partial).append(i)
    hits = exact or partial
    return hits[0] if len(hits)==1 else None


def _instructions(info, body, payload):
    receipt = {key:info[key][:128] for key in ("slug", "domain", "license", "source", "version", "sourceSha256")}
    pinned = "sourceSha256" in payload
    if pinned and payload["sourceSha256"] != info["sourceSha256"]:
        return dict(receipt,ok=False,error="技能来源版本已变化，请重新读取目录。")
    outline = payload.get("outline",False)
    if type(outline) is not bool:
        return dict(receipt,ok=False,error="outline 参数必须为布尔值。")
    if not outline and "section" not in payload:
        return dict(receipt,ok=True,content=body)
    headings = list(islice(_headings(body),_HEADING_LIMIT+1))
    if outline:
        return dict(receipt,ok=True,**_outline(headings))
    if len(headings)>_HEADING_LIMIT:
        return dict(receipt,ok=False,**_outline(headings),error="章节数量过多，无法安全核对标题。请拆分技能或明确选择全文。")
    index = _select(headings,payload["section"],pinned)
    if index is None:
        return dict(receipt,ok=False,**_outline(headings),
                    error="章节不存在或不唯一。请用标题或目录编号和 sourceSha256 重选，确需全文时仅传 slug。")
    return dict(receipt,ok=True,content=_excerpt(body,headings,index))


def _excerpt(body, headings, index):
    start, level, _ = headings[index]
    end = next((pos for pos, depth, _ in headings[index+1:] if depth<=level),len(body))
    return body[start:end].rstrip("\n")


def _model_skills(ctx):
    proj = getattr(ctx, "project_path", None)
    # Model tool arguments never confer access to host roots. Explicit choices use the turn resolver.
    items = discover_all_available_skills(proj, include_host=False)
    if any(item["source"] == "project" for item in items):
        managed = _managed_skills(ctx)
        items = [item for item in items if item["source"] != "project" or
                 (item["slug"] not in managed and Path(item["dir"]).name.lower() not in managed)]
    return items


def activate_skill(ctx, args: dict | None) -> dict:
    payload = args if isinstance(args, dict) else {}
    slug = str(payload.get("slug") or "").strip()
    items = _model_skills(ctx)
    found = _match_skill(items, slug)
    if found is None:
        avail = [s["slug"] for s in items[:_OUTLINE_LIMIT] if len(s["slug"])<=128]
        return {"ok": False, "error": f"未找到可用技能 `{slug[:128]}`", "availableSlugs": avail,
                "truncated": len(avail)<len(items)}
    result = _instructions(*found, payload)
    if hints := _tool_hints(ctx, result.get("content", "")):
        result["toolHints"] = hints
    return result


_TOOL_REF = re.compile(r"(?<![A-Za-z0-9_])[a-z][a-z0-9]*_[a-z0-9_]{1,62}(?![A-Za-z0-9_])")


def _tool_hints(ctx, text):
    """Only advertise discoverable names in the selected text. No calls, mounts or new permissions."""
    if not text or getattr(ctx, "plan_mode", False):
        return None
    from .research_mcp_server import _TOOL_ALIASES
    mentions = {_TOOL_ALIASES.get(m[0], m[0]) for m in islice(_TOOL_REF.finditer(text), 64)}
    if not mentions:
        return None
    available = {s["name"] for s, _, _ in _searchable_tools(ctx, "")}
    names = sorted(available & mentions)
    if names:
        return dict(tools=names, find=FIND_TOOLS_NAME, call=CALL_TOOL_NAME, grantsPermission=False)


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
                yield schema, getattr(mod, "TOOLPACK", None)


def _preferred_tool(query, aliases, packs):
    from . import toolpack_router

    if "://" in query or query.startswith("www."):
        return "sciauto_browser_research"
    if toolpack_router.paper_query(query):
        return "paper_search"
    if "browser" in packs and not any(t in query for t in ("阅读", "读取", "抓取", "浏览", "网页", "browser")):
        return "sciauto_web_search"
    return aliases.get(query, query)


def _searchable_tools(ctx, query):
    from . import models, process_monitor, research_mcp_server, toolpack_router

    if process_monitor.project_safe_mode(getattr(ctx, "project_path", None)):
        return
    toolpack_router.check_native_names(s["name"] for s in research_mcp_server.MCP_TOOLS)
    toolpack_router.check_native_names(research_mcp_server._TOOL_ALIASES)
    matched = toolpack_router.match_intent_packs(query)
    preferred = _preferred_tool(query, research_mcp_server._TOOL_ALIASES, matched)
    for schema, pack_id in _specialists(toolpack_router.iter_loaded_optional_modules()):
        if getattr(ctx, "plan_mode", False) and not models.is_plan_mode_safe_tool(schema["name"]):
            continue
        yield schema, "specialist", 2 if schema["name"] == preferred else int(pack_id in matched)
    if not getattr(ctx,"plan_mode",False):
        for schema in research_mcp_server.MCP_TOOLS:
            yield schema, "research_mcp", 2 if schema["name"] == preferred else 0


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

    candidates: list[tuple[int, int, dict]] = []
    for schema, kind, priority in _searchable_tools(ctx, q):
        name, description = schema["name"], schema.get("description", "")
        score = _search_score(name.lower(), description.lower(), tokens)
        if name == q:
            priority = 3
        if priority or score:
            item = {"name": name, "kind": kind, "description": description,
                    "inputSchema": schema.get("input_schema", schema.get("inputSchema", {}))}
            candidates.append((priority, score, item))

    candidates.sort(key=lambda row: (-row[0], -row[1], row[2]["name"]))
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
        eff_targs = _bound_arguments(ctx,targs)
        if tname == "bound_scientific_cli":
            return _call_bound_cli(ctx, eff_targs)
        if getattr(ctx, "plan_mode", False):
            raise PermissionError("当前会话处于只读规划模式")
        return research_mcp_server.dispatch_research_mcp_tool(tname, eff_targs)

    return _call_specialist(ctx, tname, targs)


def _bound_arguments(ctx,args):
    from . import process_monitor, tool_permissions
    project = getattr(ctx, "project_path", None)
    if process_monitor.project_safe_mode(project):
        raise tool_permissions.ToolDenied("安全模式已暂停可选工具与写操作")
    if "project_path" in args and (not project or args["project_path"] != str(project)):
        raise PermissionError("MCP 工具必须使用当前绑定的工程。")
    return dict(args,project_path=str(project)) if project else dict(args)
