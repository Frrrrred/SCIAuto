"""Read-only verification of completed workflow files against committed attempts."""
import ast
from datetime import datetime, timezone
import hashlib
from os.path import join, normcase, normpath
import sqlite3

from . import agent_tools, dag_executor as dag, dag_receipts, file_evidence, goal_plan


class DependencyIssue(ValueError):
    def __init__(self, node, reason="definition_changed", line=None):
        self.issue = dict(node=node, reason=reason)
        if line:
            self.issue["line"] = line
        message = {
            "definition_changed": "脚本、参数或输入声明与执行回执不一致",
            "undeclared_input": "脚本可能读取未声明的文件",
            "dynamic_input": "脚本含动态读取或无法静态确认的输入",
            "unsupported_reader": "文件读取方式无法静态核对",
            "unsupported_program": "程序输入无法静态核对",
        }[reason]
        super().__init__(f"步骤 {node} 的{message}，请在原流程核对。")


def _argument(call, index, *names):
    if index < len(call.args):
        return call.args[index]
    return next((kw.value for kw in call.keywords if kw.arg in names), None)


def _symbol(expr, imports):
    if isinstance(expr, ast.Name):
        return imports.get(expr.id, expr.id)
    if isinstance(expr, ast.Attribute):
        return _symbol(expr.value, imports) + "." + expr.attr
    if isinstance(expr, ast.Call) and _symbol(expr.func, imports) in {"getattr", "builtins.getattr"}:
        attr = _argument(expr, 1)
        if isinstance(attr, ast.Constant) and isinstance(attr.value, str):
            return _symbol(expr.args[0], imports) + "." + attr.value
        return "<dynamic_attribute>"
    return ""


def _literal(expr, imports, aliases):
    if isinstance(expr, ast.Constant) and isinstance(expr.value, str):
        return expr.value
    if isinstance(expr, ast.Name):
        return aliases.get(expr.id)
    if isinstance(expr, ast.Call) and _symbol(expr.func, imports) in {"Path", "pathlib.Path", "os.path.join"}:
        parts = [_literal(arg, imports, aliases) for arg in expr.args]
        if parts and None not in parts and sum(map(len, parts)) < 4096:
            return join(*parts)
    if isinstance(expr, ast.BinOp) and isinstance(expr.op, (ast.Div, ast.Add)):
        left, right = (_literal(arg, imports, aliases) for arg in (expr.left, expr.right))
        if left is not None and right is not None and len(left) + len(right) < 4096:
            return join(left, right) if isinstance(expr.op, ast.Div) else left + right


# File is the first argument. Its keyword is part of the reader contract.
_READERS = {
    "pandas.read_csv": "filepath_or_buffer", "pandas.read_table": "filepath_or_buffer",
    "pandas.read_fwf": "filepath_or_buffer", "pandas.read_sas": "filepath_or_buffer",
    "pandas.read_stata": "filepath_or_buffer", "pandas.read_pickle": "filepath_or_buffer",
    "pandas.read_excel": "io", "pandas.read_parquet": "path", "pandas.read_feather": "path",
    "pandas.read_orc": "path", "pandas.read_json": "path_or_buf", "pandas.read_hdf": "path_or_buf",
    "pandas.read_xml": "path_or_buffer", "numpy.load": "file", "numpy.fromfile": "file",
    "numpy.loadtxt": "fname", "numpy.genfromtxt": "fname",
}
_OPENERS = {"open", "io.open", "builtins.open", "gzip.open", "bz2.open", "lzma.open"}


def _unknown_reader(call, symbol, imports):
    # Never infer a path's position or mode from an unfamiliar API's name.
    if isinstance(call.func, ast.Attribute):
        if call.func.attr in {"read_text", "read_bytes", "open"}:
            return False  # Check the Path receiver below, not a detached method alias.
        if call.func.attr == "read" and _is_stream(call.func.value, imports):
            return False
    if symbol in {"json.load", "pickle.load", "tomllib.load"}:
        return not _is_stream(_argument(call, 0, "fp", "file"), imports)
    name = symbol.rsplit(".", 1)[-1]
    return (name.startswith(("read_", "load_", "open_", "scan_"))
            or name in {"<dynamic_attribute>", "read", "load", "open", "fromfile", "imread", "loadmat",
                        "loadtxt", "genfromtxt", "memmap"})


