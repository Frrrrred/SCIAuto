"""Confirm one or more saved numerical links and keep a reversible, compiled revision."""
import base64
import json

import local_claim_edits as edits
import local_claim_links as links
import local_manuscript_package as packages
import local_manuscript_workspace as workspace
import local_paper_update as papers
import local_proposal_text as text
import local_research as research
import local_research_impact as impact
import local_workflow_publication as publication
from workbench import dag_receipts, program_review, turns
from workbench.workflow_recompute import conflict


def _attachments(db, scope, key, proof, kind, rev):
    figures = []
    for update in proof["updates"]:
        ref = dict(id=update["originalId"],version=update["originalVersion"],
                   path=update["dataPath"],newSha256=update["newSha256"])
        chart = publication._existing(db,scope[0],key,ref)
        if not chart or chart["id"]!=update["figureId"] or chart["version"]!=update["version"]:
            raise conflict("图件已变化，请重新核对。")
        figures.append(dict(id=chart["id"],version=chart["version"],path=ref["path"]))
    docs,partial = impact._manuscripts(db,scope[0],list({f["id"]:f for f in figures}.values()),only_kind=kind)
    doc = next((d for d in docs if d["kind"]==kind and d["rev"]==rev),None)
    if partial or not doc:
        raise conflict("无法完整核验当前稿件及图件，请先核对附件。")
    return doc,{(f["id"],f["path"]) for f in figures}


def _load(db, desk, scope, key, kind, rev):
    research.valid_kind(kind)
    if type(rev) is not int or rev<1 or not turns.exists(db,"workflow_reviewed_papers"):
        raise conflict("请选择已保存、已关联来源的审阅稿。")
    if workspace.linked(db,desk,kind) or workspace.discover(desk,kind):
        raise conflict("关联磁盘的稿件请在编辑器中修订，磁盘文件不会被改写。")
    if research.latest(db,desk.chat,kind)["rev"]!=rev:
        raise conflict("稿件已有更新版本，请重新核对科研成果。")
    archive = {}
    _,_,checks = publication._current(db,desk,scope,key,archive=archive)
    review = links._review(db,scope,dict(kind=kind,rev=rev))
    if not review or review[0]["id"]!=key or not review[1]["bindings"]:
        raise conflict("稿件与所选采用版本不符。")
    doc,figures = _attachments(db,scope,key,review[1],kind,rev)
    return links.resolve(db,scope,doc,figures,None,archive,review),checks


def _state(proof, rev):
    return proof.get("revisionEdit",dict(origin=rev,selected=[],undoRev=None,undoIndices=[]))


def _options(scope, kind, rev, material):
    proof = material.proof
    state = _state(proof,rev)
    items = edits.options(kind,*material.current,material.rows)
    return dict(workflowId=scope[1],workflowRevision=scope[2],kind=kind,rev=rev,
                versionId=proof["versionId"],resultId=proof["resultId"],
                beforePdfSha256=proof["pdfSha256"],snapshotSha256=proof["snapshotSha256"],
                items=items,undoRev=state["undoRev"],undoIndices=state["undoIndices"])


def _undo(db, scope, options, current):
    target = current["undoRev"]
    if type(target) is not int or not current["origin"]<=target<options["rev"]:
        raise conflict("没有可以撤销的修订。")
    doc = dict(kind=options["kind"],rev=target)
    record,proof,_ = links._review(db,scope,doc)
    old = _state(proof,target)
    selected = sorted(set(current["selected"])-set(current["undoIndices"]))
    if (record["id"]!=options["versionId"] or old["origin"]!=current["origin"] or
            old["selected"]!=selected or not current["undoIndices"]):
        raise conflict("上一稿的来源已变化，无法撤销。")
    links._snapshot(db,scope[0],doc,proof,latest=False)
    return old,current["undoIndices"],proof["snapshotSha256"]


def _selection(db, scope, args, options, current):
    indices = args.get("indices")
    if args.get("snapshotSha256")!=options["snapshotSha256"]:
        raise conflict("稿件内容变化，请重新核对。")
    if args.get("mode")=="undo" and indices==[]:
        return _undo(db,scope,options,current)
    if args.get("mode")!="correct" or not indices or not edits.ordered(indices,len(options["items"])):
        raise conflict("请逐项选择已核对的数字。")
    if set(current["selected"]).intersection(indices):
        raise conflict("所选数字已修订，请重新核对。")
    if any(options["items"][i]["manualReason"] for i in indices):
        raise conflict("疑似代码或复合表达式，请在稿件编辑器中手动核对。")
    updated = dict(origin=current["origin"],selected=sorted(current["selected"]+indices),
                   undoRev=options["rev"],undoIndices=indices)
    return updated,indices,None


