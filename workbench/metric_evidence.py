"""Resolve research judgments from project-owned records and frozen inputs."""
import hashlib
import json
import sqlite3
import zipfile
from contextlib import closing, nullcontext
from decimal import Decimal
from pathlib import Path

from . import goal_plan, manuscript_io, turns


IDENTITY = ("metric", "unit", "split", "datasetPath", "sample", "independentUnit", "uncertaintyRule")
COMPUTE = frozenset({"sciauto_run_python", "sciauto_run_r", "sciauto_run_command",
                     "sciauto_notebook_cell", "sciauto_persistent_notebook_cell"})


def compare_metric(spec, observation, purpose):
    if not all(isinstance(spec.get(k), str) and spec[k].strip()
               for k in (*IDENTITY, "thresholdSource", "baseline", "direction")):
        return {"status": "evidence_insufficient"}
    fields = (*IDENTITY, "baseline")
    if "baselineVersion" in spec or "baselineVersion" in observation:
        fields += ("baselineVersion",)
    missing = [key for key in fields if spec.get(key) in (None, "") or observation.get(key) in (None, "")]
    if "baselineVersion" in fields:
        versions = (spec.get("baselineVersion"), observation.get("baselineVersion"))
        if not all((isinstance(v,str) and v.strip()) or (type(v) is int and v >= 0) for v in versions):
            missing = list(dict.fromkeys([*missing, "baselineVersion"]))
    if missing:
        return {"status": "evidence_insufficient", "missingFields": missing, "thresholdSource": spec["thresholdSource"]}
    differences = [k for k in fields if observation[k] != spec[k]]
    if differences:
        return {"status": "incomparable", "differences": differences,
                "expectedFields": {k: spec[k] for k in differences},
                "observedFields": {k: observation.get(k) for k in differences},
                "thresholdSource": spec["thresholdSource"]}
    numbers = (spec.get("expected"), spec.get("tolerance"), observation.get("value"))
    if not all(type(n) in (int, float) and Decimal(str(n)).is_finite() for n in numbers):
        return {"status": "executed_unassessed"}
    target, tol, value = map(lambda n: Decimal(str(n)), numbers)
    rule = spec.get("continueRule") if purpose == "pilot" else "within"
    if tol < 0 or spec["direction"] not in ("higher", "lower") or rule not in ("within","at_least","at_most"):
        return {"status": "evidence_insufficient"}
    delta = value - target
    passed = {"within": abs(delta) <= tol, "at_least": delta >= -tol, "at_most": delta <= tol}[rule]
    return dict(status="metric_match" if passed else "metric_mismatch", resultMatch=passed, delta=str(delta),
                expected=numbers[0], tolerance=numbers[1], observed=numbers[2], direction=spec["direction"],
                unit=spec["unit"], thresholdSource=spec["thresholdSource"], decision="continue" if passed else "stop")


def scoped_goal(db, lease, chat, run):
    grant = db.execute("SELECT role,generation FROM grants WHERE sid=?", (lease.sid,)).fetchone()
    project = db.execute("SELECT id FROM project").fetchone()
    if not grant or tuple(grant) != (lease.role, lease.generation) or not project or project[0] != lease.project:
        raise PermissionError("工程授权已改变")
    seen = set()
    while chat and chat not in seen:
        seen.add(chat)
        if not db.execute("SELECT 1 FROM chats WHERE id=? AND actor=?", (chat, lease.sid)).fetchone():
            break
        if turns.exists(db, "research_goals"):
            row = db.execute("SELECT state FROM research_goals WHERE id=? AND chat=? AND actor=? AND generation=?",
                             (run, chat, lease.sid, lease.generation)).fetchone()
            if row:
                return goal_plan.load_goal_state(row[0])
        source = db.execute("SELECT source FROM clean_handoffs WHERE chat=?", (chat,)).fetchone() if turns.exists(db, "clean_handoffs") else None
        chat = source[0] if source else None
    raise PermissionError("当前会话未获该运行权限")


def frozen_protocol(ctx,ref):
    if not isinstance(ref,dict) or not ref.get("run") or not getattr(ctx,"lease",None):
        return False
    ctx.guard()
    bound=getattr(ctx,"bound_db",None)
    path=Path(ctx.project_path)/".sciauto/project.sqlite3"
    with (nullcontext(bound) if bound is not None else closing(sqlite3.connect(path.resolve().as_uri()+"?mode=ro",uri=True))) as db:
        state=scoped_goal(db,ctx.lease,ctx.chat_id,ref["run"])
        match=any(r.get("path")==ref.get("path") and r.get("sha")==ref.get("sha256") for r in state.get("inputs",[]))
    ctx.guard()
    return match


