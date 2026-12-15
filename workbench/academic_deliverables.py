"""Academic deliverables suite: ResearchDesk literature ingest + deduplication + SyncTeX line map, nature-ref-verifier field audit, humanizer with factual-token lock, editable Paper2PPT (.pptx), and Paper-to-Patent (.docx)."""
from contextlib import closing
from datetime import datetime, timezone
import hashlib
import html
import json
from pathlib import Path
import re
import sqlite3
import subprocess
import sys
import unicodedata
from urllib.parse import quote, urlencode
import zipfile

from . import agent_tools

TOOLPACK = "researchflow_suite"

LABELS = {
    "sciauto_literature_ingest": "文献去重入库 ResearchDesk 与文稿引文对齐",
    "sciauto_verify_references": "逐条核验参考文献与 DOI 真伪 (nature-ref-verifier)",
    "sciauto_humanize_prose": "学术文本去 AI 味润色并锁定事实数值 (humanizer)",
    "sciauto_export_ppt": "生成对象级可编辑学术汇报课件 (.pptx)",
    "sciauto_export_patent": "生成中国发明专利技术交底书与权利要求草案 (.docx)",
    "sciauto_zotero_sync": "同步本机 Zotero 文献库检索与 BibTeX 导出",
    "sciauto_peer_review_response": "生成审稿意见逐点回复与正文字句一致性核查 (nature-response)",
    "sciauto_publication_figure_kit": "调用数模/Nature 图表模板与多面板排版字数审计",
    "sciauto_biomed_registry_query": "受控检索 PubMed / ClinicalTrials / bioRxiv / openFDA",
}


_obj_schema = agent_tools._obj_schema
_s, _i, _n, _b, _arr, _sub_obj = agent_tools._s, agent_tools._i, agent_tools._n, agent_tools._b, agent_tools._arr, agent_tools._sub_obj
_SRC_PAPER_DESC = "Selected workspace paper. Reads its current bytes and records citations to pages or lines."
_SRC_SHA_DESC = "Expected SHA-256 of the selected paper, if version-bound."

SCHEMAS = [
    _obj_schema("sciauto_literature_ingest",
                "Deduplicate and ingest papers (preprint + journal editions merged by DOI/normalized title) into the project's ResearchDesk SQLite library & references.bib, check missing manuscript citations, and build a section/line SyncTeX navigation map.",
                {"papers": _arr(_sub_obj({"key": _s(), "title": _s(), "authors": _arr(_s()), "year": _i(), "doi": _s(), "arxivId": _s(), "abstract": _s()}, ("title",))),
                 "bib_path": _s(), "manuscript_path": _s()}, required=("papers",)),
    _obj_schema("sciauto_verify_references",
                "Compare DOI, title, ordered authors, year, venue, volume, issue and page/article number against the returned Crossref or OpenAlex record. Report missing and conflicting fields with evidence.",
                {"bib_path": _s("Workspace-relative .bib file path."), "bibtex": _s("Optional inline BibTeX text."), "expected_sha": _s("Expected digest of the selected BibTeX file.")}),
    _obj_schema("sciauto_humanize_prose",
                "Edit Chinese or English filler phrases while checking protected spans, ordered quantities, citations and scientific qualifications. Preview before updating a workspace file.",
                {"text": _s("Input prose text."), "path": _s("Optional workspace manuscript path to read/save."),
                 "expected_sha": _s("Expected SHA-256 of the original manuscript bytes."),
                 "preview": _s("Version returned by preview mode; required to write a file."),
                 "mode": _s("'rewrite' updates the file, 'preview' returns revised text, 'audit' lists proposed changes.", enum=["rewrite", "audit", "preview"]),
                 "acknowledge_evidence_gaps": {"type": "boolean", "description": "Set true only after the author accepts that listed quantitative claims still lack evidence."}}),
    _obj_schema("sciauto_export_ppt",
                "Generate an object-level editable 16:9 ECMA-376 OpenXML PowerPoint (.pptx) academic presentation with slide master/layout/theme, structured slides, and speaker notes.",
                {"source_path": _s(_SRC_PAPER_DESC), "expected_sha": _s(_SRC_SHA_DESC), "output_path": _s(), "title": _s(), "subtitle": _s(),
                 "paper_type": _s(enum=["discovery", "methods", "resource", "clinical", "materials", "review"]),
                 "slides": _arr(_sub_obj({"title": _s(), "bullets": _arr(_s()), "notes": _s()}, ("title", "bullets")))}),
    _obj_schema("sciauto_export_patent",
                "Generate a source-grounded Chinese Invention Patent Technical Disclosure & Claims package as a valid OpenXML Word (.docx) document plus companion Markdown disclosure.",
                {"source_path": _s(_SRC_PAPER_DESC), "expected_sha": _s(_SRC_SHA_DESC), "output_path": _s(), "invention_title": _s(),
                 "technical_field": _s(), "background": _s(), "summary": _s(), "embodiments": _arr(_s()),
                 "source_map": _arr(_sub_obj({"id": _s(), "support": _s(enum=["explicit", "inherent", "needs-confirmation", "unsupported"]), "summary": _s()}, ("id", "support"))),
                 "claims": _arr(_s())}),
    _obj_schema("sciauto_zotero_sync",
                "Operate or query the local Zotero Desktop library (status, read-only search, or export-bibtex into workspace references.bib; imports require explicit confirm_write=true).",
                {"action": _s(enum=["status", "search", "export-bibtex", "import-bibtex"]), "query": _s(), "bib_path": _s(), "confirm_write": _b()},
                required=("action",)),
    _obj_schema("sciauto_peer_review_response",
                "Build a Nature-standard point-by-point peer-review response package (decision-type gate, E.1/R1.1 tracker, privacy-filtered italicized manuscript quotes, AUTHOR_INPUT_NEEDED markers, and clean-manuscript quote consistency audit).",
                {"decision_type": _s(enum=["Major Revision", "Minor Revision", "Revise and Resubmit", "Unclear"]),
                 "comments": _arr(_sub_obj({"id": _s(), "reviewer": _s(), "comment": _s(), "reply": _s(), "manuscript_quote": _s(), "location": _s()}, ("id", "comment"))),
                 "manuscript_path": _s(), "output_path": _s()}, required=("decision_type", "comments")),
    _obj_schema("sciauto_publication_figure_kit",
                "List/copy bundled MathModel scientific figure templates (paired-raincloud, multiclass-shap-combo, cv-roc-ci, taylor-diagram, etc.) or run Nature-figure multi-panel 1.5pt alignment & legend word-count (<300 words) preflight checks.",
                {"action": _s(enum=["list-templates", "copy-template", "audit-figure"]), "template_id": _s(), "legend_text": _s(),
                 "journal": _s(enum=["nature", "nmi", "general"]),
                 "panels": _arr(_sub_obj({"id": _s(), "x": _n(), "y": _n(), "width": _n(), "height": _n()}, ("id", "x", "y", "width", "height")))},
                required=("action",)),
    _obj_schema("sciauto_biomed_registry_query",
                "Query PubMed, ClinicalTrials.gov API v2 (compact fields), bioRxiv (DOI or narrow <=28-day window), or openFDA with rate-limit & license-notice compliance.",
                {"source": _s(enum=["pubmed", "clinicaltrials", "biorxiv", "openfda"]), "query": _s(), "doi": _s(),
                 "start_date": _s(), "end_date": _s(), "category": _s(), "limit": _i()},
                required=("source",)),
]


def _norm_title(title):
    return "".join(c for c in unicodedata.normalize("NFKC",str(title or "")).casefold() if c.isalnum())