def _change(row, undo):
    return dict(file=row["file"],line=row["line"],column=row["column"],before=row["literal"],
                after=row["original"] if undo else row["after"])


def _candidate(db, scope, args, options, material):
    kind,rev = options["kind"],options["rev"]
    current = _state(material.proof,rev)
    state,indices,expected = _selection(db,scope,args,options,current)
    source,package,bound = edits.rebuild(kind,material.original,state["selected"])
    packages.check_source(source,max_bytes=packages.source_limit(kind))
    package = packages.normalize(package,kind,max_text_bytes=packages.source_limit(kind))
    if len(json.dumps(package,ensure_ascii=False).encode())>min(links.MAX_SNAPSHOT, impact.MAX_BYTES):
        raise conflict("修改后的稿件超过可核验容量，未保存。")
    issue = text.validation(db,scope[0],kind,source,package)
    if issue:
        raise conflict(issue["message"])
    sha = dag_receipts.digest([kind,source,package])
    if sha==options["snapshotSha256"] or expected and sha!=expected:
        raise conflict("无法还原所选修订，原稿未改变。")
    changes = [_change(options["items"][i],args["mode"]=="undo") for i in indices]
    meta = {k:v for k,v in options.items() if k not in ("items","undoRev","undoIndices")}
    meta.update(mode=args["mode"],indices=args["indices"],changes=changes,snapshotSha256=sha)
    proof = dict(material.proof,baseRevision=rev,snapshotSha256=sha,revisionEdit=state,bindings=bound)
    return dict(source=source,package=package),meta,proof


def _prepare(db, desk, scope, key, args):
    desk.project.authorize(db,desk.lease,"write")
    kind,rev = args.get("kind"),args.get("rev")
    material,checks = _load(db,desk,scope,key,kind,rev)
    options = _options(scope,kind,rev,material)
    if args["action"].endswith("-options"):
        return dict(options=options)
    candidate,meta,proof = _candidate(db,scope,args,options,material)
    ticket = dag_receipts.digest(["claim-revision-v1",desk.project.id,desk.project.key,desk.lease.sid,
                                  desk.lease.generation,scope,material.proof,meta,proof])
    return candidate,meta,proof,ticket,checks,material.pdf


def _save(db, desk, scope, args, prepared):
    candidate,meta,proof,ticket,checks,_ = prepared
    if args.get("claimsChecked") is not True:
        raise conflict("请核对数值修订与整篇排版后再确认。")
    proof["pdfSha256"] = args.get("pdfSha256")
    if len(json.dumps(proof,ensure_ascii=False).encode())>links.MAX_PROOF:
        raise conflict("修订证据超过归档容量，未保存。")
    response = papers.commit_review(db,desk,scope,args,meta,ticket,candidate,checks,proof)
    # Verify the persisted revision through the same read path used for the next edit.
    # A new file identity or an unreadable package must roll back the entire transaction.
    saved,_ = _load(db,desk,scope,meta["versionId"],meta["kind"],meta["rev"]+1)
    if saved.proof!=proof:
        raise conflict("修订稿未通过来源复核，原稿保留。")
    return response


def request(desk, scope, key, args):
    saving = args["action"].endswith("-apply")
    with desk.transaction(saving) as db:
        ready = _prepare(db,desk,scope,key,args)
        if saving:
            return _save(db,desk,scope,args,ready)
        if args["action"].endswith("-options"):
            return ready
    candidate,meta,_,ticket,_,pdf = ready
    output,sha = papers._compile(meta["kind"],candidate)
    with desk.transaction() as db:
        if _prepare(db,desk,scope,key,args)[3]!=ticket:
            raise conflict("编译期间稿件或来源已变化，请重新预览。")
    token = program_review._issue(dag_receipts.digest([ticket,sha]),payload=output)
    return dict(preview=dict(meta,beforePdf=base64.b64encode(pdf).decode("ascii"),pdf=output["pdf"],
                             pdfSha256=sha,reviewId=token,engine=output.get("engine","")))
