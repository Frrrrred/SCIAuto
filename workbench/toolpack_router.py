"""Progressive toolpack router: keeps core tools lean while dynamically mounting downstream specialist packs without modifying core files."""
import logging
import importlib
from copy import deepcopy
from pathlib import Path
import re
from threading import RLock

from sciauto import contracts as _contracts, fs_atomic as _fs_atomic
from .mcp_providers.schemas_and_sources import SUPPORTED_ACADEMIC_SOURCES
from .tools_pkg.registry import NATIVE_SPECIALISTS

# Match Chinese around English names without treating e.g. "score" as CORE or
# "database" as BASE. Ambiguous everyday words alone should not mount a pack.
_SOURCES = "|".join(re.escape(s).replace("_", r"[\s_-]?")
                    for s in SUPPORTED_ACADEMIC_SOURCES if s not in {"base", "core", "hal"})
_PAPER_QUERY = re.compile(
    rf"(?<![a-z0-9])(?:{_SOURCES}|paper[_ ]search|literature search|search papers)(?![a-z0-9])"
    r"|(?:搜|查|检索|抓取|获取|下载|收集).{0,8}(?:文献|论文|预印本)"
    r"|(?:文献|论文|预印本)(?:搜索|检索|查询|下载)|学术(?:网站|站点|资源|库|检索|搜索)"
)


def paper_query(text):
    """Bare subject nouns make useful discovery terms, but shouldn't mount tools in a full prompt."""
    term = text.casefold()
    return term in SUPPORTED_ACADEMIC_SOURCES or term in ("论文", "文献", "学术") or bool(_PAPER_QUERY.search(term))


