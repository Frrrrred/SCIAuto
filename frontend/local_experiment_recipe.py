"""Read-only screening of unstarted local DAG declarations for experiment citations.

The caller checks project/chat access, operation history and current file evidence.
A candidate here is only a reason to compare a historical declaration.
"""
from hashlib import sha256
import math

from sciauto.contracts import DomainError
from workbench import (dag_executor as dag, dag_receipts, experiment_comparison as public,
                       goal_plan, program_checkpoint, program_environment)
import local_experiment_fork as fork

_PYTHON = "sciauto_run_python"
_READ = "sciauto_read_file"
_EMPTY = dict(status="ready", ledgerVersion=1, spec={"workflow": "agent"}, done=[], nodeStates={},
              events=[], historicalSnapshots={}, outputDigests={}, nodeOutputs={}, approvedGates={})
_BASE = set(_EMPTY) | {"id", "actor", "chatId", "objective", "tasks", "pending", "retryActions"}
_INVALID = (ValueError, TypeError, KeyError, AttributeError, RecursionError, OverflowError)
_REASON_ORDER = ("structure", "code", "inputs", "outputs", "parameters", "dependencies", "scope",
                 "template", "unsupported")


def _require(condition):
    if not condition:
        raise ValueError


def _header(state):
    _require(_BASE <= state.keys() <= _BASE | {"updatedAt", "creationDigest"})
    _require(goal_plan.same_task({key: state[key] for key in _EMPTY}, _EMPTY))
    _require(dag.WF_ID_RE.fullmatch(state["id"]))
    for key in ("actor", "chatId", "objective"):
        _require(isinstance(state[key], str) and state[key].strip())
    if "creationDigest" in state:
        _require(public.is_digest(state["creationDigest"]))
    if "updatedAt" in state:
        stamp = state["updatedAt"]
        _require(type(stamp) in (int, float) and math.isfinite(stamp) and stamp > 0)


def _nodes(state):
    # An older action can hold the sole output declaration. Never allow it to
    # silently replace a different one recorded in the task itself.
    tasks, actions = state["tasks"], state["retryActions"]
    _require(tasks.keys() == actions.keys() and 2 <= len(tasks) <= 48)
    result = {}
    for key, task in tasks.items():
        public.public_node(key)
        if "outputs" in task:
            _require(goal_plan.same_task(task["outputs"], actions[key]["outputs"]))
        result[key] = fork._declaration(state, key)
    return result


def _paths(node):
    for paths in (node.get("inputs", []), node.get("outputs", []), node.get("writeScope", []),
                  node["args"].get("checkpoint_inputs", [])):
        _require(isinstance(paths, list) and all(map(public.public_path, paths)))
        _require(len(set(paths)) == len(paths))


def _python(node, slots):
    args = node["args"]
    name = program_checkpoint._name(args)
    _require(name not in slots)
    slots.add(name)
    _require(args["use_docker"] is False and node.get("outputs"))
    _require(goal_plan.same_task(args.get("checkpoint_retries", 0), 0))
    _require(isinstance(args["code"], str) and args["code"].strip())
    _require(goal_plan.step_inputs(node, node))
    program_environment._deadline("python", args, "host")


def _read(args):
    for key in ("page", "start_line", "end_line"):
        value = args.get(key, 1)
        _require(type(value) is int and value >= 1)
    _require(args.get("end_line", args.get("start_line", 1)) >= args.get("start_line", 1))
    digits = args.get("display_decimals", 0)
    _require(type(digits) is int and 0 <= digits <= 15)


def _node(node, slots):
    _paths(node)
    args = node["args"]
    if node["tool"] == _PYTHON:
        _python(node, slots)
    else:
        _require(public.public_path(args["path"]))
        if node["tool"] == _READ:
            _require(not node.get("outputs"))
            _read(args)
        else:
            _require(isinstance(args["content"], str) and node.get("outputs") == [args["path"]])


def _queue(state):
    _header(state)
    nodes = _nodes(state)
    # Rebuild only the canonical in-memory queue. Previewing a workflow can
    # consult existing checkpoints and pilot files, neither of which is needed.
    fresh = {}
    dag._merge_tasks(fresh, list(nodes.values()))
    dag._rebuild_topological_pending(fresh)
    for field in ("tasks", "pending", "retryActions"):
        _require(goal_plan.same_task(state[field], fresh[field]))
    return nodes


def _draft_nodes(state):
    slots = set()
    for node in _queue(state).values():
        _node(node, slots)
    _require(slots)


def supported(state):
    """Structural hint only. Slot and operation checks belong to the explicit request."""
    try:
        _draft_nodes(state)
    except _INVALID:
        return False
    return True


