"""Host observations used by ResearchFlow goals and independent review requests."""
import hashlib
import os
import sqlite3
from contextlib import closing, contextmanager
from pathlib import Path
from . import agent_tools
from .tool_capabilities import check


def inspect_file(root, name, *, preview=False, read_staged=None):
    check("sciauto_specialist_review", root)
    file, rel = agent_tools.resolve_workspace_path(root, name)
    raw = read_staged(rel) if read_staged else None
    if raw is not None:
        return _description(rel, hashlib.sha256(raw).hexdigest(), len(raw), raw[:2048], preview)
    if not file.is_file() or file.stat().st_nlink != 1:
        raise ValueError("缺失或不可读取的工程文件：" + rel)
    if any((p / ".sciauto").exists() for p in file.parents if p != Path(root) and Path(root) in p.parents):
        raise ValueError("输入属于另一个科研工程：" + rel)
    digest = hashlib.sha256()
    first = b""
    with file.open("rb") as src:
        start = os.fstat(src.fileno())
        for chunk in iter(lambda: src.read(1024 * 1024), b""):
            if preview and not first:
                first = chunk[:2048]
            digest.update(chunk)
        end = file.stat()
    if (start.st_ino, start.st_size, start.st_mtime_ns) != (end.st_ino, end.st_size, end.st_mtime_ns):
        raise ValueError("读取期间输入版本改变：" + rel)
    return _description(rel, digest.hexdigest(), start.st_size, first, preview)


def _description(rel, sha, size, first, preview):
    row = {"path": rel, "sha": sha, "bytes": size}
    if preview:
        try:
            if b"\0" in first: raise UnicodeError
            text = first.decode("utf-8-sig")
            encoding = "utf-8"
        except UnicodeError:
            text, encoding = first.hex(), "hex"
        row.update(preview=text, encoding=encoding, previewBytes=len(first))
    return row


def versions(state):
    return {r["path"]:r["sha"] for r in [*state["inputs"], *state.get("contractArtifacts", {}).values()]}


def tool_receipt(state, step, call, ctx, result):
    if result.get("ok") is False or result.get("error"):
        return
    artifacts = state.setdefault("contractArtifacts", {})
    for change in ctx.file_changes:
        rel = change["path"]
        if rel in {r["path"] for r in state["inputs"]}:
            state.setdefault("inputChanges",{}).setdefault(rel,[]).append(
                {"change":change["id"],"old":change["oldsha"],"new":change["newsha"],"step":step["id"]})
        artifacts[rel] = {"path":rel, "sha":change["newsha"], "step":step["id"], "call":call, "run":state["id"],"tool":step["tool"]}


def current_input(state,item):
    digest = item["sha"]
    for edge in state.get("inputChanges",{}).get(item["path"],[]):
        if edge["old"] != digest:
            raise ValueError("输入变更历史不连续：" + item["path"])
        digest = edge["new"]
    return digest


@contextmanager
def original_stream(root, item):
    check("sciauto_export_repro_bundle",root)
    database = (Path(root)/".sciauto/project.sqlite3").resolve()
    with closing(sqlite3.connect(database.as_uri()+"?mode=ro",uri=True)) as db:
        row = db.execute("SELECT rowid FROM session_file_changes WHERE id=? AND path=? AND oldsha=?",
                         (item["change"],item["path"],item["sha"])).fetchone()
        if row is None:
            raise ValueError("缺少原始输入版本：" + item["path"])
        with db.blobopen("session_file_changes","before",row[0],readonly=True) as source:
            yield source