OPTIONAL_PACKS = (
    *(spec.as_native_pack() for spec in NATIVE_SPECIALISTS),
    {
        "id": "parallel_agents",
        "summary": "并行委派多名子智能体独立分析",
        "modules": (),
        "native": ("sciauto_delegate_parallel",),
        "extensions": (),
        "keywords": ("parallel", "并行", "多智能体", "多agent", "多 agent", "multi-agent", "multiagent", "subagent", "专家组"),
    },
    {
        "id": "deep_science",
        "summary": "科学数据精度/电镜/分子/流程图",
        "modules": ("workbench.science_precision",),
        "extensions": (".xlsx", ".xls", ".sav", ".mrc", ".map", ".nii", ".dcm", ".pdb", ".sdf", ".xyz", ".ply", ".stl", ".vtk", ".obj", ".npy", ".npz", ".h5", ".hdf5", ".mat", ".nc", ".fasta", ".aln", ".nwk", ".tre", ".drawio"),
        "keywords": ("excel", "xlsx", "精度", "有效数字", "公式", "drawio", "流程图", "架构图", "路线图", "面板", "重绘", "redraw", "widget", "持久内核", "mrc", "电镜", "4d-stem", "分子", "切片"),
        "intents": ("数据精度", "体数据", "晶体结构", "蛋白结构", "点云"),
    },
    {
        "id": "researchflow_suite",
        "summary": "选题反证/引文核验/专家评审/润色/PPT/专利",
        "modules": ("workbench.research_contracts", "workbench.academic_deliverables"),
        "extensions": (".bib", ".ris", ".pptx", ".docx", ".tex", ".typ"),
        "keywords": ("选题", "查新", "反证", "challenger", "mve", "契约", "contract", "评审", "审稿", "专家审查", "引文", "核验", "bibtex", "doi", "润色", "去ai", "humanize", "ppt", "幻灯片", "汇报", "专利", "交底书", "复现包", "evidence", "入库", "synctex"),
        "intents": ("创新点", "近邻工作", "参考文献", "去 ai", "学术写作", "rebuttal", "回复审稿"),
    },
    {
        "id": "paper2agent",
        "summary": "论文或代码仓转技能/MCP",
        "modules": ("workbench.paper2agent_factory",),
        "extensions": (),
        "keywords": ("paper2agent", "转skill", "转mcp", "代码仓转", "复现智能体", "论文工具化"),
        "intents": ("把论文变成工具", "代码仓封装"),
    },
    {
        "id": "ub_quality_memory",
        "summary": "代码质量门/记忆/交接",
        "modules": ("workbench.ub_quality_and_memory",),
        "extensions": (),
        "keywords": ("crap", "复杂度", "质量门", "quality", "重复率", "记忆", "memory", "交接", "handoff", "ruflo"),
        "intents": ("代码质量", "变异测试"),
    },
    {
        "id": "browser",
        "summary": "联网搜索和读取公开网页",
        "modules": ("workbench.cluster_and_browser_tools",),
        "extensions": (),
        "keywords": ("浏览器", "网页", "browser", "网站", "网址", "抓取", "爬取", "上网", "外网",
                     "互联网", "http://", "https://", "www.", "web_search", "web search"),
        "intents": ("网络搜索", "网络检索", "在线检索", "在线搜索", "search the web", "search online", "browse the web"),
        "pattern": re.compile(r"(?<!物)联网|" + _PAPER_QUERY.pattern),
    },
    {
        "id": "dag_orchestrator",
        "summary": "DAG 并行波次工作流",
        "modules": ("workbench.dag_executor",),
        "extensions": (),
        "keywords": ("dag", "workflow", "工作流", "波次", "并行编排", "拓扑", "续跑"),
        "intents": ("流水线", "pipeline"),
    },
    {
        "id": "fast_tools",
        "summary": "批量读取/批量检索/原子编辑",
        "modules": ("workbench.tools_pkg.fast_tools",),
        "extensions": (),
        "keywords": ("批量读取", "批量检索", "原子编辑", "batch_read", "batch_search", "atomic_apply"),
        "intents": ("批量修改", "多文件修改"),
    },
    {
        "id": "scientific_engines",
        "summary": "文献深研/综述筛查/迭代回滚/定稿门禁/假设树",
        "modules": ("workbench.scientific_engines_pack",),
        "extensions": (".nbib",),
        "keywords": ("autoresearch", "prisma", "系统综述", "先导实验", "pilot_judge", "release_gate", "hypothesis_tree", "假设树", "cli_factory"),
        "intents": (
            "文献综述", "综述", "literature review", "deep research", "深度调研", "文献调研", "筛选文献",
            "迭代实验", "自动迭代", "回滚", "pilot", "投稿前", "定稿", "主张", "研究假设", "可证伪",
            "hypothesis", "封装脚本", "命令行工具", "运行环境", "记忆反思",
        ),
    },
    {
        "id": "research_planning",
        "summary": "投稿倒排/论文评估/评测集设计/实验台账",
        "modules": ("workbench.research_planning_pack",),
        "extensions": (),
        "keywords": ("投稿", "截稿", "deadline", "benchmark", "评测集", "实验台账"),
        "intents": (
            "能不能投", "评估论文", "评估一下", "审稿人角度", "论文评价", "基准", "评测", "用例",
            "实验记录", "实验结果", "单变量", "调参", "保留还是回滚", "消融",
        ),
    },
    {
        "id": "integrity_review",
        "summary": "近邻创新核验/AI使用声明/双视角止损/会话诊断/代码讲解",
        "modules": ("workbench.integrity_review_pack",),
        "extensions": (),
        "keywords": ("近邻", "缝合", "ai 声明", "ai使用声明", "disclosure", "止损", "诊断会话", "/teach", "讲解代码"),
        "intents": (
            "创新性", "新颖性", "novelty", "查重创新", "a+b", "ai 使用", "披露", "卡住了", "反复失败", "一直失败",
            "换方案", "这个函数", "调用链", "为什么这样写",
        ),
    },
)