def require_draft(project, state):
    """Refuse any leftover execution state or an unrecognised queue layout."""
    try:
        _draft_nodes(state)
        fork._check_slots(project, state)
    except (*_INVALID, OSError) as exc:
        raise DomainError("experiment_draft_invalid", "请选择声明完整、未执行且无残留断点的本机实验草稿。",
                          http_status=409) from exc


def _history(snapshot):
    _require(snapshot["status"] == "verified" and snapshot["reusable"] is True)
    rows = {row["id"]: row for row in snapshot["nodes"]}
    _require(len(rows) == len(snapshot["nodes"]))
    return rows


def _structure(tasks):
    return {key: node["tool"] for key, node in tasks.items()}


def _same_files_and_code(step, row):
    if goal_plan.step_inputs(step, step) != row["inputs"].keys():
        return False
    if set(step.get("outputs", [])) != row["outputs"].keys():
        return False
    if step["tool"] == _PYTHON:
        return sha256(step["args"]["code"].encode()).hexdigest() == row["codeSha256"]
    return True


def match(draft, snapshot):
    """Cheap shortlist only. Never read files or resolve dynamic upstream values."""
    try:
        rows = _history(snapshot)
        if _structure(draft["tasks"]) != _structure(rows):
            return None
        same = all(_same_files_and_code(draft["retryActions"][key], row) for key, row in rows.items())
        return "candidate" if same else "similar"
    except _INVALID:
        return None


def _has_binding(value):
    # JSON escaping would hide whitespace inside a reference. Inspect the
    # exact string values that the executor will interpret, not object keys.
    if isinstance(value, str):
        return bool(dag._DATAFLOW_REF_RE.search(value))
    if isinstance(value, dict):
        return any(map(_has_binding, value.values()))
    if isinstance(value, list):
        return any(map(_has_binding, value))
    return False


def _dynamic(node):
    return _has_binding(node["args"])


def _parameters(node):
    args = node["args"].copy()
    if node["tool"] == _PYTHON:
        del args["checkpoint_id"], args["code"]
    return args


def _recipe(node):
    # Preserve types, omitted vs explicitly empty lists, and the original
    # argument template. Only opaque checkpoint names, titles and gates may differ.
    row = {"parameters": _parameters(node), "dependencies": node["after"]}
    for field, reason in (("inputs", "inputs"), ("outputs", "outputs"), ("writeScope", "scope")):
        if field in node:
            row[reason] = node[field]
    if node["tool"] == _PYTHON:
        row["code"] = node["args"]["code"]
    return row


def _check_run(source, node):
    # Saving a new checkpoint does not imply resumption. The original
    # attempt must explicitly report no restored state and no retries.
    result = dag._current_result(source, node["id"])
    checkpoint = result["checkpoint"]
    expected = dict(id=program_checkpoint._name(node["args"]), resumeAttempted=False,
                    resumed=False, retries=[], retryCount=0, retryLimit=0)
    _require(goal_plan.same_task({key: checkpoint[key] for key in expected}, expected))
    _require(checkpoint.get("resumedAfterInterruption", False) is False)


def _bound(source, node, row):
    _require(_same_files_and_code(node, row))
    if node["tool"] == _PYTHON:
        _check_run(source, node)
    # Snapshot arguments include the executor's canonical checkpoint input
    # list. Compare it separately, never in place of the declared parameters.
    step = dag._resolved_step(node, source)
    args = {k: v for k, v in step["args"].items() if k not in ("checkpoint_id", "checkpoint_retries", "code")}
    _require(dag_receipts.digest(args) == row["argsSha256"])


def _compare(draft, source, row, state):
    if _dynamic(draft) or _dynamic(source):
        return {"template"}
    _bound(state, source, row)
    a, b = _recipe(draft), _recipe(source)
    reasons = {key for key in a.keys() | b.keys() if not goal_plan.same_task(a.get(key), b.get(key))}
    if goal_plan.step_inputs(draft, draft) != goal_plan.step_inputs(source, source):
        reasons.add("inputs")
    return reasons


def _compare_all(draft, source, snapshot):
    rows = _history(snapshot)
    proposed, prior = _queue(draft), _nodes(source)
    if not _structure(proposed) == _structure(prior) == _structure(rows):
        return {"structure"}
    _require(source["status"] == "complete" and source["id"] == snapshot["workflowId"])
    _require(dag.workflow_revision(source) == snapshot["workflowRevision"])
    _require(not source.get("pilotGates") and not source["pending"])
    reasons = set()
    if (draft["actor"], draft["chatId"]) != (source["actor"], source["chatId"]):
        reasons.add("scope")
    for key, node in proposed.items():
        reasons.update(_compare(node, prior[key], rows[key], source))
    return reasons


def differences(draft, source, snapshot):
    """Compare a guarded draft against one caller-verified source, never return raw arguments."""
    try:
        reasons = _compare_all(draft, source, snapshot)
    except _INVALID:
        return ["unsupported"]
    return [reason for reason in _REASON_ORDER if reason in reasons]
