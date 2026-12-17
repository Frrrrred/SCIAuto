"""Unified ReAct-to-DAG Workflow Executor (`sciauto_dag_workflow`).

Implements the core architectural separation:
- ReAct handles hypothesis generation, reasoning, and dynamic graph synthesis.
- DAG Executor handles orchestratable, conflict-free parallel wave execution, SHA-256 output provenance,
  cascading downstream `stale` invalidation, and zero-waste checkpoint recovery across sessions.
"""
from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor
from contextlib import contextmanager
from copy import deepcopy
from datetime import datetime, timezone
from functools import cache
from graphlib import TopologicalSorter
import hashlib
import json
from os.path import normcase
from pathlib import Path
import re
import sqlite3
from threading import RLock
import time
from uuid import uuid4

from . import agent_tools, goal_plan, dag_receipts, experiment_protection
from .identity import sha256_file

WF_ID_RE = re.compile(r"[A-Za-z][A-Za-z0-9_-]{0,63}\Z")
FORBIDDEN_RECURSIVE_TOOLS = frozenset({"sciauto_dag_workflow", "sciauto_ask_question"})
LABELS = {"sciauto_dag_workflow": "编排并执行可并行、可恢复的科研 DAG 工作流"}
SCHEMAS = [agent_tools.DAG_WORKFLOW_SCHEMA] if hasattr(agent_tools, "DAG_WORKFLOW_SCHEMA") else []
HANDLERS = {"sciauto_dag_workflow": lambda ctx, args: execute_dag_workflow(ctx, args)}


def _workflows_dir(project_path: Path) -> Path:
    d = Path(project_path).resolve() / ".sciauto" / "workflows"
    d.mkdir(parents=True, exist_ok=True)
    return d


def _workflow_file(project_path: Path, workflow_id: str) -> Path:
    if not isinstance(workflow_id, str) or not WF_ID_RE.fullmatch(workflow_id.strip()):
        raise ValueError(f"非法的 workflow_id: {workflow_id!r}（须匹配字母开头的字母数字/下划线/短横线）")
    return _workflows_dir(project_path) / f"{workflow_id.strip()}.json"


def save_workflow_state(project_path: Path, state: dict) -> Path:
    from sciauto import fs_atomic

    target = _workflow_file(project_path, state["id"])
    state["updatedAt"] = round(time.time(), 3)
    with fs_atomic.cross_process_lock(target):
        fs_atomic.atomic_write_json(target, state)
    return target


def update_workflow_state_atomic(project_path,workflow_id,mutator_fn):
    with workflow_lock(project_path,workflow_id):
        return _update_workflow_state_atomic(project_path,workflow_id,mutator_fn)


def _update_workflow_state_atomic(project_path: Path, workflow_id: str, mutator_fn) -> dict:
    from sciauto import fs_atomic

    target = _workflow_file(project_path, workflow_id)
    with fs_atomic.cross_process_lock(target):
        if not target.is_file():
            raise FileNotFoundError(f"未找到可恢复的 DAG 工作流检查点: {workflow_id}")
        cur = json.loads(target.read_text(encoding="utf-8"))
        revision = workflow_revision(cur)
        nxt = mutator_fn(cur)
        experiment_protection.preflight(project_path, nxt, revision=revision,
                                        checkpoint_only=nxt.get("status") == "paused")
        nxt["updatedAt"] = round(time.time(), 3)
        fs_atomic.atomic_write_json(target, nxt)
        return nxt


def load_workflow_state(project_path: Path, workflow_id: str, *, include_relay=True) -> dict:
    target = _workflow_file(project_path, workflow_id)
    if not target.is_file():
        raise FileNotFoundError(f"未找到可恢复的 DAG 工作流检查点: {workflow_id}")
    state = json.loads(target.read_text(encoding="utf-8"))
    target_chat = relay_memberships(project_path).get(workflow_id) if include_relay else None
    if target_chat:
        state["relayedToChat"] = target_chat
    return state


def relay_memberships(project_path, chat=None):
    """Read only committed handoffs; the workflow file remains owned by its executor."""
    import sqlite3
    from contextlib import closing
    db_path = Path(project_path)/".sciauto/project.sqlite3"
    if not db_path.is_file():
        return {}
    with closing(sqlite3.connect(db_path.resolve().as_uri()+"?mode=ro",uri=True)) as db:
        from . import turns
        if not turns.exists(db,"clean_handoffs"):
            return {}
        sql = "SELECT chat,result FROM clean_handoffs"
        bindings = ()
        if chat:
            sql += " WHERE chat=?"
            bindings = (chat,)
        members = {}
        for target,raw in db.execute(sql+" ORDER BY rowid",bindings):
            for wf in json.loads(raw).get("relayedWorkflows",[]):
                members[wf] = target
        return members


def workflow_revision(state):
    """Bind review decisions to the complete persisted checkpoint, including node arguments."""
    return dag_receipts.digest(state)


def list_active_workflows(project_path: Path | None, chat_id: str = "", *, lease=None, with_progress=False) -> list[dict]:
    """Return concise summaries of persisted DAG workflows for Process.md & clean-window relay."""
    if project_path is None:
        return []
    wf_dir = Path(project_path).resolve() / ".sciauto" / "workflows"
    if not wf_dir.is_dir():
        return []
    memberships = relay_memberships(project_path,chat_id) if chat_id else {}
    rows: list[dict] = []
    for p in sorted(wf_dir.glob("*.json"), key=lambda f: f.stat().st_mtime, reverse=True):
        try:
            st = json.loads(p.read_text(encoding="utf-8"))
        except Exception:
            continue
        if lease is not None:
            try:
                check_workflow_scope(project_path, st, lease, chat_id)
            except PermissionError:
                continue
        if chat_id and st.get("chatId") and st.get("chatId") != chat_id:
            # Also include relay-linked workflows targeting this chat
            if st.get("relayedToChat") != chat_id and st.get("id") not in memberships:
                continue
        total = len(st.get("tasks") or {})
        done_n = len(st.get("done") or ())
        stale_ids = [k for k, v in (st.get("nodeStates") or {}).items() if v == "stale"]
        gated_ids = [k for k, v in (st.get("nodeStates") or {}).items() if v == "awaiting_human_gate"]
        rows.append(
            {
                "id": st.get("id", p.stem),
                "chatId": st.get("chatId") or "",
                "workflowRevision": workflow_revision(st),
                "hasCompletedOutputs": any(st.get("outputDigests", {}).get(n) for n in st.get("done", ()))
                    or any(snap.get("detail", {}).get("result", {}).get("outputDigests")
                           for history in st.get("historicalSnapshots", {}).values() for snap in history),
                "objective": st.get("objective", ""),
                "status": st.get("status", "ready"),
                "doneCount": done_n,
                "totalCount": total,
                "done": list(st.get("done") or ()),
                "staleNodes": stale_ids,
                "gatedNodes": gated_ids,
                "unsettledNodes": {n: {"state":v,"operation":(st.get("nodeReceipts",{}).get(n) or {}).get("operationId")}
                                   for n,v in st.get("nodeStates",{}).items() if v in {"effect_unknown","accepted","conflict","running"}},
                "pendingNodes": [step.get("id") for step in (st.get("pending") or ()) if isinstance(step, dict)],
                "updatedAt": st.get("updatedAt", 0),
            }
        )
        if with_progress and lease is not None:
            counters = program_counters(project_path, st)
            if counters:
                rows[-1]["programProgress"] = max(counters.values(), key=_progress_rank)
    return rows


def compute_topology_summary(state: dict) -> dict:
    tasks = state.get("tasks") or {}
    memo_depth: dict[str, int] = {}

    def _depth(nid: str, visiting: set[str]) -> int:
        if nid in memo_depth:
            return memo_depth[nid]
        if nid in visiting or nid not in tasks:
            return 0
        parents = tasks[nid].get("after") or []
        lv = 0 if not parents else 1 + max(_depth(p, visiting | {nid}) for p in parents)
        memo_depth[nid] = lv
        return lv

    nodes = []
    edges = []
    for nid, meta in tasks.items():
        lv = _depth(nid, set())
        st = goal_plan.inspect_node_detail(state, nid)["status"]
        nodes.append({"id": nid, "title": meta.get("title", nid), "after": list(meta.get("after") or ()), "layer": lv, "status": st})
        for dep in meta.get("after") or ():
            if dep in tasks:
                edges.append({"from": dep, "to": nid})
    return {"workflowId": state.get("id", ""), "status": state.get("status", ""), "nodes": nodes, "edges": edges}