NATIVE_PACK_IDS = {name: p["id"] for p in OPTIONAL_PACKS for name in p.get("native", ())}
ACTIVATE_TOOL_NAME = "sciauto_activate_toolpack"
ACTIVATE_TOOL_LABEL = "按需动态装载专业科研工具包"
ACTIVATE_TOOL_SCHEMA = {
    "name": ACTIVATE_TOOL_NAME,
    "description": (
        "Dynamically mount one or more specialist SCIAuto toolpacks into the current research session. Available packs: "
        + "; ".join(f"{p['id']} ({p['summary']})" for p in OPTIONAL_PACKS)
        + "."
    ),
    "input_schema": {
        "type": "object",
        "properties": {
            "packs": {
                "type": "array",
                "items": {
                    "type": "string",
                    "enum": [p["id"] for p in OPTIONAL_PACKS] + ["all"],
                },
            }
        },
        "required": ["packs"],
        "additionalProperties": False,
    },
}
DEFAULT_STICKY_TTL_TURNS = 5
CACHE_QUIET_SECONDS = 3600.0
_PACK_LOCK = RLock()
_SESSION_STICKY_PACKS: dict[str, set[str]] = {}
_SESSION_PACK_TTL: dict[str, dict[str, int]] = {}
_SESSION_PACK_BASE_TTL: dict[str, dict[str, int]] = {}
_SESSION_LAST_TOUCH_TS: dict[str, float] = {}


def _canonical_chat_keys(chat_id, project_id, workspace_path) -> tuple[str, str]:
    """Disk is already workspace-local. In-memory state must include that same scope."""
    raw = str(chat_id or "").strip()
    pid = str(project_id or "").strip()
    primary = f"{pid}:{raw}" if pid and raw and not raw.startswith(f"{pid}:") else raw
    scoped = f"{Path(workspace_path).resolve()}\0{primary}" if workspace_path else primary
    return primary, scoped


def _load_persisted_pack_state(workspace_path: str | Path | None) -> dict:
    if not workspace_path:
        return {}
    p = Path(workspace_path) / ".sciauto" / "toolpack_state.json"
    if not p.is_file():
        return {}
    try:
        import json
        data = json.loads(p.read_text(encoding="utf-8"))
        return data if isinstance(data, dict) else {}
    except Exception:
        return {}


def _save_persisted_pack_state(workspace_path: str | Path | None, chat_key: str, ttl_map: dict[str, int], last_ts: float) -> None:
    if not workspace_path or not chat_key:
        return
    try:
        from .event_log import host_control_write_scope, record_host_file_digest
        import hashlib

        ctrl = Path(workspace_path).resolve() / ".sciauto"
        ctrl.mkdir(parents=True, exist_ok=True)
        p = ctrl / "toolpack_state.json"

        def _mut(cur: dict) -> dict:
            nxt = dict(cur) if isinstance(cur, dict) else {}
            sessions = dict(nxt.get("sessions") or {})
            if ttl_map:
                sessions[chat_key] = {"ttl": dict(ttl_map), "lastTouchTs": round(last_ts, 3)}
            else:
                sessions.pop(chat_key, None)
            nxt["sessions"] = sessions
            return nxt

        def _record(dest: Path, raw: bytes) -> None:
            record_host_file_digest(dest, hashlib.sha256(raw).hexdigest(), raw)

        with host_control_write_scope(p):
            _fs_atomic.locked_json_update(p, _mut, default_factory=dict, on_written=_record)
    except OSError:
        pass


def get_session_pack_state(chat_id: str, *, project_id: str = "", workspace_path: str | Path | None = None) -> dict:
    primary, key = _canonical_chat_keys(chat_id, project_id, workspace_path)
    ttl_map = _SESSION_PACK_TTL.get(key)
    if ttl_map is None and workspace_path:
        saved = (_load_persisted_pack_state(workspace_path).get("sessions") or {}).get(primary)
        if isinstance(saved, dict) and isinstance(saved.get("ttl"), dict):
            ttl_map = {str(pk): int(v) for pk, v in saved["ttl"].items()}
    ttl_map = dict(ttl_map or {})
    return {
        "sessionKey": primary,
        "mountedPacks": sorted(ttl_map.keys()),
        "ttlByPack": ttl_map,
    }


def _sync_sticky_set(chat_key: str) -> None:
    ttl_map = _SESSION_PACK_TTL.get(chat_key)
    if not ttl_map:
        _SESSION_STICKY_PACKS.pop(chat_key, None)
        _SESSION_PACK_TTL.pop(chat_key, None)
        _SESSION_PACK_BASE_TTL.pop(chat_key, None)
        return
    _SESSION_STICKY_PACKS[chat_key] = set(ttl_map.keys())


