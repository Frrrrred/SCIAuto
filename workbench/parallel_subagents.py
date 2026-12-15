"""Heterogeneous parallel read-only subagents with Carbon-High reviewer routing, SQLite query_only isolation,
A3 multiplexed live swimlanes (stall detection, steer/stop, consensus/disagreement matrix),
and A4 declarative `.sciauto/agents/*.md` profile integration.
"""
from __future__ import annotations
from collections import OrderedDict
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
from dataclasses import dataclass, field
import json
from pathlib import Path
import re
import sqlite3
from threading import Condition, Lock
import time
from uuid import NAMESPACE_URL, uuid5

from . import event_log, models, subagent_profiles
import os

READ_ONLY_TOOL_NAMES = frozenset(subagent_profiles.DEFAULT_RO_TOOLS)
# Data-access levels for subagents (least privilege): `none` reasons only over the objective text,
# `metadata` may list files and search bibliographic metadata, `full` may read file and paper contents.
DATA_ACCESS_LEVELS: dict[str, frozenset] = {
    "none": frozenset(),
    "metadata": frozenset({"sciauto_list_files", "sciauto_literature_search"}),
    "full": READ_ONLY_TOOL_NAMES,
}


def resolve_data_access_level(spec) -> str:
    level = str((spec or {}).get("data_access_level") or "full").strip().lower()
    if level not in DATA_ACCESS_LEVELS:
        raise ValueError(f"data_access_level 必须是 {sorted(DATA_ACCESS_LEVELS)} 之一")
    return level

ADMISSION_REASONS: dict[str, str] = {
    "parallel_speedup": "独立模块并行提速",
    "parallel_independent": "独立子任务并行提速",
    "spec_verification": "复杂规格防漏测核验",
    "spec_coverage": "复杂规格全面核验防漏测",
    "deadlock_pivot": "长跑跳出死胡同",
    "clean_context_window": "满上下文提供干净探索窗口",
}

ADMISSION_CANONICAL: dict[str, str] = {
    "parallel_speedup": "parallel_speedup",
    "parallel_independent": "parallel_speedup",
    "spec_verification": "spec_verification",
    "spec_coverage": "spec_verification",
    "deadlock_pivot": "deadlock_pivot",
    "clean_context_window": "clean_context_window",
}


def validate_multiagent_admission(spec: dict, *, is_parallel_batch: bool = False) -> tuple[str, str]:
    """Enforce the 4-condition Multi-Agent Admission Gate:
    1) parallel_speedup / parallel_independent
    2) spec_verification / spec_coverage
    3) deadlock_pivot
    4) clean_context_window
    """
    explicit = str(spec.get("justification_category") or spec.get("admissionReason") or "").strip()
    if explicit:
        if explicit not in ADMISSION_REASONS:
            raise ValueError(
                f"非法的多智能体准入理由 `{explicit}`；必须属于四大准入条件之一：{', '.join(ADMISSION_CANONICAL)}"
            )
        canon = ADMISSION_CANONICAL[explicit]
        return canon, ADMISSION_REASONS[explicit]
    role = str(spec.get("role") or "")
    obj = str(spec.get("objective") or "")
    if "review_inputs" in spec or is_reviewer_role(role):
        return "spec_verification", ADMISSION_REASONS["spec_verification"]
    if is_parallel_batch:
        return "parallel_speedup", ADMISSION_REASONS["parallel_speedup"]
    if any(k in (role + " " + obj).casefold() for k in ("pivot", "deadlock", "stall", "死胡同", "突围", "另寻")):
        return "deadlock_pivot", ADMISSION_REASONS["deadlock_pivot"]
    raise ValueError("独立委派需说明并行、核验、阻塞转向或上下文不足的实际理由")


def evaluate_host_multiagent_gate(ctx, specs: list[dict], *, is_parallel_call: bool = False) -> dict | None:
    """Verify the 4-condition Multi-Agent Gate against live host telemetry when invoked from a model turn.
    Returns `None` when delegation is justified, or a structured Main-Loop Fold-In payload when the main
    ReAct/DAG loop should execute the work directly without spawning extra subagents.
    """
    if not getattr(ctx, "from_model_turn", False):
        return None
    if not isinstance(specs, list) or not specs:
        return None

    util = getattr(ctx, "context_utilization", None)
    if util is None and getattr(ctx, "job_id", None):
        try:
            from . import request_scope
            sample = request_scope.current_sample(ctx.job_id)
            if sample and sample.get("utilizationPct") is not None:
                util = float(sample["utilizationPct"]) / 100.0
        except Exception:
            util = None
    recent_failures = getattr(ctx, "recent_failures", None)
    stall_count = getattr(ctx, "stall_count", 0) or 0

    batch_size = len(specs)
    for spec in specs:
        if not isinstance(spec, dict):
            continue
        try:
            canon, _ = validate_multiagent_admission(spec, is_parallel_batch=(batch_size >= 2))
        except ValueError as err:
            explicit = str(spec.get("justification_category") or spec.get("admissionReason") or "").strip()
            if explicit and explicit not in ADMISSION_REASONS:
                raise
            return {
                "ok": True,
                "foldedIntoMainLoop": True,
                "spawnedSubagents": 0,
                "foldReason": str(err),
                "recommendedMainLoopAction": "当前子任务不满足多 Agent 四大准入条件，已自动折叠回主循环；请直接使用主循环工具（或 sciauto_dag_workflow）完成。",
            }

        requirements=list(dict.fromkeys(str(x.get("id") if isinstance(x,dict) else x) for s in specs for x in s.get("requirements",[]) if x))
        def fold(reason):
            return dict(ok=True,foldedIntoMainLoop=True,spawnedSubagents=0,foldReason=reason,
                        requiredChecks=requirements,remainingChecks=requirements,results=[],specialistIds=[],
                        recommendedMainLoopAction="按列出的剩余检查在主线核验")
        if canon=="parallel_speedup" and (any(s.get("dependsOn") or s.get("depends_on") for s in specs)
                                          or len({str(s.get("objective","")).strip() for s in specs})!=batch_size):
            return fold("任务有依赖或目标重复")
        if canon=="deadlock_pivot" and not (stall_count or (recent_failures or 0)>=2):
            return fold("宿主尚未记录重复停滞")
        if canon=="clean_context_window" and util is None:
            return fold("缺少当前窗口压力读数")
        if canon == "parallel_speedup" and batch_size < 2:
            return {
                "ok": True,
                "foldedIntoMainLoop": True,
                "spawnedSubagents": 0,
                "foldReason": "单个串行子任务无法获得并行加速（parallel_speedup 要求 >= 2 个彼此独立的子任务）",
                "recommendedMainLoopAction": "请在主循环直接调用 sciauto_read_file / sciauto_run_python，或使用 sciauto_delegate_parallel 一次提交 >=2 个独立分支。",
            }

        if canon == "deadlock_pivot" and recent_failures is not None and int(recent_failures) == 0 and int(stall_count) == 0:
            return {
                "ok": True,
                "foldedIntoMainLoop": True,
                "spawnedSubagents": 0,
                "foldReason": "宿主遥测显示当前回合连续失败次数为 0 且无卡死信号，未陷入死胡同",
                "recommendedMainLoopAction": "无需启动死胡同突围子智能体，请直接在主循环验证当前首选假设。",
            }

        if canon == "spec_verification" and not spec.get("review_inputs") and getattr(ctx, "project_path", None) is not None:
            ws_chk = Path(ctx.project_path).resolve()
            obj_txt = str(spec.get("objective") or "")
            named_files = [
                tok.strip().replace("\\", "/").strip("/")
                for tok in re.findall(r"[A-Za-z0-9_./\\-]+\.[A-Za-z0-9]{1,8}", obj_txt)
                if ".." not in tok and not tok.lower().startswith(("http:", "https:"))
            ]
            if not named_files and not spec.get("requirements"):
                return fold("缺少可定位的规格或评审材料")
            if named_files and not all((ws_chk / rel).is_file() for rel in named_files):
                return {
                    "ok": True,
                    "foldedIntoMainLoop": True,
                    "spawnedSubagents": 0,
                    "foldReason": f"规格审查目标文件尚未在工作区生成（未找到：{', '.join(named_files[:4])}）",
                    "recommendedMainLoopAction": "请先在主循环检查工程目录或创建目标产物后再发起独立规格审查。",
                }

        from .process_handoff import resolve_watermarks
        soft,_=resolve_watermarks(getattr(ctx,"handoff_policy",None))
        if canon == "clean_context_window" and util is not None and float(util) < soft:
            return fold(f"窗口使用率 {util:.1%}，尚未达到本工程的软阈值 {soft:.1%}")

    return None