def _build_manuscript_line_map(text: str):
    sections = []
    lines = text.splitlines()
    for idx, ln in enumerate(lines, 1):
        m_tex = re.match(r"^\s*\\(section|subsection)\*?\{([^}]+)\}", ln)
        m_typ = re.match(r"^\s*(=+)\s+(.+)$", ln)
        if m_tex:
            sections.append({"level": m_tex.group(1), "title": m_tex.group(2).strip(), "startLine": idx})
        elif m_typ:
            sections.append({"level": f"h{len(m_typ.group(1))}", "title": m_typ.group(2).strip(), "startLine": idx})
    for i, sec in enumerate(sections):
        sec["endLine"] = (sections[i + 1]["startLine"] - 1) if i + 1 < len(sections) else len(lines)
    return sections


def _extract_cited_keys(text: str):
    keys = set()
    for m in re.finditer(r"\\cite[a-zA-Z*]*\{([^}]+)\}", text):
        for k in m.group(1).split(","):
            if k.strip():
                keys.add(k.strip())
    for m in re.finditer(r"(?<![A-Za-z0-9])@([A-Za-z][A-Za-z0-9_:-]{1,60})", text):
        keys.add(m.group(1))
    return sorted(keys)


def _literature_items(papers):
    if not papers:
        raise ValueError("请选择需要入库的文献")
    by_id = {}
    for p in papers:
        title = str(p.get("title") or "").strip()
        if not title:
            raise ValueError("文献题名不能为空")
        doi = re.sub(r"^https?://(?:dx\.)?doi\.org/", "", str(p.get("doi") or "").strip(), flags=re.I).lower()
        arxiv = str(p.get("arxivId") or "").strip()
        identity = "doi:"+doi if doi else "arxiv:"+arxiv if arxiv else "title:"+_norm_title(title)
        key = re.sub(r"[^A-Za-z0-9_:-]+", "", str(p.get("key") or ""))
        item = dict(key=key, title=title, authors=list(p.get("authors") or []), year=p.get("year"),
                    doi=doi, arxivId=arxiv, abstract=str(p.get("abstract") or "").strip())
        if identity in by_id:
            existing = by_id[identity]
            for field, value in item.items():
                if value and not existing[field]:
                    existing[field] = value
        else:
            by_id[identity] = item
    return by_id


def _append_bibliography(before, items):
    existing = _parse_bibtex_entries(before.decode("utf-8-sig"))
    keys = {row["key"] for row in existing}
    identities = {("doi:"+r["doi"].lower() if r.get("doi") else "arxiv:"+r["eprint"]
                   if r.get("eprint") else "title:"+_norm_title(r.get("title",""))):r["key"] for r in existing}
    additions = []
    auto = 1
    for identity,item in items.items():
        if identity in identities:
            item["key"] = identities[identity]
            continue
        if not item["key"]:
            while f"ref{auto}" in keys:
                auto += 1
            item["key"] = f"ref{auto}"
        if item["key"] in keys:
            raise ValueError("BibTeX 引用键已用于另一条文献："+item["key"])
        keys.add(item["key"])
        fields = {"title":item["title"],"author":" and ".join(item["authors"]),
                  "year":item["year"],"doi":item["doi"],"eprint":item["arxivId"]}
        body = ",\n".join(f"  {name} = {{{value}}}" for name,value in fields.items() if value)
        additions.append("@article{"+item["key"]+",\n"+body+"\n}")
    if not additions:
        return before,keys
    text = "\n\n".join(additions)+"\n"
    parsed = _parse_bibtex_entries(text)
    if [r["key"] for r in parsed] != [v["key"] for k,v in items.items() if k not in identities]:
        raise ValueError("文献字段不能无损写入 BibTeX")
    separator = b"\r\n" if b"\r\n" in before else b"\n"
    return before + (separator if before else b"") + text.encode().replace(b"\n",separator), keys


def _tool_literature_ingest(ctx, args):
    from . import literature_metadata, paper_outputs
    papers = args.get("papers") or []
    items = _literature_items(papers)
    bib_target,bib_posix = agent_tools.resolve_workspace_path(ctx.project_path,args.get("bib_path") or "references.bib")
    db_path = Path(ctx.project_path)/".sciauto/project.sqlite3"
    if not db_path.is_file() or not ctx.chat_id:
        raise ValueError("文献入库需要已打开的工程和会话")
    line_map,cited = [],[]
    if args.get("manuscript_path"):
        ms_target,_ = agent_tools.resolve_workspace_path(ctx.project_path,args["manuscript_path"])
        ms_text = ms_target.read_text(encoding="utf-8-sig")
        line_map,cited = _build_manuscript_line_map(ms_text),_extract_cited_keys(ms_text)
    with closing(sqlite3.connect(db_path.as_uri()+"?mode=rw", uri=True, timeout=5.0)) as conn:
        conn.execute("PRAGMA foreign_keys=ON")
        conn.execute("BEGIN IMMEDIATE")
        conn.execute(literature_metadata.SCHEMA)
        existed = bib_target.is_file()
        before = bib_target.read_bytes() if existed else b""
        for identity,item in items.items():
            saved = conn.execute("SELECT record FROM research_metadata WHERE chat=? AND identity=?",
                                 (ctx.chat_id,identity)).fetchone()
            if saved:
                for name,value in json.loads(saved[0]).items():
                    if value and not item.get(name):
                        item[name] = value
                    elif value and name != "key" and item[name] != value:
                        raise ValueError("已入库文献的字段存在冲突："+name)
        after,known_keys = _append_bibliography(before,items)
        for identity,item in items.items():
            conn.execute("INSERT INTO research_metadata VALUES (?,?,?) ON CONFLICT(chat,identity) "
                         "DO UPDATE SET record=excluded.record",
                         (ctx.chat_id,identity,json.dumps(item,ensure_ascii=False)))
        ctx.guard()
        change_count = len(ctx.file_changes)
        if before!=after:
            paper_outputs.replace_bytes(bib_target,after)
        try:
            if before!=after:
                agent_tools._record_file_change(ctx,bib_posix,bib_target,before,after,existed_before=existed)
            conn.commit()
        except BaseException:
            if before!=after:
                if existed:
                    paper_outputs.replace_bytes(bib_target,before)
                else:
                    bib_target.unlink()
            del ctx.file_changes[change_count:]
            raise
    return dict(ok=True,inputCount=len(papers),ingestedUnique=len(items),bibPath=bib_posix,
                keys=sorted(item["key"] for item in items.values()),missingCitations=sorted(set(cited)-known_keys),
                lineMap=line_map,storage="research_metadata")


def _read_balanced_braces(text: str, start_brace_idx: int):
    depth = 0
    n = len(text)
    i = start_brace_idx
    while i < n:
        ch = text[i]
        if ch == "\\" and i + 1 < n:
            i += 2
            continue
        if ch == "{":
            depth += 1
        elif ch == "}":
            depth -= 1
            if depth == 0:
                return text[start_brace_idx + 1 : i], i + 1
        i += 1
    return text[start_brace_idx + 1 :], n


def _strip_tex_braces(val: str) -> str:
    cleaned = re.sub(r"\\[\"'`^~=.uvHcdbkr]\s*\{?([A-Za-z])\}?", r"\1", str(val or ""))
    cleaned = cleaned.replace("{", "").replace("}", "")
    return " ".join(cleaned.split())