def _used_packs(used_tools, mounted):
    """Only mounted packs can renew their TTL. Do not load a catalog for a text-only turn."""
    used = set(map(str, used_tools or ()))
    if not used:
        return set()
    matched = set()
    for pack in OPTIONAL_PACKS:
        pid = pack["id"]
        if pid not in mounted:
            continue
        if used.intersection(pack.get("native", ())):
            matched.add(pid)
            continue
        for mod_name in pack["modules"]:
            mod = _try_import(mod_name)
            if any(s["name"] in used for s in getattr(mod, "SCHEMAS", ())):
                matched.add(pid)
                break
    return matched


def activate_session_packs(
    chat_id: str,
    pack_ids,
    *,
    ttl_turns: int = DEFAULT_STICKY_TTL_TURNS,
    project_id: str = "",
    workspace_path: str | Path | None = None,
) -> dict:
    import time

    valid_ids = [p["id"] for p in OPTIONAL_PACKS]
    req = list(pack_ids or ())
    chosen = set(valid_ids) if "all" in req else {str(p) for p in req if str(p) in valid_ids}
    if not chosen:
        raise ValueError(f"请指定有效的工具包 ID（可选：{valid_ids}）")
    ttl_val = max(1, min(int(ttl_turns or DEFAULT_STICKY_TTL_TURNS), 32))
    now_ts = time.time()
    primary, ckey = _canonical_chat_keys(chat_id, project_id, workspace_path)
    if primary:
        if len(_SESSION_STICKY_PACKS) >= 512 and ckey not in _SESSION_STICKY_PACKS:
            evict_k = next(iter(_SESSION_STICKY_PACKS))
            _SESSION_STICKY_PACKS.pop(evict_k, None)
            _SESSION_PACK_TTL.pop(evict_k, None)
            _SESSION_PACK_BASE_TTL.pop(evict_k, None)
            _SESSION_LAST_TOUCH_TS.pop(evict_k, None)
        if ckey not in _SESSION_PACK_TTL:
            state = get_session_pack_state(chat_id, project_id=project_id, workspace_path=workspace_path)
            _SESSION_PACK_TTL[ckey] = state["ttlByPack"]
        ttl_map = _SESSION_PACK_TTL[ckey]
        base_map = _SESSION_PACK_BASE_TTL.setdefault(ckey, {})
        for pid in chosen:
            ttl_map[pid] = ttl_val
            base_map[pid] = ttl_val
        _SESSION_LAST_TOUCH_TS[ckey] = now_ts
        _sync_sticky_set(ckey)
        _save_persisted_pack_state(workspace_path, primary, ttl_map, now_ts)
    mounted = []
    for pack in OPTIONAL_PACKS:
        if pack["id"] in chosen:
            mounted.extend(pack.get("native", ()))
            for mod_name in pack["modules"]:
                mod = _try_import(mod_name)
                if mod is not None:
                    mounted.extend(s["name"] for s in getattr(mod, "SCHEMAS", ()))
    ensure_all_registered()
    return {
        "ok": True,
        "activatedPacks": sorted(chosen),
        "ttlTurns": ttl_val,
        "mountedTools": mounted,
        "availablePacks": valid_ids,
    }