def _is_step_gate_unapproved(state: dict, step: dict) -> bool:
    sid = str(step.get("id") or "")
    tmeta = (state.get("tasks") or {}).get(sid) or {}
    needs_gate = bool(tmeta.get("requiresHumanApproval")) or bool(step.get("requiresHumanApproval"))
    if not needs_gate:
        return False
    return sid not in (state.get("approvedGates") or {})


_DATAFLOW_REF_RE = re.compile(r"\{\{\s*nodes\.([A-Za-z0-9_-]+)\.output\.([A-Za-z0-9_.-]+)\s*\}\}")


def _lookup_dot_path(obj: object, dot_path: str) -> tuple[bool, object]:
    cur = obj
    for part in str(dot_path or "").split("."):
        if isinstance(cur, dict) and part in cur:
            cur = cur[part]
        elif isinstance(cur, (list, tuple)) and part.isdigit() and int(part) < len(cur):
            cur = cur[int(part)]
        else:
            return False, None
    return True, cur


def _matches_result(result, receipt):
    if not isinstance(result, dict) or result.get("ok", True) is not True:
        return False
    if result.get("error") or result.get("effectState"):
        return False
    if any(result.get(k) != receipt.get(k) for k in ("operationId", "attempt", "inputSha")):
        return False
    return "resultSha" not in receipt or receipt["resultSha"] == dag_receipts.digest(result)


def _current_result(state, node):
    # Retiring a node preserves historical events, but revokes their use as inputs.
    if node not in state.get("done", ()) or state.get("nodeStates", {}).get(node):
        return None
    receipt = state.get("nodeReceipts", {}).get(node, {})
    if state.get("ledgerVersion"):
        epoch = state.get("nodeEpochs", {}).get(node, 0)
        expected = dag_receipts.operation_id(state["id"], node, epoch, receipt.get("inputSha"))
        if receipt.get("operationId") != expected:
            return None
    event = goal_plan._latest_tool_event_for(state, node) or {}
    result = event.get("result")
    return result if _matches_result(result, receipt) else None


def _resolve_node_dataflow_args(value, lookup, *, preview=False) -> object:
    """Resolve `{{nodes.<id>.output.<field>}}` bindings across DAG waves."""
    if isinstance(value, str):
        exact = _DATAFLOW_REF_RE.fullmatch(value.strip())
        if exact:
            found, resolved = lookup(exact)
            if found:
                return deepcopy(resolved)
        def _sub(m: re.Match) -> str:
            ok_v, res_v = lookup(m)
            if not ok_v or res_v is None:
                if preview:
                    return m.group(0)
                raise ValueError("缺少 DAG 上游输出：" + m.group(0))
            return res_v if isinstance(res_v, str) else json.dumps(res_v, ensure_ascii=False)

        return _DATAFLOW_REF_RE.sub(_sub, value)
    if isinstance(value, list):
        return [_resolve_node_dataflow_args(v, lookup, preview=preview) for v in value]
    if isinstance(value, dict):
        return {k: _resolve_node_dataflow_args(v, lookup, preview=preview) for k, v in value.items()}
    return value


def _resolved_step(step, state, *, preview=False, bindings=None):
    @cache
    def current(node):
        return _current_result(state, node)

    def lookup(match):
        node, path = match.groups()
        if bindings is not None:
            bindings.add(node)
        result = current(node)
        if result and _binding_may_be_truncated(state, node, result, path):
            if preview:
                return False, None
            raise ValueError(f"DAG 上游节点 {node} 的内容可能已截断，请缩小读取范围或传递文件路径")
        return _lookup_dot_path(result, path)

    args = _resolve_node_dataflow_args(step.get("args") or {}, lookup, preview=preview)
    if step.get("tool") in ("sciauto_run_python", "sciauto_run_r") and "checkpoint_id" in args:
        # The DAG must not reuse a completed job after an input changed, and
        # the program must not restore a stale loop state after invalidation.
        inputs = goal_plan.step_inputs(dict(step, args=args), state["tasks"][step["id"]])
        args = dict(args, checkpoint_inputs=sorted(inputs))
    return dict(step, args=args)


def _binding_may_be_truncated(state, node, result, path):
    value = result.get(path)
    if not isinstance(value, str):
        return False
    receipt = state.get("nodeReceipts", {}).get(node)
    # A pre-digest event could itself contain the 4,000-character preview.
    if receipt and "resultSha" not in receipt and len(value) == 4000:
        return True
    if path != "content":
        return False
    action = state.get("retryActions", {}).get(node, {})
    return _text_page_incomplete(result, action.get("args", {}))


def _text_page_incomplete(result, args):
    end = result.get("endLine") or 0
    more = end < (result.get("totalLines") or 0)
    if more and not (args.get("start_line") or args.get("end_line")):
        return True
    if "contentTruncated" in result:
        return result["contentTruncated"] is not False
    value = result["content"]
    if "scanStatus" not in result:
        return bool(result.get("truncated")) or ("totalLines" in result and len(value) == 16000)
    return _legacy_page_incomplete(result, args, end, more)


def _legacy_page_incomplete(result, args, end, more):
    # Legacy paged reads also set truncated when another page follows.
    if result["scanStatus"] != "complete":
        return True
    if not result.get("truncated"):
        return False
    if not more or len(result["content"]) >= 32000:
        return True
    requested = args.get("end_line") or end
    return not str(requested).isdecimal() or int(requested) > end


_ACTIVE_STEPS = set()
_ACTIVE_LOCK = RLock()
_LANGUAGES = {"sciauto_run_python": "python", "sciauto_run_r": "r"}


@contextmanager
def _executing_step(root, workflow, node):
    # A persisted "running" marker survives a crash and cannot prove liveness.
    key = Path(root).resolve(), workflow, node
    with _ACTIVE_LOCK:
        _ACTIVE_STEPS.add(key)
    try:
        yield
    finally:
        with _ACTIVE_LOCK:
            _ACTIVE_STEPS.discard(key)


def _progress_rank(item):
    return item["active"], item.get("completed", 0) < item.get("total", 0), item.get("updatedAt", "")


def _progress_row(root, state, step):
    from .program_checkpoint import read_progress
    language = _LANGUAGES.get(step.get("tool"))
    if not language or "checkpoint_id" not in step.get("args", {}):
        return None
    node = step["id"]
    with _ACTIVE_LOCK:
        active = (root, state.get("id"), node) in _ACTIVE_STEPS
    args = _resolved_step(step, state)["args"]
    count = read_progress(root, language, args)
    row = dict(nodeId=node, language=language, active=active)
    if not count or count.get("total") is None or (count["source"] == "staged" and not active):
        return row if active else None
    updated = datetime.fromtimestamp(count["updatedAt"], timezone.utc).isoformat(timespec="milliseconds")
    return dict(row, completed=count["completed"], total=count["total"], source=count["source"], updatedAt=updated)


def program_counters(root, state):
    """Read counters for a previously authorized workflow, leaving the revision untouched."""
    root = Path(root).resolve()
    actions = _queued_actions(state)
    counters = {}
    for node, task in state.get("tasks", {}).items():
        if (state.get("nodeStates") or {}).get(node) in ("stale", "skipped", "superseded"):
            continue
        try:
            step = dict(task, **actions.get(node, {}))
            step["id"] = node
            row = _progress_row(root, state, step)
        except (LookupError, OSError, TypeError, ValueError, OverflowError):
            continue
        if row:
            counters[node] = row
    return counters


def _compact_node_output(res_obj: dict) -> dict:
    out: dict = {}
    for k, v in (res_obj or {}).items():
        if isinstance(v, (bool, int, float)) or v is None:
            out[k] = v
        elif isinstance(v, str):
            out[k] = v[:4000]
        elif isinstance(v, (dict, list)):
            raw_s = json.dumps(v, ensure_ascii=False)
            if len(raw_s) <= 4000:
                out[k] = v
    return out