def _bib_fields(body,macros):
    fields,unknown={},set()
    pos=0
    while pos<len(body):
        at=re.match(r"[\s,]*(?:%[^\n]*\n[\s,]*)*",body[pos:])
        pos+=at.end()
        if pos==len(body): break
        name=re.match(r"([A-Za-z_][\w-]*)\s*=\s*",body[pos:])
        if not name: raise ValueError("不能完整解析 BibTeX 字段")
        key=name[1].lower()
        if key in fields: raise ValueError("BibTeX 字段重复："+key)
        pos+=name.end()
        pieces=[]
        while pos<len(body):
            if body[pos]=="{":
                value,pos=_read_balanced_braces(body,pos)
            elif body[pos]=='"':
                quoted=re.match(r'"((?:\\.|[^"\\])*)"',body[pos:],re.S)
                if not quoted: raise ValueError("BibTeX 字段引号未结束")
                value=quoted[1];pos+=quoted.end()
            else:
                atom=re.match(r"[^,\s#{}]+",body[pos:])
                if not atom: raise ValueError("BibTeX 字段值缺失")
                word=atom[0];pos+=atom.end()
                if word.isdecimal(): value=word
                elif word.casefold() in macros: value=macros[word.casefold()]
                else:
                    unknown.add(key)
                    value=word
            pieces.append(value)
            pos+=len(body[pos:])-len(body[pos:].lstrip())
            if pos==len(body) or body[pos]!="#": break
            pos+=1
            pos+=len(body[pos:])-len(body[pos:].lstrip())
            if pos==len(body):raise ValueError("BibTeX 串联字段未结束")
        fields[key]=_strip_tex_braces("".join(pieces))
    return fields,unknown


def _parse_bibtex_entries(raw_bib: str):
    entries = []
    macros = {}
    pos = 0
    n = len(raw_bib)
    while pos < n:
        m = re.search(r"@(\w+)\s*([({])", raw_bib[pos:])
        if not m:
            break
        etype = m.group(1)
        brace_start = pos + m.end() - 1
        opener = m[2]
        end = brace_start+1
        depth = 0
        quoted = False
        while end < len(raw_bib):
            c = raw_bib[end]
            if c == "\\":
                end += 2
                continue
            if c == '"' and depth == 0:
                quoted = not quoted
            elif not quoted:
                if depth == 0 and c == ("}" if opener=="{" else ")"):
                    break
                if c == "{": depth += 1
                if c == "}": depth -= 1
            end += 1
        if end >= len(raw_bib):
            raise ValueError("BibTeX 条目缺少结束符")
        entry_inner = raw_bib[brace_start+1:end]
        pos = end+1
        if etype.casefold()=="string":
            values,unknown=_bib_fields(entry_inner,macros)
            macros.update({k:v for k,v in values.items() if k not in unknown})
            continue
        if etype.casefold() in ("comment","preamble"):
            continue
        if "," not in entry_inner:
            raise ValueError("BibTeX 条目缺少键或字段")
        key_part, body = entry_inner.split(",", 1)
        key = key_part.strip()
        if not key:
            continue
        fields,unresolved = _bib_fields(body,macros)
        entries.append({**fields,"type":etype,"key":key,"unresolvedFields":sorted(unresolved)})
    if len({entry["key"] for entry in entries})!=len(entries):
        raise ValueError("BibTeX 引用键重复")
    return entries


def _fetch_citation_record(url):
    if url.startswith("https://export.arxiv.org/api/query?"):
        return agent_tools._http_get_text(url)
    return agent_tools._http_get_json(url)


def _tool_verify_references(ctx, args):
    raw_bib = str(args.get("bibtex") or "")
    source_path = None
    source_sha = hashlib.sha256(raw_bib.encode()).hexdigest()
    if not raw_bib and args.get("bib_path"):
        target, source_path = agent_tools.resolve_workspace_path(ctx.project_path, args["bib_path"])
        if not target.is_file():
            raise ValueError(f"未找到 BibTeX 文件: {args['bib_path']}")
        source_bytes = target.read_bytes()
        source_sha = hashlib.sha256(source_bytes).hexdigest()
        if args.get("expected_sha") and source_sha != args["expected_sha"]:
            raise ValueError("所选参考文献库已改变，请重新选择")
        raw_bib = source_bytes.decode("utf-8-sig")
    entries = _parse_bibtex_entries(raw_bib)
    if not entries:
        raise ValueError("未解析到有效的 BibTeX 条目")

    from . import citation_audit
    results = []
    for entry in entries:
        ctx.guard()
        results.append(citation_audit.verify(entry, _fetch_citation_record))

    hallucinated = [r["key"] for r in results if r["status"] != "verified"]
    return {
        "ok": True,
        "sourcePath":source_path, "sourceSha":source_sha, "fieldAuditVersion":citation_audit.AUDIT_VERSION,
        "total": len(results),
        "verifiedCount": len(results) - len(hallucinated),
        "flaggedKeys": hallucinated,
        "results": results,
    }


_PROTECTED_PROSE_SPAN_RE = re.compile(
    r"(\A---\r?\n[\s\S]*?\r?\n---\r?\n"
    r"|^(?P<fence>`{3,}|~{3,})[^\n]*\n[\s\S]*?(?:^(?P=fence)[`~]*[ \t]*\r?$|\Z)"
    r"|^(?: {4}|\t)[^\n]*|^[ \t]*>[^\n]*"
    r'|"[^"\n]*"|“[^”]*”|‘[^’]*’'
    r"|\\verb\*?(?P<delim>[^\w\s])[^\n]*?(?P=delim)"
    r"|\\begin\{(?:equation|align|lstlisting|verbatim)\*?\}[\s\S]*?\\end\{(?:equation|align|lstlisting|verbatim)\*?\}"
    r"|\$\$[\s\S]*?\$\$"
    r"|\$[^$\n]+\$"
    r"|`[^`\n]+`"
    r"|\\cite[a-zA-Z*]*\{[^}]+\}"
    r"|@[A-Za-z][A-Za-z0-9_:-]{1,60}"
    r"|\[[^\]]*\]\([^)]+\))",
    flags=re.M,
)

_AI_FILLER_SUBS = (
    (r"值得注意的是[，, \t]*", ""),
    (r"需要指出的是[，, \t]*", ""),
    (r"在当今快速发展的科学研究背景下[，, \t]*", ""),
    (r"(?i)\bIt is (?:important to note|worth noting) that[ \t]+", ""),
    (r"(?i)\bdelves into\b", "analyzes"),
    (r"(?i)\bdelve into\b", "analyze"),
)


def _extract_immutable_tokens(text: str):
    protected = _PROTECTED_PROSE_SPAN_RE.pattern
    facts = (r"|[+−-]?(?:\d+(?:\.\d+)?|\.\d+)(?:[eE][+-]?\d+)?"
             r"(?:[ \t]*(?:%|[a-zA-Zµμ°]+(?:/[a-zA-Zµμ]+)*))?"
             r"|\[\d+(?:\s*[-,–]\s*\d+)*\]"
             r"|\b(?:not|never|no|may|might|possibly|increased?|decreased?|failed|significant)\b"
             r"|并非|没有|未|不|阴性|阳性|显著|增加|减少|降低|似乎|可能|一定程度")
    return [m.group() for m in re.finditer(protected+facts,text,re.I|re.M)]