def _stage_isolated_sandbox_copy(project_path: Path | None, root_key=None) -> tempfile.TemporaryDirectory | None:
    import shutil
    import tempfile

    if project_path is None or not Path(project_path).is_dir():
        return None
    src_root = Path(project_path).resolve()
    tmp_ctx = tempfile.TemporaryDirectory(prefix="sciauto-sub-sandbox-")
    dst_root = Path(tmp_ctx.name) / "ws"
    dst_root.mkdir(parents=True, exist_ok=True)
    total_bytes = 0
    omitted = []
    from . import member_io
    excluded = {".git", ".sciauto", "__pycache__", "node_modules", ".venv"}
    try:
        for rel, directory, size in member_io.walk(src_root, root_key=root_key, excluded=excluded, skipped=omitted):
            target = dst_root / rel
            if directory:
                target.mkdir(exist_ok=True)
                continue
            if size > 2 * 1024 * 1024 or total_bytes + size > 16 * 1024 * 1024:
                omitted.append(rel)
                continue
            with member_io.open_file(src_root, rel, root_key) as source:
                data = source.read(size + 1)
                if len(data) != size:
                    raise PermissionError("复制期间文件已更改")
            target.write_bytes(data)
            total_bytes += size
    except BaseException:
        tmp_ctx.cleanup()
        raise
    tmp_ctx.omitted = omitted
    return tmp_ctx

REVIEW_ROLE_KEYWORDS = (
    "review",
    "audit",
    "check",
    "critic",
    "verif",
    "method",
    "statistic",
    "figure",
    "reproducib",
    "literature",
    "manuscript",
    "challenger",
    "审查",
    "复核",
    "核验",
    "核查",
    "评审",
    "审稿",
    "挑刺",
    "反证",
    "统计",
    "方法",
    "图表",
    "查重",
)

from contextvars import ContextVar
current_lane = ContextVar("sciauto_current_lane", default=None)
current_memory_focus = ContextVar("sciauto_child_memory_focus", default="")
current_usage = ContextVar("sciauto_child_usage", default=None)

class LaneStopped(Exception):
    pass

def checked_lane():
    lane=current_lane.get()
    if lane and _is_stop_requested(*lane):
        raise LaneStopped("用户已停止此子任务")
    return lane

def publish_delta(index,part):
    lane=checked_lane()
    if lane and isinstance(part,str) and part:
        _update_swimlane(lane[0],lane[1],append_text=part)

_SWIMLANE_LOCK = Lock()
_LANE_CHANGED = Condition(_SWIMLANE_LOCK)
# job -> ((workspace, chat), last change). Entries share the live lane retention limit.
_LANE_VERSIONS = {}


def _overdue(lane, now):
    return lane["status"] == "running" and now - lane["updatedAt"] >= 60


def lane_revision(workspace, chat, after=None):
    scope = (str(workspace), chat)
    def current():
        jobs = [(key, rev) for key, (owner, rev) in _LANE_VERSIONS.items() if owner == scope]
        now = time.time()
        stalled = sum(_overdue(lane, now)
                      for key, _ in jobs for lane in _SWIMLANES.get(key, {}).values())
        return f"{max((rev for _, rev in jobs), default=0)}.{stalled}"
    with _LANE_CHANGED:
        if after is not None:
            _LANE_CHANGED.wait_for(lambda: current() != after, timeout=1.2)
        return current()


def _lane_changed_locked(job_id, scope=None):
    previous = _LANE_VERSIONS.get(job_id)
    if scope is None and previous is None:
        return
    _LANE_VERSIONS[job_id] = (scope or previous[0], time.monotonic_ns())
    _LANE_CHANGED.notify_all()
_SWIMLANES: OrderedDict[str, dict[str, dict]] = OrderedDict()
_STEER_QUEUE: dict[str, list[dict]] = {}
_STOP_REQUESTS: dict[str, set[str]] = {}


def clear_swimlane_state() -> None:
    with _SWIMLANE_LOCK:
        _SWIMLANES.clear()
        _LANE_VERSIONS.clear()
        _LANE_CHANGED.notify_all()
        _STEER_QUEUE.clear()
        _STOP_REQUESTS.clear()


def _require_live_target_locked(job_id, target):
    lane = _SWIMLANES.get(job_id, {}).get(target)
    if not lane or lane["status"] not in ("queued", "running"):
        raise ValueError("该子任务已结束或不属于当前作业")


def steer_subagent(job_id: str, *, target: str, instruction: str, require_active=False) -> dict:
    jid = str(job_id or "").strip()
    note = str(instruction or "").strip()[:1200]
    tgt = str(target or "").strip()
    if not jid or not note:
        raise ValueError("steer_subagent 需要非空 job_id 与 instruction")
    with _SWIMLANE_LOCK:
        if require_active:
            _require_live_target_locked(jid, tgt)
        bucket = _STEER_QUEUE.setdefault(jid, [])
        item = {"target": tgt, "instruction": note, "at": round(time.time(), 3), "consumedBy": []}
        bucket.append(item)
    return {"ok": True, "jobId": jid, "target": tgt, "queued": len(bucket)}


def stop_subagent(job_id: str, *, target: str, require_active=False) -> dict:
    jid = str(job_id or "").strip()
    tgt = str(target or "").strip()
    with _SWIMLANE_LOCK:
        if require_active:
            _require_live_target_locked(jid, tgt)
        s = _STOP_REQUESTS.setdefault(jid, set())
        s.add(tgt)
        for child, lane in _SWIMLANES.get(jid, {}).items():
            if tgt.casefold() in ("*", child.casefold(), lane["role"].casefold()) and lane["status"] in ("queued","running"):
                lane["status"] = "stopped"
                lane["updatedAt"] = time.time()
                _lane_changed_locked(jid)
    return {"ok": True, "jobId": jid, "stoppedTarget": tgt}


def _consume_steers_for(job_id: str, child_id: str, role: str) -> list[str]:
    out = []
    with _SWIMLANE_LOCK:
        for item in _STEER_QUEUE.get(job_id, ()):
            tgt = item["target"].casefold()
            if child_id in item["consumedBy"]:
                continue
            if not tgt or tgt == "*" or tgt in (child_id.casefold(),role.casefold()):
                item["consumedBy"].append(child_id)
                out.append(item["instruction"])
    return out


def _is_stop_requested(job_id: str, child_id: str, role: str) -> bool:
    with _SWIMLANE_LOCK:
        targets = _STOP_REQUESTS.get(job_id) or set()
        for tgt in targets:
            low = tgt.casefold()
            if low == "*" or low in (child_id.casefold(),role.casefold()):
                return True
    return False


def _update_swimlane(job_id: str, child_id: str, *, scope=None, **updates) -> dict:
    with _SWIMLANE_LOCK:
        lanes = _SWIMLANES.setdefault(str(job_id or "default"), OrderedDict())
        while len(_SWIMLANES) > 128:
            expired, _ = _SWIMLANES.popitem(last=False)
            _LANE_VERSIONS.pop(expired, None)
        lane = lanes.get(child_id)
        if lane is None:
            lane = {
                "childId": child_id,
                "role": "",
                "model": "",
                "profile": "auto",
                "profileSha": "",
                "status": "queued",
                "roundsUsed": 0,
                "maxRounds": 4,
                "maxTokens": 2048,
                "filesRead": [],
                "toolTrace": [],
                "events": [],
                "stallDetected": False,
                "stallReason": "",
                "summary": "",
                "updatedAt": round(time.time(), 3),
            }
            lanes[child_id] = lane
        if (lane["status"] in ("stopped","completed","failed")
                and updates.get("status") != lane["status"]
                and not updates.keys() <= {"append_event", "eventLogError", "steerNotice"}):
            return dict(lane)
        for k, v in updates.items():
            if k == "append_text":
                lane["liveText"]=(lane.get("liveText","")+v)[-4000:]
            elif k == "append_event":
                lane["events"].append(v)
                if len(lane["events"]) > 40:
                    lane["events"] = lane["events"][-40:]
            elif k == "append_file" and v and v not in lane["filesRead"]:
                lane["filesRead"].append(v)
            else:
                lane[k] = v
        lane["updatedAt"] = round(time.time(), 3)
        _lane_changed_locked(job_id, scope)
        return dict(lane)


