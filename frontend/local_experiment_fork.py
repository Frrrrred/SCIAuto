"""Create a never-dispatched draft from a caller-verified, same-chat experiment."""
from contextlib import ExitStack
from copy import deepcopy
from hashlib import sha256
from os.path import normcase

from sciauto.contracts import DomainError
from sciauto.json_codec import strict_loads
from workbench import agent_tools, dag_executor as dag, dag_receipts, experiment_snapshot, goal_plan, rule_files, turns, workflow_evidence

_ARGS = {
    "sciauto_read_file": {"path", "page", "start_line", "end_line", "display_decimals"},
    "sciauto_write_file": {"path", "content"},
    "sciauto_run_python": {"code", "checkpoint_id", "checkpoint_inputs", "use_docker", "timeout_sec", "checkpoint_retries"},
}
_FIELDS = {"title", "after", "tool", "args", "inputs", "outputs", "writeScope", "requiresHumanApproval"}


def _conflict():
    return DomainError("experiment_fork_conflict", "原流程、目标草稿或授权已变化，请刷新核对。", http_status=409)


def _unsupported():
    return DomainError("experiment_fork_unsupported", "仅支持本机文件读写及明确使用本机、声明输出且不自动重试的断点 Python 脚本。"
                       "含先导条件、其他工具或不一致参数的流程请手动新建。", http_status=422)


def checkpoint(project, name):
    """Read one bounded, non-redirected checkpoint. The caller owns chat authorization."""
    from local_research_impact import CHECKPOINT_BYTES

    if not isinstance(name, str) or not dag.WF_ID_RE.fullmatch(name):
        raise _conflict()
    status, raw = rule_files.read(project.path, ".sciauto/workflows/" + name + ".json", project, limit=CHECKPOINT_BYTES)
    if status == "missing":
        return None
    if status != "ok":
        raise _conflict()
    try:
        state = strict_loads(raw)
    except (ValueError, RecursionError) as exc:
        raise _conflict() from exc
    if not isinstance(state, dict) or state.get("id") != name:
        raise _conflict()
    return state


def _python_args(node, target):
    from workbench import program_checkpoint

    args = node["args"]
    old = program_checkpoint._name(args)
    if args.get("use_docker") is not False or args.get("checkpoint_retries", 0) != 0:
        raise _unsupported()
    if not isinstance(args.get("code"), str) or not node.get("outputs"):
        raise _unsupported()
    # Program snapshots are keyed by name, independent of the DAG's identity.
    name = dag_receipts.digest([target, node["id"], old])
    if name == old:
        raise _conflict()
    args["checkpoint_id"] = name


def _declaration(state, key):
    task, action = state["tasks"][key], state["retryActions"][key]
    tool = task["tool"]
    if task.keys() - _FIELDS or tool not in _ARGS or task["args"].keys() - _ARGS[tool]:
        raise _unsupported()
    # The executor may store outputs only on its queued action. Never carry over
    # a rerun argument override or any resolved data from the preceding run.
    node = dict(task, id=key)
    if "outputs" in action:
        node["outputs"] = action["outputs"]
    canonical = dag._pending_step(key, node, node)
    if not goal_plan.same_task(action, canonical) and not goal_plan.same_task(action, node):
        raise _unsupported()
    return deepcopy(node)


def _node(state, key, target):
    node = _declaration(state, key)
    tool = node["tool"]
    if "*" in node.get("writeScope", ()):
        raise _unsupported()
    if tool == "sciauto_run_python":
        _python_args(node, target)
    if tool != "sciauto_read_file" or not node["after"]:
        node["requiresHumanApproval"] = True
    return node


def _fresh(project, lease, state, revision, target):
    if state.get("status") != "complete" or state.get("pending") or state.get("pilotGates"):
        raise _unsupported()
    # Only committed actions can become a recipe. No output or approval is copied.
    workflow_evidence._committed(project, state)
    nodes = [_node(state, key, target) for key in state["tasks"]]
    ctx = agent_tools.ToolContext(project.path, state["chatId"], target, lease=lease,
                                  guard=lambda: project.check(lease, "write"))
    # Build a fresh graph even on replay. Supplying an existing id here would
    # merge the prior checkpoint, including its approvals and receipts.
    spec = dict(nodes=nodes, objective=state["objective"])
    draft = dag._build_or_merge_workflow_state(project.path, ctx, spec, preview=True)
    draft.update(id=target, creationDigest=dag_receipts.digest([
        "experiment-fork-v1", project.id, lease.sid, lease.generation, state["chatId"], state["id"], revision, target, spec]))
    return draft