def _tool_humanize_prose(ctx, args):
    src_text = str(args.get("text") or "")
    mode = str(args.get("mode") or "rewrite").strip().lower()
    rel_posix = None
    target = None
    source_bytes = None
    from . import manuscript_io
    version=None
    if not src_text and args.get("path"):
        target,rel_posix,source_bytes,version=manuscript_io.preview(ctx.project_path,args["path"],"academic-humanize")
        src_text = source_bytes.decode("utf-8-sig")
        if args.get("expected_sha") and args["expected_sha"]!=hashlib.sha256(source_bytes).hexdigest():
            raise ValueError("文稿已改变，请重新预览")
    if not src_text.strip():
        raise ValueError("请提供待去 AI 味润色的文本或文稿路径")

    if mode not in ("rewrite","audit","preview"):
        raise ValueError("未知的润色模式")
    if mode == "rewrite" and not args.get("acknowledge_evidence_gaps"):
        from .release_gate import find_evidence_gaps

        gaps = find_evidence_gaps(src_text)
        if gaps:
            return {
                "ok": False,
                "code": "EVIDENCE_GAPS_BEFORE_POLISH",
                "error": "以下定量主张没有引文、图表或公式依据。润色不应掩盖证据缺口：请先补证据，或在作者确认后传 acknowledge_evidence_gaps=true。",
                "evidenceGaps": gaps[:10],
            }
    before_tokens = _extract_immutable_tokens(src_text)
    protected_spans = []

    def _mask(m):
        idx = len(protected_spans)
        protected_spans.append(m.group(0))
        return f"\x00SCIAUTO_SPAN_{idx}\x00"

    masked = _PROTECTED_PROSE_SPAN_RE.sub(_mask, src_text)
    audit_hits = []
    applied = 0
    for pat, repl in _AI_FILLER_SUBS:
        for hm in re.finditer(pat, masked):
            audit_hits.append({"matched": hm.group(0), "suggested": repl})
        next_txt, n = re.subn(pat, repl, masked)
        if n:
            applied += n
            masked = next_txt

    if mode == "audit":
        return {
            "ok": True,
            "mode": "audit",
            "findingsCount": len(audit_hits),
            "findings": audit_hits[:40],
            "path": rel_posix,
        }

    revised = re.sub(r"\x00SCIAUTO_SPAN_(\d+)\x00", lambda m: protected_spans[int(m.group(1))], masked)
    preserved = before_tokens == _extract_immutable_tokens(revised)
    if not preserved:
        raise ValueError("润色会改变受保护的数值、引文或限定词，原稿已保留")
    source_sha = hashlib.sha256(source_bytes if source_bytes is not None else src_text.encode()).hexdigest()
    if target is not None and mode=="rewrite":
        changed=manuscript_io.apply(ctx.project_path,rel_posix,"academic-humanize",args.get("preview"),source_bytes,revised,ctx.guard)
        if changed:
            after_b=(b"\xef\xbb\xbf" if source_bytes.startswith(b"\xef\xbb\xbf") else b"")+revised.encode()
            agent_tools._record_file_change(ctx,rel_posix,target,source_bytes,after_b)

    return {
        "ok": True, "mode": mode, "sourceSha":source_sha, "preview":version,
        "replacementsApplied": applied,
        "preservedTokensVerified": preserved,
        "immutableTokenCount": len(before_tokens),
        "revisedText": revised,
        "path": rel_posix,
    }