def _select_next_wave(state: dict, max_concurrency: int) -> list[dict]:
    """Select the next conflict-free ready wave (size 1..max_concurrency) from `state['pending']`."""
    tasks = state.get("tasks") or {}
    excluded = goal_plan.unavailable_nodes(state) | set(state.get("legacyUnknown",[]))
    done = set(state.get("done") or ()) - excluded
    ready_steps = [
        step
        for step in (state.get("pending") or ())
        if step.get("id") not in excluded
        and step.get("id") not in done
        and done.issuperset((tasks.get(step["id"]) or {}).get("after") or ())
    ]
    if not ready_steps:
        return []
    # Prioritize non-gated ready branches ahead of human-gated nodes so independent waves complete before pausing
    ready_steps.sort(key=lambda s: 1 if _is_step_gate_unapproved(state, s) else 0)
    wave, scopes = [], []
    for step in ready_steps:
        scope = goal_plan.step_scope(_resolved_step(step, state, preview=True), tasks.get(step["id"], {}))
        # During preview an unresolved destination cannot be shown as conflict-free.
        if any(_DATAFLOW_REF_RE.search(path) for path in scope["write"] + scope["read"]):
            scope["write"] = ["*"]
        if any(goal_plan.access_conflict(prev, scope) for prev in scopes):
            continue
        wave.append(step)
        scopes.append(scope)
        if len(wave) >= max_concurrency or "*" in scope["write"]:
            break
    return wave


def _digest_declared_outputs(project_path: Path, step: dict, tasks: dict) -> dict[str, str]:
    scope = goal_plan.infer_step_write_scope(step, tasks.get(step["id"]))
    digests: dict[str, str] = {}
    required=set(step.get("outputs") or ())
    for rel in dict.fromkeys([*scope,*required]):
        if rel == "*":
            continue
        try:
            target, norm_rel = agent_tools.resolve_workspace_path(project_path, rel)
            if target.is_file():
                digests[norm_rel] = sha256_file(target)
            elif rel in required:
                raise ValueError("DAG 声明的产物缺失："+rel)
        except (OSError, ValueError, PermissionError):
            if rel in required: raise
            continue
    return digests


def _changed_output(project_path: Path, digests: dict[str, str]) -> str | None:
    for rel, expected in digests.items():
        path, _ = agent_tools.resolve_workspace_path(project_path, rel)
        if not path.is_file() or sha256_file(path) != expected:
            return rel


def _confirmed_write(args, result, digests):
    """An identical write_file replaces the file but deliberately returns no diff."""
    name = str(args.get("path") or "").replace("\\", "/")
    if not name or name != result.get("path"):
        return {}
    content = args["content"].encode("utf-8")
    expected = hashlib.sha256(content).hexdigest()
    if result.get("bytes") != len(content) or digests.get(name) != expected:
        raise ValueError("文件写入回执与实际产物不符：" + name)
    return {name: expected}


def _confirm_outputs(step, args, result, changes, before, digests):
    producer = dict(result.get("outputDigests") or {})
    recorded = {r["path"]: r["newsha"] for r in changes if "newsha" in r}
    for name in step.get("outputs", ()):
        if any(name in source and source[name] != digests.get(name) for source in (producer, recorded)):
            raise ValueError("输出文件与生产者回执不符：" + name)
    producer.update(recorded)
    if step["tool"] == "sciauto_write_file" and before:
        producer.update(_confirmed_write(args, result, digests))
    for name in step.get("outputs", ()):
        if name not in digests:
            raise ValueError("DAG 声明的产物缺失：" + name)
        if name in before and before[name] != digests[name]:
            continue
        if producer.get(name) != digests[name]:
            raise ValueError("缺少本次生产者对输出版本的确认：" + name)


def _task_row(node):
    if not isinstance(node, dict) or not isinstance(node.get("args", {}), dict):
        raise ValueError("DAG 节点定义与工具参数必须为对象")
    nid = goal_plan.identifier(node.get("id"))
    tool = str(node.get("tool") or "").strip()
    if tool in FORBIDDEN_RECURSIVE_TOOLS:
        raise ValueError(f"DAG 节点内禁止递归或交互阻塞工具: {tool}")
    if not agent_tools.is_known_tool(tool):
        raise ValueError(f"未知的 DAG 节点工具: {tool}")
    if not isinstance(node.get("requiresHumanApproval", False), bool):
        raise ValueError("requiresHumanApproval 必须为布尔值")
    title = str(node.get("title") or nid).strip()[:240]
    _, meta = goal_plan.task(dict(node, title=title, tool=tool, after=node.get("after", []), args=node.get("args", {})))
    if "outputs" in node:
        meta["outputs"] = goal_plan.normalize_write_scope(node["outputs"])
    return dict(meta, id=nid)


def _queued_actions(state):
    # Older checkpoints may only record the output contract on the queued action.
    actions = {p["id"]: p for p in state.get("pending", ()) if isinstance(p, dict) and "id" in p}
    actions.update(state.get("retryActions", {}))
    return actions


def _merge_tasks(state, raw_nodes):
    if not isinstance(raw_nodes, list) or not 2 <= len(raw_nodes) <= 48:
        raise ValueError("DAG 工作流须声明 2 至 48 个有序/并行节点 (nodes)")
    rows = [_task_row(node) for node in raw_nodes]
    if len({row["id"] for row in rows}) != len(rows):
        raise ValueError("节点标识不能重复")
    tasks = state.get("tasks", {})
    actions = _queued_actions(state)
    # goal_plan.extend checks task identity, but its shared schema omits DAG outputs.
    prior = {key: dict(meta) for key, meta in tasks.items()}
    for row in rows:
        key = row["id"]
        if key in prior:
            outputs = prior[key].pop("outputs", actions.get(key, {}).get("outputs", []))
            if outputs != row.get("outputs", []):
                raise ValueError("不能改写已有节点的输出，请使用节点编辑")
    state["tasks"] = goal_plan.extend(prior, rows)
    state["tasks"].update(tasks)
    state.setdefault("approvedGates", {})
    retry = state.setdefault("retryActions", {})
    excluded = set(state.get("done", ())) | set(state.get("skippedNodes", ()))
    for row in rows:
        if row["id"] not in excluded:
            retry[row["id"]] = actions.get(row["id"], row)


def _build_or_merge_workflow_state(project_path: Path, ctx, args: dict, *, preview=False) -> dict:
    from . import dag_pilot

    raw_nodes = args.get("nodes")
    wf_id = args.get("workflow_id")
    prior_revision = None
    if wf_id and _workflow_file(project_path, wf_id).is_file():
        state = _checked_workflow(project_path, ctx, wf_id)
        prior_revision = workflow_revision(state)
    else:
        wf_id = wf_id.strip() if wf_id else ("preview_wf" if preview else "wf_" + uuid4().hex[:10])
        state = dict(id=wf_id, ledgerVersion=1, actor=getattr(getattr(ctx, "lease", None), "sid", None),
                     chatId=str(getattr(ctx, "chat_id", "") or ""),
                     objective=str(args.get("objective") or "科研 DAG 工作流").strip()[:1000],
                     status="ready", spec={"workflow": "agent"}, done=[], nodeStates={}, pending=[],
                     events=[], historicalSnapshots={}, outputDigests={}, nodeOutputs={})
    _merge_tasks(state, raw_nodes)
    for node, gate in dag_pilot.freeze(project_path, raw_nodes).items():
        gate["producerSpec"] = dag_receipts.digest(state["tasks"][gate["node"]])
        if state.setdefault("pilotGates", {}).setdefault(node, gate) != gate:
            raise ValueError("先导输入已改变，请建立新版本的实验")
    _rebuild_topological_pending(state)
    if prior_revision and state["pending"] and not preview:
        experiment_protection.preflight(project_path, state, revision=prior_revision, checkpoint_only=True)
    return state


def _rerun_branch(state, node_id, override_args=None):
    if not isinstance(node_id, str):
        raise ValueError("重跑节点标识必须为字符串")
    node_id = node_id.strip()
    changed = goal_plan.apply_node_action(state, node_id, "rerun", override_args=override_args)
    affected = changed["invalidatedDownstream"]
    if any(state["nodeStates"].get(node) == "stale" for node in affected):
        goal_plan.apply_node_action(state, node_id, "recover_stale")
    return affected


