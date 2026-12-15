"""Compile an immutable candidate with the complete saved package. Commit only the reviewed bytes."""
import base64
import json

import local_manuscript_package as packages
import local_manuscript_workspace as workspace
import local_paper_claims
import local_proposal_text
import local_research as research
import local_result_versions as versions
import local_update_preview as links
from workbench import dag_receipts, program_review
from workbench.workflow_recompute import conflict

MAX_BUILD = 24 << 20


def _selection(args, view):
    kind, rev, names = args.get("kind"), args.get("rev"), args.get("names")
    research.valid_kind(kind)
    if (type(rev) is not int or not isinstance(names,list) or not names or len(names)>64 or
            not all(isinstance(n,str) for n in names) or len(names)!=len(set(names))):
        raise conflict("请明确选择已保存稿件的待更新附件。")
    doc = next((d for d in view["manuscripts"] if d["kind"]==kind and d["rev"]==rev), None)
    if not doc:
        raise conflict("稿件版本或附件关联已变化，请刷新。")
    available = {a["name"]:a for a in doc["attachments"] if a["status"]=="update"}
    charts = {f["id"]:f for f in view["figures"] if f.get("adopted") and f["status"]=="update"}
    if any(n not in available or available[n]["id"] not in charts for n in names):
        raise conflict("请先采用对应的新图。冲突、手工编辑或来源不明确的附件须另行核对。")
    return kind,rev,{n:charts[available[n]["id"]] for n in names}


def _swap(kind, source, files, name, chart):
    """Only rewrite literal references inserted by the workbench. Never rewrite arbitrary prose."""
    issued = chart["adopted"]
    target = name
    if links._FILENAME.fullmatch(name):
        target = f"figure-{issued['id']}-{issued['version']}.svg"
        literal = f'#image("{name}")'
        # Workbench insertions occupy a complete line. Raw blocks and block comments
        # can make an otherwise identical line inert, so leave ambiguous source alone.
        if (kind != "typ" or target in files or source.count(name) != 1 or literal not in source.splitlines()
                or any(marker in source for marker in ("`", "/*", "*/"))
                or any(name in value for path,value in files.items() if path.lower().endswith(packages.TEXT[kind]))):
            raise conflict("图件文件名被其他位置引用，请在稿件编辑器中手动核对。")
        source = source.replace(literal, f'#image("{target}")')
    original = base64.b64decode(files[name],validate=True)
    if research.sha256(original).hexdigest() != chart["oldSha256"]:
        raise conflict("原附件内容已变更。")
    if target != name:
        files.pop(name)
    files[target] = chart["newSvg"]
    return source, dict(name=name,target=target,figureId=issued["id"],version=issued["version"],
                        originalId=chart["id"],originalVersion=chart["version"],
                        dataPath=chart["path"],dataSha256=issued["source"],
                        oldSha256=chart["oldSha256"],newSha256=issued["sha256"])


def _snapshot(db, desk, view, fingerprint, args):
    kind, rev, selected = _selection(args, view)
    doc = research.latest(db,desk.chat,kind)
    if doc["rev"] != rev:
        raise conflict("稿件已有更新版本。")
    if workspace.linked(db,desk,kind) or workspace.discover(desk,kind):
        raise conflict("稿件关联磁盘文件，请在稿件编辑器中核对，不会改写磁盘稿件。")
    source = doc["source"]
    package = packages.lookup(db,desk.chat,kind,rev)
    baseline = dag_receipts.digest([source,package])
    updates = []
    for name, chart in selected.items():
        source, change = _swap(kind,source,package["files"],name,chart)
        updates.append(change)
    packages.check_source(source,max_bytes=packages.source_limit(kind))
    package = packages.normalize(package,kind,max_text_bytes=packages.source_limit(kind))
    issue = local_proposal_text.validation(db,desk.chat,kind,source,package)
    if issue:
        raise conflict(issue["message"])
    candidate = dag_receipts.digest([kind,source,package])
    meta = dict(kind=kind,rev=rev,names=list(selected),updates=updates,versionId=view["versionId"],
                workflowId=view["workflowId"],workflowRevision=view["workflowRevision"],
                snapshotSha256=candidate,sourceChanged=source!=doc["source"])
    meta.update(resultId=view["resultId"],archiveSha256=view["archiveSha256"],
                claims=local_paper_claims.review(kind, source, package, selected.values()))
    ticket = dag_receipts.digest(["paper-snapshot-v1", fingerprint, baseline, meta])
    return meta, ticket, dict(source=source,package=package)