def assessment(ctx, ref, purpose, *, target=None):
    if not isinstance(ref, dict) or not ref.get("run"):
        return {"status": "evidence_insufficient", "resultMatch": False}
    if not getattr(ctx, "lease", None):
        raise PermissionError("读取运行回执需要有效的项目授权")
    ctx.guard()
    root = Path(ctx.project_path)
    bound = getattr(ctx, "bound_db", None)
    with (nullcontext(bound) if bound is not None else closing(sqlite3.connect(
            (root/".sciauto/project.sqlite3").resolve().as_uri()+"?mode=ro", uri=True))) as db:
        state = scoped_goal(db, ctx.lease, ctx.chat_id, ref["run"])
        result = assess_record(root, state, ref, purpose, getattr(ctx, "read_staged", None), target=target)
        scoped_goal(db, ctx.lease, ctx.chat_id, ref["run"])
    ctx.guard()
    return result


def assess_record(root, state, ref, purpose, staged=None, *, target=None):
    sid, call = ref.get("step"), ref.get("call")
    inputs = {i["path"]: i["sha"] for i in state.get("inputs", [])}
    details = [e["detail"] for e in state.get("events", []) if e["kind"]=="工具" and e["detail"].get("id")==sid]
    output = state.get("contractArtifacts", {}).get(ref.get("measurement")) or {}
    detail = details[-1] if details else {}
    if purpose == "reproduction":
        from . import research_contracts
        bundle = state.get("outputs", {}).get("evidenceBundle") or {}
        if state.get("status") != "complete" or not bundle.get("runEvidenceDigest"):
            return {"status":"evidence_insufficient"}
        path,_ = manuscript_io.check_path(root, bundle["path"], write=False)
        if not research_contracts.verify_evidence_bundle(path, expected_run_digest=bundle["runEvidenceDigest"])["ok"]:
            return {"status":"evidence_stale"}
        with zipfile.ZipFile(path) as archive:
            record=json.loads(archive.read("manifest.json"))["runRecord"]
        if record.get("run")!=state["id"]:
            return {"status":"evidence_stale"}
        matches=[r for r in record.get("executions",[]) if r.get("step")==sid and r.get("call")==call]
        if len(matches)!=1:
            return {"status":"evidence_insufficient"}
        signed=matches[0]
        detail={**signed,"executionInputs":signed.get("inputs")}
        output=next((r for r in signed.get("outputs",[]) if r.get("path")==ref.get("measurement")),{})
    if (not sid or not call or sid not in state.get("done",[]) or detail.get("call")!=call or detail.get("tool") not in COMPUTE
            or detail.get("result",{}).get("ok") is not True or detail["result"].get("exitCode")!=0):
        return {"status":"evidence_insufficient"}
    if not inputs or inputs!=detail.get("executionInputs") or state.get("nodeStates",{}).get(sid) in ("stale","failed"):
        return {"status":"evidence_stale"}
    protocol = ref.get("protocol")
    if protocol not in inputs or (output.get("run"),output.get("step"),output.get("call"))!=(state["id"],sid,call):
        return {"status":"executed_unassessed"}
    docs = {}
    for name, expected in [*inputs.items(), (output["path"],output["sha"])]:
        try:
            if name in (protocol,output["path"]):
                raw = staged(name) if staged else None
                if raw is None:
                    raw = manuscript_io.preview(root,name,"research-evidence")[2]
                digest=hashlib.sha256(raw).hexdigest()
                if digest==expected:
                    docs[name]=json.loads(raw)
            else:
                from .researchflow_evidence import inspect_file
                digest=inspect_file(root,name,read_staged=staged)["sha"]
        except (FileNotFoundError, OSError, UnicodeError, ValueError):
            return {"status":"evidence_insufficient"}
        if digest!=expected:
            return {"status":"evidence_stale","path":name}
    if purpose=="reproduction" and target is not None:
        from .academic_closures import _matches_reproduction
        if not target.strip() or not _matches_reproduction(root,target,signed):
            return {"status":"incomparable","differences":["target_command"]}
    spec,obs=docs[protocol],docs[output["path"]]
    if not isinstance(spec,dict) or not isinstance(obs,dict) or spec.get("datasetPath") not in inputs:
        return {"status":"executed_unassessed"}
    return {**compare_metric(spec,obs,purpose),"run":state["id"],"step":sid,"call":call,
            "inputVersions":inputs,"observationSha":output["sha"],"protocolSha":inputs[protocol]}