def _is_stream(expr, imports):
    # The opening call itself is still inspected, including nested Path.open().
    if not isinstance(expr, ast.Call):
        return _symbol(expr, imports) == "<stream>"
    source = _symbol(expr.func, imports)
    return (source in _OPENERS or source in {"io.StringIO", "io.BytesIO"}
            or isinstance(expr.func, ast.Attribute) and expr.func.attr == "open")


def _access(call, imports, aliases, key):
    symbol = _symbol(call.func, imports)
    if symbol in _READERS:
        arg = _argument(call, 0, _READERS[symbol])
        if _is_stream(arg, imports):
            return
        return arg, "r"
    if symbol in _OPENERS:
        path = _argument(call, 0, "file", "filename")
        mode = _argument(call, 1, "mode")
    elif _unknown_reader(call, symbol, imports):
        raise DependencyIssue(key, "unsupported_reader", call.lineno)
    elif isinstance(call.func, ast.Attribute):
        if call.func.attr in {"to_csv", "to_json", "to_excel", "to_parquet", "to_feather", "to_pickle"}:
            target = _argument(call, 0, "path", "path_or_buf", "excel_writer")
            mode = next((kw.value for kw in call.keywords if kw.arg == "mode"), None)
            return target, "w" if mode is None else _literal(mode, imports, aliases)
        path = call.func.value
        if call.func.attr not in {"open", "read_text", "read_bytes", "write_text", "write_bytes"}:
            return
        if any(isinstance(n, ast.Call) and _symbol(n.func, imports) == "importlib.resources.files"
               for n in ast.walk(path)):
            return
        if call.func.attr != "open":
            return path, "r" if call.func.attr.startswith("read") else "w"
        mode = _argument(call, 0, "mode")
    else:
        return
    return path, "r" if mode is None else _literal(mode, imports, aliases)


def _bindings(stmt, imports, aliases):
    if isinstance(stmt, (ast.Import, ast.ImportFrom)):
        prefix = (stmt.module or "") + "." if isinstance(stmt, ast.ImportFrom) else ""
        for name in stmt.names:
            imports[name.asname or name.name] = prefix + name.name
    if isinstance(stmt, (ast.Assign, ast.AnnAssign)):
        targets = stmt.targets if isinstance(stmt, ast.Assign) else [stmt.target]
        value = _literal(stmt.value, imports, aliases)
        source = _symbol(stmt.value, imports)
        stream = _is_stream(stmt.value, imports)
        for target in targets:
            if isinstance(target, ast.Name):
                aliases[target.id] = value
                imports[target.id] = source or target.id
                if stream:
                    imports[target.id] = "<stream>"
    else:
        for name in (n.id for n in ast.walk(stmt) if isinstance(n, ast.Name) and isinstance(n.ctx, ast.Store)):
            aliases.pop(name, None)
            imports.pop(name, None)


def _writes_before_next_statement(stmt, call):
    if isinstance(stmt, ast.With):
        return any(item.context_expr is call for item in stmt.items)
    if not isinstance(stmt, (ast.Expr, ast.Assign, ast.AnnAssign)):
        return False
    value = stmt.value
    if isinstance(value, ast.Call) and isinstance(value.func, ast.Attribute) and value.func.attr == "write":
        value = value.func.value
    return value is call


def _scan_body(stmt, key, declared, imports, aliases):
    if isinstance(stmt, ast.With):
        for item in stmt.items:
            if isinstance(item.optional_vars, ast.Name):
                name = item.optional_vars.id
                aliases.pop(name, None)
                imports[name] = "<stream>" if _is_stream(item.context_expr, imports) else name
    else:
        for arg in ast.iter_child_nodes(stmt.args):
            if isinstance(arg, ast.arg):
                aliases.pop(arg.arg, None)
                imports.pop(arg.arg, None)
    _scan_reads(stmt, key, declared.copy(), imports, aliases)