def _build_pptx_bytes(title: str, subtitle: str, slides: list, paper_type: str = "discovery"):
    arc_note = f"叙事弧线类型 (paper_type): {paper_type}；封面页"
    all_slides = [{"title": title, "bullets": [subtitle] if subtitle else ["SCIAuto 证据驱动学术汇报"], "notes": arc_note}, *slides]
    n = len(all_slides)
    ct_overrides = [
        '<Override PartName="/ppt/presentation.xml" ContentType="application/vnd.openxmlformats-officedocument.presentationml.presentation.main+xml"/>',
        '<Override PartName="/ppt/slideMasters/slideMaster1.xml" ContentType="application/vnd.openxmlformats-officedocument.presentationml.slideMaster+xml"/>',
        '<Override PartName="/ppt/slideLayouts/slideLayout1.xml" ContentType="application/vnd.openxmlformats-officedocument.presentationml.slideLayout+xml"/>',
        '<Override PartName="/ppt/theme/theme1.xml" ContentType="application/vnd.openxmlformats-officedocument.theme+xml"/>',
    ]
    pres_rels = [
        '<Relationship Id="rIdMaster1" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/slideMaster" Target="slideMasters/slideMaster1.xml"/>',
        '<Relationship Id="rIdTheme1" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/theme" Target="theme/theme1.xml"/>',
    ]
    sld_ids = []
    files = {}

    files["ppt/theme/theme1.xml"] = (
        '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
        '<a:theme xmlns:a="http://schemas.openxmlformats.org/drawingml/2006/main" name="SCIAutoAcademic">'
        '<a:themeElements>'
        '<a:clrScheme name="SCIAuto"><a:dk1><a:srgbClr val="0F172A"/></a:dk1><a:lt1><a:srgbClr val="FFFFFF"/></a:lt1>'
        '<a:dk2><a:srgbClr val="1E293B"/></a:dk2><a:lt2><a:srgbClr val="F8FAFC"/></a:lt2>'
        '<a:accent1><a:srgbClr val="0072B2"/></a:accent1><a:accent2><a:srgbClr val="D55E00"/></a:accent2>'
        '<a:accent3><a:srgbClr val="009E73"/></a:accent3><a:accent4><a:srgbClr val="CC79A7"/></a:accent4>'
        '<a:accent5><a:srgbClr val="E69F00"/></a:accent5><a:accent6><a:srgbClr val="56B4E9"/></a:accent6>'
        '<a:hlink><a:srgbClr val="0072B2"/></a:hlink><a:folHlink><a:srgbClr val="475569"/></a:folHlink></a:clrScheme>'
        '<a:fontScheme name="SCIAutoFont"><a:majorFont><a:latin typeface="Arial"/><a:ea typeface="Microsoft YaHei"/><a:cs typeface="Arial"/></a:majorFont>'
        '<a:minorFont><a:latin typeface="Arial"/><a:ea typeface="Microsoft YaHei"/><a:cs typeface="Arial"/></a:minorFont></a:fontScheme>'
        '<a:fmtScheme name="SCIAutoFmt">'
        '<a:fillStyleLst><a:solidFill><a:schemeClr val="phClr"/></a:solidFill><a:solidFill><a:schemeClr val="phClr"/></a:solidFill><a:solidFill><a:schemeClr val="phClr"/></a:solidFill></a:fillStyleLst>'
        '<a:lnStyleLst><a:ln w="9525"><a:solidFill><a:schemeClr val="phClr"/></a:solidFill></a:ln><a:ln w="19050"><a:solidFill><a:schemeClr val="phClr"/></a:solidFill></a:ln><a:ln w="25400"><a:solidFill><a:schemeClr val="phClr"/></a:solidFill></a:ln></a:lnStyleLst>'
        '<a:effectStyleLst><a:effectStyle><a:effectLst/></a:effectStyle><a:effectStyle><a:effectLst/></a:effectStyle><a:effectStyle><a:effectLst/></a:effectStyle></a:effectStyleLst>'
        '<a:bgFillStyleLst><a:solidFill><a:schemeClr val="phClr"/></a:solidFill><a:solidFill><a:schemeClr val="phClr"/></a:solidFill><a:solidFill><a:schemeClr val="phClr"/></a:solidFill></a:bgFillStyleLst>'
        '</a:fmtScheme>'
        '</a:themeElements></a:theme>'
    )
    files["ppt/slideMasters/slideMaster1.xml"] = (
        '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
        '<p:sldMaster xmlns:a="http://schemas.openxmlformats.org/drawingml/2006/main" '
        'xmlns:r="http://schemas.openxmlformats.org/officeDocument/2006/relationships" '
        'xmlns:p="http://schemas.openxmlformats.org/presentationml/2006/main">'
        '<p:cSld><p:bg><p:bgPr><a:solidFill><a:srgbClr val="FFFFFF"/></a:solidFill><a:effectLst/></p:bgPr></p:bg>'
        '<p:spTree><p:nvGrpSpPr><p:cNvPr id="1" name=""/><p:cNvGrpSpPr/><p:nvPr/></p:nvGrpSpPr><p:grpSpPr/></p:spTree></p:cSld>'
        '<p:clrMap bg1="lt1" tx1="dk1" bg2="lt2" tx2="dk2" accent1="accent1" accent2="accent2" accent3="accent3" accent4="accent4" accent5="accent5" accent6="accent6" hlink="hlink" folHlink="folHlink"/>'
        '<p:sldLayoutIdLst><p:sldLayoutId id="2147483649" r:id="rIdLayout1"/></p:sldLayoutIdLst></p:sldMaster>'
    )
    files["ppt/slideMasters/_rels/slideMaster1.xml.rels"] = (
        '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
        '<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">'
        '<Relationship Id="rIdLayout1" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/slideLayout" Target="../slideLayouts/slideLayout1.xml"/>'
        '<Relationship Id="rIdTheme1" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/theme" Target="../theme/theme1.xml"/>'
        '</Relationships>'
    )
    files["ppt/slideLayouts/slideLayout1.xml"] = (
        '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
        '<p:sldLayout xmlns:a="http://schemas.openxmlformats.org/drawingml/2006/main" '
        'xmlns:r="http://schemas.openxmlformats.org/officeDocument/2006/relationships" '
        'xmlns:p="http://schemas.openxmlformats.org/presentationml/2006/main" type="blank" preserve="1">'
        '<p:cSld name="AcademicBlank"><p:spTree><p:nvGrpSpPr><p:cNvPr id="1" name=""/><p:cNvGrpSpPr/><p:nvPr/></p:nvGrpSpPr><p:grpSpPr/></p:spTree></p:cSld>'
        '<p:clrMapOvr><a:masterClrMapping/></p:clrMapOvr></p:sldLayout>'
    )
    files["ppt/slideLayouts/_rels/slideLayout1.xml.rels"] = (
        '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
        '<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">'
        '<Relationship Id="rIdMaster1" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/slideMaster" Target="../slideMasters/slideMaster1.xml"/>'
        '</Relationships>'
    )

    for idx, sl in enumerate(all_slides, 1):
        ct_overrides.append(f'<Override PartName="/ppt/slides/slide{idx}.xml" ContentType="application/vnd.openxmlformats-officedocument.presentationml.slide+xml"/>')
        ct_overrides.append(f'<Override PartName="/ppt/notesSlides/notesSlide{idx}.xml" ContentType="application/vnd.openxmlformats-officedocument.presentationml.notesSlide+xml"/>')
        pres_rels.append(f'<Relationship Id="rId{idx}" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/slide" Target="slides/slide{idx}.xml"/>')
        sld_ids.append(f'<p:sldId id="{255 + idx}" r:id="rId{idx}"/>')

        bullet_paras = "".join(
            '<a:p><a:pPr marL="228600"><a:spcBef><a:spcPts val="600"/></a:spcBef></a:pPr>'
            f'<a:r><a:rPr lang="zh-CN" altLang="en-US" sz="2000"><a:solidFill><a:srgbClr val="1E293B"/></a:solidFill>'
            f'<a:latin typeface="Arial"/><a:ea typeface="Microsoft YaHei"/></a:rPr><a:t>{html.escape(str(b))}</a:t></a:r></a:p>'
            for b in (sl.get("bullets") or [])
        ) or '<a:p><a:endParaRPr lang="zh-CN"/></a:p>'
        files[f"ppt/slides/slide{idx}.xml"] = (
            '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
            '<p:sld xmlns:a="http://schemas.openxmlformats.org/drawingml/2006/main" '
            'xmlns:r="http://schemas.openxmlformats.org/officeDocument/2006/relationships" '
            'xmlns:p="http://schemas.openxmlformats.org/presentationml/2006/main">'
            '<p:cSld><p:spTree>'
            '<p:nvGrpSpPr><p:cNvPr id="1" name=""/><p:cNvGrpSpPr/><p:nvPr/></p:nvGrpSpPr><p:grpSpPr/>'
            '<p:sp><p:nvSpPr><p:cNvPr id="2" name="Title"/><p:cNvSpPr/><p:nvPr/></p:nvSpPr>'
            '<p:spPr><a:xfrm><a:off x="685800" y="457200"/><a:ext cx="10820400" cy="914400"/></a:xfrm></p:spPr>'
            f'<p:txBody><a:bodyPr/><a:lstStyle/><a:p><a:r><a:rPr lang="zh-CN" altLang="en-US" sz="2800" b="1">'
            f'<a:solidFill><a:srgbClr val="0F172A"/></a:solidFill><a:latin typeface="Arial"/><a:ea typeface="Microsoft YaHei"/></a:rPr>'
            f'<a:t>{html.escape(str(sl["title"]))}</a:t></a:r></a:p></p:txBody></p:sp>'
            '<p:sp><p:nvSpPr><p:cNvPr id="3" name="Content"/><p:cNvSpPr/><p:nvPr/></p:nvSpPr>'
            '<p:spPr><a:xfrm><a:off x="685800" y="1600200"/><a:ext cx="10820400" cy="4572000"/></a:xfrm></p:spPr>'
            f'<p:txBody><a:bodyPr wrap="square"/><a:lstStyle/>{bullet_paras}</p:txBody></p:sp>'
            '</p:spTree></p:cSld><p:clrMapOvr><a:masterClrMapping/></p:clrMapOvr></p:sld>'
        )
        files[f"ppt/slides/_rels/slide{idx}.xml.rels"] = (
            '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
            '<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">'
            '<Relationship Id="rIdLayout1" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/slideLayout" Target="../slideLayouts/slideLayout1.xml"/>'
            f'<Relationship Id="rIdNotes1" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/notesSlide" Target="../notesSlides/notesSlide{idx}.xml"/>'
            '</Relationships>'
        )
        note_txt = html.escape(str(sl.get("notes") or ""))
        files[f"ppt/notesSlides/notesSlide{idx}.xml"] = (
            '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
            '<p:notes xmlns:a="http://schemas.openxmlformats.org/drawingml/2006/main" '
            'xmlns:r="http://schemas.openxmlformats.org/officeDocument/2006/relationships" '
            'xmlns:p="http://schemas.openxmlformats.org/presentationml/2006/main">'
            '<p:cSld><p:spTree><p:nvGrpSpPr><p:cNvPr id="1" name=""/><p:cNvGrpSpPr/><p:nvPr/></p:nvGrpSpPr><p:grpSpPr/>'
            '<p:sp><p:nvSpPr><p:cNvPr id="2" name="Notes"/><p:cNvSpPr/><p:nvPr/></p:nvSpPr><p:spPr/>'
            f'<p:txBody><a:bodyPr/><a:lstStyle/><a:p><a:r><a:rPr lang="zh-CN" sz="1400"/><a:t>{note_txt}</a:t></a:r></a:p></p:txBody></p:sp>'
            '</p:spTree></p:cSld></p:notes>'
        )
        files[f"ppt/notesSlides/_rels/notesSlide{idx}.xml.rels"] = (
            '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
            '<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">'
            f'<Relationship Id="rIdSlide1" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/slide" Target="../slides/slide{idx}.xml"/>'
            '</Relationships>'
        )

    files["[Content_Types].xml"] = (
        '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
        '<Types xmlns="http://schemas.openxmlformats.org/package/2006/content-types">'
        '<Default Extension="rels" ContentType="application/vnd.openxmlformats-package.relationships+xml"/>'
        '<Default Extension="xml" ContentType="application/xml"/>'
        + "".join(ct_overrides)
        + "</Types>"
    )
    files["_rels/.rels"] = (
        '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
        '<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">'
        '<Relationship Id="rId1" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/officeDocument" Target="ppt/presentation.xml"/>'
        '</Relationships>'
    )
    files["ppt/presentation.xml"] = (
        '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
        '<p:presentation xmlns:a="http://schemas.openxmlformats.org/drawingml/2006/main" '
        'xmlns:r="http://schemas.openxmlformats.org/officeDocument/2006/relationships" '
        'xmlns:p="http://schemas.openxmlformats.org/presentationml/2006/main">'
        '<p:sldMasterIdLst><p:sldMasterId id="2147483648" r:id="rIdMaster1"/></p:sldMasterIdLst>'
        f'<p:sldIdLst>{"".join(sld_ids)}</p:sldIdLst>'
        '<p:sldSz cx="12192000" cy="6858000"/><p:notesSz cx="6858000" cy="9144000"/></p:presentation>'
    )
    files["ppt/_rels/presentation.xml.rels"] = (
        '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
        '<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">'
        + "".join(pres_rels)
        + "</Relationships>"
    )

    import io
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as zf:
        for name, content in files.items():
            zf.writestr(name, content)
    return buf.getvalue(), n


