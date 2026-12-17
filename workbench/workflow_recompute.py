"""Plan and execute a reviewed, file-based branch without advancing the original DAG."""
import hashlib
import os
from os.path import normcase
from pathlib import Path
from tempfile import TemporaryDirectory
from uuid import uuid4

from sciauto.contracts import DomainError
from . import (agent_tools, dag_executor as dag, dag_receipts, execution_policy, experiment_io, file_evidence,
               goal_plan, member_io, process_monitor, program_review, runtime_paths, tool_capabilities, workflow_evidence)
from .delimited_records import MAX_BYTES
from .tools_pkg.execution_receipt import launcher_path_digest, package_proofs, python_packages


def conflict(message):
    return DomainError("recompute_changed", message, http_status=409)


def _check_step(state, row, step, task):
    key = row["id"]
    if row["inputs"] is None:
        raise conflict("旧回执缺少逐文件摘要，无法确定重算范围。")
    parents = {p: state["nodeReceipts"][p]["operationId"] for p in task.get("after", ())}
    if dag_receipts.input_digest(step, task, parents, row["inputs"]) != row["inputSha"]:
        raise conflict("工作流定义与上次执行不一致，请重新核对步骤。")
    if set(step.get("outputs", [])) != set(row["outputs"]):
        raise conflict("上次输出与声明不符，无法确定重算范围。")
    if task.get("requiresHumanApproval") or step.get("requiresHumanApproval") or key in state.get("pilotGates", {}):
        raise conflict("需要单独审批的节点请回到原流程核对。")


def _node(project, state, row):
    key = row["id"]
    queued, task = state["retryActions"][key], state["tasks"][key]
    step = dag._resolved_step(queued, state)
    _check_step(state, row, step, task)
    node = dict(id=key, tool=row["tool"], inputs=list(row["inputs"]), outputs=list(row["outputs"]),
                environment="local")
    if step["tool"] == "sciauto_read_file" and not node["outputs"]:
        if step["args"]["path"].lower().endswith((".sav", ".zsav")):
            raise conflict("该文件需要独立科研环境，无法在本机副本内核对。")
        return step, node
    if not program_review.reviewable(step) or step["tool"] != "sciauto_run_python" or not node["outputs"]:
        raise conflict("仅支持有检查点和明确输出的本机 Python 脚本及文件读取步骤。")
    review = program_review._describe(project.path, task, step, node["inputs"])
    runtime = row.get("runtime", {})
    if review["environment"] != "local" or runtime.get("transport") != "host":
        names = {"project_rpc":"项目沙箱", "staged_docker":"临时 Docker", "host":"本机 Python"}
        origin = names.get(runtime.get("transport"), "未记录")
        target = names[review["execution"]["transport"]]
        raise conflict(f"步骤 {key} 原环境为{origin}，当前为{target}。仅本机 Python 支持在独立副本重算，"
                       "请在原环境核对，不会自动切换运行环境。")
    original = runtime.get("launcherPathSha256")
    if original and original != launcher_path_digest(runtime_paths.execution_python()):
        raise conflict("Python 解释器路径与原执行回执不同，请核对环境后再重算。")
    if runtime.get("launcherStamp") and runtime["launcherStamp"] != review["launcherStamp"]:
        raise conflict(f"步骤 {key} 的 Python 解释器文件已变化，请恢复原环境后重算。")
    if runtime.get("timeoutSec") and runtime["timeoutSec"] != review["execution"]["timeoutSec"]:
        raise conflict(f"步骤 {key} 的超时上限与原运行不符，请核对执行环境。")
    node.update(code=review["code"], launcherStamp=review["launcherStamp"], checkpointId=review["checkpointId"],
                execution=review["execution"], originalVersion=runtime.get("version"),
                originalLauncherVerified=bool(runtime.get("launcherStamp")))
    packages = python_packages(review["code"])
    if packages:
        node["packages"] = list(packages)
        if row["runtime"].get("packageRevision"):
            node["packageRevision"] = row["runtime"]["packageRevision"]
            proofs = row["runtime"].get("packageProofs")
            if proofs is not None:
                if not package_proofs(proofs, len(packages)):
                    raise conflict(f"步骤 {key} 的依赖包回执不完整，请核对原执行环境。")
                node["packageProofs"] = proofs
    return step, node