def advance_session_pack_window(
    chat_id: str,
    *,
    used_tools=(),
    default_ttl: int = DEFAULT_STICKY_TTL_TURNS,
    respect_cache_window: bool = False,
    project_id: str = "",
    workspace_path: str | Path | None = None,
) -> dict:
    """Sliding-window TTL metabolism for sticky optional toolpacks with optional 60-min Prompt-Cache quiet window."""
    import time

    primary, ckey = _canonical_chat_keys(chat_id, project_id, workspace_path)
    if not primary:
        return {"activePacks": [], "evictedPacks": []}
    if ckey in _SESSION_STICKY_PACKS and ckey not in _SESSION_PACK_TTL:
        _SESSION_PACK_TTL[ckey] = {pid: int(default_ttl) for pid in _SESSION_STICKY_PACKS[ckey]}
        _SESSION_PACK_BASE_TTL[ckey] = {pid: int(default_ttl) for pid in _SESSION_STICKY_PACKS[ckey]}
    ttl_map = _SESSION_PACK_TTL.get(ckey)
    if not ttl_map:
        return {"activePacks": [], "evictedPacks": []}

    now_ts = time.time()
    last_ts = _SESSION_LAST_TOUCH_TS.get(ckey, now_ts)
    base_map = _SESSION_PACK_BASE_TTL.setdefault(ckey, {})
    used_packs = _used_packs(used_tools, ttl_map)
    # Prompt-Cache protection (`TokenEconomizer` quiet window): do not evict tool schemas mid-session while cache is warm!
    if respect_cache_window and (now_ts - last_ts) < CACHE_QUIET_SECONDS:
        for pid in used_packs:
            ttl_map[pid] = int(base_map.get(pid) or default_ttl)
        _SESSION_LAST_TOUCH_TS[ckey] = now_ts
        _save_persisted_pack_state(workspace_path, primary, ttl_map, now_ts)
        return {"activePacks": sorted(ttl_map.keys()), "evictedPacks": [], "cacheProtected": True}

    evicted: list[str] = []
    for pid in list(ttl_map.keys()):
        if pid in used_packs:
            ttl_map[pid] = int(base_map.get(pid) or default_ttl)
        else:
            nxt = int(ttl_map[pid]) - 1
            if nxt <= 0:
                ttl_map.pop(pid, None)
                base_map.pop(pid, None)
                evicted.append(pid)
            else:
                ttl_map[pid] = nxt
    _sync_sticky_set(ckey)
    _SESSION_LAST_TOUCH_TS[ckey] = now_ts
    _save_persisted_pack_state(workspace_path, primary, ttl_map, now_ts)
    return {"activePacks": sorted(ttl_map.keys()), "evictedPacks": sorted(evicted), "cacheProtected": False}


def _tool_activate_toolpack(ctx, args):
    chat_key = str(getattr(ctx, "chat_id", "") or "")
    return activate_session_packs(
        chat_key,
        (args or {}).get("packs"),
        project_id=str(getattr(ctx, "project_id", "") or ""),
        workspace_path=getattr(ctx, "project_path", None),
    )


class ProjectConnector:
    def __init__(self, name, resolve, version=None):
        self.version=version
        self.name = name
        self.resolve = resolve


def _try_import(mod_name):
    try:
        return importlib.import_module(mod_name)
    except Exception:
        return None


def _optional_modules(pack_ids=None):
    seen = set()
    for pack in OPTIONAL_PACKS:
        if pack_ids is not None and pack["id"] not in pack_ids:
            continue
        for mod_name in pack["modules"]:
            if mod_name in seen:
                continue
            seen.add(mod_name)
            mod = _try_import(mod_name)
            if mod is not None:
                yield mod_name, mod


def iter_loaded_optional_modules():
    for _, mod in _optional_modules():
        yield mod


def load_mcp_bridge():
    return _contracts.get_mcp_bridge_provider()


class ToolNameConflict(ValueError):
    """A tool source tried to claim a name owned by another source."""


def check_native_names(names):
    for name in names:
        if name in NATIVE_PACK_IDS:
            raise ToolNameConflict(f"工具 ID 与内置工具冲突: {name}")


def _add_connector_tools(bridge, connector, tools, existing):
    from . import tool_permissions
    schemas = list(bridge.offered_mcp_schemas(connector))
    labels = bridge.registered_labels()
    selected = {}
    for schema in schemas:
        name = schema["name"]
        if not name.startswith("mcp__") or name in existing or name in selected:
            raise ToolNameConflict(f"MCP 工具 ID 冲突或缺少来源: {name}")
        selected[name] = labels[name]
    # Validate the entire response before making any of its tools available.
    tool_permissions.TOOLS.update(selected)
    tools.extend(schemas)