def _outputs_stale(root, ctx, state, node, receipt, owners):
    # A later write may have reached SQLite but not the workflow checkpoint.
    for path, digest in state.get("outputDigests", {}).get(node, {}).items():
        if owners[normcase(path)] != node or not _changed_output(root, {path: digest}):
            continue
        with dag_receipts.transaction(root, ctx) as db:
            later = dag_receipts.later_outputs(db, state, receipt.get("operationId"))
            if not any(normcase(name) == normcase(path) for name in later):
                return True
    return False


def _upgrade_legacy(state):
    # A pre-ledger checkpoint cannot prove whether a pending write was dispatched.
    done = set(state.get("done", ()))
    prior = done | {k for k, v in state.get("nodeStates", {}).items() if v == "running"}
    if state.get("status") == "running":
        pending = {n["id"] for n in state.get("pending", [])}
        for node, task in state["tasks"].items():
            if node not in pending or set(task.get("after", ())) <= done:
                prior.add(node)
    unverified = prior - state["nodeReceipts"].keys()
    for sid in unverified:
        step = state.get("retryActions", {}).get(sid) or state["tasks"].get(sid, {})
        goal_plan._archive_node_snapshot(state, sid, reason="legacy_unverified")
        state.setdefault("approvedGates", {}).pop(sid, None)
        if step.get("tool") not in goal_plan.READ_ONLY_DAG_TOOLS:
            state.setdefault("legacyUnknown", []).append(sid)
            state.setdefault("nodeStates", {})[sid] = "effect_unknown"
    state["done"] = [sid for sid in state.get("done", ()) if sid not in unverified]
    state["ledgerVersion"] = 1


def _input_identity(root, step, state, *, with_hashes=False, read_digest=sha256_file):
    meta = state["tasks"][step["id"]]
    parents = {p: state["nodeReceipts"].get(p, {}).get("operationId") for p in meta.get("after", ())}
    return dag_receipts.input_version(root, step, meta, parents, with_hashes=with_hashes, read_digest=read_digest)


def _restore_missing_event(root, ctx, state, step, receipt):
    sid = step["id"]
    if state.get("nodeStates", {}).get(sid):
        return
    if "resultSha" in receipt and _current_result(state, sid) is not None:
        return
    with dag_receipts.transaction(root, ctx) as db:
        result = dag_receipts.completed_result(db, state, sid, receipt)
    if not _matches_result(result, receipt):
        return
    if "resultSha" not in receipt:
        receipt["resultSha"] = dag_receipts.digest(result)
    if _current_result(state, sid) is None:
        _record_tool_event(state, step, result)


def _step_access(step, state):
    scope = goal_plan.step_scope(step, state["tasks"][step["id"]])
    # A writeScope can coexist with separately declared outputs.
    scope["write"] = list(dict.fromkeys([*scope["write"], *step.get("outputs", ())]))
    return scope


def _check_step_files(root, state, steps):
    def paths():
        for step in steps:
            scope = _step_access(_resolved_step(step, state, preview=True), state)
            yield from scope["read"]
            yield from scope["write"]
    if steps:
        _check_pending_versions(root, None, paths=paths())


def _restore_checkpoint(root, ctx, state):
    prior = state.get("retryActions", {})
    _check_step_files(root, state, [prior[n] for n in (*state["done"], *state.get("runningNodes", ())) if n in prior])
    receipts = state.setdefault("nodeReceipts", {})
    state.setdefault("nodeEpochs", {})
    if not state.get("ledgerVersion"):
        _upgrade_legacy(state)
    # Only the last completed version of each path is expected to remain on disk.
    outputs = state.get("outputDigests", {})
    owners = {normcase(p): node for node in state["done"] for p in outputs.get(node, {})}
    for sid in list(state["done"]):
        receipt = receipts.get(sid)
        step = state.get("retryActions", {}).get(sid)
        if not receipt or not step:
            continue
        try:
            version, _ = _input_identity(root, _resolved_step(step, state), state)
            changed = version != receipt.get("inputSha") or _outputs_stale(root, ctx, state, sid, receipt, owners)
        except (OSError, ValueError):
            changed = True
        if changed:
            _rerun_branch(state, sid)
        else:
            _restore_missing_event(root, ctx, state, step, receipt)
    _rebuild_topological_pending(state)


def _child_context(root, parent, operation):
    # Each worker owns its accumulators and never inherits the coordinator's database handle.
    child = agent_tools.ToolContext(
        project_path=root, root_key=getattr(parent, "root_key", ""), chat_id=parent.chat_id,
        job_id=parent.job_id, project_id=parent.project_id, model_id=parent.model_id,
        catalogue=parent.catalogue, lease=parent.lease, guard=parent.guard, request_fn=parent.request_fn,
        static_mode=parent.static_mode,
        from_model_turn=parent.from_model_turn, call_id=operation, consent_source=parent.consent_source,
        named_targets=parent.named_targets, reviewer_policy=parent.reviewer_policy,
        plan_mode=parent.plan_mode, _dag_disjoint_wave=True,
    )
    child.host_project = getattr(parent, "host_project", None)
    child.dag_operation = operation
    return child


def _tool_reply(raw, tool):
    result = json.loads(raw) if isinstance(raw, str) else None
    if not isinstance(result, dict):
        raise ValueError("缺少可识别的执行回执")
    if "ok" not in result and not result.get("error"):
        if tool != "sciauto_read_file" or not isinstance(result.get("text", result.get("content")), str):
            raise ValueError("工具没有返回完成凭据")
        result["ok"] = True
    return result


def _invoke_node(ctx, step, query, async_submit, before):
    ctx.guard()
    if query is not None:
        result = query(ctx, ctx.call_id)
        if not isinstance(result, dict) or result.get("operationId") != ctx.call_id or "ok" not in result:
            raise ValueError("未收到匹配的执行回执")
        return result
    for name in step.get("outputs", ()):
        path, _ = agent_tools.resolve_workspace_path(ctx.project_path, name)
        before[name] = sha256_file(path) if path.is_file() else None
    raw = agent_tools.execute_tool(ctx, step["tool"], step["args"])
    result = _tool_reply(raw, step["tool"])
    if async_submit and result.get("ok") is True:
        return dag_receipts.async_result(ctx.project_path, ctx.call_id, step["args"])
    return result


def _outcome(result):
    if result.get("status") in ("effect_unknown", "accepted"):
        result["effectState"] = result["status"]
    elif not result.get("ok") and re.search(r"timeout|timed out|超时", str(result.get("error", "")), re.I):
        result["effectState"] = "effect_unknown"
    if result.get("effectState"):
        return "accepted" if result["effectState"] == "accepted" else "unknown"
    return "failed" if result.get("ok") is False or result.get("error") else "done"


def _execute_claim(child, step, tasks, query, async_submit):
    before = {}
    try:
        result = _invoke_node(child, step, query, async_submit, before)
        if "ok" in result and not isinstance(result["ok"], bool):
            raise ValueError("工具回执的 ok 字段必须为布尔值")
    except Exception as exc:
        return dict(ok=False, effectState="effect_unknown", error=str(exc)[:500]), "unknown"
    outcome = _outcome(result)
    if outcome == "done":
        try:
            digests = _digest_declared_outputs(child.project_path, step, tasks)
            _confirm_outputs(step, step["args"], result, child.file_changes, before, digests)
            result["outputDigests"] = digests
        except (OSError, ValueError) as exc:
            result.update(ok=False, error=str(exc))
            outcome = "failed"
    return result, outcome


def _finish_inputs(root, step, reads, result, outcome):
    if outcome != "done":
        return outcome
    # A step may deliberately update its own declared output in place.
    written = {normcase(rel) for rel in step.get("outputs", ())}
    inputs = {rel:sha for rel,sha in reads.items() if normcase(rel) not in written}
    try:
        changed = _changed_output(root, inputs)
    except (OSError, ValueError):
        changed = True
    if changed:
        result.update(ok=False, error="执行期间输入文件已变化或不可读，请核对产物后再运行。")
        return "failed"
    # Keep each declared version in the same committed result as the aggregate
    # identity. This lets a later read-only audit localize a change.
    result["inputDigests"] = dict(reads)
    return outcome