def _tool_export_ppt(ctx, args):
    from .paper_outputs import grounded_args, publish
    source = None
    if args.get("source_path"):
        args,source = grounded_args(ctx,args,"pptx")
    elif not (args.get("slides") and args.get("title") and args.get("output_path")):
        raise ValueError("请选择来源论文或提供明确的交付内容")
    out_rel = str(args["output_path"]).strip()
    if not out_rel.lower().endswith(".pptx"):
        out_rel += ".pptx"
    paper_type = str(args.get("paper_type") or ("source-extract" if source else "discovery")).strip().lower()
    target, rel_posix = agent_tools.resolve_workspace_path(ctx.project_path, out_rel)
    target.parent.mkdir(parents=True, exist_ok=True)
    raw_pptx, count = _build_pptx_bytes(args["title"], args.get("subtitle") or "", args.get("slides") or [], paper_type=paper_type)
    publish(ctx,[(target,rel_posix,raw_pptx)])
    return {"ok": True, "source":source, "pptxPath": rel_posix, "paperType": paper_type, "aspectRatio": "16:9", "slideCount": count, "bytes": len(raw_pptx)}


def _docx_p(text, bold=False, size_half_pt=24):
    ea_font = "微软雅黑" if bold else "宋体"
    rpr = (
        f'<w:rPr><w:rFonts w:ascii="Times New Roman" w:hAnsi="Times New Roman" w:eastAsia="{ea_font}"/>'
        f'{("<w:b/>" if bold else "")}<w:sz w:val="{size_half_pt}"/><w:szCs w:val="{size_half_pt}"/></w:rPr>'
    )
    return f'<w:p><w:r>{rpr}<w:t xml:space="preserve">{html.escape(str(text))}</w:t></w:r></w:p>'


def _tool_export_patent(ctx, args):
    from .paper_outputs import grounded_args, publish
    source = None
    if args.get("source_path"):
        args,source = grounded_args(ctx,args,"patent")
    elif not (args.get("claims") and args.get("invention_title") and args.get("summary") and args.get("output_path")):
        raise ValueError("请选择来源论文或提供明确的交付内容")
    out_rel = str(args["output_path"]).strip()
    if not out_rel.lower().endswith(".docx"):
        out_rel += ".docx"
    target, rel_posix = agent_tools.resolve_workspace_path(ctx.project_path, out_rel)
    target.parent.mkdir(parents=True, exist_ok=True)

    source_map = list(args.get("source_map") or [])
    unsupported_ids = {str(s["id"]).strip() for s in source_map if s.get("support") == "unsupported"}
    filtered_claims = []
    excluded_claims = []
    for cl in args["claims"]:
        cl_str = str(cl).strip()
        if (
            any(uid and re.search(rf"(?<![A-Za-z0-9]){re.escape(uid)}(?![A-Za-z0-9])", cl_str) for uid in unsupported_ids)
            or "[UNSUPPORTED" in cl_str.upper()
        ):
            excluded_claims.append(cl_str)
        else:
            filtered_claims.append(cl_str)

    disclaimer = "【合规声明】本技术交底书与权利要求书草案根据所选材料或填写内容生成，供发明人与专利代理师审阅确认，不构成可专利性法律意见、不侵权意见或授权保证；缺失事实请按 [TO CONFIRM: ...] 逐项核实。"
    embodiments = list(args.get("embodiments") or ["具体实施条件待发明人补充。"])
    tech_field = args.get("technical_field") or "技术领域待确认。"
    background = args.get("background") or "现有技术及其局限待核对。"

    paras = [
        _docx_p("中国发明专利技术交底书与权利要求书草案", bold=True, size_half_pt=32),
        _docx_p(f"发明名称：{args['invention_title']}", bold=True, size_half_pt=28),
        _docx_p(disclaimer, bold=False, size_half_pt=20),
        _docx_p("零、原文证据溯源映射表（Source Grounding）", bold=True, size_half_pt=26),
    ]
    for sm in source_map:
        paras.append(_docx_p(f"- [{sm['id']}] 支撑状态={sm['support']}：{sm.get('summary') or ''}"))
    paras.extend(
        [
            _docx_p("一、技术领域", bold=True, size_half_pt=26),
            _docx_p(tech_field),
            _docx_p("二、背景技术与现有技术缺陷", bold=True, size_half_pt=26),
            _docx_p(background),
            _docx_p("三、发明内容（技术问题、技术方案与有益效果）", bold=True, size_half_pt=26),
            _docx_p(args["summary"]),
            _docx_p("四、具体实施方式（实施例）", bold=True, size_half_pt=26),
        ]
    )
    for emb in embodiments:
        paras.append(_docx_p(emb))
    paras.append(_docx_p("五、权利要求书", bold=True, size_half_pt=26))
    for cl in filtered_claims:
        paras.append(_docx_p(cl))

    doc_xml = (
        '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
        '<w:document xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main">'
        f'<w:body>{"".join(paras)}<w:sectPr/></w:body></w:document>'
    )
    ct_xml = (
        '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
        '<Types xmlns="http://schemas.openxmlformats.org/package/2006/content-types">'
        '<Default Extension="rels" ContentType="application/vnd.openxmlformats-package.relationships+xml"/>'
        '<Default Extension="xml" ContentType="application/xml"/>'
        '<Override PartName="/word/document.xml" ContentType="application/vnd.openxmlformats-officedocument.wordprocessingml.document.main+xml"/>'
        '</Types>'
    )
    rels_xml = (
        '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
        '<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">'
        '<Relationship Id="rId1" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/officeDocument" Target="word/document.xml"/>'
        '</Relationships>'
    )
    import io
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as zf:
        zf.writestr("[Content_Types].xml", ct_xml)
        zf.writestr("_rels/.rels", rels_xml)
        zf.writestr("word/document.xml", doc_xml)
    raw_docx = buf.getvalue()

    # Companion Markdown disclosure per nature-paper-to-patent section 4
    md_target,md_rel = agent_tools.resolve_workspace_path(ctx.project_path,Path(rel_posix).with_suffix(".md").as_posix())
    md_lines = [
        f"# 中国发明专利技术交底书：{args['invention_title']}",
        "",
        f"> {disclaimer}",
        "",
        "## 零、证据溯源映射（Source Grounding）",
        *[f"- `{sm['id']}` (`{sm['support']}`)：{sm.get('summary') or ''}" for sm in source_map],
        "",
        "## 一、技术领域",
        tech_field,
        "",
        "## 二、背景技术",
        background,
        "",
        "## 三、发明内容",
        args["summary"],
        "",
        "## 四、具体实施方式",
        *embodiments,
        "",
        "## 五、权利要求书（已排除 unsupported 项）",
        *filtered_claims,
        "",
    ]
    raw_md = "\n".join(md_lines).encode("utf-8")
    publish(ctx,[(target,rel_posix,raw_docx),(md_target,md_rel,raw_md)])
    return {
        "ok": True,
        "source":source, "docxPath": rel_posix,
        "disclosureMdPath": md_rel,
        "claimCount": len(filtered_claims),
        "excludedUnsupportedClaims": len(excluded_claims),
        "bytes": len(raw_docx),
    }


MATHMODEL_TEMPLATE_IDS = (
    "multiclass-shap-combo",
    "paired-raincloud",
    "cv-roc-ci",
    "taylor-diagram",
    "correlation-pairgrid",
    "prediction-marginal-grid",
    "rf-tpe-surface",
    "grouped-corr-split-violin",
    "grouped-circular-heatmap",
    "urban-park-cooling-combo",
    "nature-chord-diagram",
)