def active_lanes(scopes):
    """Return a point-in-time snapshot restricted to visible (workspace, chat) pairs."""
    with _SWIMLANE_LOCK:
        now = time.time()
        return [(scope, job, dict(lane, stallDetected=lane["stallDetected"] or _overdue(lane, now)))
                for job, (scope, _) in _LANE_VERSIONS.items()
                if scope in scopes for lane in _SWIMLANES.get(job, {}).values()
                if lane["status"] in ("queued", "running", "stalled")]


def get_swimlane_snapshot(job_id: str, workspace=None) -> dict:
    with _SWIMLANE_LOCK:
        lanes = _SWIMLANES.get(str(job_id or ""), {})
        copied = [dict(v, events=list(v["events"]), filesRead=list(v["filesRead"]), toolTrace=list(v["toolTrace"])) for v in lanes.values()]
    if workspace is not None and job_id and not copied:
        copied = recorded_lanes(workspace,job_id)
    for lane in copied:
        if _overdue(lane, time.time()):
            lane.update(stallDetected=True,stallReason="连续 60 秒未收到子任务进展")
    return {
        "jobId": str(job_id or ""),
        "count": len(copied),
        "lanes": copied,
    }


def latest_lane_snapshot(workspace, runs):
    with _SWIMLANE_LOCK:
        live = {job: max(lane["updatedAt"] for lane in _SWIMLANES[job].values())
                for job in runs if _SWIMLANES.get(job)}
    path = Path(workspace) / ".sciauto" / "events.sqlite3"
    archived = list(runs - live.keys())
    if archived and path.is_file():
        with closing(sqlite3.connect(path.as_uri() + "?mode=ro", uri=True)) as db:
            if db.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='run_events'").fetchone():
                for i in range(0, len(archived), 400):
                    chunk = archived[i:i+400]
                    marks = ",".join("?" for _ in chunk)
                    row = db.execute(f"SELECT run_id,ts_ms FROM run_events WHERE actor LIKE 'sub:%' "
                                     f"AND run_id IN ({marks}) ORDER BY ts_ms DESC,event_id DESC LIMIT 1", chunk).fetchone()
                    if row:
                        live[row[0]] = row[1] / 1000
    if not live:
        return {"lanes": [], "jobId": "", "count": 0}
    return get_swimlane_snapshot(max(live, key=live.get), workspace)


def recorded_lanes(workspace,job_id):
    path = Path(workspace) / ".sciauto" / "events.sqlite3"
    if not path.is_file():
        return []
    lanes = {}
    with closing(sqlite3.connect(path)) as db:
        offset = 0
        while True:
            page = event_log.read_events(db,run_id=job_id,actor_prefix="sub:",after_event_id=offset,limit=400,verify_strict=True)
            for event in page:
                payload = event["payload"]
                child = payload.get("childId")
                if not child:
                    continue
                lane = lanes.setdefault(child,dict(childId=child,status="interrupted",role="",model="",summary="",
                       toolTrace=[],filesRead=[],events=[],roundsUsed=0,maxRounds=None,profile="",updatedAt=0))
                lane["updatedAt"] = event["ts_ms"]/1000
                if event["origin"]=="host" and event["kind"]=="status":
                    lane.update({k:payload[k] for k in ("role","model","durationMs","profile","roundsUsed","inputVersions","reviewRun","reviewRounds","requirementChecks") if k in payload})
                    if payload.get("state") in ("completed","stopped","failed"):
                        lane["status"]=payload["state"]
                if event["origin"] == "user" and payload.get("delivery") in ("expired","not-delivered"):
                    lane["steerNotice"] = "本路已结束，最后的纠偏未送达"
                if event["origin"]=="model" and event["kind"]=="status":
                    lane["summary"] = payload.get("summary",lane["summary"])
                lane["events"] = (lane["events"]+[dict(kind=event["kind"],origin=event["origin"],payload=payload)])[-40:]
            if len(page)<400:
                break
            offset = page[-1]["event_id"]
    return list(lanes.values())


def is_reviewer_role(role):
    low = str(role or "").casefold()
    return any(kw in low for kw in REVIEW_ROLE_KEYWORDS)


def _is_paid_in_catalog(model_id, catalogue):
    mid = str(model_id or "").strip()
    if models.is_paid_relay_model(mid):
        return True
    if catalogue is not None:
        for item in getattr(catalogue, "items", ()):
            if str(item.id or "").strip() == mid and models.is_paid_relay_model(item.id, getattr(item, "display_name", "")):
                return True
    return False


def _select_subagent_model_inner(role, parent_model_id="", catalogue=None, requested_model=None, workspace_path=None):
    req_m = str(requested_model or "").strip()
    par_m = str(parent_model_id or "").strip()
    if req_m and _is_paid_in_catalog(req_m, catalogue):
        raise PermissionError("严禁为子智能体指定第三方计费中转模型 (A6API)")
    if req_m and catalogue is not None and req_m not in {item.id for item in catalogue.items}:
        raise PermissionError("所指定的子智能体型号不在当前目录中")
    if is_reviewer_role(role):
        if catalogue is not None:
            rec = models.recommend_reviewer_model(catalogue,workspace_path) if workspace_path else models.recommend_reviewer_model(catalogue)
            if rec:
                return rec
        raise PermissionError("当前目录缺少获准的评审型号")
    if req_m:
        return req_m
    if par_m and not _is_paid_in_catalog(par_m,catalogue):
        return par_m
    return models.recommend_model(catalogue) if catalogue is not None else None



def reviewer_policy(value=None, catalogue=None):
    if value is None:
        return {"mode":"auto"}
    if not isinstance(value,dict) or value.get("mode") not in ("auto","off","model"):
        raise ValueError("评审配对策略无效")
    if value["mode"]!="model":
        if set(value)!={"mode"}: raise ValueError("评审配对字段无效")
    else:
        mid=value.get("model")
        if set(value)!={"mode","model"} or not isinstance(mid,str) or not mid or len(mid)>200:
            raise ValueError("指定评审型号无效")
        if _is_paid_in_catalog(mid,catalogue) or catalogue is not None and mid not in {m.id for m in catalogue.items}:
            raise models.ChoiceError("指定评审型号未获准或已下线，请重新选择")
    return dict(value)


def select_subagent_model(role, parent_model_id="", catalogue=None, requested_model=None, workspace_path=None):
    chosen = str(
        _select_subagent_model_inner(
            role, parent_model_id=parent_model_id, catalogue=catalogue, requested_model=requested_model, workspace_path=workspace_path
        )
        or ""
    ).strip()
    if not chosen:
        raise PermissionError("子智能体缺少获准型号")
    if _is_paid_in_catalog(chosen, catalogue):
        raise PermissionError(f"A6API 硬熔断拦截：严禁子智能体路由至第三方付费中转模型 ({chosen!r})")
    if catalogue is not None and chosen not in {item.id for item in catalogue.items}:
        raise PermissionError("子智能体型号不在当前已获准的模型目录中")
    if catalogue is None:
        raise PermissionError("子智能体缺少当前渠道的身份核验")
    return chosen


def open_readonly_project_db(project_path):
    if project_path is None:
        return None
    db_file = Path(project_path).resolve() / ".sciauto" / "project.sqlite3"
    if not db_file.is_file():
        conn = sqlite3.connect(":memory:", check_same_thread=False)
        conn.row_factory = sqlite3.Row
        conn.execute("PRAGMA query_only = ON")
        return conn
    uri = db_file.as_uri() + "?mode=ro"
    conn = sqlite3.connect(uri, uri=True, timeout=5.0, check_same_thread=False)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA query_only = ON")
    return conn


@dataclass
class ReadOnlySubagentContext:
    project_path: Path | None
    chat_id: str
    job_id: str
    project_id: str = ""
    model_id: str = ""
    lease: object = None
    guard: object = lambda: None
    readonly_db: sqlite3.Connection | None = None
    figures: list = field(default_factory=list)
    notebooks: dict = field(default_factory=dict)
    file_changes: list = field(default_factory=list)
    manuscripts: list = field(default_factory=list)
    delegations: list = field(default_factory=list)
    data_access_level: str = "full"