def _scan_statement(stmt, roots, key, declared, imports, aliases):
    produced = set()
    for call in (n for root in roots for n in ast.walk(root) if isinstance(n, ast.Call)):
        access = _access(call, imports, aliases, key)
        if access is None:
            continue
        path, mode = access
        name = _literal(path, imports, aliases)
        if mode and mode.startswith(("w", "x")):
            if name and _writes_before_next_statement(stmt, call):
                produced.add(normcase(normpath(name)))
            continue
        if name is None or not mode:
            raise DependencyIssue(key, "dynamic_input", call.lineno)
        if normcase(normpath(name)) not in declared:
            raise DependencyIssue(key, "undeclared_input", call.lineno)
    declared.update(produced)


def _scan_reads(tree, key, declared, imports=None, aliases=None):
    # Examine source only. Never resolve or open paths discovered in a program.
    imports, aliases = imports or {}, aliases or {}
    for stmt in tree.body:
        scoped = isinstance(stmt, (ast.With, ast.FunctionDef, ast.AsyncFunctionDef))
        # Defaults, annotations and context managers use the outer bindings.
        roots = (n for n in ast.iter_child_nodes(stmt) if not isinstance(n, ast.stmt)) if scoped else (stmt,)
        _scan_statement(stmt, roots, key, declared, imports, aliases)
        if scoped:
            _scan_body(stmt, key, declared, imports.copy(), aliases.copy())
            if not isinstance(stmt, ast.With):
                # The helper's body was inspected above, even if named load_table().
                aliases.pop(stmt.name, None)
                imports[stmt.name] = stmt.name if stmt.decorator_list else "<scanned_function>"
                continue
        _bindings(stmt, imports, aliases)


def _check_python_reads(step, inputs):
    if step["tool"] != "sciauto_run_python":
        if (step["tool"].startswith("sciauto_run_") or step["tool"].endswith("_notebook_cell")
                or "code" in step.get("args", {})):
            raise DependencyIssue(step["id"], "unsupported_program")
        return
    try:
        tree = ast.parse(step["args"]["code"])
        _scan_reads(tree, step["id"], {normcase(normpath(name)) for name in inputs})
    except (SyntaxError, RecursionError, OverflowError) as exc:
        raise DependencyIssue(step["id"], "dynamic_input") from exc


def _rerun_origin(db, state, key, task):
    # A rerun advances the operation epoch but keeps the original graph arguments.
    # The effective arguments are still checked against the committed inputSha.
    epoch = state["nodeEpochs"].get(key, 0)
    attempts = state.get("attempts", {}).get(key, 0)
    if type(epoch) is not int or type(attempts) is not int or min(epoch, attempts) < 1:
        return False
    history = state.get("historicalSnapshots", {}).get(key, ())
    # Later snapshots can themselves contain overrides. Only the first rerun
    # since the last graph edit can attest to the original declaration.
    original = None
    for snapshot in reversed(history):
        if snapshot["reason"] in ("node_updated", "node_deleted"):
            break
        if snapshot["reason"] == "manual_rerun":
            original = snapshot["detail"]
    if original is not None:
        return (original["id"] == key and original["tool"] == task["tool"]
                and goal_plan.same_task(original["args"], task["args"]))
    # A queued override before the first human approval has no result to archive.
    return (not history and task.get("requiresHumanApproval") is True and key in state.get("approvedGates", {})
            and not db.execute("SELECT 1 FROM dag_operations WHERE wf=? AND node=? AND epoch<? LIMIT 1",
                               (state["id"], key, epoch)).fetchone())