def _validate_paths(root, step, task, node):
    expected = {agent_tools.resolve_workspace_path(root, p)[1] for p in goal_plan.step_inputs(step, task)}
    if set(node["inputs"]) != expected:
        raise conflict("声明输入与原始回执不匹配。")
    for rel in node["inputs"] + node["outputs"]:
        if agent_tools.resolve_workspace_path(root, rel)[1] != rel:
            raise conflict("文件路径已改变，请核对文件名和大小写。")


def _dependencies(nodes):
    inputs, produced, seen = set(), set(), {}
    for node in nodes:
        for rel in node["inputs"] + node["outputs"]:
            if seen.setdefault(normcase(rel), rel) != rel:
                raise conflict("多个路径指向同一文件，不能安全重算。")
        inputs.update(set(node["inputs"]) - produced)
        for rel in node["outputs"]:
            if rel in inputs or rel in produced:
                raise conflict("存在原地改写或重复写入，请先将输入和输出改为独立路径。")
            produced.add(rel)
    if not produced:
        raise conflict("受影响步骤没有可单独生成的文件。")
    return inputs, produced


def _package_impact(nodes, dependencies):
    downstream = {}
    for node in reversed(nodes):
        key = node["id"]
        children = downstream.get(key, set())
        if node.get("packageRevision"):
            node["downstream"] = [item["id"] for item in nodes if item["id"] in children]
        for parent in dependencies[key]:
            downstream.setdefault(parent, set()).update(children | {key})


def _branch(project, state, trace, affected):
    nodes, steps, outputs = [], [], {}
    for row in trace["rows"]:
        if row["id"] not in affected:
            continue
        step, node = _node(project, state, row)
        _validate_paths(project.path, step, state["tasks"][row["id"]], node)
        for path, consumed in row["inputs"].items():
            if path in outputs and outputs[path] != consumed:
                raise conflict(f"步骤 {row['id']} 当时读取的 {path} 与上游原输出不同，"
                               "不能用新结果替代原输入。请分批复核后再重算。")
        if dag._DATAFLOW_REF_RE.search(str(state["retryActions"][row["id"]]["args"])):
            raise conflict("含动态上游参数的步骤需要逐批复核，请使用原流程。")
        steps.append(step)
        nodes.append(node)
        outputs.update(row["outputs"])
    _package_impact(nodes, trace["dependencies"])
    return steps, nodes, outputs


def _large_references(nodes, lengths):
    # Preview only. Evaluating tool permissions here could dispatch user hooks before consent.
    from .tool_permissions import MAX_INSPECTED_SCRIPT_BYTES
    names = {rel for node in nodes if "code" in node for rel in node["inputs"] + node["outputs"]}
    return sorted(rel for rel in names if lengths.get(rel, 0) > MAX_INSPECTED_SCRIPT_BYTES)


def prepare(project, state, revision):
    if state["status"] != "complete":
        raise conflict("仅可对已完成的工作流预览重算。")
    check = file_evidence.FileCheck(project, full=True)
    try:
        trace = workflow_evidence.inspect_files(project, state, check)
    except workflow_evidence.DependencyIssue as exc:
        raise conflict(str(exc)) from exc
    if not trace["changes"]:
        raise conflict("没有能够定位到具体文件的变更，未启动重算。")
    return prepare_branch(project, state, revision, check, trace, set(trace["changedNodes"]))


def prepare_branch(project, state, revision, check, trace, affected):
    """Materialize one verified branch plan, before making any staged copies."""
    steps, nodes, outputs = _branch(project, state, trace, affected)
    inputs, produced = _dependencies(nodes)
    other_writes = {normcase(path) for row in trace["rows"] if row["id"] not in affected for path in row["outputs"]}
    if other_writes.intersection(map(normcase, produced)):
        raise conflict("保留的步骤也写入同一文件，无法确定原件属于哪个步骤。")
    live = {rel: sha for _, sha, rel in check.files.values()}
    if inputs - live.keys():
        raise conflict("缺少重算需要的原始输入，请恢复后再试。")
    lengths = check.sizes()
    isolation = experiment_io.describe(lengths, inputs, produced & live.keys())
    sizes = isolation["inputBytes"] + isolation["originalBytes"]
    check.finish()
    plan = dict(workflowId=state["id"], workflowRevision=revision, nodes=nodes,
                kept=[k for k in state["done"] if k not in affected], protectedFiles=sorted(produced & live.keys()),
                changes=trace["changes"], bytes=sizes, largeReferences=_large_references(nodes, lengths),
                modifiedOutputs=sorted(p for p in produced & live.keys() if live[p] != outputs[p]))
    return dict(plan=plan, steps=steps, outputs=outputs, live=live, check=check, trace=trace,
                lengths=lengths, isolation=isolation,
                inputs={rel:live[rel] for rel in sorted(inputs)})