def _check_upstream_outputs(state, reads):
    """A file replaced between two waves must not become a new, trusted input."""
    pending = {normcase(rel): digest for rel, digest in reads.items()}
    for key in reversed(state["done"]):
        if not pending:
            break
        for rel, digest in state.get("outputDigests", {}).get(key, {}).items():
            if pending.pop(normcase(rel), digest) != digest:
                raise ValueError("上游输出文件已变化，请核对后再运行：" + rel)


def _run_node(root, ctx, state, step, *, recover_only=False):
    from . import dag_pilot

    started = time.monotonic()
    step = _resolved_step(step, state)
    sid, tool, args = step["id"], step["tool"], step["args"]
    version, reads = _input_identity(root, step, state, with_hashes=True)
    _check_upstream_outputs(state, reads)
    # Reject a late edit before recording the intent to execute this step.
    review = getattr(ctx, "desktop_review", None)
    grant = review.grant_for(step, version) if review is not None and not recover_only else None
    scope = _step_access(step, state)
    writes = scope["write"]
    # Keep the original canonical order for interrupted read receipts.
    read_scope = list(dict.fromkeys([*goal_plan.access_scope([], reads)["read"], *scope["read"]]))
    async_submit = tool == "sciauto_async_job" and args.get("action", "submit") == "submit"
    reconcile = (getattr(ctx, "dag_reconcilers", None) or {}).get(tool)
    if async_submit:
        reconcile = lambda child, op: dag_receipts.async_result(root, op, args)
    if sid in state.get("pilotGates", {}) and not dag_pilot.ready(root, state, sid):
        return dict(ok=False, error="先导证据在调度前改变"), None
    safe = tool in {"sciauto_read_file", "sciauto_project_info"}
    resume = None
    if recover_only:
        safe = tool == "sciauto_read_file" and bool(reads) and not writes
        if not async_submit:
            reconcile = None
    with dag_receipts.transaction(root, ctx) as db:
        # Recheck after desktop review, before redeeming a restart or claiming an operation.
        dag_receipts.require_settled(db, [*read_scope, *writes])
        if recover_only:
            db.execute("PRAGMA busy_timeout=350")
            if tool in _LANGUAGES and "checkpoint_id" in args:
                from .program_recovery import redeem
                resume = redeem(root, db, ctx, state, step, version)
        claim = dag_receipts.claim(db, state["id"], sid, state["nodeEpochs"].get(sid, 0), version, writes,
                                   read_scope,
                                   safe=safe or bool(resume), queryable=callable(reconcile), recover_only=recover_only,
                                   local_read=tool == "sciauto_read_file",
                                   supersedes=None if recover_only else state.get("explicitReplacements", {}).get(sid))
        if claim["mode"] == "dispatch":
            experiment_protection.dispatch(db, root, state, step)
        if recover_only and safe and claim["mode"] == "dispatch":
            # The original read intent is already durable. Roll back its new owner
            # together with the result if the dashboard cannot commit the receipt.
            child = _child_context(root, ctx, claim["op"])
            result, outcome = _execute_claim(child, step, state["tasks"], None, False)
            outcome = _finish_inputs(root, step, reads, result, outcome)
            result.update(durationMs=round((time.monotonic() - started) * 1000, 2), inputSha=version)
            return dag_receipts.record(db, claim, result, outcome), child
    if claim["mode"] == "hold":
        return None, None
    if claim["mode"] in ("project", "wait"):
        result = claim["result"]
        changed = _changed_output(root, result.get("outputDigests", {}))
        if changed:
            result = dict(result, ok=False, effectState="effect_unknown", error="已记录的输出版本发生变化：" + changed)
        return result, None
    child = _child_context(root, ctx, claim["op"])
    query = reconcile if claim["mode"] == "query" else None
    if grant is not None:
        review.authorize(child, step, grant)
        child.program_claim = claim
    if resume is not None:
        child.consent_source = "human_named"
        child.named_targets = (tool,)
        child.program_input_hashes = resume["inputs"]
        child.sandbox_only = resume["environment"] == "sandbox"
        child.program_expected = resume
    with _executing_step(root, state["id"], sid):
        result, outcome = _execute_claim(child, step, state["tasks"], query, async_submit)
        outcome = _finish_inputs(root, step, reads, result, outcome)
    result.update(durationMs=round((time.monotonic() - started) * 1000, 2), inputSha=version)
    with dag_receipts.transaction(root, ctx) as db:
        return dag_receipts.record(db, claim, result, outcome), child


def _dispatch_wave(root, ctx, state, wave, workers):
    """Finish the entire wave before projecting results in the original graph order."""
    from .event_log import read_wave_member

    nested_lock = RLock()

    def run(step):
        try:
            with read_wave_member(root, nested_lock):
                ctx.guard()
                return _run_node(root, ctx, state, step)
        except Exception as exc:
            return {"ok": False, "error": str(exc)[:500]}, None

    if workers <= 1:
        return [run(step) for step in wave]
    with ThreadPoolExecutor(max_workers=workers, thread_name_prefix="sciauto-react-dag") as pool:
        return list(pool.map(run, wave))


def _record_tool_event(state, step, result):
    events = state.setdefault("events", [])
    events.append({"kind": "工具", "sequence": len(events) + 1, "detail": {**deepcopy(step), "result": result}})


def _project_node(state, ctx, step, result, child):
    sid = step["id"]
    if result.get("operationId"):
        keys = ("operationId", "inputSha", "effectState", "attempt", "owner", "jobId", "outputDigests", "error")
        state["nodeReceipts"][sid] = {k: result[k] for k in keys if k in result}
    effect = result.get("effectState")
    failed = result.get("ok") is False or bool(result.get("error"))
    statuses = state.setdefault("nodeStates", {})
    if effect or failed:
        statuses[sid] = effect or "failed"
        state.setdefault("retryActions", {})[sid] = deepcopy(step)
        if effect:
            return True
    else:
        state["done"].append(sid)
        statuses.pop(sid, None)
        if result.get("operationId"):
            state["nodeReceipts"][sid]["resultSha"] = dag_receipts.digest(result)
        if result.get("outputDigests"):
            state.setdefault("outputDigests", {})[sid] = result["outputDigests"]
        state.setdefault("nodeOutputs", {})[sid] = _compact_node_output(result)
        if child is not None:
            ctx.figures.extend(child.figures)
            ctx.notebooks.update(child.notebooks)
            ctx.file_changes.extend(child.file_changes)
            ctx.manuscripts.extend(child.manuscripts)
            ctx.delegations.extend(child.delegations)
    _record_tool_event(state, step, result)
    return failed


def _approved_wave(root, state, maximum):
    from . import dag_pilot

    wave = []
    for step in _select_next_wave(state, maximum):
        sid = step["id"]
        held = sid in state.get("pilotGates", {}) and not dag_pilot.ready(root, state, sid)
        if held or _is_step_gate_unapproved(state, step):
            state.setdefault("nodeStates", {})[sid] = "awaiting_human_gate"
        else:
            wave.append(step)
    return wave


def _workflow_status(state, blocked):
    required = set(state["tasks"]) - set(state.get("skippedNodes") or ())
    if required and required <= set(state.get("done", ())):
        return "complete"
    statuses = set(state.get("nodeStates", {}).values())
    if "awaiting_human_gate" in statuses:
        return "awaiting_human_gate"
    return "blocked" if blocked or statuses.intersection({"failed", "effect_unknown"}) else "ready"


def _release_reviewed_jobs(root, ctx, state):
    # A submitted job locks the workspace, including reads needed to recompute
    # its parents. A reviewed requeue can release that lock on explicit resume.
    for node, prior in state.get("explicitReplacements", {}).items():
        if state["tasks"].get(node, {}).get("tool") == "sciauto_async_job":
            epoch = state["nodeEpochs"].get(node, 0)
            with dag_receipts.transaction(root, ctx) as db:
                dag_receipts.supersede_reviewed(db, state["id"], node, epoch, prior, {"nextEpoch": epoch})


def _finish_waves(project_path, parent_ctx, state, blocked):
    state.pop("runningNodes", None)
    state.pop("runningGeneration", None)
    state["status"] = _workflow_status(state, blocked)
    _track_submissions(state, parent_ctx)
    save_workflow_state(project_path, state)


