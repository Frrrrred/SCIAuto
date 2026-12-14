"""Deep literature research pipeline with independent-source verification (`workbench/deep_research_pipeline.py`).

Roles:
1. Harvester: multi-source search plus 4-tier deduplication (DOI -> arXiv ID -> PMID -> normalized title).
2. Proposition extractor: picks result-bearing sentences from each paper's abstract (and full text when supplied).
3. Independent verifier: judges each proposition only against *other* papers. Status is one of
   `corroborated` (at least one other paper agrees, i.e. two independent papers), `contradicted`
   (another paper reports the opposite direction), or `single_source` (only its own paper says it).
4. Optional model writer: when `request_fn` is given, the model drafts citation-free synthesis
   sentences, and every sentence is checked against all papers; sentences without support are
   marked `unsupported` and receive no citation.

Without `request_fn` the pipeline is fully deterministic and offline, and reports
`semanticSynthesis: false` so callers know no model-written synthesis was produced.
"""
from __future__ import annotations

import hashlib
from pathlib import Path
import re
import unicodedata

from sciauto import fs_atomic
from workbench import agent_tools, integrity_gates

_RESULT_CUE_RE = re.compile(
    r"\d|\b(?:we\s+(?:find|show|report|observe|demonstrate)|results?\s+show|achiev\w*|outperform\w*)\b|发现|表明|显示|实现",
    re.I,
)
MAX_PROPS_PER_PAPER = 2
MAX_MODEL_SENTENCES = 12


def _norm_doi(v: str) -> str:
    return re.sub(r"^(?:https?://(?:dx\.)?doi\.org/|doi:\s*)", "", str(v or "").strip(), flags=re.I).lower()


def _norm_arxiv(v: str) -> str:
    s = re.sub(r"^(?:arXiv:)", "", str(v or "").strip(), flags=re.I)
    return re.sub(r"v\d+$", "", s).lower()


def _norm_title(v: str) -> str:
    t = unicodedata.normalize("NFKC", str(v or "")).casefold()
    return re.sub(r"[^a-z0-9\u4e00-\u9fff]+", "", t)


def deduplicate_four_tier(papers: list[dict]) -> list[dict]:
    # Determine unambiguous cross-identifiers before grouping any rows. An
    # unversioned preprint shared by two publications cannot pick a DOI by order.
    identified = []
    related_dois = {}
    for paper in papers or ():
        if not isinstance(paper, dict) or not str(paper.get("title") or "").strip():
            continue
        doi = _norm_doi(paper.get("doi"))
        arxiv = _norm_arxiv(paper.get("arxivId") or paper.get("arxiv_id"))
        if not arxiv and doi.startswith("10.48550/arxiv."):
            arxiv = _norm_arxiv(doi.removeprefix("10.48550/arxiv."))
        pmid = str(paper.get("pmid") or "").strip()
        alternate = [key for key in (("arxiv", arxiv), ("pmid", pmid)) if key[1]]
        identified.append((paper, doi, arxiv, alternate))
        if doi:
            for key in alternate:
                related_dois.setdefault(key, set()).add(doi)

    groups = {}
    for paper, doi, arxiv, alternate in identified:
        if not doi and alternate:
            related = set().union(*(related_dois.get(key, ()) for key in alternate))
            if len(related) == 1:
                doi = next(iter(related))
        key = ("doi", doi) if doi else next(iter(alternate), ("title", _norm_title(paper["title"])))
        if not key[1]:
            key = ("row", len(groups))
        if key not in groups:
            groups[key] = dict(paper, canonicalDoi=doi, canonicalArxiv=arxiv, origins=[])
            if doi:
                groups[key]["doi"] = doi
        row = groups[key]
        if not row["canonicalArxiv"] and arxiv:
            row["canonicalArxiv"] = arxiv
        for origin in paper.get("origins") or ():
            if origin not in row["origins"]:
                row["origins"].append(origin)
    return list(groups.values())


def _paper_text(paper: dict) -> str:
    parts = [str(paper.get("abstract") or paper.get("summary") or "")]
    if paper.get("fulltext"):
        parts.append(str(paper["fulltext"]))
    return " ".join(p for p in parts if p).strip()