def _read(root, key, rel, expected, budget):
    with member_io.open_file(root, rel, key) as stream:
        size = os.fstat(stream.fileno()).st_size
        if size > budget:
            raise conflict("文件超过本地重算容量，未保存部分结果。")
        data = stream.read(size + 1)
    if len(data) != size:
        raise conflict("文件长度已变化，请重新预览。")
    if hashlib.sha256(data).hexdigest() != expected:
        raise conflict("核对期间文件发生变化，请重新预览。")
    return data


def _originals(project, prepared):
    before, remaining = {}, MAX_BYTES
    for name in prepared["plan"]["protectedFiles"]:
        data = _read(project.path, project.key, name, prepared["live"][name], remaining)
        remaining -= len(data)
        before[name] = data
    return before


def _size(value):
    return len(value) if isinstance(value, bytes) else value.size


def _stage(root, node, available):
    experiment_io.require_space(root, sum(_size(available[name]) for name in node["inputs"]))
    for name in node["inputs"] + node["outputs"]:
        path, _ = agent_tools.resolve_workspace_path(root, name)
        path.parent.mkdir(parents=True, exist_ok=True)
        if name in node["inputs"]:
            value = available[name]
            if isinstance(value, bytes):
                with path.open("xb") as stream:
                    stream.write(value)
            else:
                value.copy(path)


def _authorize(project, ctx, step, reviewed):
    # Enforce original project policy as well as the standard tool checks in the temporary workspace.
    from .tool_permissions import evaluate_permission_cascade
    from .tools_pkg.manuscript_and_dispatch import _model_turn_authority
    tool = step["tool"]
    tool_capabilities.check(tool, project.path)
    mode, _, runs = _model_turn_authority(ctx, tool, step["args"])
    verdict = evaluate_permission_cascade(workspace_path=project.path, tool_name=tool, args=step["args"],
                                         active_run_ids=runs, static_mode=mode, consent_source=ctx.consent_source,
                                         named_targets=ctx.named_targets, reviewed_digests=reviewed)
    if ctx.sandbox_only or verdict["decision"] != "allow":
        raise PermissionError(f"当前工程工具权限不允许步骤 {step['id']} 重算。请核对脚本引用的文件和运行环境，原件未改动。")
    ctx.static_mode = mode


def _probe_packages(project, guard, nodes):
    """Batch unique groups without losing any proofs to the guarded stdout limit."""
    groups = list(dict.fromkeys(",".join(n["packages"]) for n in nodes))
    # Full SHA-256 plus 17 characters per package and at most a CRLF.
    batch = 12000 // (66 + 17 * max(len(n["packages"]) for n in nodes))
    version, signals = None, {}
    for i in range(0, len(groups), batch):
        guard()
        current, chunk = _probe_batch(project, guard, nodes, groups[i:i+batch])
        if version and current != version:
            raise conflict("依赖包检查期间解释器版本变化，未运行科研脚本。")
        version = current
        signals.update(chunk)
    return version, signals


def _probe_batch(project, guard, nodes, groups):
    exe = runtime_paths.execution_python()
    stamp = runtime_paths.python_launcher_stamp(exe)
    if any(n["launcherStamp"] != stamp for n in nodes) or agent_tools._host_has_real_scancel():
        raise conflict("科研 Python 或执行环境已变化，请重新预览。")
    # Only static distribution names enter the probe. No code, data or project paths.
    program = ("import sys\nfrom sitecustomize import _package_digest\n"
               "for group in sys.stdin: print(_package_digest(group.strip(), detailed=True))")
    with TemporaryDirectory(prefix="sciauto-environment-") as folder:
        run = agent_tools._host_python(
            exe, ["-B", "-s", "-P", "-c", program], Path(folder).resolve(), guard, 15,
            stdin_bytes="\n".join(groups).encode("ascii"), policy_root=project.path)
    guard()
    rc, out, _ = run["process"]
    version = run["python_startup"].version
    values = out.splitlines()
    if rc or not version or len(values) != len(groups):
        raise conflict("未能核对 Python 依赖包环境，未运行科研脚本。请检查解释器后重新预览。")
    return version, dict(zip(groups, values, strict=True))