def review_record(state, spec, evidence):
    required = versions(state)
    reviews = {}
    history = []
    executions = []
    idea = None
    for event in state["events"]:
        detail = event["detail"]
        if event["kind"] == "工具" and detail.get("tool")=="sciauto_specialist_review":
            history.append({"step":detail["id"],"call":detail.get("call"),"results":detail["result"].get("results",[]),
                            "error":detail["result"].get("error"),"matrix":detail["result"].get("consensusMatrix",{})})
        if event["kind"] != "工具" or detail.get("id") not in evidence:
            continue
        result = detail["result"]
        generated = [r for r in state.get("contractArtifacts",{}).values() if r["step"] == detail["id"] and r["call"] == detail.get("call")]
        if generated and detail.get("executionInputs") == {r["path"]:current_input(state,r) for r in state["inputs"]} and detail["tool"] in ("sciauto_run_python","sciauto_run_command","sciauto_run_r","sciauto_notebook_cell","sciauto_persistent_notebook_cell") and result.get("ok") and result.get("exitCode",0) == 0:
            executions.append({"step":detail["id"],"call":detail["call"],"tool":detail["tool"],
                               "args":detail.get("args",{}),"inputs":detail["executionInputs"],"outputs":generated,"result":result})
        if detail["tool"] == "sciauto_idea_challenger" and result.get("ok") and result.get("designStatus")=="design_ready":
            idea = {"step":detail["id"], "reportPath":result["reportPath"], "mve":result["mve"], "verdict":result["verdict"]}
        if detail["tool"] != "sciauto_specialist_review":
            continue
        for row in result.get("results", []):
            if (row.get("ok") and row.get("readOnlyDb") and row.get("evidencePolicyPassed")
                and row.get("summary") and row.get("delegateId") and row.get("inputVersions") == required):
                reviews[row["specialistId"]] = row
    missing = [k for k in spec["reviewers"] if k not in reviews]
    if missing:
        raise ValueError("当前输入与交付文件版本缺少独立评审：" + ", ".join(missing))
    if spec["id"] == "workflow" and not idea:
        raise ValueError("缺少本轮选题反证与 MVE 设计回执")
    if spec["id"] in ("workflow","experiment","reproduction") and not executions:
        raise ValueError("本契约缺少成功的宿主计算运行回执")
    citations = {}
    unresolved = {}
    for event in state["events"]:
        detail = event["detail"]
        if event["kind"] != "工具" or detail["tool"] != "sciauto_verify_references":
            continue
        result = detail["result"]
        key = result.get("sourcePath") or result.get("sourceSha") or detail.get("args",{}).get("bib_path","inline")
        if key in required and result.get("sourceSha") != required[key]:
            continue
        from .citation_audit import complete
        passed = complete(result)
        if passed:
            unresolved.pop(key,None)
            citations[key]=result
        else:
            unresolved[key]=True
            citations.pop(key,None)
    bibliographies = {p for p in required if p.lower().endswith(".bib")}
    if unresolved or (spec["id"] in ("literature","manuscript","workflow","release") and bibliographies-citations.keys()):
        raise ValueError("缺少当前版本的完整引文核验："+"、".join(sorted(set(unresolved)|(bibliographies-citations.keys()))))
    return {"citations":citations,"reviewHistory":history,"executions":executions,"reviews": list(reviews.values()), "idea":idea}


def run_record(root, state, evidence, final_report, review, *, read_staged=None):
    rows = []
    original_inputs = []
    for item in state["inputs"]:
        edges = state.get("inputChanges",{}).get(item["path"],[])
        if edges:
            original_inputs.append({**item,"archivePath":"inputs/"+item["sha"]+"/"+item["path"],"change":edges[0]["change"]})
        else:
            rows.append(inspect_file(root,item["path"],read_staged=read_staged))
            if rows[-1]["sha"] != item["sha"]:
                raise ValueError("已绑定输入发生变更：" + item["path"])
    for item in [*state["contractArtifacts"].values(), final_report]:
        ref = inspect_file(root,item["path"],read_staged=read_staged)
        if ref["sha"] != item["sha"]:
            raise ValueError("已绑定文件发生变更：" + item["path"])
        if ref not in rows:
            rows.append(ref)
    return {"run":state["id"], "contract":state["spec"]["contract"], "objective":state["objective"],
            "inputs":state["inputs"], "artifacts":list(state["contractArtifacts"].values()),
            "inputChanges":state.get("inputChanges",{}),"steps":list(evidence), "required":rows+original_inputs, "report":final_report, **review}
