"""A reviewed local variant runs against copies and produces a separate evidence bundle."""
from datetime import datetime, timezone
from hashlib import sha256
import io
import json
from uuid import uuid4
import zipfile

from sciauto.contracts import DomainError
from . import (dag_executor as dag, dag_receipts, experiment_comparison as comparison, experiment_parameters as params,
               experiment_snapshot, program_recovery, workflow_recompute as runs)


def affected(dependencies, changes):
    """The receipt trace is already in verified topological order."""
    selected = set(changes or dependencies)
    for node, parents in dependencies.items():
        if selected.intersection(parents):
            selected.add(node)
    return selected


def invalid():
    return DomainError("variant_parameters", "参数无效或没有变化。请核对参数类型与原值。", http_status=422)


def _fields(key, code):
    for name, value in params.parameters(code).items():
        yield dict(node=key, name=name, kind=type(value).__name__, value=json.dumps(value))


def _edit(node, step, fields, changes):
    try:
        values = params.parse_changes(node["code"], changes)
        updated = params.replace(node["code"], values)
    except ValueError as exc:
        raise invalid() from exc
    node["code"] = updated
    step["args"]["code"] = updated
    return [dict(node=node["id"], name=f["name"], before=f["value"], after=json.dumps(values[f["name"]]))
            for f in fields if f["name"] in values]


def _derive(prepared, changes):
    fields, edits = [], []
    for node, step in zip(prepared["plan"]["nodes"], prepared["steps"], strict=True):
        if "code" in node:
            choices = list(_fields(node["id"], node["code"]))
            fields.extend(choices)
            if node["id"] in changes:
                edits.extend(_edit(node, step, choices, changes[node["id"]]))
    if set(changes) != {row["node"] for row in edits}:
        raise invalid()
    return fields, edits


def prepare(project, source, trace, changes):
    generation = program_recovery.stop_generation()
    scripts = {row["id"] for row in trace["rows"] if row["tool"]=="sciauto_run_python"}
    if not changes.keys() <= scripts:
        raise invalid()
    revision = dag.workflow_revision(source)
    selected = affected(trace["dependencies"], changes)
    prepared = runs.prepare_branch(project, source, revision, trace["fileCheck"], trace, selected)
    prepared["stopGeneration"] = generation
    plan = prepared["plan"]
    plan["isolation"] = prepared["isolation"]
    plan["environment"] = runs.snapshot(plan["nodes"])
    plan["verifiedOutputs"] = prepared["outputs"]
    fields, plan["changes"] = _derive(prepared, changes)
    # Retain other editable owners on a partial preview, so a second edit can expand the branch.
    for key in plan["kept"]:
        if key in scripts:
            fields.extend(_fields(key, source["retryActions"][key]["args"]["code"]))
    plan["parameters"] = sorted(fields, key=lambda f:(f["node"],f["name"]))
    return prepared


def _observation(data, inputs):
    try:
        return comparison._measurement(comparison.parse_output(data), inputs)
    except (ValueError, KeyError, TypeError, ArithmeticError, RecursionError) as exc:
        raise runs.conflict("副本没有生成可验证的实验指标，未发布结果。") from exc


def measure(key, before, after, original, current):
    left, right = _observation(before, original), _observation(after, current)
    row = comparison._measurement_row(left["metric"], [left], [right])
    if not row.pop("reason"):
        return dict(row, node=key)


def live_inputs(inputs, derived):
    return {p: _sha(derived[p]) if p in derived else digest for p, digest in inputs.items()}


def _checked_nodes(project, prepared, after):
    executions = iter(prepared["executions"])
    rows = {row["id"]:row for row in prepared["trace"]["rows"]}
    for step in prepared["steps"]:
        if step["tool"] == "sciauto_run_python":
            original = rows[step["id"]]
            current = live_inputs(original["inputs"], after)
            receipt = next(executions, {})
            expected = experiment_snapshot._script_digest(step["args"], current, origin=project.path,
                                                           outputs=step["outputs"])
            if receipt.get("node") != step["id"] or receipt.get("inputSha256") != expected:
                raise runs.conflict("副本实际执行的脚本或输入与审批不一致，未发布结果。")
            yield original, current
    if any(True for _ in executions):
        raise runs.conflict("副本含审批之外的执行回执，未发布结果。")


def _sha(data):
    return sha256(data).hexdigest()


def _json(data):
    return json.dumps(data, allow_nan=False, ensure_ascii=False, separators=(",", ":")).encode()


def _step(node):
    item = {k: node[k] for k in ("id", "tool", "inputs", "outputs")}
    if "code" in node:
        item.update(codeSha256=_sha(node["code"].encode()), checkpointId=node["checkpointId"])
    return item


def _archive(identity, result, prepared, before, after):
    plan = prepared["plan"]
    files = {"before/"+p: data for p,data in before.items()}
    files.update({"after/"+p:data for p,data in after.items()})
    files["comparison.json"] = _json(result)
    manifest = dict(identity, format="sciauto.experiment-variant.v1", id=result["id"], createdAt=result["createdAt"],
                    sourceWorkflowId=plan["workflowId"], sourceWorkflowRevision=plan["workflowRevision"],
                    steps=[_step(n) for n in plan["nodes"]], changes=plan["changes"], kept=plan["kept"],
                    executions=prepared["executions"], inputs=prepared["inputs"],
                    environment=result["environment"], isolation=result["isolation"],
                    files={name:_sha(data) for name, data in files.items()}, comparisonSha256=dag_receipts.digest(result))
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w", zipfile.ZIP_DEFLATED) as archive:
        archive.writestr("manifest.json", _json(manifest))
        for name, data in files.items():
            archive.writestr(name, data)
    return buffer.getvalue()


def _elapsed(rows):
    times = [row.get("elapsedMs") for row in rows]
    if all(type(value) is int and value >= 0 for value in times) and sum(times) < 2**53:
        return sum(times)


def complete(project, identity, prepared, before, after):
    if not before or before.keys() != after.keys() or before.keys() != prepared["outputs"].keys():
        raise runs.conflict("缺少原件或副本输出，未发布结果。")
    metrics, previous = [], []
    for row, current in _checked_nodes(project, prepared, after):
        previous.append(row["runtime"])
        if not prepared["measurements"]:
            continue
        for path in row["outputs"]:
            score = measure(row["id"], before[path], after[path], row["inputs"], current)
            if score:
                metrics.append(dict(score, path=path))
    outputs = [dict(path=p, beforeSha256=_sha(before[p]), afterSha256=_sha(after[p])) for p in sorted(after)]
    result = dict(id=uuid4().hex, createdAt=datetime.now(timezone.utc).isoformat(),
                  changes=prepared["plan"]["changes"], outputs=outputs, metrics=metrics,
                  environment=prepared["plan"]["environment"], isolation=prepared["plan"]["isolation"],
                  cost=dict(originalMs=_elapsed(previous),variantMs=_elapsed(prepared["executions"])))
    bundle = _archive(identity, result, prepared, before, after)
    return dict(result,archiveSha256=_sha(bundle)), bundle