def _locate_zotero_helper():
    for cand in (
        Path.home() / ".gemini/config/plugins/migrated-settings/skills/Zotero/scripts/zotero.py",
        Path.home() / ".agents/skills/Zotero/scripts/zotero.py",
    ):
        if cand.is_file():
            return cand
    return None


def _tool_zotero_sync(ctx, args):
    from tempfile import TemporaryDirectory
    from . import paper_outputs
    action = str(args.get("action") or "status")
    if action not in {"status", "search", "export-bibtex", "import-bibtex"}:
        raise ValueError("未知 Zotero 操作")
    if action == "import-bibtex" and args.get("confirm_write") is not True:
        raise PermissionError("导入本机 Zotero 文献库需要写入确认")
    helper = _locate_zotero_helper()
    base = dict(action=action, helperFound=helper is not None, port23119Open=None)
    if not helper:
        return dict(base, ok=action=="status", available=False, note="未找到 Zotero 助手，服务状态未观测")
    cmd = [sys.executable, str(helper), action]
    with TemporaryDirectory() as staging:
        if action in ("status","search"):
            if action == "search":
                cmd.append(str(args.get("query") or ""))
            cmd.append("--json")
        else:
            target,rel = agent_tools.resolve_workspace_path(ctx.project_path,args.get("bib_path") or "references.bib")
            if action == "import-bibtex":
                if not getattr(ctx,"_last_has_approved_ticket",False):
                    raise PermissionError("导入 Zotero 需要本次调用的人审票据")
                _parse_bibtex_entries(target.read_text("utf-8-sig"))
                cmd.extend(["--file",str(target),"--yes"])
            else:
                output = Path(staging)/"export.bib"
                cmd.extend(["--out",str(output)])
        try:
            cp = subprocess.run(cmd,capture_output=True,text=True,encoding="utf-8",timeout=15,
                                creationflags=getattr(subprocess,"CREATE_NO_WINDOW",0))
        except (OSError,subprocess.TimeoutExpired,UnicodeError) as error:
            return dict(base,ok=False,error=type(error).__name__,outcome="unconfirmed")
        if cp.returncode:
            return dict(base,ok=False,error=f"Zotero 助手退出码 {cp.returncode}",outcome="unconfirmed")
        if action=="export-bibtex":
            if not output.is_file():
                return dict(base,ok=False,error="助手未写出本次导出文件")
            data=output.read_bytes()
            _parse_bibtex_entries(data.decode("utf-8-sig"))
            paper_outputs.publish(ctx,[(target,rel,data)])
            return dict(base,ok=True,bibPath=rel,bytes=len(data))
        try:
            reply=json.loads(cp.stdout)
        except (TypeError,ValueError):
            return dict(base,ok=False,error="Zotero 助手未返回可验证的 JSON",outcome="unconfirmed")
        if action=="import-bibtex" and not (isinstance(reply,dict) and type(reply.get("status")) is int
                                             and 200<=reply["status"]<300):
            return dict(base,ok=False,error="未收到 Zotero 导入成功回执",outcome="unconfirmed")
        return dict(base,ok=True,zotero=reply)


def _tool_peer_review_response(ctx, args):
    decision = str(args["decision_type"]).strip()
    comments = args.get("comments") or []
    from . import manuscript_io
    if not comments or any(not str(c.get("comment") or "").strip() for c in comments):
        raise ValueError("请提供审稿意见原文")
    ms_text=""
    if args.get("manuscript_path"):
        _,_,raw,_=manuscript_io.preview(ctx.project_path,args["manuscript_path"],"peer-review")
        ms_text=raw.decode("utf-8-sig")

    tracker = []
    letter_blocks = [
        "# Point-by-Point Response to Referees",
        "",
        f"**Editorial Decision Gate**: `{decision}`"
        + (" *(Decision type unconfirmed: pausing decision-dependent restructuring until author confirms Major vs Minor Revision)*" if decision == "Unclear" else ""),
        "",
    ]
    inconsistencies = []
    author_needed = []

    for item in comments:
        cid = str(item["id"]).strip()
        rev = str(item.get("reviewer") or ("Editor" if cid.upper().startswith("E") else "Reviewer")).strip()
        comment_txt = str(item["comment"]).strip()
        reply_txt = str(item.get("reply") or "").strip()
        quote_txt = str(item.get("manuscript_quote") or "").strip()
        loc = str(item.get("location") or "AUTHOR_INPUT_NEEDED").strip()
        if not reply_txt or "AUTHOR_INPUT_NEEDED" in reply_txt or loc == "AUTHOR_INPUT_NEEDED":
            author_needed.append(cid)
            if not reply_txt:
                reply_txt = "[AUTHOR_INPUT_NEEDED: 请补充实测证据或确认修订范围，严禁编造实验与行号]"
        quote_verified = bool(quote_txt and ms_text and quote_txt in ms_text)
        if quote_txt:
            if not quote_verified:
                inconsistencies.append({"id": cid, "missingQuote": quote_txt[:120]})

        tracker.append({"id": cid, "reviewer": rev, "location": loc, "quoteVerified": quote_verified})
        letter_blocks.append(f"## [{cid}] ({rev})")
        letter_blocks.append(f"> **Comment**: {comment_txt}")
        letter_blocks.append("")
        letter_blocks.append(f"**Response**: {reply_txt} *(Location: {loc})*")
        if quote_txt:
            # Per nature-response: format quoted revised manuscript text in italics
            letter_blocks.append(f"\n*\"{quote_txt}\"*")
        letter_blocks.append("")

    out_rel = str(args.get("output_path") or "reports/response_to_reviewers.md").strip()
    target, rel_posix = agent_tools.resolve_workspace_path(ctx.project_path, out_rel)
    before = b""
    after = ("\n".join(letter_blocks) + "\n").encode("utf-8")
    manuscript_io.write_new(ctx.project_path,rel_posix,after,getattr(ctx,"guard",None))
    agent_tools._record_file_change(ctx, rel_posix, target, before, after)

    return {
        "ok": True,
        "decisionType": decision,
        "responsePath": rel_posix,
        "itemCount": len(tracker),
        "authorInputNeededIds": author_needed,
        "packageConsistencyPassed": len(inconsistencies) == 0,
        "inconsistencies": inconsistencies,
        "tracker": tracker,
    }