def _check_declarations(db, state, key, action):
    task = state["tasks"][key]
    if action["id"] != key or action["tool"] != task["tool"]:
        raise ValueError("执行工具与流程定义不符")
    # Older graphs can keep the output contract on the queued action alone.
    if task.get("outputs") and "outputs" not in action:
        raise ValueError("输出声明未记录在执行步骤中")
    for field in ("args", "inputs", "outputs", "writeScope"):
        if field in task and field in action and not goal_plan.same_task(task[field], action[field]):
            if field == "args" and _rerun_origin(db, state, key, task):
                continue
            raise DependencyIssue(key)


def _receipt_result(db, state, key):
    receipt = state["nodeReceipts"][key]
    action = state["retryActions"][key]
    _check_declarations(db, state, key, action)
    if not isinstance(receipt, dict) or type(receipt.get("attempt")) is not int or receipt["attempt"] < 1:
        raise ValueError("执行回执损坏")
    result = dag._current_result(state, key)
    stored = dag_receipts.completed_result(db, state, key, receipt)
    if not result or not stored or receipt.get("resultSha") != dag_receipts.digest(stored):
        raise ValueError("执行回执不完整")
    outputs = result.get("outputDigests", {})
    if outputs != state.get("outputDigests", {}).get(key, {}) or outputs != receipt.get("outputDigests", outputs):
        raise ValueError("输出记录不一致")
    return result


def _committed(project, state):
    done = state["done"]
    if state.get("skippedNodes") or not done or set(done) != set(state["tasks"]) or len(set(done)) != len(done):
        raise ValueError("存在未执行的节点")
    results = {}
    with project.transaction() as db:
        for key in done:
            if not set(state["tasks"][key].get("after", ())) <= results.keys():
                raise ValueError("节点顺序与依赖关系不符")
            results[key] = _receipt_result(db, state, key)
    return results


def _row(key, step, result, inputs, outputs):
    # Do not copy tool arguments, stdout, environment variables or absolute paths.
    row = dict(id=key, tool=step["tool"], inputs=inputs, outputs=outputs,
               operationId=result["operationId"], attempt=result["attempt"], inputSha=result["inputSha"])
    code = step["args"].get("code")
    if isinstance(code, str):
        row["codeSha256"] = hashlib.sha256(code.encode()).hexdigest()
    runtime = result.get("runtime")
    if isinstance(runtime, dict) and result.get("transport") in ("host", "staged_docker", "project_rpc"):
        fields = ("language", "version", "packageRevision", "packageProofs", "projectPackages",
                  "launcherPathSha256", "launcherStamp", "timeoutSec", "elapsedMs", "inputSha256")
        row["runtime"] = dict(transport=result["transport"], **{k: runtime[k] for k in fields if k in runtime})
    return row


def _compare(root, files, key, role, expected, owners, resolved=None):
    for rel, sha in expected.items():
        if role == "output" and owners[normcase(rel)] != key:
            continue
        path = resolved[rel] if resolved is not None else agent_tools.resolve_workspace_path(root, rel)[0]
        if path.is_file():
            if files.digest(path) == sha:
                continue
            status = "changed"
        else:
            files.note_missing(path)
            status = "missing"
        yield dict(node=key, role=role, path=rel, status=status)


def _recorded_inputs(root, state, step, expected, version):
    # Verify the committed operation independently of today's file contents.
    task = state["tasks"][step["id"]]
    parents = {p: state["nodeReceipts"][p]["operationId"] for p in task.get("after", ())}
    if dag_receipts.input_digest(step, task, parents, expected) != version:
        raise DependencyIssue(step["id"])
    paths = {}
    for name in goal_plan.step_inputs(step, task):
        path, rel = agent_tools.resolve_workspace_path(root, name)
        paths[rel] = path
    if paths.keys() != expected.keys():
        raise DependencyIssue(step["id"])
    return paths


def _legacy_inputs(root, step, state, files, recorded):
    # Aggregate receipts cannot localize a changed input.
    try:
        version, inputs = dag._input_identity(root, step, state, with_hashes=True, read_digest=files.digest)
    except (FileNotFoundError, ValueError):
        return None
    return inputs if version == recorded else None