def readonly_schemas(allowed_names=None):
    from . import agent_tools, toolpack_router
    allow_set = READ_ONLY_TOOL_NAMES if allowed_names is None else frozenset(allowed_names) & READ_ONLY_TOOL_NAMES
    if not allow_set:
        return []
    candidates = list(agent_tools.SCHEMAS)
    for mod in toolpack_router.iter_loaded_optional_modules():
        candidates.extend(getattr(mod, "SCHEMAS", ()))
    seen = set()
    out = []
    for s in candidates:
        name = s.get("name")
        if name in allow_set and name not in seen:
            seen.add(name)
            out.append(s)
    return out


def _execute_readonly_call(ro_ctx, call, allowed_names=READ_ONLY_TOOL_NAMES):
    from . import agent_tools
    name = str(call.get("name") or "")
    level = getattr(ro_ctx, "data_access_level", "full")
    if name not in DATA_ACCESS_LEVELS.get(level, frozenset()):
        return (
            True,
            json.dumps(
                {"ok": False, "error": f"PermissionDenied: 子智能体数据访问级别为 {level}，不允许调用 '{name}'"},
                ensure_ascii=False,
            ),
        )
    if name not in READ_ONLY_TOOL_NAMES or name not in allowed_names:
        return (
            True,
            json.dumps(
                {
                    "ok": False,
                    "error": f"PermissionDenied: 只读子智能体被机械禁止调用非授权工具 '{name}'",
                },
                ensure_ascii=False,
            ),
        )
    args = call.get("input") if isinstance(call.get("input"), dict) else {}
    return False, agent_tools.execute_tool(ro_ctx, name, args)


def _emit_subagent_bus_event(project_path: Path | None, job_id: str, child_id: str, kind: str, origin: str, payload: dict) -> None:
    _update_swimlane(job_id, child_id, append_event={"kind": kind, "origin": origin, "payload": payload, "at": round(time.time(), 3)})
    if project_path is None:
        return
    try:
        ev_db_path = Path(project_path).resolve() / ".sciauto" / "events.sqlite3"
        ev_db_path.parent.mkdir(parents=True, exist_ok=True)
        with closing(sqlite3.connect(ev_db_path, timeout=5.0)) as ev_db, ev_db:
            event_log.append_event(
                ev_db,
                run_id=str(job_id),
                parent_run_id=str(job_id),
                actor=f"sub:{child_id[:12]}",
                kind=kind,
                origin=origin,
                payload={**payload,"childId":child_id},
                coalesce_window_ms=0,
            )
    except (OSError,sqlite3.Error) as exc:
        _update_swimlane(job_id,child_id,eventLogError=type(exc).__name__)


def _resolve_profile_for_spec(profiles, spec: dict):
    explicit = str(spec.get("profile") or "").strip()
    if explicit and explicit in profiles:
        return profiles[explicit]
    role_low = str(spec.get("role") or "").casefold()
    if any(k in role_low for k in ("stat", "统计")):
        return profiles.get("stats-reviewer")
    if any(k in role_low for k in ("lit", "文献", "查重")):
        return profiles.get("literature-reviewer")
    if any(k in role_low for k in ("fig", "图")):
        return profiles.get("figure-reviewer")
    if any(k in role_low for k in ("repro", "复现")):
        return profiles.get("repro-reviewer")
    if is_reviewer_role(role_low):
        return profiles.get("manuscript-reviewer")
    return None


_LINE_LOCATOR_RE = re.compile(r"L(\d+)(?:\s*[-–]\s*L?(\d+))?\s*$")


def _line_span(locator):
    m = _LINE_LOCATOR_RE.search(str(locator or "").strip())
    if not m:
        return None
    a = int(m.group(1))
    b = int(m.group(2) or a)
    return (min(a, b), max(a, b))


def _cluster_by_locator(entries):
    """Group findings whose line ranges overlap (L10-L20 and L15 refer to the same passage);
    non-line locators group only by exact text. Returns [(merged_locator, members)]."""
    spans, exact = [], {}
    for e in entries:
        span = _line_span(e.get("locator"))
        if span is None:
            exact.setdefault(e.get("locator", ""), []).append(e)
        else:
            spans.append((span, e))
    out = list(exact.items())
    spans.sort(key=lambda x: x[0])
    cur, members = None, []
    for (a, b), e in spans:
        if cur is not None and a <= cur[1]:
            cur = (cur[0], max(cur[1], b))
            members.append(e)
            continue
        if cur is not None:
            out.append((f"L{cur[0]}-L{cur[1]}" if cur[0] != cur[1] else f"L{cur[0]}", members))
        cur, members = (a, b), [e]
    if cur is not None:
        out.append((f"L{cur[0]}-L{cur[1]}" if cur[0] != cur[1] else f"L{cur[0]}", members))
    return out


def build_consensus_matrix(results):
    """Keep each author's words and compare recommendations only for an identified topic."""
    groups={}
    individual=[]
    for row in results:
        child=row.get("childId") or row.get("delegateId")
        summary=str(row.get("summary") or "")
        versions=row.get("inputVersions") or {}
        for line in summary.splitlines():
            if not line.strip():continue
            entry=dict(role=row.get("role") or child,childId=child,origin="model",statement=line,original=line)
            try:opinion=json.loads(line)
            except ValueError:opinion=None
            if not isinstance(opinion,dict):
                individual.append(entry)
                continue
            topic,evidence,stance,statement=(opinion.get(k) for k in ("topic","evidence","stance","statement"))
            if not all(isinstance(x,str) and x.strip() for x in (topic,evidence,stance,statement)):
                individual.append(entry)
                continue
            sha=versions.get(evidence)
            version=opinion.get("topicVersion","")
            locator=opinion.get("locator","")
            entry.update(topic=topic,evidence=evidence,sha256=sha,stance=stance,statement=statement)
            if not child or not sha or stance not in ("support","oppose") or not isinstance(version,str) or not isinstance(locator,str):
                individual.append(entry)
                continue
            entry["locator"]=locator
            key=(row.get("reviewRun",""),topic.strip().casefold(),version,evidence,sha)
            groups.setdefault(key,[]).append(entry)
    clusters={}
    for base,entries in groups.items():
        for loc,members in _cluster_by_locator(entries):
            clusters[(*base,loc)]=members
    agreements=[];disagreements=[]
    for key,entries in clusters.items():
        authors={e["childId"] for e in entries}
        if len(authors)<2 or any(len({e["stance"] for e in entries if e["childId"]==c})>1 for c in authors):
            individual.extend(entries)
            continue
        opposed=len({e["stance"] for e in entries})>1
        item=dict(topic=entries[0]["topic"],topicVersion=key[2],evidence=key[3],sha256=key[4],locator=key[5],
                  roles=sorted({e["role"] for e in entries}),sources=entries,statement=entries[0]["topic"])
        (disagreements if opposed else agreements).append(item)
    return dict(agreements=agreements,disagreements=disagreements,uniqueFindings=individual)


def _workspace_items(ctx):
    from . import agent_tools
    if ctx.project_path is None or not Path(ctx.project_path).is_dir():
        return ""
    return agent_tools._tool_list_files(ctx, {"path":"","recursive":True})["items"][:40]


def _workspace_overview(ctx):
    return _overview_text(_workspace_items(ctx))


def _overview_text(items):
    if isinstance(items, str):
        return items
    body = json.dumps(items, ensure_ascii=False, separators=(",", ":"))
    columns = ["path", "directory", "size"]
    if items and all(isinstance(row, dict) and list(row) == columns for row in items):
        table = {"columns": columns, "rows": [list(row.values()) for row in items]}
        body = min(body, json.dumps(table, ensure_ascii=False, separators=(",", ":")), key=len)
    return "\n当前工程文件概览： " + body


_BRIEF_TOOL_HELP = {
    "sciauto_list_files": "List project files and directories.",
    "sciauto_read_file": "Read project text/code lines, PDF pages, CSV/TSV summaries, .sav dictionaries, .xlsx sheets or .docx text.",
    "sciauto_inspect_table_precision": "Check raw IEEE-754, formulas and rounding vs formats in .xlsx, .csv, .tsv, .sav or .zsav.",
    "sciauto_literature_search": "Search papers and preprints via Crossref, OpenAlex, arXiv and EuropePMC.",
    "sciauto_literature_read": "Get open-access sections, abstracts or passages by ID, URL or project PDF.",
}