def _extract_propositions(paper: dict, cite_key: str) -> list[dict]:
    abstract = str(paper.get("abstract") or paper.get("summary") or "").strip()
    sents = integrity_gates.split_sentences(abstract) or ([abstract] if abstract else [])
    picked = [s for s in sents if _RESULT_CUE_RE.search(s)][:MAX_PROPS_PER_PAPER] or sents[:1]
    fulltext = paper.get("fulltext")
    sources = [{"key": cite_key, "text": fulltext}] if fulltext else []
    checks = integrity_gates.assess_claims([(s, None) for s in picked], sources=sources)
    return [
        {
            "citeKey": cite_key,
            "paperTitle": paper["title"],
            "year": paper.get("year"),
            "doi": paper.get("canonicalDoi") or paper.get("doi") or "",
            "claim": s,
            "locator": "Abstract",
            "groundedInFullText": bool(check["supporting"]),
        }
        for s, check in zip(picked, checks, strict=True)
    ]


def _model_synthesis(request_fn, topic: str, propositions: list[dict], sources: list[dict]) -> dict:
    facts = "\n".join(f"- {p['claim']}" for p in propositions[:30])
    prompt = (
        f"Topic: {topic}\nFindings extracted from papers:\n{facts}\n\n"
        "Write a short synthesis, one sentence per line, without citations or invented numbers. "
        "Only restate or contrast the findings above."
    )
    _reason, blocks = request_fn({"max_tokens": 700, "messages": [{"role": "user", "content": prompt}]})
    text = "".join(b.get("text", "") for b in (blocks or ()) if isinstance(b, dict) and b.get("type") == "text")
    lines = []
    for raw in re.split(r"\n+", text):
        line = re.sub(r"^\s*(?:[-*•]|\d+[.)])\s+", "", raw).strip()
        lines.extend(integrity_gates.split_sentences(line, min_length=1))
    rows = []
    lines = lines[:MAX_MODEL_SENTENCES]
    checks = integrity_gates.assess_claims([(line, None) for line in lines], sources=sources)
    for line, verdict in zip(lines, checks, strict=True):
        status = "supported" if verdict["status"] == "corroborated" else verdict["status"]
        rows.append(
            {
                "sentence": line,
                "status": status,
                "citeKeys": sorted({s["key"] for s in verdict["supporting"]}) if status == "supported" else [],
                "contradictedBy": sorted({s["key"] for s in verdict["contradicting"]}),
            }
        )
    return {"sentences": rows, "unsupportedCount": sum(1 for r in rows if r["status"] != "supported")}


