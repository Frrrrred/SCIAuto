"""Read-only references to committed local DAG outputs, never a cache or a rerun."""
import ast
from collections import Counter
from hashlib import sha256
import json
import os
import sqlite3

from sciauto.contracts import DomainError
from . import (dag_executor as dag, dag_receipts, experiment_comparison as comparison,
               hooks, memory_sources, program_checkpoint, program_environment, program_runtime, provenance,
               runtime_paths, workflow_evidence)
from .tools_pkg import execution_receipt


_PYTHON = "sciauto_run_python"
_UNVERIFIED = "缺少可核对的本机计算回执、声明输入或独立输出，仅保留历史。"
_VERIFIED = "已核对原始回执和声明文件，可引用现有产物。未重新运行或独立复现，未核验完整环境和当前依赖包。"
_CHANGED = "声明文件或执行环境已变化，请在原流程核对受影响的步骤。"


def _literal(expr):
    if not isinstance(expr, (ast.Constant, ast.UnaryOp)):
        return None
    try:
        value = ast.literal_eval(expr)
    except ValueError:
        return None  # A dynamic declaration isn't evidence of a parameter value.
    return value if comparison.is_parameter(value) else None


def _assignment_name(stmt):
    if isinstance(stmt, ast.AnnAssign):
        return getattr(stmt.target, "id", None)
    if isinstance(stmt, ast.Assign) and len(stmt.targets) == 1:
        return getattr(stmt.targets[0], "id", None)


def _parameters(code):
    """Report only unambiguous, top-level numeric and Boolean declarations."""
    tree = ast.parse(code)
    writes = Counter(n.id for n in ast.walk(tree) if isinstance(n, ast.Name) and isinstance(n.ctx, ast.Store))
    found = {}
    for stmt in tree.body:
        name = _assignment_name(stmt)
        if name in comparison.PARAMETERS and writes[name] == 1:
            value = _literal(stmt.value)
            if value is not None:
                found[name] = value
    return found


def _file_map(files):
    if not isinstance(files, dict):
        raise ValueError
    for path, digest in files.items():
        if not comparison.public_path(path) or not comparison.is_digest(digest):
            raise ValueError
    return dict(files)


def _launcher():
    path = runtime_paths.execution_python()
    return dict(launcherPathSha256=execution_receipt.launcher_path_digest(path),
                launcherStamp=runtime_paths.python_launcher_stamp(path))


def _script_digest(args, inputs, *, origin=None, outputs=None):
    # Checkpoint execution hashes the instrumented payload. Rebuild strings only;
    # program_checkpoint.prepare would create progress directories.
    code = args["code"]
    if "checkpoint_id" in args:
        name = program_checkpoint._name(args)
        path = ".sciauto-progress/" + sha256(name.encode()).hexdigest() + ".bin"
        spec = json.dumps([1, name, "python", code, inputs], sort_keys=True)
        code = program_runtime.instrument("python", code, path, sha256(spec.encode()).hexdigest(),
                                          program_checkpoint.MAX_STATE)
    if origin is not None:
        code = program_runtime.guarded_copy(code, origin, inputs=inputs, outputs=outputs,
                                            checkpoint_id=program_checkpoint._name(args))
    return sha256(code.encode()).hexdigest()


def _facts(raw):
    facts = execution_receipt.environment_summary(raw, "host")
    # Distinguish missing evidence (including the existing host sentinel)
    # from malformed evidence. Never expose free-form runtime text.
    for field in ("version", "packageRevision", "packageProofs"):
        if field in raw and field not in facts:
            if field != "packageRevision" or raw[field] != "0"*64:
                raise ValueError
    for field in ("launcherPathSha256", "launcherStamp", "inputSha256"):
        if field in raw:
            if not comparison.is_digest(raw[field]):
                raise ValueError
            facts[field] = raw[field]
    return facts


def _program_facts(row, args):
    raw = row["runtime"]
    if raw["transport"] != "host" or raw["language"] != "python" or args.get("use_docker"):
        raise ValueError
    facts = _facts(raw)
    if "timeoutSec" in raw:
        if type(raw["timeoutSec"]) is not int or not 0 < raw["timeoutSec"] < 2**53:
            raise ValueError
        facts["timeoutSec"] = raw["timeoutSec"]
    if "inputSha256" in facts and facts["inputSha256"] != _script_digest(args, row["inputs"]):
        raise ValueError
    return facts