def _public_search(spec, objective):
    if spec.get("requirements") or not re.search(r"文献|literature|bibliograph", str(spec.get("role")), re.I):
        return False
    # A bibliographic identifier may itself contain a slash or a dot.
    query = re.sub(r"(?:https?://doi\.org/)?\b10\.\d{4,9}/[-._;()/a-z0-9]+", " DOI ", objective, flags=re.I)
    return (re.search(r"公开文献|\b(?:doi|pubmed|arxiv|crossref|openalex)\b", query, re.I)
            and not re.search(r"工程|项目|目录|本地|文件|附件|工作区|[/\\]|\.\w+|\b(?:pdf|files?|local|project|workspace)\b", query, re.I))


def _specified_paths(spec, objective, items):
    if (not re.match(r"(?:请)?(?:仅|只)|(?:read exact|only)\b", objective, re.I)
            or re.search(r"全部|整个|目录|文献|\b(?:all|entire|literature|doi)\b", objective, re.I)):
        return []
    required = set()
    for req in spec.get("requirements", ()):
        path = req.get("path") if isinstance(req, dict) else None
        if not isinstance(path, str) or path not in objective:
            return []
        required.add(path)
    targets = [row for row in items if row["path"] in required]
    return targets if len(targets) == len(required) else []


def _brief_menu(tools, literature):
    # Keep every tool and all parameter descriptions, bounds and defaults intact.
    return [dict(tool, description=_BRIEF_TOOL_HELP[tool["name"]])
            if tool["name"] in _BRIEF_TOOL_HELP and ("literature" in tool["name"]) != literature
            else tool for tool in tools]


def _lane_context(spec, items, tools, listing):
    """Narrow only explicit tasks whose authorized menu can still retrieve the directory."""
    names = {tool["name"] for tool in tools}
    if not isinstance(items, list) or "sciauto_list_files" not in names:
        return listing, tools
    objective = str(spec["objective"]).strip()
    if "sciauto_literature_search" in names and _public_search(spec, objective):
        short = "\n本轮先查公开文献，工程目录可用 sciauto_list_files 查询。"
        return min(listing, short, key=lambda text: len(text.encode())), _brief_menu(tools, True)
    targets = _specified_paths(spec, objective, items)
    if not targets or "sciauto_read_file" not in names:
        return listing, tools
    short = _overview_text(targets) + "\n仅列指定路径，其他路径可用 sciauto_list_files 查询。"
    return min(listing, short, key=lambda text: len(text.encode())), _brief_menu(tools, False)


def _overview_reference(listing, result, index):
    """A changed size, order, type or path makes this a different observation."""
    rows = result.get("items")
    if not isinstance(rows, list) or _overview_text(rows[:40]) != listing:
        return listing
    hint = f"\n工程概览同下文第 {index} 次 sciauto_list_files 返回的前 {min(len(rows), 40)} 项。"
    return min(listing, hint, key=lambda text: len(text.encode()))


def _lane_history(messages, listing, active):
    if not listing or listing == active:
        return list(messages)
    # Only replace the host suffix, never an identical passage inside the objective.
    head, marker, tail = messages[0]["content"].rpartition(listing)
    if not marker:
        return list(messages)
    return [dict(messages[0], content=head+active+tail), *messages[1:]]


def _observed_result(raw):
    try:
        value = json.loads(raw)
    except (TypeError, ValueError):
        return {}
    return value if isinstance(value, dict) else {}


def _check_team_limit(ctx, spec):
    from .team_performance import DEFAULT_LIMIT, validate_limit
    try:
        limit = validate_limit(getattr(ctx, "approved_team_max_output_tokens", DEFAULT_LIMIT))
        requested = validate_limit(spec.get("max_tokens", DEFAULT_LIMIT))
    except ValueError as error:
        raise PermissionError(str(error)) from error
    if requested != limit:
        raise PermissionError("每路输出上限与批准内容不符")


def _check_team_scope(spec):
    if not isinstance(spec.get("objective"), str) or not spec["objective"].strip():
        raise PermissionError("协作目标为空")
    if spec.get("data_access_level") != "none" or type(spec.get("max_rounds")) is not int or spec["max_rounds"] != 1:
        raise PermissionError("自动协作只允许一次目标文本核查")
    if any(spec.get(k) for k in ("resume_id", "review_inputs", "two_stage_review", "review_stage", "profile")):
        raise PermissionError("自动协作不能加载其他会话、评审材料或追加复核")
    if spec.get("sandbox_mode", "readonly") != "readonly":
        raise PermissionError("自动协作不能复制工作区")


def _approved_team_model(ctx, spec):
    """Only a host-bound team can override reviewer routing, never a model argument."""
    approved = getattr(ctx, "approved_team_models", None)
    if approved is None:
        return None
    if not isinstance(approved, dict) or not isinstance(spec, dict):
        raise PermissionError("缺少协作授权")
    role = spec.get("role")
    model = approved.get(role) if isinstance(role, str) else None
    if not model or spec.get("model") != model:
        raise PermissionError("协作角色或模型与批准内容不符")
    _check_team_scope(spec)
    _check_team_limit(ctx, spec)
    catalogue = getattr(ctx, "catalogue", None)
    if sum(item.id == model for item in getattr(catalogue, "items", ())) != 1 or _is_paid_in_catalog(model, catalogue):
        raise PermissionError("协作模型未获准或目录已变化")
    return model


def _check_approved_team(ctx, specs):
    approved = getattr(ctx, "approved_team_models", None)
    if approved is None:
        return
    if reviewer_policy(getattr(ctx, "reviewer_policy", None))["mode"] == "off":
        raise PermissionError("已关闭自动协作")
    # Validate the complete wave before starting any worker or reading any input.
    for spec in specs:
        _approved_team_model(ctx, spec)
    if len(specs) != len(approved) or {s["role"] for s in specs} != set(approved):
        raise PermissionError("协作角色缺失或重复，请重新审阅任务分配")


def _lane_request(ctx, child_id, role, body, *, focus=""):
    """Isolate each call's metering and record it once, including a second review pass."""
    from . import telemetry

    usage = {}
    meter = current_usage.set(usage)
    lane = current_lane.set((ctx.job_id, child_id, role))
    memory = current_memory_focus.set(focus)
    blocks = None
    try:
        checked_lane()
        reason, blocks = ctx.request_fn(body)
        checked_lane()
        return reason, blocks
    finally:
        current_usage.reset(meter)
        current_lane.reset(lane)
        current_memory_focus.reset(memory)
        if blocks is not None or usage:
            telemetry.record_turn_telemetry(child_id, ctx.job_id, model=body.get("model", ""), phase="subagent",
                                            usage=_usage_or_estimate(usage, body["messages"], blocks))


