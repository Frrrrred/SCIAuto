"""Read-only candidate selection, declaration review and historical citations."""
from collections import Counter
import json

from sciauto.contracts import DomainError
from workbench import dag_executor as dag, dag_receipts, experiment_comparison, turns
import local_experiment_recipe as recipe
import local_experiment_store as store


_PYTHON = "sciauto_run_python"
_RUNTIME = {"launcherStamp", "launcherPathSha256", "timeoutSec", "version", "environmentSha256"}


def require_unused(db, project, draft):
    if turns.exists(db, "dag_operations") and db.execute(
            "SELECT 1 FROM dag_operations WHERE wf=? LIMIT 1", (draft["id"],)).fetchone():
        raise DomainError("experiment_started", "流程已有执行记录，请核对原流程。", http_status=409)
    recipe.require_draft(project, draft)


def _candidate(draft, record):
    snap = record["snapshot"]
    if snap["status"] == "verified" and snap["reusable"] is True:
        match = recipe.match(draft, snap)
        if match:
            return dict(versionId=record["id"], workflowId=snap["workflowId"], match=match,
                        createdAt=record["createdAt"])


def candidates(db, scope, draft, args):
    # One bounded history page. No raw declarations, metrics or file reads on historical projects.
    page = store.page(db, scope, args.get("offset", 0), project_record=lambda record: _candidate(draft, record))
    page["scanned"] = len(page["items"])
    page["items"] = [item for item in page["items"] if item]
    return dict(page, workflowId=draft["id"], workflowRevision=args["workflowRevision"])


def reference(record, *, details=False):
    snap = record["snapshot"]
    outputs = []
    lines = ["SCIAuto 已核验本地结果引用（仅限声明的输入、输出与执行回执，未独立复现或核验当前依赖包）",
             "实验版本 "+record["id"], "流程 "+snap["workflowId"], "流程修订 "+snap["workflowRevision"]]
    for node in snap["nodes"]:
        role = "计算输出" if node["tool"] == "sciauto_run_python" else "辅助写入"
        for path, sha in node["outputs"].items():
            item = dict(path=path, sha256=sha)
            if details:
                item.update(node=node["id"], role="compute" if node["tool"] == _PYTHON else "write")
            outputs.append(item)
            lines.append(f'{role} {node["id"]} · {json.dumps(path, ensure_ascii=False)}  SHA-256 {sha}')
    return dict(versionId=record["id"], reference="\n".join(lines), outputs=outputs)


def _metric(obs):
    bindings = obs["bindings"]
    return dict(node=obs["node"], metric=obs["metric"], unit=obs["unit"],
                datasetSha256=bindings["datasetSha256"], sampleSha256=bindings["sample"],
                splitSha256=bindings["split"], sourceSha256=obs["sourceSha256"])


def _coverage(computations, metrics):
    # An output with no validated measurement cannot borrow another output's sample identity.
    if not metrics or any("issue" in obs for obs in metrics):
        return False
    outputs = Counter((node["id"], sha) for node in computations for sha in node["outputs"].values())
    return outputs == Counter((obs["node"], obs["sourceSha256"]) for obs in metrics)


def _cost(rows):
    times = [row["runtime"].get("elapsedMs") for row in rows if row["tool"] == _PYTHON]
    # Sum of recorded Python durations only. Missing or unsafe numbers never become zero.
    known = all(type(t) is int and t >= 0 for t in times)
    elapsed = sum(times) if known and sum(times) < 2**53 else None
    return dict(computations=len(times), historicalMs=elapsed)


def _ordered(draft, trace):
    # File hand-offs observed in one execution must be guaranteed by explicit ordering in this plan.
    tasks = draft["tasks"]
    for key, edges in trace["incoming"].items():
        ancestors = set()
        pending = list(tasks[key]["after"])
        while pending:
            parent = pending.pop()
            if parent not in ancestors:
                ancestors.add(parent)
                pending.extend(tasks[parent]["after"])
        if any(edge["files"] and edge["node"] not in ancestors for edge in edges):
            return False
    return True


def _runtime_complete(computations, rows):
    if not all(_RUNTIME <= node["runtime"].keys() for node in computations):
        return False
    scripts = [row["runtime"].get("inputSha256") for row in rows if row["tool"] == _PYTHON]
    return len(scripts) == len(computations) and all(map(experiment_comparison.is_digest, scripts))


def _proof(draft, saved, trace):
    if not _ordered(draft, trace):
        return "unverified", ["dependencies"]
    computations = [n for n in saved["nodes"] if n["tool"] == _PYTHON]
    if not _runtime_complete(computations, trace["rows"]):
        return "unverified", ["runtime"]
    if not _coverage(computations, saved["metrics"]):
        return "unverified", ["coverage"]
    return "eligible", []


def _decision(draft, saved, live, source, trace):
    if live["status"] == "changed":
        roles = {"runtime" if item["role"] == "environment" else "upstream" for item in live["changes"]}
        return "changed", sorted(roles)
    if not live["reusable"] or not saved["reusable"]:
        return "unverified", ["evidence"]
    reasons = recipe.differences(draft, source, saved)
    if reasons:
        return "different", reasons
    return _proof(draft, saved, trace)


def assess(draft, record, live, source, trace):
    saved = record["snapshot"]
    status, reasons = _decision(draft, saved, live, source, trace)
    result = dict(workflowId=draft["id"], workflowRevision=dag.workflow_revision(draft), versionId=record["id"],
                  status=status, reasons=reasons, reviewId=None, sourceWorkflowRevision=None, metrics=[], outputs=[],
                  cost=dict(computations=0, historicalMs=None))
    if status == "eligible":
        result.update(sourceWorkflowRevision=saved["workflowRevision"], metrics=[_metric(obs) for obs in saved["metrics"]],
                      outputs=reference(record, details=True)["outputs"],
                      cost=_cost(trace["rows"]))
        # This digest binds the displayed evidence. It is never an execution approval.
        result["reviewId"] = dag_receipts.digest(["experiment-reference-v1", result])
    return result


def cite(reply, args, record):
    if reply["status"] != "eligible" or reply["reviewId"] != args["reviewId"]:
        raise DomainError("experiment_review_changed", "草稿、来源或证据已变化，请重新核对后再引用。", http_status=409)
    lines = [reference(record)["reference"], "仅引用原实验范围，不代表新运行或独立复现",
             "待审流程 "+reply["workflowId"]+" "+reply["workflowRevision"]]
    for metric in reply["metrics"]:
        lines.append(("{node} · {metric} ({unit})  数据 {datasetSha256}  划分 {splitSha256}"
                      "  样本 {sampleSha256}  来源 {sourceSha256}").format(**metric))
    return dict(reply, reference="\n".join(lines))