def _inspect_node(root, state, key, result, files, owners, bindings):
    step = dag._resolved_step(state["retryActions"][key], state, bindings=bindings)
    outputs = result.get("outputDigests", {})
    expected = result.get("inputDigests")
    changes = []
    if expected is not None:
        paths = _recorded_inputs(root, state, step, expected, result["inputSha"])
        _check_python_reads(step, expected)
        changes.extend(_compare(root, files, key, "input", expected, owners, paths))
    else:
        expected = _legacy_inputs(root, step, state, files, result["inputSha"])
        if expected is not None:
            _check_python_reads(step, expected)
    changes.extend(_compare(root, files, key, "output", outputs, owners))
    valid = expected is not None and not changes and set(step.get("outputs", ())).issubset(outputs)
    return _row(key, step, result, expected, outputs), valid, changes


def _incoming(after, inputs, producers, bindings, template):
    # An ordering constraint and a file hand-off can coexist on the same edge.
    parents = {node: dict(node=node, after=True, files=[]) for node in after}
    if bindings:
        # Equal resolved values can mask different parameter positions or templates.
        digest = dag_receipts.digest(template)
        for node in bindings:
            parents.setdefault(node, dict(node=node, after=False, files=[]))["referenceSha256"] = digest
    for path, sha in sorted(inputs.items()):
        producer = producers.get(normcase(path))
        if producer and producer[1] == sha:
            key = producer[0]
            parents.setdefault(key, dict(node=key, after=False, files=[]))["files"].append(path)
    return [parents[key] for key in sorted(parents)]


def inspect_files(project, state, files):
    """Collect identities from committed results. Caller must finish the file check."""
    results = _committed(project, state)
    outputs = state.get("outputDigests", {})
    owners = {normcase(p): key for key in state["done"] for p in outputs.get(key, {})}
    rows, changes, changed = [], [], []
    producers, dependencies, incoming = {}, {}, {}
    for key in state["done"]:
        bindings = set()
        row, valid, differences = _inspect_node(project.path, state, key, results[key], files, owners, bindings)
        rows.append(row)
        changes.extend(differences)
        incoming[key] = _incoming(state["tasks"][key].get("after", ()), row["inputs"] or {}, producers,
                                  bindings, state["retryActions"][key].get("args"))
        parents = {edge["node"] for edge in incoming[key]}
        if not parents <= dependencies.keys():
            raise DependencyIssue(key)
        dependencies[key] = parents
        if not valid or parents.intersection(changed):
            changed.append(key)
        for path, sha in row["outputs"].items():
            producers[normcase(path)] = key, sha
    return dict(rows=rows, changedNodes=changed, changes=changes, dependencies=dependencies, incoming=incoming)


def report(project, state, revision, *, full=False, trace=None, batch=None):
    try:
        files = file_evidence.FileCheck(project, full, batch=batch)
        result = inspect_files(project, state, files)
        files.finish()
        if trace is not None and full:
            # Private to this impact request. Include any additional adopted files in the final recheck.
            trace.update(result, fileCheck=files)
        if result["changedNodes"]:
            checked = dict(status="changed", changedNodes=result["changedNodes"])
        else:
            checked = dict(status="verified", nodes=result["rows"], fileCount=len(files.files))
        # A syntax scan cannot certify all I/O performed by arbitrary libraries.
        checked["dependencyCoverage"] = "declared_files"
    except file_evidence.Deferred:
        checked = dict(status="deferred")
    except (OSError, file_evidence.Changed):
        if batch is not None:
            raise
        checked = dict(status="unverified")
    except DependencyIssue as exc:
        checked = dict(status="unverified", dependencyIssues=[exc.issue])
    except (ValueError, KeyError, TypeError, AttributeError, sqlite3.Error):
        checked = dict(status="unverified")
    return dict(format="sciauto.workflow-evidence.v1", workflowId=state["id"], workflowRevision=revision,
                checkedAt=datetime.now(timezone.utc).isoformat(), **checked)