def ensure_all_registered():
    from . import skill_router, tool_permissions
    if not hasattr(tool_permissions, "TOOLS"):
        return {}
    tool_permissions.TOOLS[ACTIVATE_TOOL_NAME] = ACTIVATE_TOOL_LABEL
    tool_permissions.TOOLS[skill_router.ACTIVATE_SKILL_NAME] = skill_router.ACTIVATE_SKILL_LABEL
    tool_permissions.TOOLS[skill_router.FIND_TOOLS_NAME] = skill_router.FIND_TOOLS_LABEL
    tool_permissions.TOOLS[skill_router.CALL_TOOL_NAME] = skill_router.CALL_TOOL_LABEL
    modules = {}
    for name, mod in _optional_modules():
        check_native_names(getattr(mod, "HANDLERS", ()))
        check_native_names(s["name"] for s in getattr(mod, "SCHEMAS", ()))
        modules[name] = mod
        labels = getattr(mod, "LABELS", None)
        if isinstance(labels, dict):
            check_native_names(labels)
            tool_permissions.TOOLS.update(labels)
    bridge = load_mcp_bridge()
    if bridge is not None and hasattr(bridge, "registered_labels"):
        try:
            tool_permissions.TOOLS.update({k: v for k, v in bridge.registered_labels().items() if k.startswith("mcp__")})
        except Exception as _exc:
            logging.getLogger(__name__).debug("optional bridge label registration skipped: %s", _exc)
    return modules


def _pack_terms(pack) -> tuple[str, ...]:
    return tuple(str(t).casefold() for t in (*pack.get("keywords", ()), *pack.get("intents", ())))


def _matches_intent(pack, low) -> bool:
    pattern = pack.get("pattern")
    return bool(pattern and pattern.search(low)) or any(term and term in low for term in _pack_terms(pack))


def match_intent_packs(prompt: str, *, plan_mode: bool = False) -> list[str]:
    """Return pack ids whose keywords or everyday intent phrases occur in the prompt."""
    low = str(prompt or "").casefold()
    if not low.strip():
        return []
    blocked = set()
    if plan_mode:
        from . import models
        blocked = {pid for name, pid in NATIVE_PACK_IDS.items() if not models.is_plan_mode_safe_tool(name)}
        blocked.add("browser")  # Never leave a browsing pack mounted by a planning turn.
    return [p["id"] for p in OPTIONAL_PACKS if p["id"] not in blocked and _matches_intent(p, low)]


def mount_intent_packs(chat_id: str, prompt: str, *, project_id: str = "", workspace_path: str | Path | None = None,
                       plan_mode: bool = False) -> list[str]:
    """Add-only sticky mounting for cache-stable live turns.

    The tool list changes only on the first turn that needs a new capability; afterwards the pack stays
    in the sticky set, so `body["tools"]` remains byte-stable across turns.
    """
    from . import process_monitor
    if not str(chat_id or "").strip() or process_monitor.project_safe_mode(workspace_path):
        return []
    wanted = match_intent_packs(prompt, plan_mode=plan_mode)
    if not wanted:
        return []
    state = get_session_pack_state(chat_id, project_id=project_id, workspace_path=workspace_path)
    already = set(state.get("mountedPacks") or ())
    fresh = [pid for pid in wanted if pid not in already]
    if fresh:
        activate_session_packs(chat_id, fresh, project_id=project_id, workspace_path=workspace_path)
    return fresh


def build_toolpack_catalog() -> str:
    """One-line-per-pack catalog for the cache-stable system prefix."""
    lines = ["【可挂载工具包（需要时调用 `sciauto_activate_toolpack`）】"]
    lines.extend(f"- `{p['id']}`: {p['summary']}" for p in OPTIONAL_PACKS)
    return "\n".join(lines) + "\n"


def select_pack_ids(*, prompt="", files=(), options=None):
    return _selection(prompt, files, options or {})[0]