def _runtime(row, args, launcher):
    facts = _program_facts(row, args)
    declared = program_environment.describe("python", args, "host", launcher=launcher["launcherStamp"])
    expected = dict(launcher, timeoutSec=declared["timeoutSec"])
    changed = any(facts[k] != expected[k] for k in expected.keys() & facts.keys())
    env = {k: v for k, v in facts.items() if k in comparison.RUNTIME}
    env.update(transport="host", language="python")
    env["environmentSha256"] = dag_receipts.digest([env, facts.get("packageProofs")])
    return env, changed


def _receipt(state, key):
    result = dag._current_result(state, key)
    if result["ok"] is not True or not isinstance(result.get("inputDigests"), dict):
        raise ValueError
    if any(result.get(flag) for flag in ("effectUnknown", "effectState", "error", "cancelled", "timedOut", "blockedByHook")):
        raise ValueError
    return result


def _check_file_node(node, step, result):
    path = result["path"]
    if node["tool"] == "sciauto_read_file":
        if node["outputs"] or path not in node["inputs"]:
            raise ValueError
        if "sourceSha256" in result and result["sourceSha256"] != node["inputs"][path]:
            raise ValueError
    elif node["tool"] == "sciauto_write_file":
        if node["outputs"] != {path: sha256(step["args"]["content"].encode()).hexdigest()}:
            raise ValueError
    else:
        raise ValueError


def _check_computation(node, result):
    if not node["inputs"] or not node["outputs"]:
        raise ValueError
    if type(result["exitCode"]) is not int or result["exitCode"] != 0:
        raise ValueError
    if result.get("transport") != "host" or result.get("executor", "local") != "local":
        raise ValueError


def _node(state, row, launcher):
    key = comparison.public_node(row["id"])
    step = dag._resolved_step(state["retryActions"][key], state)
    result = _receipt(state, key)
    inputs, outputs = _file_map(row["inputs"]), _file_map(row["outputs"])
    if set(step.get("outputs", [])) != outputs.keys():
        raise ValueError
    args = step["args"]
    semantic = {k: v for k, v in args.items() if k not in ("code", "checkpoint_id", "checkpoint_retries")}
    node = dict(id=key, tool=row["tool"], operationId=row["operationId"], attempt=row["attempt"],
                inputs=inputs, outputs=outputs, codeSha256=None, argsSha256=dag_receipts.digest(semantic),
                parameters={}, runtime={})
    if row["tool"] != _PYTHON:
        _check_file_node(node, step, result)
        return node, False
    _check_computation(node, result)
    node["runtime"], changed = _runtime(row, args, launcher)
    node.update(codeSha256=row["codeSha256"], parameters=_parameters(args["code"]))
    return node, changed


def _unique_files(nodes):
    read, produced = set(), {}
    for node in nodes:
        for name, digest in node["inputs"].items():
            key = os.path.normcase(name)
            if key in produced and produced[key] != digest:
                raise ValueError
            read.add(key)
        for name, digest in node["outputs"].items():
            key = os.path.normcase(name)
            if key in read or key in produced:
                raise ValueError
            produced[key] = digest


def _fingerprint(nodes, dependencies):
    # A duplicate candidate is a recipe, not evidence that two measurements
    # agree. Keep output contracts but omit operation IDs and measured outputs.
    recipe = {}
    for node in nodes:
        key = node["id"]
        recipe[key] = dict(tool=node["tool"], after=sorted(dependencies[key]), inputs=node["inputs"],
                           outputs=sorted(node["outputs"]), args=node["argsSha256"], code=node["codeSha256"],
                           runtime=node["runtime"])
    return dag_receipts.digest(recipe)


def _locked(root):
    ledger = root / ".sciauto" / "provenance.sqlite3"
    try:
        ledger.lstat()
    except FileNotFoundError:
        if not memory_sources.ledger_expected(root):
            # A project can have no ledger yet. Still check both legacy root
            # locks and the in-process ledger key, even after file loss.
            with provenance._BLIND_MEM_LOCK:
                if provenance._INPROC_BLIND_LOCKS.get(provenance._ctrl_key(ledger)):
                    return True
            return hooks._list_blind_locks_readonly(root, strict=True)
    return memory_sources._read_locks(root) or hooks._list_blind_locks_readonly(root, strict=True)