def _checked_wave(root, ctx, state, maximum, first_revision):
    experiment_protection.preflight(root, state, revision=first_revision)
    if first_revision is not None:
        _release_reviewed_jobs(root, ctx, state)
    wave = _approved_wave(root, state, maximum)
    _check_step_files(root, state, wave)
    return wave


def _run_waves(project_path: Path, parent_ctx, state: dict, max_concurrency: int, *, one_wave=False) -> list[dict]:
    from .event_log import get_workspace_guard_lock
    from .hooks_pkg import parallel_policy

    if getattr(parent_ctx, "bound_db", None) is not None and parent_ctx.bound_db.in_transaction:
        raise ValueError("DAG 节点必须在外层提交事务之外执行")
    # Restoring an externally changed input may requeue only a read. The
    # previous checkpoint is still evidence even if the new wave writes nothing.
    prior_revision = workflow_revision(state)
    _restore_checkpoint(project_path, parent_ctx, state)
    if state.get("status") == "complete" and not state["pending"]:
        # A timestamp-only rewrite would revoke references to this checkpoint.
        return []
    waves = []
    blocked = False
    while not blocked:
        parent_ctx.guard()
        try:
            wave = _checked_wave(project_path, parent_ctx, state, max_concurrency, prior_revision)
            prior_revision = None
            if not wave:
                break
        except (dag_receipts.Unsettled, experiment_protection.ProtectionError):
            if waves:
                _finish_waves(project_path, parent_ctx, state, True)
            raise
        review = getattr(parent_ctx, "desktop_review", None)
        if review is not None:
            from .program_review import reviewable
            if waves and any(map(reviewable, wave)):
                # Commit earlier receipts before asking about the newly resolved code.
                _finish_waves(project_path, parent_ctx, state, blocked)
                review.revision = workflow_revision(state)
            review.check(project_path, parent_ctx, state, wave, review.revision)
        # A crash must leave every dispatched step pending until its receipt is projected.
        state["status"] = "running"
        ids = [step["id"] for step in wave]
        state["runningNodes"] = ids
        state["runningGeneration"] = getattr(parent_ctx.lease, "generation", None)
        save_workflow_state(project_path, state)
        selected = set(ids)
        state["pending"] = [step for step in state["pending"] if step["id"] not in selected]
        started = time.monotonic()
        workers = parallel_policy.effective_wave_workers(
            project_path, max_concurrency=max_concurrency, wave_size=len(wave), disjoint_scope=True)
        with get_workspace_guard_lock(project_path):
            results = _dispatch_wave(project_path, parent_ctx, state, wave, workers)
            for step, (result, child) in zip(wave, results, strict=True):
                blocked |= _project_node(state, parent_ctx, step, result, child)
        waves.append(dict(waveIndex=len(waves), width=len(ids), parallel=workers > 1, nodes=ids,
                          durationMs=round((time.monotonic() - started) * 1000, 2)))
        if one_wave:
            break
    _finish_waves(project_path, parent_ctx, state, blocked)
    return waves


def _pending_step(nid, meta, action):
    # Retries may override arguments, never the declared input and output contracts.
    tool = str(action.get("tool") or meta.get("tool", "")).strip()
    if not tool:
        return None
    args = action.get("args")
    step = dict(id=nid, tool=tool, args=dict(args if isinstance(args, dict) else meta.get("args", {})))
    scope = action.get("writeScope") or meta.get("writeScope")
    if scope:
        step["writeScope"] = list(scope)
    if meta.get("requiresHumanApproval"):
        step["requiresHumanApproval"] = True
    for name in ("inputs", "outputs"):
        paths = meta.get(name, action.get(name))
        if paths is not None:
            step[name] = list(paths)
    return step


def _rebuild_topological_pending(state: dict) -> None:
    tasks = state["tasks"]
    order = TopologicalSorter({key: task.get("after", ()) for key, task in tasks.items()}).static_order()
    excluded = set(state.get("done", ())) | set(state.get("skippedNodes", ()))
    actions = _queued_actions(state)
    retry = state.setdefault("retryActions", {})
    state["pending"] = []
    for nid in order:
        if nid in excluded:
            continue
        step = _pending_step(nid, tasks[nid], actions.get(nid, {}))
        if step:
            state["pending"].append(step)
            retry[nid] = deepcopy(step)
    if state.get("status") == "awaiting_human_gate":
        state["status"] = _workflow_status(state, False)


def _gate_approval(root, state, nid, note, override_args):
    from . import dag_pilot

    approval = dict(approvedAt=round(time.time(), 3), steeringNote=note)
    if nid in state.get("pilotGates", {}):
        checked = dag_pilot.assess(root, state, nid)
        if checked.get("decision") != "continue" or override_args is not None:
            raise ValueError("先导证据未放行：" + checked["status"])
        approval["pilotVersion"] = checked["version"]
    return approval


def approve_gate(project_path, state, node_id, *, steering_note="", override_args=None):
    """Apply one approval in memory. The caller owns the lock and the checkpoint."""
    nid = goal_plan.identifier(node_id)
    tasks = state["tasks"]
    if nid not in tasks:
        raise ValueError(f"未找到目标节点: {nid}")
    note = str(steering_note or "").strip()[:1000]
    approval = _gate_approval(project_path, state, nid, note, override_args)
    if isinstance(override_args, dict):
        _replace_task(state, nid, {}, override_args)
    state.setdefault("approvedGates", {})[nid] = approval
    statuses = state.setdefault("nodeStates", {})
    if statuses.get(nid) == "awaiting_human_gate":
        statuses.pop(nid)
    for child in goal_plan.downstream_closure(tasks, nid):
        if statuses.get(child) == "stale":
            statuses.pop(child)
    _rebuild_topological_pending(state)
    if state.get("status") in ("paused", "blocked"):
        state["status"] = _workflow_status(state, False)
    events = state.setdefault("events", [])
    events.append({
        "kind": "人工放行", "sequence": len(events) + 1,
        "detail": {"id": nid, "steeringNote": note, "overrideArgs": override_args if isinstance(override_args, dict) else None},
    })


def mutate_workflow_graph(project_path, workflow_id, op, *, node_id="", node_spec=None, **kwargs):
    spec = node_spec if isinstance(node_spec, dict) else {}
    nid = goal_plan.identifier(node_id or spec.get("id"))
    if spec.get("id", nid) != nid:
        raise ValueError("目标节点与编辑内容不匹配")
    with workflow_lock(project_path, workflow_id):
        return _mutate_workflow_graph(project_path, workflow_id, op, nid, spec, **kwargs)


def _insert_task(state, nid, spec):
    tasks = state["tasks"]
    if nid in tasks:
        raise ValueError(f"节点标识已存在: {nid}")
    if len(tasks) >= 48:
        raise ValueError("单个 DAG 工作流最多支持 48 个节点")
    entry = _task_row(dict(spec, id=nid, tool=spec.get("tool") or "sciauto_run_python"))
    if not tasks.keys() >= set(entry["after"]):
        raise ValueError("前置依赖节点不存在")
    entry.pop("id")
    tasks[nid] = entry
    if state.get("status") == "complete":
        goal_plan.invalidate_completion(state, "ready")


def _replace_task(state, nid, spec, override_args):
    tasks = state["tasks"]
    previous = tasks[nid]
    queued = _queued_actions(state).get(nid, {})
    # A rerun can carry different arguments from the original graph definition.
    current = dict(previous, args=queued.get("args", previous.get("args", {})))
    candidate = {**current, **spec, "id": nid}
    if "args" not in spec and override_args is not None:
        candidate["args"] = override_args
    if "writeScope" in spec and not spec["writeScope"]:
        candidate.pop("writeScope", None)
    replacement = _task_row(candidate)
    replacement.pop("id")
    if not tasks.keys() >= set(replacement["after"]):
        raise ValueError("前置依赖节点不存在")
    current["title"] = replacement["title"]
    if goal_plan.same_task(current, replacement):
        previous["title"] = replacement["title"]
        return False
    if nid in state.get("done", ()):
        goal_plan.retire_node_result(state, nid, "node_updated")
        goal_plan.cascade_invalidate_downstream(state, nid, reason=f"node_updated:{nid}")
    else:
        for child in goal_plan.downstream_closure(tasks, nid):
            state.get("approvedGates", {}).pop(child, None)
    tasks[nid] = replacement
    queued.update(tool=replacement["tool"], args=replacement["args"])
    queued.pop("writeScope", None)
    state.setdefault("retryActions", {})[nid] = queued
    return True