def _selection(prompt, files, opts):
    """Share one pass over attachment names and the prompt between packs and core tools."""
    explicit = opts.get("toolpacks")
    if explicit == "all" or explicit == ["all"]:
        return [p["id"] for p in OPTIONAL_PACKS], True, "", set()
    selected = set(explicit) if isinstance(explicit, (list, tuple, set)) else set()
    chat_key = str(opts.get("chatId") or "").strip()
    if chat_key:
        pack_st = get_session_pack_state(
            chat_key,
            project_id=str(opts.get("projectId") or ""),
            workspace_path=opts.get("workspacePath"),
        )
        selected.update(pack_st.get("mountedPacks") or ())
    if opts.get("contract"):
        selected.add("researchflow_suite")
    exts = {Path(str(f.get("name", "") if isinstance(f, dict) else f)).suffix.lower() for f in (files or ())}
    cache_stable = bool(opts.get("cacheStable", False))
    low_prompt = "" if cache_stable else str(prompt or "").casefold()
    for pack in OPTIONAL_PACKS:
        if exts.intersection(pack["extensions"]) or (low_prompt and _matches_intent(pack, low_prompt)):
            selected.add(pack["id"])
    return [p["id"] for p in OPTIONAL_PACKS if p["id"] in selected], False, low_prompt, exts


def offered_tools(*, prompt="", files=(), options=None, connector=None, extra_schemas=()):
    tools, _ = assemble_tools(prompt=prompt, files=files, options=options, connector=connector,
                              extra_schemas=extra_schemas)
    return tools


def _deferred_core(mount_all, low_p, exts, opts_dict):
    deferred_core = set(NATIVE_PACK_IDS)
    if not mount_all:
        if not exts and not any(k in low_p for k in ("chunk", "attachment", "附件", "日志分块")):
            deferred_core.add("sciauto_search_attachment_chunks")
        if not opts_dict.get("contract") and not any(k in low_p for k in ("harness", "驾驭", "契约", "人审门")):
            deferred_core.add("sciauto_harness_manage")
    return deferred_core


def _core_schemas(modules, deferred):
    from . import agent_tools, skill_router
    yield from (s for s in agent_tools.SCHEMAS if s["name"] not in deferred)
    dag_schema = getattr(agent_tools, "DAG_WORKFLOW_SCHEMA", None)
    if isinstance(dag_schema, dict) and dag_schema.get("name"):
        yield dag_schema
    yield ACTIVATE_TOOL_SCHEMA
    yield skill_router.ACTIVATE_SKILL_SCHEMA
    yield skill_router.FIND_TOOLS_SCHEMA
    yield skill_router.CALL_TOOL_SCHEMA
    mem_mod = modules.get("workbench.ub_quality_and_memory")
    for schema in getattr(mem_mod, "SCHEMAS", ()):
        if schema["name"] in ("sciauto_memory_store", "sciauto_memory_recall"):
            yield schema


def _pack_schemas(modules, active_ids):
    for pack in OPTIONAL_PACKS:
        if pack["id"] not in active_ids:
            continue
        if native := pack.get("native"):
            from . import agent_tools
            yield from (deepcopy(spec.schema) for spec in agent_tools.native_pack_specs(native))
        for mod_name in pack["modules"]:
            yield from getattr(modules.get(mod_name), "SCHEMAS", ())


def _local_menu(modules, prompt, files, options, extra_schemas):
    tools = list(extra_schemas)
    existing = {t["name"] for t in tools}
    check_native_names(existing)
    def add(schemas):
        for schema in schemas:
            if schema["name"] not in existing:
                existing.add(schema["name"])
                tools.append(schema)

    selected, mount_all, low_p, exts = _selection(prompt, files, options or {})
    add(_core_schemas(modules, _deferred_core(mount_all, low_p, exts, options or {})))
    base_count = len(tools)
    add(_pack_schemas(modules, set(selected)))
    return tools, existing, base_count


def additional_pack_schemas(packs):
    """Increment over a fresh cache-stable research menu, without project state or connectors."""
    if not packs:
        return ()
    from . import process_monitor
    if process_monitor.project_safe_mode(None):
        return ()
    from . import interactive_controls
    modules = dict(_optional_modules(set(packs) | {"ub_quality_memory"}))
    tools, _, start = _local_menu(modules, "", (), {"toolpacks":packs}, [interactive_controls.ASK_QUESTION_SCHEMA])
    return tuple(tools[start:])