def _compile(kind, candidate):
    output = research.compile_snapshot(kind, candidate["source"], candidate["package"])
    if output.get("ok") is not True:
        issue = output.get("error") or {}
        message = issue.get("message") if isinstance(issue,dict) else str(issue)
        raise conflict("整篇编译未通过，原稿未改变。" + str(message or "请检查排版环境。")[:600])
    if len(json.dumps(output,ensure_ascii=False).encode()) > MAX_BUILD:
        raise conflict("编译结果超过预览容量，请使用稿件编辑器。")
    data = base64.b64decode(output["pdf"],validate=True)
    if not data.startswith(b"%PDF-") or b"%%EOF" not in data[-1024:]:
        raise conflict("排版程序未返回完整 PDF，原稿未改变。")
    return output, research.sha256(data).hexdigest()


def _save(db, desk, scope, args, meta, ticket, candidate, checks):
    claims = meta["claims"]
    if (claims["count"] or claims["partial"]) and args.get("claimsChecked") is not True:
        raise conflict("请核对论文数值、图注与表格后再确认保存。")
    try:
        bindings = local_paper_claims.bind(claims,meta["updates"],args.get("claimBindings",[]))
    except ValueError as exc:
        raise conflict("论文数值来源选择无效，请重新核对。") from exc
    sha = args.get("pdfSha256")
    rev = meta["rev"]
    provenance = dict(snapshotSha256=meta["snapshotSha256"],pdfSha256=sha,updates=meta["updates"],
                      versionId=meta["versionId"],baseRevision=rev,claims=claims,bindings=bindings,
                      claimsChecked=args.get("claimsChecked") is True,
                      resultId=meta["resultId"],archiveSha256=meta["archiveSha256"])
    return commit_review(db,desk,scope,args,meta,ticket,candidate,checks,provenance)


def commit_review(db, desk, scope, args, meta, ticket, candidate, checks, provenance):
    sha = args.get("pdfSha256")
    output = program_review.consume_once(args.get("reviewId"),dag_receipts.digest([ticket,sha]))
    if not output or research.sha256(base64.b64decode(output["pdf"],validate=True)).hexdigest()!=sha:
        raise conflict("编译预览已失效，请重新编译。")
    kind, rev = meta["kind"], meta["rev"]
    result = desk.save_in(db,kind,rev,candidate,False)
    if result["rev"] != rev+1 or result.get("workspace"):
        raise conflict("版本保存冲突，未写入新稿。")
    versions.retain_pdf(db, meta["versionId"], kind, rev+1, provenance, base64.b64decode(output["pdf"], validate=True))
    packages.store_build(db,(desk.chat,kind,rev+1),dict(output,figureUpdate=provenance))
    checks.verify(desk.project, scope)
    return dict(saved=dict(kind=kind,rev=rev+1,pdfSha256=sha,versionId=meta["versionId"]))


def request(desk, scope, key, args, context):
    saving = args["action"] == "workflow-recompute-paper-apply"
    with desk.transaction(saving) as db:
        desk.project.authorize(db,desk.lease,"write")
        view, fingerprint, _, checks = context(db,desk,scope,key)
        meta, ticket, candidate = _snapshot(db,desk,view,fingerprint,args)
        if saving:
            return _save(db,desk,scope,args,meta,ticket,candidate,checks)
    # No database writer or workflow lock is held during the actual typesetting run.
    output, sha = _compile(meta["kind"], candidate)
    with desk.transaction() as db:
        desk.project.authorize(db,desk.lease,"write")
        view, fingerprint, _, _ = context(db,desk,scope,key)
        if _snapshot(db,desk,view,fingerprint,args)[1] != ticket:
            raise conflict("编译期间数据、图件或稿件发生变化，请重新预览。")
    token = program_review._issue(dag_receipts.digest([ticket,sha]), payload=output)
    return dict(preview=dict(meta,pdf=output["pdf"],pdfSha256=sha,reviewId=token,engine=output.get("engine","")))