def _edit_gate_or_task(state, nid, op, spec, override_args):
    task = state["tasks"][nid]
    if op == "toggle_breakpoint":
        if not task.pop("requiresHumanApproval", False):
            task["requiresHumanApproval"] = True
    elif not _replace_task(state, nid, spec, override_args):
        return
    state.get("approvedGates", {}).pop(nid, None)
    statuses = state.get("nodeStates", {})
    if not state["tasks"][nid].get("requiresHumanApproval") and statuses.get(nid) == "awaiting_human_gate":
        statuses.pop(nid)


def _delete_task(state, nid):
    tasks = state["tasks"]
    if len(tasks) <= 2:
        raise ValueError("DAG 工作流至少保留 2 个节点")
    goal_plan.cascade_invalidate_downstream(state, nid, reason="dependency_removed")
    parents = tasks.pop(nid).get("after", ())
    for task in tasks.values():
        after = task.get("after", ())
        if nid in after:
            rewired = (key for dep in after for key in (parents if dep == nid else [dep]))
            task["after"] = list(dict.fromkeys(rewired))
    goal_plan.retire_node_result(state, nid, "node_deleted")
    state["skippedNodes"] = [s for s in state.get("skippedNodes", ()) if s != nid]
    for slot in ("nodeStates", "retryActions", "pilotGates", "pilotAssessments"):
        state.get(slot, {}).pop(nid, None)
    return next(iter(tasks))


def _mutate_workflow_graph(
    project_path: Path,
    workflow_id: str,
    op: str,
    nid: str,
    spec: dict,
    *,
    override_args: dict | None = None,
    steering_note: str = "",
) -> tuple[dict, str]:
    """Validate and project each graph edit before the single checkpoint write."""
    state = load_workflow_state(project_path, workflow_id, include_relay=False)
    revision = workflow_revision(state)
    tasks = state["tasks"]
    if op == "add_node":
        _insert_task(state, nid, spec)
    elif nid not in tasks:
        raise ValueError(f"未找到目标节点: {nid}")
    elif op == "approve_gate":
        approve_gate(project_path, state, nid, steering_note=steering_note, override_args=override_args)
    elif op == "delete_node":
        nid = _delete_task(state, nid)
    elif op in ("update_node", "toggle_breakpoint"):
        _edit_gate_or_task(state, nid, op, spec, override_args)
    else:
        raise ValueError(f"不支持的 DAG 图结构操作: {op}")
    if op != "approve_gate":
        _rebuild_topological_pending(state)
    experiment_protection.preflight(project_path, state, revision=revision, checkpoint_only=op != "approve_gate")
    save_workflow_state(project_path, state)
    return state, nid


def run_workflow_from_rpc(project_path,workflow_id,**kwargs):
    with workflow_lock(project_path,workflow_id):
        return _run_workflow_from_rpc(project_path,workflow_id,**kwargs)


def _run_workflow_from_rpc(
    project_path: Path,
    workflow_id: str,
    *,
    chat_id: str = "",
    lease=None, guard=lambda:None, host_project=None,
    max_concurrency: int | None = None,
    one_wave: bool = False,
    prepare=None, desktop_review=None,
) -> dict:
    """Execute ready waves of a persisted DAG workflow from an authorized user RPC control action."""
    ws = Path(project_path).resolve()
    state = load_workflow_state(ws, workflow_id, include_relay=False)
    if desktop_review is not None:
        desktop_review.revision = workflow_revision(state)
    if prepare:
        # Validation and dispatch share the same cross-process workflow lock.
        prepare(state)
    ctx = agent_tools.ToolContext(
        project_path=ws,
        lease=lease,guard=guard,
        chat_id=chat_id or str(state.get("chatId") or "rpc-dag"),
        job_id=uuid4().hex,
    )
    ctx.host_project = host_project
    ctx.desktop_review = desktop_review
    _run_waves(ws, ctx, state, max_concurrency=goal_plan.default_dag_concurrency(max_concurrency),
               one_wave=one_wave)
    return state


def _check_pending_versions(root, workflow_id, *, paths=None):
    from contextlib import closing
    from . import turns
    path = Path(root) / ".sciauto/project.sqlite3"
    if not path.is_file():
        return
    with closing(sqlite3.connect(path.resolve().as_uri()+"?mode=ro", uri=True)) as db:
        if paths is not None:
            db.row_factory = sqlite3.Row
            return dag_receipts.require_settled(db, paths)
        if turns.exists(db, "workflow_versions") and db.execute(
                "SELECT 1 FROM workflow_versions WHERE workflow=? AND status='pending' LIMIT 1",
                (workflow_id,)).fetchone():
            raise PermissionError("上次成果写入中断，请先在成果版本中核对并恢复原件。")


@contextmanager
def workflow_lock(root, wf_id, *, timeout_sec=10.0, restoring=False):
    from sciauto.fs_atomic import cross_process_lock
    # Windows mandatory byte locks must not intersect snapshot reads of the empty lock file.
    target = _workflow_file(root,wf_id).with_suffix(".dispatch")
    with cross_process_lock(target, byte_offset=1<<32, timeout_sec=timeout_sec):
        if not restoring:
            _check_pending_versions(root, wf_id)
        yield


def check_workflow_scope(project_path,state,lease,chat=None):
    import sqlite3
    from contextlib import closing
    db_path=Path(project_path)/".sciauto/project.sqlite3"
    if not db_path.is_file():
        return
    if not lease:
        raise PermissionError("DAG 需要有效工程授权")
    origin=state.get("chatId")
    with closing(sqlite3.connect(db_path.resolve().as_uri()+"?mode=ro",uri=True)) as db:
        grant=db.execute("SELECT role,generation FROM grants WHERE sid=?",(lease.sid,)).fetchone()
        if grant!=(lease.role,lease.generation) or db.execute("SELECT id FROM project").fetchone()[0]!=lease.project:
            raise PermissionError("工程授权已改变")
        if state.get("actor") and state["actor"]!=lease.sid:
            raise PermissionError("当前会话未绑定此工作流")
        if origin and origin!="lab-ui":
            current=chat or origin
            if not db.execute("SELECT 1 FROM chats WHERE id=? AND actor=?",(current,lease.sid)).fetchone():
                raise PermissionError("当前会话未绑定此工作流")
            if current!=origin and state["id"] not in relay_memberships(project_path,current):
                raise PermissionError("该工作流未交接给当前会话")


def _checked_workflow(root, ctx, workflow_id):
    # Only persisted fields participate in revision checks. Scope validation
    # below consults current relay membership independently.
    state = load_workflow_state(root, workflow_id, include_relay=False)
    check_workflow_scope(root, state, ctx.lease, ctx.chat_id)
    return state


def _track_submissions(state, ctx):
    if "accepted" in state.get("nodeStates", {}).values():
        state["submissionGeneration"] = getattr(ctx.lease, "generation", None)
    else:
        state.pop("submissionGeneration", None)


def _pending_jobs(state):
    return [node for node, status in state.get("nodeStates", {}).items()
            if status == "accepted" and state["tasks"][node]["tool"] == "sciauto_async_job"]


def _jobs_still_running(root, state, jobs):
    # A refresh only reads local job records. Don't manufacture a new attempt
    # or checkpoint revision for a job that has not published a result yet.
    for node in jobs:
        receipt = state["nodeReceipts"][node]
        step = _resolved_step(state["retryActions"][node], state)
        status = dag_receipts.async_result(root, receipt["operationId"], step["args"])
        if status.get("effectState") == "accepted":
            return True
    return False


def _reconcile_submissions(root, ctx, state, jobs):
    # Invalidation can detach a receipt and advance its epoch. Retain the original
    # operation so an explicitly reviewed replacement can supersede it.
    prior = {node: (state["nodeEpochs"].get(node, 0), state["nodeReceipts"][node]["operationId"])
             for node in jobs}
    state["runningNodes"] = jobs
    restored = _recover_wave(root, ctx, state)
    for node, (epoch, op) in prior.items():
        if node in state["nodeReceipts"] and state["nodeStates"].get(node) != "stale":
            continue
        with dag_receipts.transaction(root, ctx) as db:
            receipt = dag_receipts.hold_finished_submission(db, state["id"], node, epoch, op)
        if receipt:
            state["nodeReceipts"][node] = receipt
            state["nodeStates"][node] = "effect_unknown"
    return restored


