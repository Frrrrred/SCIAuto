"""Versioned research designs. A reading lead, a located excerpt and a replicated run carry different evidence."""
from __future__ import annotations

import hashlib
import json
import re
from pathlib import Path

from sciauto import fs_atomic
from . import manuscript_io, metric_evidence, neighbour_matrix


def located_source(root, ref, paper_id=None, ctx=None):
    if isinstance(ref,dict) and ref.get("noteId") and ctx is not None:
        reopen=getattr(getattr(ctx,"host_project",None),"reopen_public_citation",None)
        if not reopen or not ctx.chat_id or not ctx.lease:return None
        try:
            reopened=reopen(ctx.lease,ctx.chat_id,ref["noteId"])
            passage=reopened["passage"]
            if (passage["doi"].casefold()!=str(paper_id).casefold() or passage["edition"]!=ref.get("edition")
                    or passage["anchor"]!=ref.get("anchor") or reopened["status"]=="来源待复核"
                    or str(passage["section"]).strip().casefold() in ("title","abstract","references")
                    or not ref.get("quote") or ref["quote"] not in passage["text"]):return None
            return dict(ref,kind="archived_article",pdfSha=reopened["pdfSha"],xmlSha=reopened["xmlSha"],section=passage["section"],page=passage["page"])
        except (ValueError,KeyError,OSError,PermissionError):return None
    if not isinstance(ref, dict) or not all(ref.get(k) for k in ("path","sha256","quote")):
        return None
    if paper_id and str(ref.get("paperId","")).casefold() != str(paper_id).casefold():
        return None
    try:
        _, rel, raw, _ = manuscript_io.preview(root, ref["path"], "research-excerpt")
        text = raw.decode("utf-8-sig")
    except (OSError, ValueError, UnicodeError):
        return None
    quote = ref["quote"]
    if not isinstance(quote,str) or not quote.strip() or hashlib.sha256(raw).hexdigest() != ref["sha256"]:
        return None
    start = text.find(quote)
    if start < 0 or text.find(quote,start+1) >= 0:
        return None
    if paper_id:
        # Plain text deposits must identify the article in its header and the cited body section.
        header = re.split(r"(?im)^\s*(?:abstract|introduction|methods?|references)\s*$",text,maxsplit=1)[0][:1200]
        identities=re.findall(r"(?im)^\s*(?:DOI|arXiv)\s*:\s*(\S+)\s*$",header)
        sections=re.findall(r"(?im)^\s*#*\s*(methods?|materials and methods|methodology|results|discussion|abstract|references)\s*$",text[:start])
        if ([i.casefold() for i in identities]!=[str(paper_id).casefold()] or not sections
                or sections[-1].casefold() in ("abstract","references")):return None
    return dict(ref,path=rel,kind="local_deposit",line=1+text.count("\n",0,start))


def evaluate(ctx, study):
    result = neighbour_matrix.build_neighbour_matrix(study,study.get("neighbours",[]),root=ctx.project_path,ctx=ctx)
    observations = []
    repeats = {}
    for ref in study.get("observations",[]):
        measured = metric_evidence.assessment(ctx,ref,"reproduction")
        observations.append(measured)
        if measured.get("resultMatch"):
            comparison=(measured["protocolSha"],tuple(sorted(measured["inputVersions"].items())))
            repeats.setdefault(comparison,set()).add(measured["run"])
    supported = any(len(runs)>=2 for runs in repeats.values())
    support = "replicated" if supported else "exploratory"
    gaps = [k for k in ("failureCondition","prediction","alternative","minimalExperiment") if not str(study.get(k) or "").strip()]
    if not any(r["verification"]=="verified" for r in result["closestNeighbours"]):
        gaps.append("nearest_source")
    if not located_source(ctx.project_path,study.get("ablation")):
        gaps.append("ablation")
    return dict(result,support=support,observations=observations,missing=gaps,contributionState="needs_evidence" if gaps else
                ("supported" if supported else "design_only"),study=study)