def require_access(project):
    """Shared read-only gate for history, recording, referencing and draft creation."""
    try:
        locked = _locked(project.path)
    except (OSError, ValueError, sqlite3.Error) as exc:
        raise PermissionError("无法核对工程盲锁账本，请先检查或恢复原账本。") from exc
    if locked:
        raise PermissionError("工程存在活动盲锁，暂不可访问实验版本和产物。")


def check_publication(db, state, trace):
    """Recheck signatures and conflicting writers after acquiring the publication transaction."""
    files = trace["fileCheck"]
    paths = [rel for _, _, rel in files.files.values()]
    dag_receipts.require_settled(db, paths)
    dag_receipts.require_idle(db, paths)
    for key in state["done"]:
        workflow_evidence._receipt_result(db, state, key)
    if trace["launcher"] != _launcher():
        raise ValueError("运行环境已变化")
    files.finish()


def _finish(project, state, revision, trace, launcher):
    require_access(project)
    trace["launcher"] = launcher
    with project.transaction() as db:
        check_publication(db, state, trace)
    if dag.workflow_revision(state) != revision:
        raise ValueError


def _project_nodes(state, trace, launcher):
    nodes, changed = [], set(trace["changedNodes"])
    changes = [dict(item) for item in trace["changes"]]
    for row in trace["rows"]:
        node, drift = _node(state, row, launcher)
        key = node["id"]
        if drift:
            changes.append(dict(node=key, role="environment", path="", status="changed"))
        if drift or trace["dependencies"][key].intersection(changed):
            changed.add(key)
        nodes.append(node)
    return nodes, changed, changes


def _verified(project, state, revision, trace):
    launcher = _launcher()
    nodes, changed, changes = _project_nodes(state, trace, launcher)
    if not any(n["tool"] == _PYTHON for n in nodes):
        raise ValueError
    _unique_files(nodes)
    metrics = [] if changed else comparison.collect_metrics(project, nodes)
    _finish(project, state, revision, trace, launcher)
    if changed:
        return dict(status="changed", reason=_CHANGED, changedNodes=[k for k in state["done"] if k in changed],
                    changes=changes, nodes=nodes)
    # Preserve the v1 recipe identity of old snapshots. Runtime bindings participate in
    # impact analysis, while the v1 fingerprint covered only ordering and file edges.
    recipe = {key: [e["node"] for e in edges if e["after"] or e["files"]]
              for key, edges in trace["incoming"].items()}
    return dict(status="verified", reason=_VERIFIED, reusable=True, nodes=nodes,
                fingerprint=_fingerprint(nodes, recipe), metrics=metrics)


def _review(project, state, revision, trace):
    if state.get("status") == "failed" or "failed" in state.get("nodeStates", {}).values():
        return dict(status="failed", reason="原流程记录执行失败，仅保留失败历史。")
    if state.get("status") != "complete":
        return dict(status="incomplete", reason="原流程未确认完成，不能引用计算产物。")
    if type(state.get("ledgerVersion")) is not int or state["ledgerVersion"] != 1:
        raise ValueError
    if any(state.get(k) for k in ("pending", "runningNodes", "legacyUnknown", "skippedNodes")):
        raise ValueError
    require_access(project)
    report = workflow_evidence.report(project, state, revision, full=True, trace=trace)
    if report["status"] not in ("changed", "verified"):
        raise ValueError
    return _verified(project, state, revision, trace)


def capture(project, state, revision, *, trace=None):
    """The caller owns the project lease and must bind this exact checkpoint before publication."""
    snapshot = dict(workflowId="", workflowRevision=None, status="unverified", reason=_UNVERIFIED,
                    changedNodes=[], changes=[], reusable=False, fingerprint=None, nodes=[], metrics=[])
    try:
        if not dag.WF_ID_RE.fullmatch(state["id"]) or comparison.sensitive_name(state["id"]):
            return snapshot
        snapshot.update(workflowId=state["id"], workflowRevision=dag.workflow_revision(state))
        if snapshot["workflowRevision"] == revision:
            snapshot.update(_review(project, state, revision, {} if trace is None else trace))
    except (OSError, ValueError, TypeError, KeyError, AttributeError, ArithmeticError, RecursionError,
            sqlite3.Error, SyntaxError, DomainError):
        pass  # Never include private payloads or raw exception text in a public manifest.
    return snapshot