def _tool_publication_figure_kit(ctx, args):
    from . import runtime_paths
    action = str(args["action"]).strip()
    skill_dir = runtime_paths.locate_skill_dir("mathmodel-figure-templates", getattr(ctx, "project_path", None))
    if action == "list-templates":
        return {
            "ok": True,
            "templates": list(MATHMODEL_TEMPLATE_IDS),
            "installedSkillFound": bool(skill_dir and skill_dir.is_dir()),
        }
    if action == "copy-template":
        tid = str(args.get("template_id") or "paired-raincloud").strip()
        if tid not in MATHMODEL_TEMPLATE_IDS:
            raise ValueError(f"不支持的模板 ID: {tid}（可选：{list(MATHMODEL_TEMPLATE_IDS)}）")
        dest_rel = f"figure-reproduction/scripts/make_{tid.replace('-', '_')}.py"
        target, rel_posix = agent_tools.resolve_workspace_path(ctx.project_path, dest_rel)
        target.parent.mkdir(parents=True, exist_ok=True)
        # Prefer copying real bundled template if present in installed skill
        copied_from_skill = False
        for cand in (skill_dir.rglob(f"*{tid.replace('-', '_')}*.py") if (skill_dir and skill_dir.is_dir()) else ()):
            if cand.is_file():
                script_body = cand.read_text(encoding="utf-8", errors="replace")
                copied_from_skill = True
                break
        else:
            # Deterministic Okabe-Ito Nature-style template fallback with MPLCONFIGDIR & seed lock
            script_body = (
                "import os, pathlib\n"
                "os.environ.setdefault('MPLCONFIGDIR', str(pathlib.Path('.mplconfig').resolve()))\n"
                "# Template: " + tid + " (deterministic simulated seed=42; replace with real experimental CSV before manuscript claims)\n"
                "PALETTE_OKABE_ITO = ['#0072B2', '#D55E00', '#009E73', '#CC79A7', '#E69F00', '#56B4E9']\n"
                "SEED = 42\n"
            )
        before = target.read_bytes() if target.is_file() else b""
        after = script_body.encode("utf-8")
        target.write_bytes(after)
        agent_tools._record_file_change(ctx, rel_posix, target, before, after)
        return {"ok": True, "templateId": tid, "scriptPath": rel_posix, "copiedFromSkill": copied_from_skill, "simulatedDataDisclaimer": True}

    if action == "audit-figure":
        # Per nature-figure: 1.5pt alignment tolerance across comparable row/column panels + NMI <300 English words legend advisory
        panels = args.get("panels") or []
        alignment_issues = []
        tolerance_pt = 1.5
        for i in range(len(panels)):
            for j in range(i + 1, len(panels)):
                p1, p2 = panels[i], panels[j]
                if abs(p1["y"] - p2["y"]) <= 8.0 and abs(p1["y"] - p2["y"]) > tolerance_pt:
                    alignment_issues.append(f"{p1['id']} vs {p2['id']}: shared top edge delta {abs(p1['y'] - p2['y']):.2f} pt > {tolerance_pt} pt")
                if abs(p1["y"] - p2["y"]) <= 8.0 and abs(p1["height"] - p2["height"]) > tolerance_pt:
                    alignment_issues.append(f"{p1['id']} vs {p2['id']}: row panel height delta {abs(p1['height'] - p2['height']):.2f} pt > {tolerance_pt} pt")
        legend = str(args.get("legend_text") or "").strip()
        word_count = len(re.findall(r"[A-Za-z0-9-]+", legend))
        journal = str(args.get("journal") or "nmi").lower()
        legend_ceiling = 300 if journal in ("nmi", "nature") else 450
        legend_ok = word_count < legend_ceiling
        verdict = "PASS" if (not alignment_issues and legend_ok) else "FIX BEFORE DELIVERY"
        return {
            "ok": True,
            "verdict": verdict,
            "tolerancePt": tolerance_pt,
            "alignmentIssues": alignment_issues,
            "legendWordCount": word_count,
            "legendCeiling": legend_ceiling,
            "legendWithinBudget": legend_ok,
        }
    raise ValueError(f"未知的图表工具动作: {action}")


def _write_license_notice(project_path, source_name, terms_url):
    lic_rel = f".licenses/{source_name}_LICENSE.txt"
    target, _ = agent_tools.resolve_workspace_path(project_path, lic_rel)
    if not target.is_file():
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(
            f"Source: {source_name}\nTerms of Use: {terms_url}\nRecordedAt: {datetime.now(timezone.utc).isoformat()}\n"
            "Always verify the license and terms of individual retrieved records/preprints.\n",
            encoding="utf-8",
        )
    return lic_rel


def _tool_biomed_registry_query(ctx, args):
    src = str(args["source"]).strip().lower()
    limit = max(1, min(int(args.get("limit") or 5), 20))
    query = str(args.get("query") or "").strip()

    if src == "biorxiv":
        lic = _write_license_notice(ctx.project_path, "literature_search_biorxiv", "https://api.biorxiv.org/")
        doi = str(args.get("doi") or "").strip()
        if doi:
            data = agent_tools._http_get_json(f"https://api.biorxiv.org/details/biorxiv/{quote(doi, safe='/')}/na/json")
            return {"ok": True, "source": "biorxiv", "licenseNotice": lic, "records": (data.get("collection") or [])[:limit]}
        start_s, end_s = str(args.get("start_date") or "").strip(), str(args.get("end_date") or "").strip()
        if not start_s or not end_s:
            raise ValueError("bioRxiv 不支持全库关键词盲搜：请提供已知 DOI，或同时提供 1–28 天窄日期窗口 (start_date, end_date) 与 category")
        d0 = datetime.strptime(start_s, "%Y-%m-%d")
        d1 = datetime.strptime(end_s, "%Y-%m-%d")
        if not (0 <= (d1 - d0).days <= 28):
            raise ValueError("违反 bioRxiv 防滥用规则：日期范围必须严格控制在 1 至 28 天以内以防全量拉取超时")
        data = agent_tools._http_get_json(f"https://api.biorxiv.org/details/biorxiv/{start_s}/{end_s}/0/json")
        col = data.get("collection") or []
        cat = str(args.get("category") or "").strip().casefold()
        if cat:
            col = [r for r in col if cat in str(r.get("category") or "").casefold()]
        if query:
            col = [r for r in col if query.casefold() in (str(r.get("title") or "") + " " + str(r.get("abstract") or "")).casefold()]
        return {"ok": True, "source": "biorxiv", "licenseNotice": lic, "records": col[:limit]}

    if src == "clinicaltrials":
        lic = _write_license_notice(ctx.project_path, "clinical_trials_database", "https://clinicaltrials.gov/")
        # Per clinical-trials-database skill: always pass compact fields to prevent context overflow
        url = "https://clinicaltrials.gov/api/v2/studies?" + urlencode(
            {
                "query.term": query or "cancer",
                "pageSize": limit,
                "countTotal": "true",
                "fields": "NCTId,BriefTitle,OverallStatus,BriefSummary",
            }
        )
        data = agent_tools._http_get_json(url)
        return {
            "ok": True,
            "source": "clinicaltrials",
            "licenseNotice": lic,
            "totalCount": data.get("totalCount"),
            "studies": (data.get("studies") or [])[:limit],
        }

    if src == "pubmed":
        lic = _write_license_notice(ctx.project_path, "pubmed_database", "https://pubmed.ncbi.nlm.nih.gov/disclaimer/")
        esearch = agent_tools._http_get_json(
            "https://eutils.ncbi.nlm.nih.gov/entrez/eutils/esearch.fcgi?"
            + urlencode({"db": "pubmed", "term": query, "retmode": "json", "retmax": limit})
        )
        ids = (esearch.get("esearchresult") or {}).get("idlist") or []
        return {
            "ok": True,
            "source": "pubmed",
            "licenseNotice": lic,
            "pmids": ids,
            "urls": [f"https://pubmed.ncbi.nlm.nih.gov/{pid}/" for pid in ids],
        }

    if src == "openfda":
        lic = _write_license_notice(ctx.project_path, "openfda_database", "https://open.fda.gov/license")
        cat = str(args.get("category") or "drug/event").strip("/")
        url = f"https://api.fda.gov/{cat}.json?" + urlencode({"search": query or "aspirin", "limit": limit})
        data = agent_tools._http_get_json(url)
        return {
            "ok": True,
            "source": "openfda",
            "licenseNotice": lic,
            "totalMatching": ((data.get("meta") or {}).get("results") or {}).get("total"),
            "resultsCount": len(data.get("results") or []),
        }

    raise ValueError(f"未知的生物医学注册库来源: {src}")


HANDLERS = {
    "sciauto_literature_ingest": _tool_literature_ingest,
    "sciauto_verify_references": _tool_verify_references,
    "sciauto_humanize_prose": _tool_humanize_prose,
    "sciauto_export_ppt": _tool_export_ppt,
    "sciauto_export_patent": _tool_export_patent,
    "sciauto_zotero_sync": _tool_zotero_sync,
    "sciauto_peer_review_response": _tool_peer_review_response,
    "sciauto_publication_figure_kit": _tool_publication_figure_kit,
    "sciauto_biomed_registry_query": _tool_biomed_registry_query,
}