def _recover_wave(root, ctx, state):
    """Reconcile only the interrupted wave. Never start the next dependency."""
    before = set(state["done"])
    epochs = dict(state.get("nodeEpochs", {}))
    _restore_checkpoint(root, ctx, state)
    invalid = before - set(state["done"])
    if invalid:
        state["nodeStates"].update(dict.fromkeys(invalid, "stale"))
        # Invalidation retires descendants. Keep interrupted file intents available for review.
        with dag_receipts.transaction(root, ctx) as db:
            for node in state["runningNodes"]:
                if state["tasks"][node]["tool"] not in {"sciauto_read_file", "sciauto_write_file"}:
                    continue
                prior = dag_receipts.interrupted_file_operation(db, state["id"], node, epochs.get(node, 0))
                if prior:
                    state["nodeReceipts"][node] = prior
                    state["nodeStates"][node] = "effect_unknown"
        return []
    interrupted = set(state["runningNodes"])
    restored = []
    for step in _approved_wave(root, state, len(state["tasks"])):
        node = step["id"]
        if node not in interrupted:
            continue
        try:
            result, child = _run_node(root, ctx, state, step, recover_only=True)
        except (dag_receipts.Unsettled, experiment_protection.ProtectionError):
            raise
        except (FileNotFoundError, ValueError):
            result = None
        if result is None:
            state["nodeStates"][node] = "stale"
        elif not _project_node(state, ctx, step, result, child):
            restored.append(node)
    _rebuild_topological_pending(state)
    return restored


def _checkpoint_review(state, ctx, revision, jobs):
    running = state.get("status") == "running"
    if not (running or jobs) or workflow_revision(state) != revision:
        return "changed"
    if state.get("ledgerVersion") != 1 or not (jobs or state.get("runningNodes")):
        return "review"
    generation = state.get("runningGeneration" if running else "submissionGeneration")
    if (generation, state.get("actor"), state.get("chatId")) != (ctx.lease.generation, ctx.lease.sid, ctx.chat_id):
        return "review"


def _save_recovery(root, ctx, state, restored):
    review = set(restored) != set(state.pop("runningNodes"))
    state.pop("runningGeneration", None)
    _track_submissions(state, ctx)
    state["status"] = _workflow_status(state, review)
    ctx.guard()
    save_workflow_state(root, state)
    status = "waiting" if _pending_jobs(state) else "review" if review else state["status"]
    return state, dict(state=status, restored=restored)


def _recover_locked(root, ctx, workflow_id, state, jobs):
    from .program_recovery import WorkerRunning

    try:
        if jobs:
            if _jobs_still_running(root, state, jobs):
                return state, dict(state="waiting", restored=[])
            restored = _reconcile_submissions(root, ctx, state, jobs)
        else:
            restored = _recover_wave(root, ctx, state)
    except WorkerRunning:
        return _checked_workflow(root, ctx, workflow_id), dict(state="active", restored=[])
    except sqlite3.OperationalError as exc:
        if (getattr(exc, "sqlite_errorcode", 0) & 255) not in (sqlite3.SQLITE_BUSY, sqlite3.SQLITE_LOCKED):
            raise
        return _checked_workflow(root, ctx, workflow_id), dict(state="active", restored=[])
    return _save_recovery(root, ctx, state, restored)


def recover_checkpoint(root, workflow_id, ctx, revision):
    """An open is an optimistic, bounded lock attempt, never a second coordinator."""
    from contextlib import ExitStack
    from .event_log import get_workspace_guard_lock

    ctx.guard()
    with ExitStack() as stack:
        try:
            stack.enter_context(workflow_lock(root, workflow_id, timeout_sec=0.2))
        except TimeoutError:
            return _checked_workflow(root, ctx, workflow_id), dict(state="active", restored=[])
        state = load_workflow_state(root, workflow_id, include_relay=False)
        check_workflow_scope(root, state, ctx.lease, ctx.chat_id)
        jobs = [] if state.get("status") == "running" else _pending_jobs(state)
        status = _checkpoint_review(state, ctx, revision, jobs)
        if status:
            return state, dict(state=status, restored=[])
        with get_workspace_guard_lock(root):
            return _recover_locked(root, ctx, workflow_id, state, jobs)


def _workflow_summary(state):
    return dict(ok=True, workflowId=state["id"], status=state["status"], done=list(state.get("done", ())),
                nodeStates=dict(state.get("nodeStates", {})), topology=compute_topology_summary(state))


def _preview_workflow(root, ctx, args, maximum):
    state = _build_or_merge_workflow_state(root, ctx, args, preview=True)
    check_workflow_scope(root, state, getattr(ctx, "lease", None), getattr(ctx, "chat_id", None))
    _check_step_files(root, state, state["pending"])
    topology = compute_topology_summary(state)
    planned = []
    while wave := _select_next_wave(state, maximum):
        nodes = [step["id"] for step in wave]
        planned.append(dict(waveIndex=len(planned), width=len(nodes), nodes=nodes))
        state["done"].extend(nodes)
        state["pending"] = [step for step in state["pending"] if step["id"] not in nodes]
    return dict(ok=True, valid=True, maxConcurrency=maximum, plannedWaves=planned, topology=topology)


def execute_dag_workflow(ctx, args):
    """Keep previews, status checks and rejected requests outside the dispatch lock."""
    if ctx.project_path is None:
        raise PermissionError("sciauto_dag_workflow 需要绑定科研工程目录")
    root = Path(ctx.project_path).resolve()
    action = str(args.get("action", "execute")).strip().lower()
    workflow_id = args.get("workflow_id")
    if action == "status":
        if not workflow_id:
            return dict(ok=True, workflows=list_active_workflows(root, ctx.chat_id, lease=ctx.lease))
        return _workflow_summary(_checked_workflow(root, ctx, workflow_id))
    maximum = goal_plan.default_dag_concurrency(args.get("max_concurrency"))
    if action == "plan_validate":
        return _preview_workflow(root, ctx, args, maximum)
    if action not in ("execute", "resume", "rerun_node"):
        raise ValueError(f"未知的 sciauto_dag_workflow 动作: {action!r}")
    if getattr(ctx, "plan_mode", False):
        return dict(ok=False, code="PLAN_MODE_READONLY",
                    error="当前处于只读规划模式 (Plan Mode)：仅允许 `plan_validate` 或 `status` 校验 DAG 拓扑，待人类批准后再执行 `execute`。")
    ctx.guard()
    if getattr(ctx.lease, "role", None) == "reader":
        raise PermissionError("当前工程授权为只读")
    workflow_id = workflow_id or "wf_" + uuid4().hex[:10]
    with workflow_lock(root, workflow_id):
        return _execute_dag_workflow(root, ctx, dict(args, workflow_id=workflow_id), action, maximum)


def _execute_dag_workflow(root, ctx, args, action, maximum):
    if action == "execute":
        state = _build_or_merge_workflow_state(root, ctx, args)
    else:
        state = _checked_workflow(root, ctx, args["workflow_id"])
    affected = None
    if action == "resume":
        for nid, status in list(state.get("nodeStates", {}).items()):
            if status in ("failed", "stale"):
                goal_plan.apply_node_action(state, nid, "retry")
    elif action == "rerun_node":
        experiment_protection.preflight(root, state, revision=workflow_revision(state), checkpoint_only=True)
        affected = _rerun_branch(state, args.get("node_id"), args.get("override_args"))

    waves = _run_waves(root, ctx, state, max_concurrency=maximum)
    result = _workflow_summary(state)
    result.update(ok=state["status"] in ("complete", "awaiting_human_gate"), waves=waves)
    if affected is None:
        result["approvedGates"] = dict(state.get("approvedGates", {}))
    else:
        result["invalidatedDownstream"] = affected
        result["historicalCount"] = {k: len(v) for k, v in state.get("historicalSnapshots", {}).items()}
    if action == "execute":
        result["maxConcurrency"] = maximum
    if action != "resume":
        result["outputDigests"] = dict(state.get("outputDigests", {}))
    return result