def assemble_tools(*, prompt="", files=(), options=None, connector=None, extra_schemas=()):
    """Return the menu and its local modules for this assembly only. Never cache connectors or results."""
    from . import agent_tools, process_monitor
    if process_monitor.project_safe_mode((options or {}).get("workspacePath")):
        from .tool_permissions import READ_ONLY_SAFE_TOOLS
        return [s for s in agent_tools.SCHEMAS if s["name"] in READ_ONLY_SAFE_TOOLS], {}
    modules = agent_tools.ensure_registered()  # Includes optional packs and bridge labels.
    tools, existing, _ = _local_menu(modules, prompt, files, options, extra_schemas)
    if connector:
        bridge = load_mcp_bridge()
        if bridge is not None and hasattr(bridge, "offered_mcp_schemas"):
            try:
                _add_connector_tools(bridge, connector, tools, existing)
            except ToolNameConflict:
                raise
            except Exception:
                if isinstance(connector, ProjectConnector):
                    raise
        elif isinstance(connector, ProjectConnector):
            raise ValueError("当前工程的 MCP 桥接模块不可用")
    return tools, modules


def find_optional_handler(tool_name, *, modules=None):
    from . import skill_router
    if modules is None:
        modules = ensure_all_registered()
    if tool_name == ACTIVATE_TOOL_NAME:
        return _tool_activate_toolpack
    if tool_name == skill_router.ACTIVATE_SKILL_NAME:
        return skill_router.activate_skill
    if tool_name == skill_router.FIND_TOOLS_NAME:
        return skill_router.find_tools
    if tool_name == skill_router.CALL_TOOL_NAME:
        return skill_router.call_discovered_tool
    for mod in modules.values():
        handlers = getattr(mod, "HANDLERS", None)
        if isinstance(handlers, dict) and tool_name in handlers:
            return handlers[tool_name]
    if str(tool_name or "").startswith("mcp__"):
        bridge = load_mcp_bridge()
        if bridge is not None and hasattr(bridge, "execute_mcp_tool"):
            return bridge.execute_mcp_tool
    return None


_CJK_SPAN_RE = re.compile(r"[\u4e00-\u9fff]+")


def _estimate_text_tokens(text: str) -> int:
    s = str(text or "")
    if not s:
        return 0
    cjk_count = sum(m.end() - m.start() for m in _CJK_SPAN_RE.finditer(s))
    other_chars = max(0, len(s) - cjk_count)
    return int(round(cjk_count * 0.65 + other_chars / 3.8))


def compute_context_anatomy(
    *,
    model_window: int | None = None,
    system_text: str = "",
    instructions_text: str = "",
    memory_text: str = "",
    tools: list | tuple = (),
    messages: list | tuple = (),
    attachments_bytes: int = 0,
    image_count: int = 0,
    auto_compact_threshold_pct: float = 80.0,
) -> dict:
    """B5 Live Context Anatomy breakdown across 7 segments with auto-compaction watermark."""
    import json

    win = model_window if type(model_window) is int and model_window>0 else None
    sys_tok = _estimate_text_tokens(system_text)
    inst_tok = _estimate_text_tokens(instructions_text)
    mem_tok = _estimate_text_tokens(memory_text)
    tools_tok = _estimate_text_tokens(json.dumps(list(tools), ensure_ascii=False)) if tools else 0
    hist_tok = _estimate_text_tokens(json.dumps(list(messages), ensure_ascii=False)) if messages else 0
    att_tok = int(max(0, int(attachments_bytes or 0)) / 4)
    img_tok = max(0, int(image_count or 0)) * 1100

    raw_segments = {
        "system": sys_tok,
        "instructions": inst_tok,
        "memory": mem_tok,
        "tools": tools_tok,
        "history": hist_tok,
        "attachments": att_tok,
        "images": img_tok,
    }
    total = sum(raw_segments.values())
    segments = {
        k: {
            "tokens": v,
            "windowPct": round(v * 100.0 / win, 2) if win else None,
            "sharePct": round(v * 100.0 / max(total, 1), 2),
        }
        for k, v in raw_segments.items()
    }
    util_pct = round(total * 100.0 / win, 2) if win else None
    return {
        "modelWindow": win,
        "totalEstimatedTokens": total,
        "utilizationPct": util_pct,
        "thresholdPct": float(auto_compact_threshold_pct),
        "shouldAutoCompact": util_pct >= float(auto_compact_threshold_pct) if win else None,
        "segments": segments,
    }