def run_deep_research_synthesis(
    workspace_path: str | Path,
    *,
    topic: str,
    raw_papers: list[dict] | None = None,
    sources: list[str] | str = "default",
    max_results: int = 8,
    fetch_fn=None,
    request_fn=None,
) -> dict:
    ws = Path(workspace_path).resolve()
    from workbench.mcp_providers.cache import GLOBAL_MCP_CACHE
    started = GLOBAL_MCP_CACHE.start_search()
    clean_topic = str(topic or "").strip()
    if not clean_topic:
        raise ValueError("请提供综述主题 topic")

    from uuid import uuid4
    coverage = {"searchId": None, "status": "unknown", "attempts": [], "origin": "supplied_papers"}
    if raw_papers is None:
        from workbench import research_mcp_server

        res_s = research_mcp_server.dispatch_research_mcp_tool(
            "paper_search",
            {"query": clean_topic, "sources": sources, "max_results": max_results, "project_path": str(ws)},
            fetch_fn=fetch_fn,
        )
        coverage = res_s["coverage"]
        harvested = list(res_s.get("items") or ())
    else:
        harvested = list(raw_papers)
    deduped = deduplicate_four_tier(harvested)

    keyed = [(f"P{idx:02d}", paper) for idx, paper in enumerate(deduped, 1)]
    source_texts = [{"key": key, "text": _paper_text(paper)} for key, paper in keyed]
    propositions = [prop for key, paper in keyed for prop in _extract_propositions(paper, key)]

    items: list[dict] = []
    contradictions: list[dict] = []
    seen_pairs: set[frozenset] = set()
    checks = integrity_gates.assess_claims([(p["claim"], p["citeKey"]) for p in propositions], sources=source_texts)
    for prop, verdict in zip(propositions, checks, strict=True):
        items.append(
            {
                **prop,
                "status": verdict["status"],
                "supportingSources": verdict["supporting"],
                "contradictingSources": verdict["contradicting"],
            }
        )
        for c in verdict["contradicting"]:
            pair = frozenset((prop["citeKey"], c["key"]))
            if pair in seen_pairs:
                continue
            seen_pairs.add(pair)
            contradictions.append(
                {
                    "claimKey": prop["citeKey"],
                    "claim": prop["claim"],
                    "againstKey": c["key"],
                    "againstSentence": c["sentence"],
                    "sharedTerms": c["sharedTerms"],
                }
            )

    synthesis = _model_synthesis(request_fn, clean_topic, propositions, source_texts) if callable(request_fn) else None
    counts = {s: sum(1 for it in items if it["status"] == s) for s in ("corroborated", "contradicted", "single_source")}

    slug = re.sub(r"[^a-z0-9\u4e00-\u9fff_-]+", "-", clean_topic.lower()).strip("-")[:40] or "topic"
    target, rel_posix = agent_tools.resolve_workspace_path(ws, f"docs/literature/topic-{slug}.md")
    target.parent.mkdir(parents=True, exist_ok=True)
    md = [
        f"# Literature Ledger — {clean_topic}",
        "",
        f"- Review started (ns): {started}",
        f"- Search coverage: {coverage['status']} · search ID: {coverage['searchId']}",
        *[f"- {a['source']} ({a['provider']}): {a['state']} · count {a['rawCount']} · {a['error'] or ''}" for a in coverage['attempts']],
        f"- Harvested: {len(harvested)} · After 4-tier dedup: {len(deduped)}",
        f"- Propositions: {len(items)} · corroborated {counts['corroborated']} · contradicted {counts['contradicted']} · single source {counts['single_source']}",
        f"- Model-written synthesis: {'yes' if synthesis else 'no (deterministic ledger only)'}",
        "",
        "## Propositions",
    ]
    for it in items:
        support = ", ".join(s["key"] for s in it["supportingSources"]) or "-"
        against = ", ".join(s["key"] for s in it["contradictingSources"]) or "-"
        md.append(f"- [{it['citeKey']}] {it['claim']} — `{it['status']}` (supported by: {support}; contradicted by: {against})")
    md += ["", "## Contradictions"]
    md += [f"- [{c['claimKey']}] vs [{c['againstKey']}]: {c['claim']} ⟷ {c['againstSentence']}" for c in contradictions] or ["- none found"]
    if synthesis:
        md += ["", "## Model-written synthesis (checked sentence by sentence)"]
        md += [
            f"- {r['sentence']} — `{r['status']}`" + (f" [{', '.join(r['citeKeys'])}]" if r["citeKeys"] else "")
            for r in synthesis["sentences"]
        ]
    md += ["", "## Sources"]
    md += [f"- [{key}] {p['title']} ({p.get('year') or 'n.d.'})" + (f" · DOI {p['canonicalDoi']}" if p.get("canonicalDoi") else "") for key, p in keyed]
    import json
    for key,paper in keyed:
        if paper["origins"]:
            md.append(f"- {key} origins: " + json.dumps(paper["origins"], ensure_ascii=False))
    md.extend(["","## Search receipt","",chr(96)*3+"json",json.dumps(coverage,ensure_ascii=False,indent=2),chr(96)*3])
    content = ("\n".join(md) + "\n").encode("utf-8")
    version_file = target.parent / "runs" / (uuid4().hex + ".md")
    version_file.parent.mkdir(parents=True, exist_ok=True)
    fs_atomic.atomic_write_bytes(version_file, content)
    with fs_atomic.cross_process_lock(target):
        previous = target.read_text(encoding="utf8") if target.exists() else ""
        generation = re.search(r"(?m)^- Review started \(ns\): (\d+)$",previous)
        if not generation or int(generation[1]) <= started:
            fs_atomic.atomic_write_bytes(target, content)

    return {
        "ok": True,
        "topic": clean_topic,
        "rawCount": len(harvested),
        "deduplicatedCount": len(deduped),
        "sources": [{"key": key, "title": paper["title"], "doi": paper["canonicalDoi"],
                     "origins": paper["origins"]} for key, paper in keyed],
        "topicLedgerPath": rel_posix,
        "ledgerVersionPath": version_file.relative_to(ws).as_posix(),
        "coverage": coverage,
        "ledgerSha256": hashlib.sha256(content).hexdigest(),
        "semanticSynthesis": synthesis is not None,
        "synthesis": synthesis,
        "contradictions": contradictions,
        "groundingReport": {
            "totalClaims": len(items),
            "corroboratedClaims": counts["corroborated"],
            "contradictedClaims": counts["contradicted"],
            "singleSourceClaims": counts["single_source"],
            "statusDefinitions": {
                "corroborated": "At least one other paper reports the same finding (two independent papers).",
                "contradicted": "Another paper reports the opposite direction on the same topic terms.",
                "single_source": "Only the originating paper states this; not independently verified.",
            },
            "items": items,
        },
    }