def _package_difference(node, signal):
    names = node["packages"]
    prior = package_proofs(node.get("packageProofs"), len(names))
    current = package_proofs(signal[64:], len(names))
    # The old aggregate is still authoritative. A short label can never authorize a run.
    if signal[:64] == node["packageRevision"] and signal[:64] != "0"*64 and (not prior or current == prior):
        return ""
    details = []
    if prior and current:
        for name, old, new in zip(names, prior, current, strict=True):
            if old != new:
                change = "元数据缺失" if new.startswith("m") else "新检测到版本" if old.startswith("m") else "版本变化"
                details.append(f"{name} {change}")
    return "、".join(details) or f"组合（{','.join(names)}）版本变化或无法核验"


def _check_environment(project, guard, nodes, original):
    checks = [n for n in nodes if n.get("packageRevision")]
    scripts = [n for n in nodes if n.get("launcherStamp")]
    if checks:
        version, revisions = _probe_packages(project, guard, checks)
    elif any(original[n["id"]].get("version") for n in scripts):
        version, revisions = _probe_batch(project, guard, scripts, [])
    else:
        return
    for node in scripts:
        key = node["id"]
        prior = original[key].get("version")
        if prior and prior != version:
            raise conflict(f"步骤 {key} 的 Python 版本由 {prior} 变为 {version}，未运行科研脚本。")
    for node in checks:
        key = node["id"]
        group = ",".join(node["packages"])
        difference = _package_difference(node, revisions[group])
        if difference:
            affected = "、".join(node["downstream"]) or "无"
            raise conflict(f"步骤 {key} 的依赖包 {difference}。"
                           f"下游步骤　{affected}。未运行科研脚本，原件未变。请核对原环境后重新预览。")


def _watch_outputs(root, names, guard):
    def watch():
        guard()
        experiment_io.check_outputs(root, names)
    return watch


def _execute(project, lease, state, step, node, root, guard, hashes, reviewed, preflight):
    ctx = agent_tools.ToolContext(project_path=project.path, chat_id=state["chatId"], job_id=uuid4().hex,
                                  lease=lease, guard=guard, call_id=uuid4().hex)
    if node["tool"] == "sciauto_run_python":
        program_review.DesktopReview.authorize(ctx, step, (hashes, dict(node, retries=0)))
    _authorize(project, ctx, step, reviewed)
    preflight()
    ctx.project_path = root
    ctx.recompute_origin = project.path
    ctx.recompute_outputs = tuple(node["outputs"])
    ctx.guard = _watch_outputs(root, ctx.recompute_outputs, guard)
    result, status = dag._execute_claim(ctx, step, state["tasks"], None, False)
    ctx.guard()
    if status != "done":
        if result.get("exitCode") == 77 and "SCIAUTO_COPY_ACCESS_DENIED" in str(result.get("stderr")):
            raise conflict("副本尝试访问未授权的文件或操作，已停止。请核对输入、输出和脚本调用。")
        raise conflict("步骤 " + node["id"] + " 重算未成功，未发布任何新成果。请检查脚本与输入声明。")
    if node["tool"] == "sciauto_read_file":
        source = hashes.get(result.get("path"))
        if not source or result.get("sourceSha256") != source:
            raise conflict("文件读取回执无法验证本次输入，未发布结果。")
    return result


def check_stop(prepared):
    from . import program_recovery
    if program_recovery.stop_generation() != prepared["stopGeneration"]:
        raise PermissionError("已停止工作台，此次重算确认已失效。")


def snapshot(nodes):
    from . import experiment_environment
    try:
        facts = experiment_environment.capture(runtime_paths.execution_python())
    except (OSError, ValueError) as error:
        raise conflict("无法核对本机 Python 环境，请检查解释器和依赖后重试。") from error
    if any(n["launcherStamp"] != facts["launcherStamp"] for n in nodes if "launcherStamp" in n):
        raise conflict("本机解释器已变化，请重新核对环境。")
    if facts["condaStatus"] == "unverified":
        raise conflict("Conda 环境元数据不完整或无法核验，已暂停本次副本重跑。")
    return facts