def _check_slots(project, draft):
    # Never import a leftover or legacy checkpoint, even if a caller reused
    # an intent after an earlier workflow file was lost. Check no file bodies.
    for step in draft["pending"]:
        if step["tool"] == "sciauto_run_python":
            name = sha256(step["args"]["checkpoint_id"].encode()).hexdigest() + ".bin"
            for prefix in (".sciauto-progress/", ".sciauto-progress-"):
                status, _ = rule_files.read(project.path, prefix + name, project, limit=0)
                if status != "missing":
                    raise _conflict()


def _save(project, lease, state, revision, draft, trace):
    name = draft["id"]
    with project.transaction(write=True) as db:
        project.authorize(db, lease, "write")
        if not db.execute("SELECT 1 FROM chats WHERE actor=? AND id=?", (lease.sid, draft["chatId"])).fetchone():
            raise PermissionError("原会话已不可用。")
        if dag.workflow_revision(checkpoint(project, state["id"])) != revision:
            raise _conflict()
        if turns.exists(db, "dag_operations") and db.execute("SELECT 1 FROM dag_operations WHERE wf=? LIMIT 1", (name,)).fetchone():
            raise _conflict()
        _check_slots(project, draft)
        saved = checkpoint(project, name)
        experiment_snapshot.require_access(project)
        try:
            experiment_snapshot.check_publication(db, state, trace)
        except ValueError as exc:
            raise _conflict() from exc
        if saved is not None:
            if not goal_plan.same_task(saved, dict(draft, updatedAt=saved.get("updatedAt"))):
                raise _conflict()
            return saved, True
        dag.save_workflow_state(project.path, draft)
        return draft, False


def _recheck(project, state, revision, snapshot):
    if not isinstance(snapshot, dict) or snapshot.get("reusable") is not True or snapshot.get("status") != "verified":
        raise _conflict()
    # Hash after building the draft, under both workflow locks but before the
    # SQLite writer reservation. Compare the entire record, not just its recipe.
    trace = {}
    current = experiment_snapshot.capture(project, state, revision, trace=trace)
    if not goal_plan.same_task(current, snapshot):
        raise DomainError("experiment_fork_changed", "创建草稿期间实验文件、回执或环境已变化，请重新核验。", http_status=409)
    return trace


def _create(project, lease, state, revision, target, snapshot):
    source = state["id"]
    if not dag.WF_ID_RE.fullmatch(source) or normcase(target) == normcase(source):
        raise _conflict()
    if state.get("actor") != lease.sid or not state.get("chatId"):
        raise PermissionError("仅支持当前用户的原会话。")
    if dag.workflow_revision(state) != revision:
        raise _conflict()
    with ExitStack() as stack:
        stack.enter_context(rule_files.directory(project.path, [".sciauto", "workflows"], project))
        # The two dispatch locks must always be taken in the same order. Calling
        # _save_creation here would lock the target a second time on Windows.
        for key in sorted((source, target), key=normcase):
            stack.enter_context(dag.workflow_lock(project.path, key))
        current = checkpoint(project, source)
        if dag.workflow_revision(current) != revision:
            raise _conflict()
        dag.check_workflow_scope(project.path, current, lease, state["chatId"])
        draft = _fresh(project, lease, current, revision, target)
        trace = _recheck(project, current, revision, snapshot)
        saved, replayed = _save(project, lease, current, revision, draft, trace)
        return dict(workflowId=target, workflowRevision=dag.workflow_revision(saved), status="ready", replayed=replayed)


def create(project, lease, state, revision, intent, *, snapshot):
    """The RPC supplies a freshly verified snapshot. No execution flag is accepted."""
    from frontend.rpc.workflows_rpc import _creation_id

    project.check(lease, "write")
    target = _creation_id({"intent":intent})
    try:
        return _create(project, lease, state, revision, target, snapshot)
    except (DomainError, PermissionError):
        raise
    except (ValueError, KeyError, TypeError, AttributeError) as exc:
        raise _unsupported() from exc
    except OSError as exc:
        raise _conflict() from exc