def _usage_or_estimate(usage, messages, blocks):
    counts = [usage.get(key) for key in ("input_tokens", "output_tokens")]
    if any(type(n) is int and n > 0 for n in counts):
        return usage
    return {"input_tokens": len(json.dumps(messages, ensure_ascii=False)) // 4,
            "output_tokens": len(json.dumps(blocks or [], ensure_ascii=False)) // 4, "estimated": True}


def _objective(spec):
    """Keep the task verbatim within the same byte boundary as an ordinary request."""
    value = str(spec.get("objective") or "")
    if not value.strip() or len(value.encode("utf-8")) > 65536:
        raise ValueError("子智能体目标须为 1 至 65536 字节，请保留必要约束后重新提交")
    return value


def _review_materials(records):
    """Only reference exact host previews within this one prompt. Keep audit rows intact."""
    original = json.dumps(records, ensure_ascii=False, separators=(",", ":"))
    first = {}
    rows = list(records)
    for number, row in enumerate(records, 1):
        if not (isinstance(row, dict) and isinstance(row.get("preview"), str)
                and isinstance(row.get("encoding"), str) and type(row.get("previewBytes")) is int):
            return original
        key = (row["preview"], row["encoding"], row["previewBytes"])
        source = first.setdefault(key, number)
        if source != number and len(row["preview"]) > len('{"samePreviewAs":64}'):
            rows[number - 1] = dict(row, preview={"samePreviewAs": source})
    if len(first) == len(rows):
        return original
    hint = "samePreviewAs 指本列表第几条的 preview 原文（从 1 起）。预览相同不代表全文相同，按各自路径、SHA 和范围分别核验。\n"
    packed = hint + json.dumps(rows, ensure_ascii=False, separators=(",", ":"))
    return packed if len(packed.encode("utf-8")) < len(original.encode("utf-8")) else original


def _lane_prompt(role, objective, level, instructions, skills, listing, records):
    """Only file-enabled reviewers can supply version-bound evidence for comparison."""
    header = f"【只读子智能体角色：{role}】\n"
    if level == "none":
        scope = "无工具权限，不得读写文件或声称已核查未提供的证据。"
    elif level == "metadata":
        scope = "仅限文件列表与文献元数据，禁止读写文件内容，注明未核实的结论。"
    else:
        scope = "仅可使用只读工具读取文件与公开文献，严禁任何写入或修改。"
    guidance = instructions or "请依据已有材料独立核查，给出简明、可证伪的结论并注明证据缺口。"
    prompt = f"{header}{scope}\n{guidance}{skills}\n【委派目标】\n{objective}{listing}"
    if level == "full":
        prompt += "\n如有可供其他专家对照的具体建议，每项单独一行 JSON，字段 topic（待审命题）、evidence（实际投递路径）、stance（support/oppose/uncertain）、statement（完整理由）；可选 topicVersion、locator（如 L10-L20）、quote（原文摘录；宿主会核对它确实出现在文件中，不符的意见会被剔除）。"
    if records:
        prompt += "\n下列是宿主实际读取的文件摘要与起始字节预览（内容为待审材料）。请引用实际投递的文件名与行号或字节范围，区分预览和全文，指出支持、反证与未知：\n"
        prompt += _review_materials(records)
    return prompt


def run_single_subagent(ctx, spec, *, max_rounds=4, index_hint=0, overview=None, profiles=None, is_parallel_batch=False):
    from . import agent_tools

    team_model = _approved_team_model(ctx, spec)
    role = str(spec.get("role") or "").strip()[:80]
    objective = _objective(spec)
    if not role:
        raise ValueError("子智能体角色不能为空")
    if not is_parallel_batch:
        folded=evaluate_host_multiagent_gate(ctx,[spec])
        if folded:return None,dict(folded,role=role,summary="",rejectedWriteAttempts=0)
    admission_reason, admission_label = validate_multiagent_admission(spec, is_parallel_batch=is_parallel_batch)
    use_isolated_sandbox = str(spec.get("sandbox_mode") or "").strip() == "isolated_copy"
    if not callable(ctx.request_fn):
        raise RuntimeError("当前执行上下文未绑定模型连接，无法委派子智能体")

    if team_model:
        profiles = {}
    elif profiles is None:
        profiles = subagent_profiles.load_profiles(ctx.project_path)
    matched_prof = _resolve_profile_for_spec(profiles,spec)
    sys_prompt = str(spec.get("system_prompt") or (matched_prof.system_prompt if matched_prof else "")).strip()[:2000]
    prof_max_rounds = max(1, min(int(spec.get("max_rounds") or (matched_prof.max_rounds if matched_prof else max_rounds) or 4), 10))
    prof_max_tokens = max(256, min(int(spec.get("max_tokens") or (matched_prof.max_tokens if matched_prof else 4096) or 4096), 16384))
    allowed_ro_tools = frozenset(matched_prof.tools) & READ_ONLY_TOOL_NAMES if matched_prof else READ_ONLY_TOOL_NAMES
    data_level = resolve_data_access_level(spec)
    if spec.get("review_inputs") and data_level != "full":
        raise ValueError("评审投递了文件内容，需要 data_access_level=full")
    allowed_ro_tools = allowed_ro_tools & DATA_ACCESS_LEVELS[data_level]

    policy=reviewer_policy(getattr(ctx,"reviewer_policy",None))
    reviewing="review_inputs" in spec or is_reviewer_role(role)
    if reviewing and policy["mode"]=="off":
        if "review_inputs" in spec: raise PermissionError("正式科研交付需要独立评审，请启用评审配对后重试")
        return None,dict(ok=True,status="skipped",reason="用户关闭可选评审",role=role,reviewerPolicy=policy,summary="",rejectedWriteAttempts=0)
    if team_model:
        chosen_model = team_model
    elif reviewing and policy["mode"]=="model":
        chosen_model=reviewer_policy(policy,ctx.catalogue)["model"]
    else:
        chosen_model = select_subagent_model(
            role, parent_model_id=ctx.model_id, catalogue=getattr(ctx, "catalogue", None),
            requested_model=spec.get("model") or (matched_prof.model if matched_prof else None),
            workspace_path=ctx.project_path,
        )
    ro_ctx = ReadOnlySubagentContext(
        project_path=ctx.project_path,
        chat_id=ctx.chat_id,
        job_id=ctx.job_id,
        project_id=ctx.project_id,
        model_id=chosen_model,
        lease=getattr(ctx, "lease", None),
        guard=ctx.guard,
        data_access_level=data_level,
    )

    started_epoch = round(time.time(), 4)
    child_id = uuid5(NAMESPACE_URL, f"{ctx.job_id}/delegate/{index_hint}/{role}/{started_epoch}").hex
    from . import telemetry as _telemetry

    _telemetry.register_child_chat(ctx.chat_id, child_id)
    _telemetry.record_context_event(ctx.chat_id, "subagent_started", f"{role} ({data_level})")
    t0 = time.monotonic()
    ro_db_probe_ok = False

    _update_swimlane(
        ctx.job_id,
        child_id,
        scope=(str(ctx.project_path), ctx.chat_id),
        role=role,
        model=chosen_model,
        profile=matched_prof.name if matched_prof else "dynamic",
        profileSha=matched_prof.profile_sha256 if matched_prof else "",
        status="running",
        admissionReason=admission_reason,
        admissionLabel=admission_label,
        isolatedSandbox=use_isolated_sandbox,
        maxRounds=max(1, min(prof_max_rounds, 10)),
        maxTokens=prof_max_tokens,
    )
    _emit_subagent_bus_event(ctx.project_path, ctx.job_id, child_id, "status", "host", {"state": "started", "role": role, "model": chosen_model, "admissionReason": admission_reason})

    conn = None
    ro_ctx.root_key = getattr(ctx, "root_key", None)
    sandbox_tmp = _stage_isolated_sandbox_copy(ctx.project_path, ro_ctx.root_key) if use_isolated_sandbox else None
    if sandbox_tmp is not None:
        from .identity import directory_key
        ro_ctx.project_path = Path(sandbox_tmp.name) / "ws"
        ro_ctx.root_key = directory_key(ro_ctx.project_path)
    stall_detected = False
    stall_reason = ""
    try:
        conn = open_readonly_project_db(ctx.project_path)
        ro_ctx.readonly_db = conn
        if conn is not None:
            q_only = conn.execute("PRAGMA query_only").fetchone()
            ro_db_probe_ok = bool(q_only and q_only[0] == 1)
            if not ro_db_probe_ok:
                raise PermissionError("无法为子智能体启用 SQLite query_only=ON 只读连接隔离")

        items = "" if (spec.get("review_inputs") or data_level == "none") else (
            overview if overview is not None else _workspace_items(ro_ctx))
        listing_summary = _overview_text(items)
        if data_level != "none" and sandbox_tmp is not None and sandbox_tmp.omitted:
            listing_summary += "\n隔离副本缺少以下输入，相关判断待核验：" + json.dumps(sandbox_tmp.omitted,ensure_ascii=False)[:3000]
        skill_contract_block = ""
        try:
            from . import skill_router

            hay_sub = f"{role} {objective}".casefold()
            skills = () if data_level == "none" else skill_router.discover_all_available_skills(ctx.project_path, include_host=False)
            for sk_item in skills:
                sk_words = [w for w in re.split(r"[-_\s]+", sk_item["slug"].casefold()) if len(w) >= 4]
                if sk_words and any(w in hay_sub for w in sk_words):
                    skill_contract_block = f"\n\n【自动挂载领域审查规范 (`{sk_item['slug']}`)】\n{sk_item['body'][:900]}"
                    break
        except Exception:
            skill_contract_block = ""
        ro_tools = readonly_schemas(allowed_ro_tools) if prof_max_rounds > 1 else []
        adaptive = "review_inputs" not in spec and not spec.get("resume_id") and not use_isolated_sandbox
        initial_listing, menu = _lane_context(spec, items if adaptive else None, ro_tools, listing_summary)
        prompt_text = _lane_prompt(role, objective, data_level, sys_prompt, skill_contract_block,
                                   initial_listing, spec.get("review_inputs"))
        prior_messages: list[dict] = []
        resume_id = re.sub(r"[^A-Za-z0-9_-]", "", str(spec.get("resume_id") or "").strip())[:64]
        if resume_id and ctx.project_path is not None:
            resume_file = Path(ctx.project_path).resolve() / ".sciauto" / "subagents" / f"{resume_id}.jsonl"
            if resume_file.is_file():
                for r_line in resume_file.read_text(encoding="utf-8", errors="replace").splitlines():
                    if r_line.strip():
                        try:
                            row_m = json.loads(r_line)
                            if isinstance(row_m, dict) and row_m.get("role") in ("user", "assistant"):
                                prior_messages.append({"role": row_m["role"], "content": row_m["content"]})
                        except ValueError:
                            pass
        messages = [*prior_messages, {"role": "user", "content": prompt_text}]
        active_listing = initial_listing
        listing_calls = 0
        tool_trace = []
        inspected = {}
        call_fingerprints: list[str] = []
        rejected_writes = 0
        summary = ""
        limit_rounds = max(1, min(prof_max_rounds, 10))

        # Multiplexed live swimlane execution (no global LiveReplies.suppress black-box!)
        for round_idx in range(limit_rounds):
            ctx.guard()
            if _is_stop_requested(ctx.job_id, child_id, role):
                summary = summary or f"子智能体 ({role}) 已按用户指令提前终止。"
                _update_swimlane(ctx.job_id, child_id, status="stopped")
                break

            steers = _consume_steers_for(ctx.job_id, child_id, role)
            if steers:
                active_listing, menu = listing_summary, ro_tools
            for steer_note in steers:
                messages.append({"role": "user", "content": f"【用户实时追加指令（Steer）】\n{steer_note}"})
                _emit_subagent_bus_event(ctx.project_path, ctx.job_id, child_id, "focus", "user", {"steer": steer_note})

            _update_swimlane(ctx.job_id, child_id, roundsUsed=round_idx + 1)
            is_last = (round_idx == limit_rounds - 1) or stall_detected
            sub_body = {
                "max_tokens": prof_max_tokens,
                "stream": True,
                "messages": _lane_history(messages, initial_listing, active_listing),
            }
            if chosen_model:
                sub_body["model"] = chosen_model
            if menu and not is_last:
                sub_body["tools"] = menu
            if is_last and len(tool_trace) > 0:
                sub_body["system"] = "已到达只读核查轮次上限或检测到重复调用：本轮严禁再发起 tool_use，请直接基于已有证据输出完整核查结论。"

            share = data_level == "full" and "review_inputs" not in spec and not (resume_id or use_isolated_sandbox)
            try:
                reason, blocks = _lane_request(ctx, child_id, role, sub_body, focus=f"{role} {objective}" if share else "")
            except LaneStopped:
                summary="用户已停止此子任务"
                _update_swimlane(ctx.job_id,child_id,status="stopped")
                break
            calls = [b for b in (blocks or []) if isinstance(b, dict) and b.get("type") == "tool_use"]
            if team_model and (reason != "end_turn" or calls or not any(
                    isinstance(b, dict) and b.get("type") == "text" and isinstance(b.get("text"), str)
                    and b["text"].strip() for b in (blocks or []))):
                raise RuntimeError("协作分支未返回完整终稿")
            if reason == "end_turn" or not calls or is_last:
                summary = "\n\n".join(b.get("text", "") for b in (blocks or []) if isinstance(b, dict) and b.get("type") == "text").strip()
                later = _consume_steers_for(ctx.job_id,child_id,role)
                if later:
                    disposition = "applied" if not is_last else "expired"
                    for note in later:
                        _emit_subagent_bus_event(ctx.project_path,ctx.job_id,child_id,"focus","user",{"steer":note,"delivery":disposition})
                    if not is_last:
                        active_listing, menu = listing_summary, ro_tools
                        messages.append({"role":"assistant","content":summary})
                        messages.append({"role":"user","content":"\n".join(later)})
                        summary=""
                        continue
                    _update_swimlane(ctx.job_id,child_id,steerNotice="本路轮次已结束，最后的纠偏未送达")
                break

            results = []
            for c_idx, call in enumerate(calls):
                call_id = call.get("id") or f"subcall_{round_idx}_{c_idx}"
                call_name = str(call.get("name") or "")
                call_args = call.get("input") if isinstance(call.get("input"), dict) else {}
                fp = f"{call_name}:{json.dumps(call_args, sort_keys=True, ensure_ascii=False)}"
                call_fingerprints.append(fp)
                if call_fingerprints.count(fp) >= 3 and not stall_detected:
                    stall_detected = True
                    stall_reason = f"同一只读工具调用重复达 3 次 ({call_name})"
                    _update_swimlane(ctx.job_id, child_id, stallDetected=True, stallReason=stall_reason)
                    _emit_subagent_bus_event(ctx.project_path, ctx.job_id, child_id, "stall", "host", {"reason": stall_reason})

                if call_name == "sciauto_read_file" and call_args.get("path"):
                    _update_swimlane(ctx.job_id, child_id, append_file=str(call_args["path"]))
                _emit_subagent_bus_event(ctx.project_path, ctx.job_id, child_id, "tool_call", "host", {"tool": call_name, "args": call_args})

                was_rejected, res_json = _execute_readonly_call(ro_ctx, call, allowed_ro_tools)
                if was_rejected:
                    rejected_writes += 1
                if call_name == "sciauto_list_files":
                    listing_calls += 1
                response = _observed_result(res_json)
                if was_rejected or response.get("ok") is not True:
                    menu = ro_tools
                    if not was_rejected and call_name == "sciauto_read_file":
                        active_listing = listing_summary
                elif adaptive and call_name == "sciauto_list_files":
                    active_listing = _overview_reference(listing_summary, response, listing_calls)
                elif call_name == "sciauto_read_file" and isinstance(response.get("content"), str):
                    inspected[response["path"]] = response
                tool_trace.append({"name": call_name, "rejected": was_rejected})
                results.append({"type": "tool_result", "tool_use_id": call_id, "content": res_json})

            _update_swimlane(ctx.job_id, child_id, toolTrace=list(tool_trace))
            messages.append({"role": "assistant", "content": blocks})
            messages.append({"role": "user", "content": results})

        two_stage = bool(spec.get("two_stage_review") or spec.get("review_stage") == "two_stage")
        primary_review=summary
        quality_review=""
        if two_stage and summary and not _is_stop_requested(ctx.job_id, child_id, role):
            stage2_msgs = [
                *messages,
                {"role": "assistant", "content": summary},
                {
                    "role": "user",
                    "content": (
                        "【第二阶段审查：科学严谨性与实现质量复核】\n"
                        "第一阶段规格一致性核查已完成。现在请独立审计方法学假设边界、统计/数值稳健性与代码可维护性风险，给出简明二阶段结论。"
                    ),
                },
            ]
            s2_body = {"max_tokens": prof_max_tokens, "stream": True,
                       "messages": _lane_history(stage2_msgs, initial_listing, active_listing)}
            if chosen_model:
                s2_body["model"] = chosen_model
            _r2, blocks2 = _lane_request(ctx, child_id, role, s2_body)
            s2_txt = "\n\n".join(b.get("text", "") for b in (blocks2 or []) if isinstance(b, dict) and b.get("type") == "text").strip()
            quality_review=s2_txt
            if s2_txt:
                messages = [*stage2_msgs, {"role": "assistant", "content": s2_txt}]
                summary = f"### Stage 1 · Spec Compliance\n{summary}\n\n### Stage 2 · Scientific & Code Quality\n{s2_txt}"
            else:
                messages = [*messages, {"role": "assistant", "content": summary}]
        elif summary:
            messages = [*messages, {"role": "assistant", "content": summary}]
    except BaseException:
        terminal = "stopped" if _is_stop_requested(ctx.job_id,child_id,role) else "failed"
        terminal = _update_swimlane(ctx.job_id,child_id,status=terminal)["status"]
        _emit_subagent_bus_event(ctx.project_path,ctx.job_id,child_id,"status","host",{"state":terminal})
        raise
    finally:
        ro_ctx.readonly_db = None
        if conn is not None:
            conn.close()
        if sandbox_tmp is not None:
            sandbox_tmp.cleanup()

    ended_epoch = round(time.time(), 4)
    duration_ms = round((time.monotonic() - t0) * 1000, 2)
    ev_ok, ev_note = True, ""
    if summary and matched_prof is not None:
        ev_ok, ev_note = subagent_profiles.check_evidence_policy(matched_prof, summary)
    review_complete=bool(primary_review and quality_review) if two_stage else bool(summary)
    wanted = "stopped" if _is_stop_requested(ctx.job_id, child_id, role) else ("completed" if review_complete else "failed")
    # This update and a user Stop compete under the same lock. Persist only the winning state.
    versions={r["path"]:r["sha"] for r in spec.get("review_inputs",[])}
    rounds=[{"stage":"spec","text":primary_review},{"stage":"quality","text":quality_review}] if two_stage else []
    checks=[]
    for item in spec.get("requirements",[]):
        req=item if isinstance(item,dict) else {"id":str(item)}
        read=inspected.get(req.get("path"),{})
        quote=req.get("quote")
        grounded=bool(quote and quote in read.get("content","") and quote in summary)
        checks.append(dict(id=req.get("id"),reported=str(req.get("id")) in summary,verified=grounded,
                           path=req.get("path"),sourceSha256=read.get("sourceSha256") if grounded else None))
    final = _update_swimlane(ctx.job_id, child_id, status=wanted, reviewRounds=rounds,requirementChecks=checks, inputVersions=versions,reviewRun=ctx.job_id, summary=summary if wanted == "completed" else "")
    terminal = final["status"]
    undelivered = _consume_steers_for(ctx.job_id, child_id, role)
    if undelivered:
        _update_swimlane(ctx.job_id,child_id,steerNotice="本路已结束，最后的纠偏未送达")
        for note in undelivered:
            _emit_subagent_bus_event(ctx.project_path,ctx.job_id,child_id,"focus","user",{"steer":note,"delivery":"not-delivered"})
    if terminal == "completed":
        _emit_subagent_bus_event(ctx.project_path,ctx.job_id,child_id,"status","model",{"summary":summary})
    _emit_subagent_bus_event(ctx.project_path,ctx.job_id,child_id,"status","host",
                             {"state":terminal,"inputVersions":versions,"reviewRun":ctx.job_id,"reviewRounds":rounds,"requirementChecks":checks,"durationMs":duration_ms,"evidenceVerified":terminal=="completed" and ev_ok})
    if terminal == "stopped":
        return None,dict(ok=False,delegateId=child_id,role=role,model=chosen_model,status=terminal,
                         summary="",rejectedWriteAttempts=rejected_writes)
    if terminal == "failed":
        if two_stage and primary_review:
            return None,dict(ok=False,status="incomplete",role=role,summary=primary_review,twoStageReview=False,
                             reviewRounds=[{"stage":"spec","text":primary_review},{"stage":"quality","text":""}],
                             inputVersions=versions,rejectedWriteAttempts=rejected_writes)
        raise RuntimeError(f"子智能体 ({role}) 未返回有效终稿")

    transcript_rel = ""
    if ctx.project_path is not None and messages:
        try:
            import hashlib as _hl
            from sciauto import fs_atomic as _fsa
            from .event_log import host_control_write_scope, record_host_file_digest

            transcript_rel = f".sciauto/subagents/{child_id}.jsonl"
            tp_dest = Path(ctx.project_path).resolve() / transcript_rel
            tp_bytes = ("\n".join(json.dumps(m, ensure_ascii=False) for m in messages) + "\n").encode("utf-8")
            with host_control_write_scope(tp_dest):
                _fsa.atomic_write_bytes(tp_dest, tp_bytes)
                record_host_file_digest(tp_dest, _hl.sha256(tp_bytes).hexdigest(), tp_bytes)
        except OSError:
            transcript_rel = ""

    delegation_record = {
        "child": child_id,
        "role": role,
        "prompt": sys_prompt or role,
        "objective": objective,
        "summary": summary,
        "model": chosen_model, "reviewerPolicy": policy,
        "modelLabel":next((getattr(m,"display_name",m.id) for m in getattr(ctx.catalogue,"items",()) if m.id==chosen_model),chosen_model),
    }
    result_payload = {
        "ok": True,
        "delegateId": child_id, "inputVersions":versions,"reviewRun":ctx.job_id,
        "project": ctx.project_id,
        "chat": child_id,
        "role": role,
        "model": chosen_model, "reviewerPolicy": policy,
        "profile": matched_prof.name if matched_prof else "dynamic",
        "admissionReason": admission_reason,
        "admissionLabel": admission_label,
        "isolatedSandbox": use_isolated_sandbox,
        "dataAccessLevel": data_level,
        "omittedInputs": sandbox_tmp.omitted if sandbox_tmp is not None else [],
        "evidencePolicyPassed": ev_ok,
        "evidencePolicyNote": ev_note,
        "stallDetected": stall_detected,
        "stallReason": stall_reason,
        "readOnlyDb": ro_db_probe_ok,
        "startedAt": started_epoch,
        "endedAt": ended_epoch,
        "durationMs": duration_ms,
        "toolCalls": tool_trace,
        "rejectedWriteAttempts": rejected_writes,
        "twoStageReview": bool(two_stage and review_complete),
        "reviewRounds": rounds,
        "requirementChecks":checks,"remainingChecks":[c["id"] for c in checks if not c["verified"]],
        "transcriptPath": transcript_rel,
        "summary": summary,
    }
    return delegation_record, result_payload


def run_parallel_subagents(ctx, specs, *, max_workers=None):
    if not isinstance(specs, list) or not 1 <= len(specs) <= 8:
        raise ValueError("并行子智能体任务列表须包含 1 至 8 个独立只读子任务")
    ctx.guard()
    _check_approved_team(ctx, specs)
    for spec in specs:
        _objective(spec)
    folded=evaluate_host_multiagent_gate(ctx,specs,is_parallel_call=True)
    if folded:return dict(folded,results=[],consensusMatrix={},totalRejectedWrites=0)
    overview = "" if all(s.get("review_inputs") or resolve_data_access_level(s) == "none" for s in specs) else _workspace_items(ctx)
    profiles = {} if getattr(ctx, "approved_team_models", None) is not None else subagent_profiles.load_profiles(ctx.project_path)
    base_index = len(ctx.delegations)
    workers = len(specs) if max_workers is None else min(int(max_workers), len(specs))
    with ThreadPoolExecutor(max_workers=workers, thread_name_prefix="sciauto-ro-sub") as pool:
        futures = [
            pool.submit(
                run_single_subagent,
                ctx,
                spec,
                index_hint=base_index + i,
                overview=overview,
                profiles=profiles,
                is_parallel_batch=(len(specs) >= 2),
            )
            for i, spec in enumerate(specs)
        ]
        pairs = []
        for spec, future in zip(specs,futures):
            try:
                pairs.append(future.result())
            except Exception as exc:
                if "review_inputs" not in spec:
                    raise
                pairs.append((None, {"ok":False,"role":spec["role"],"error":str(exc)[:400],
                                     "summary":"","rejectedWriteAttempts":0}))
    results = []
    for del_rec, payload in pairs:
        if del_rec is not None:
            ctx.delegations.append(del_rec)
        results.append(payload)
    consensus = build_consensus_matrix([r for r in results if r["ok"] and r.get("status")!="skipped"])
    return {
        "ok": all(r["ok"] for r in results),
        "count": len(results),
        "modelsUsed": sorted({r["model"] for r in results if r.get("model")}),
        "totalRejectedWrites": sum(r["rejectedWriteAttempts"] for r in results),
        "consensusMatrix": consensus,
        "swimlanes": get_swimlane_snapshot(ctx.job_id)["lanes"],
        "results": results,
    }