def check_environment(plan):
    if "environment" in plan and snapshot(plan["nodes"]) != plan["environment"]:
        raise conflict("本机 Python、Conda 或 CUDA 配置已变化，请重新预览，未发布结果。")


def _guard(project, lease, prepared):
    control = execution_policy.directory(project.path)
    def check():
        check_stop(prepared)
        project.check(lease, "write")
        if process_monitor.project_safe_mode(project.path):
            raise PermissionError("安全模式下不能重算。")
    return execution_policy.live_guard(control, execution_policy.generation(control), check)


def _io_guard(project, guard):
    from . import experiment_snapshot
    def check():
        guard()
        experiment_snapshot.require_access(project)
    return check


def _reviewed_files(prepared, node):
    # Bind old outputs only to their producer receipts, never to a manual edit.
    source = prepared["inputs"] | prepared["plan"]["verifiedOutputs"]
    return {path:source[path] for path in node["inputs"]+node["outputs"]
            if path in source and source[path] == prepared["live"].get(path)}


def _preflight(project, guard, prepared, original, node, check):
    def confirm():
        if node["tool"] == "sciauto_run_python" and not prepared["executions"]:
            _check_environment(project, guard, prepared["plan"]["nodes"], original)
        # Permission checks and the package probe can be slow. Check again at dispatch.
        check_environment(prepared["plan"])
        check()
    return confirm


def _execution_facts(node, result, prior):
    if result.get("transport") != "host" or result.get("exitCode") != 0:
        raise conflict("实际重算环境或退出状态与确认不一致，未发布结果。")
    facts = result["runtime"]
    for field, label in (("packageRevision", "依赖包版本变化或无法核验"), ("packageProofs", "依赖包明细与原回执不符")):
        if prior.get(field) and prior[field] != facts.get(field):
            raise conflict(f"步骤 {node['id']} 的 Python {label}，未发布对比结果。")
    # Older receipts may predate the startup version signal.
    fields = ("language", "version", "launcherPathSha256", "launcherStamp", "timeoutSec")
    if any(prior.get(k) and prior[k] != facts.get(k) for k in fields):
        raise conflict("Python 解释器、版本或超时与原执行回执不同，未发布对比结果。")
    keys = fields + ("packageRevision", "packageProofs", "inputSha256", "elapsedMs")
    return dict(node=node["id"], transport="host", **{k:facts[k] for k in keys if k in facts})


def execute(project, lease, state, prepared):
    """Each step sees only copied declared inputs, including fresh outputs of earlier steps."""
    guard = _guard(project, lease, prepared)
    check = _io_guard(project, guard)
    check()
    available = experiment_io.sources(project, prepared, check)
    before = _originals(project, prepared)
    after, remaining = {}, MAX_BYTES
    prepared["executions"] = []
    original = {row["id"]:row.get("runtime", {}) for row in prepared["trace"]["rows"]}
    # Root identities come from the review, descendants from their producer.
    # Never grant approval based on reading back an untrusted staging file.
    verified = dict(prepared["inputs"])

    for step, node in zip(prepared["steps"], prepared["plan"]["nodes"], strict=True):
        check()
        with experiment_io.private_step(project.path) as root:
            _stage(root, node, available)
            hashes = {path:verified[path] for path in node["inputs"]}
            reviewed = _reviewed_files(prepared, node)
            grant = dict(node,stopGeneration=prepared["stopGeneration"])
            probe = _preflight(project, guard, prepared, original, node, check)
            check()
            with experiment_io.checked_reads(check):
                result = _execute(project, lease, state, step, grant, root, guard, hashes, reviewed, probe)
            experiment_io.verify_staged(root, hashes, check)
            if node["tool"] == "sciauto_run_python":
                prepared["executions"].append(_execution_facts(node, result, original[node["id"]]))
            for path in node["outputs"]:
                data = _read(root, None, path, result["outputDigests"][path], remaining)
                remaining -= len(data)
                verified[path] = result["outputDigests"][path]
                after[path] = available[path] = data
    check()
    experiment_io.recheck(project, prepared, check)
    check_environment(prepared["plan"])
    return before, after