def contribution_inputs(out):
    rows=out["matrix"]
    def dependency(row):
        src=row.get("source") or {}
        return (row["id"],src.get("sha256") or src.get("xmlSha"),src.get("anchor"),src.get("quote"))
    study=out["study"]
    contributions=study.get("contributions") or [{"id":"primary"}]
    results={}
    for item in contributions:
        key=item["id"]
        if not isinstance(key,str) or not key.strip() or key in results:
            raise ValueError("贡献标识须非空且唯一")
        selected=item.get("nearest")
        evidence=[dependency(r) for r in (out["closestNeighbours"] if selected is None else rows) if selected is None or r["id"] in selected]
        ablation=study.get("ablation") or {}
        facts=dict(neighbours=evidence,ablation={k:ablation.get(k) for k in ("sha256","path","quote")},
                   experiment=study.get("minimalExperiment"),prediction=study.get("prediction"))
        fingerprint=hashlib.sha256(json.dumps(facts,sort_keys=True,ensure_ascii=False).encode()).hexdigest()
        present=bool(evidence) and all(line[1] for line in evidence) and (not selected or set(selected)=={line[0] for line in evidence})
        results[key]=dict(inputs=facts,version=fingerprint,state=out["contributionState"] if present else "needs_evidence")
    return results


def assess_dependencies(out, prior):
    results=contribution_inputs(out)
    for key,current in results.items():
        old=prior.get(key)
        if old and old["version"]!=current["version"]:
            current["previousVersion"]=old["version"]
            current["state"]="needs_revisit"
        elif old and old.get("state")=="needs_revisit":
            current["state"]="needs_revisit"
            current["previousVersion"]=old.get("previousVersion")
        # Revalidation explicitly cites the inputs evaluated by new replicated observations.
        confirmations=out["study"].get("revalidated",{})
        if (current["state"]=="needs_revisit" and out["contributionState"]=="supported"
                and confirmations.get(key)==current["version"] and current["inputs"]["neighbours"]):
            current["state"]="supported"
    out["contributions"]=results
    return out


def _history(path):
    records = fs_atomic.read_json_state(path, list)
    if not isinstance(records, list) or any(
        not isinstance(row, dict) or row.get("revision") != revision
        or not isinstance(row.get("study"), dict) or not isinstance(row.get("assessment"), dict)
        for revision, row in enumerate(records, 1)
    ):
        raise ValueError("研究设计历史或版本号无效，原文件已保留")
    return records


def operate(ctx, args):
    study=args.get("study") or {}
    ident=str(args.get("id") or study.get("id") or "")
    if not re.fullmatch(r"[A-Za-z0-9_-]{1,80}",ident):
        raise ValueError("研究记录需要稳定的字母、数字或短横线标识")
    path=Path(ctx.project_path)/".sciauto"/"studies"/(ident+".json")
    action=args.get("action","read")
    if action=="read":
        records=_history(path)
        if not records:
            return dict(ok=True,id=ident,revision=0,history=[],study=None)
        latest=records[-1]
        out=assess_dependencies(evaluate(ctx,latest["study"]),latest["assessment"].get("contributions",{}))
        return dict(out,revision=len(records),history=records)
    if action!="save":
        raise ValueError("未知研究记录操作")
    path.parent.mkdir(parents=True,exist_ok=True)
    with fs_atomic.cross_process_lock(path.with_suffix(".lock")):
        records=_history(path)
        if args.get("expectedRevision")!=len(records):
            raise ValueError("研究设计已修改，请重新读取")
        prior=records[-1]["assessment"].get("contributions",{}) if records else {}
        out=assess_dependencies(evaluate(ctx,study),prior)
        records.append(dict(revision=len(records)+1,study=study,assessment={k:v for k,v in out.items() if k!="study"}))
        ctx.guard()
        fs_atomic.atomic_write_json(path,records)
        return dict(out,revision=len(records),history=records)
