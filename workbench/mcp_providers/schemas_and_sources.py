"""MCP tool schemas, 20-source catalog, HTTP fetcher, and query normalizers (`workbench/mcp_providers/schemas_and_sources.py`)."""
from __future__ import annotations

import json
import os
import re
import unicodedata
from contextlib import nullcontext
from urllib.parse import urlsplit
from urllib.request import ProxyHandler, Request, build_opener

from sciauto.public_http import use_system_proxy
from .search_diagnostics import ResponseError, check_markup, respect_backoff

SUPPORTED_ACADEMIC_SOURCES = (
    "openalex",
    "arxiv",
    "pubmed",
    "pmc",
    "europepmc",
    "crossref",
    "acm",
    "semantic_scholar",
    "openreview",
    "dblp",
    "biorxiv",
    "medrxiv",
    "zenodo",
    "doaj",
    "core",
    "openaire",
    "hal",
    "iacr",
    "chemrxiv",
    "base",
)
DEFAULT_SEARCH_SOURCES = ("openalex", "arxiv", "semantic_scholar", "europepmc")
DEFAULT_RESULTS_PER_SOURCE = 6
MAX_RESULTS_PER_SOURCE = 25
MAX_SEARCH_ITEMS = 75  # Preserve the largest previous response budget, independent of source count.

MCP_TOOLS = [
    {"name":"bound_scientific_cli","description":"Inspect registered scientific operations and use a host-bound project receipt.",
     "inputSchema":{"type":"object","properties":{"action":{"enum":["schemas","preview","execute","status","artifact"]},
     "tool":{"type":"string"},"source_path":{"type":"string"},"sourceSha256":{"type":"string"},"actionId":{"type":"string"}},"additionalProperties":False}},
    {
        "name": "paper_search",
        "description": (
            f"Search {', '.join(SUPPORTED_ACADEMIC_SOURCES)} concurrently. "
            f"Default sources: {', '.join(DEFAULT_SEARCH_SOURCES)}. "
            "If every default source fails, try Crossref once. Explicit lists never expand. "
            f"Returns up to {MAX_SEARCH_ITEMS} deduplicated papers, rotating sources when capped. "
            "count is the number returned. See coverage for source status, uniqueCount and omittedCount."
        ),
        "inputSchema": {
            "type": "object",
            "properties": {
                "query": {"type": "string", "description": "Keywords, paper title, or DOI."},
                "sources": {
                    "oneOf": [
                        {"type": "string", "description": "'all', 'default', or comma-separated source names."},
                        {"type": "array", "items": {"type": "string"}},
                    ],
                    "default": "default",
                },
                "max_results": {"type": "integer", "default": DEFAULT_RESULTS_PER_SOURCE,
                                "minimum": 1, "maximum": MAX_RESULTS_PER_SOURCE,
                                "description": "Requested results per source before deduplication."},
                "year": {"type": "string", "description": "Optional publication year filter (e.g. '2024' or '2022-2026')."},
            },
            "required": ["query"],
        },
    },
    {
        "name": "paper_citation_graph",
        "description": "Retrieve one citation hop by DOI or OpenAlex work ID. Inspect coverage.status and missingIds before interpreting an empty or incomplete graph.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "identifier": {"type": "string", "description": "DOI (e.g. 10.1038/...) or OpenAlex ID (W...)."},
                "direction": {"type": "string", "enum": ["citing", "referenced"], "default": "citing"},
                "max_results": {"type": "integer", "minimum": 1, "maximum": 25, "default": 10},
            },
            "required": ["identifier"],
        },
    },
    {
        "name": "paper_fetch_arxiv_tex",
        "description": (
            "Download and safely extract arXiv LaTeX (.tex/.bib) source files into ref-papers/<arxiv_id>/ "
            "for high-fidelity equation and method reading."
        ),
        "inputSchema": {
            "type": "object",
            "properties": {
                "arxiv_id": {"type": "string", "description": "arXiv identifier such as '2401.12345' or '1706.03762'."},
                "save_dir": {"type": "string", "default": "ref-papers"},
            },
            "required": ["arxiv_id"],
        },
    },
    {
        "name": "paper_download_verified_pdf",
        "description": (
            "Download an open-access PDF with 4-tier fallback and verify PDF magic bytes + first-3-page "
            "DOI/title overlap before atomic save (blocks HTML challenge pages and wrong papers)."
        ),
        "inputSchema": {
            "type": "object",
            "properties": {
                "pdf_url": {"type": "string", "description": "Direct PDF URL if known."},
                "doi": {"type": "string", "description": "Optional DOI for OA fallback and verification."},
                "expected_title": {"type": "string", "description": "Expected paper title for identity verification."},
                "save_dir": {"type": "string", "default": "ref-papers/pdfs"},
            },
        },
    },
    {
        "name": "paper_extract_sections",
        "description": "Extract structured academic sections (Abstract, Methods, Results, Conclusion) from a local PDF inside an isolated subprocess.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "pdf_path": {"type": "string", "description": "Relative PDF filename under pdf_root."},
                "pdf_root": {"type": "string", "default": "ref-papers/pdfs"},
                "max_pages": {"type": "integer", "default": 35},
                "max_chars": {"type": "integer", "default": 64000},
            },
            "required": ["pdf_path"],
        },
    },
    {
        "name": "dataset_verify",
        "description": "Verify public HuggingFace dataset existence, license, download count, and split files before running experiments.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "dataset_id": {"type": "string", "description": "HuggingFace dataset repo ID (e.g. 'squad' or 'glue')."},
            },
            "required": ["dataset_id"],
        },
    },
    {
        "name": "citation_verify",
        "description": "Verify BibTeX/reference metadata across Crossref, OpenAlex, arXiv, and PubMed (L1) plus optional claim entailment (L3).",
        "inputSchema": {
            "type": "object",
            "properties": {
                "entry": {"type": "object", "description": "Reference dict (doi, arxivId, pmid, title, author, year, journal, volume, pages)."},
                "claim": {"type": "string", "description": "Optional attributed manuscript claim for L3 entailment."},
                "source_excerpt": {"type": "string", "description": "Optional verbatim excerpt from primary source."},
                "locator": {"type": "string", "description": "Optional section/page/table/equation locator."},
            },
            "required": ["entry"],
        },
    },
    {
        "name": "prose_deai_audit",
        "description": "Run quantitative 6-metric English SCI de-AI prose audit and CoT leakage cleanup preview.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "text": {"type": "string", "description": "Manuscript paragraph or section text."},
                "humanize": {"type": "boolean", "default": True},
                "lang": {"type": "string", "default": "en"},
            },
            "required": ["text"],
        },
    },
    {
        "name": "integrity_failure_audit",
        "description": "Audit analysis code, manuscript claims, and review convergence across the 7 analytical failure modes.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "code_text": {"type": "string"},
                "manuscript_text": {"type": "string"},
                "round_index": {"type": "integer", "default": 1},
                "evidence_score": {"type": "number", "default": 4.0},
            },
        },
    },
    {
        "name": "dag_workflow_validate",
        "description": "Validate a declarative research DAG topology and preview conflict-free parallel execution waves.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "objective": {"type": "string"},
                "nodes": {"type": "array", "items": {"type": "object"}},
                "max_concurrency": {"type": "integer"},
            },
            "required": ["nodes"],
        },
    },
    {
        "name": "paper_translate_arxiv_tex",
        "description": "Translate extracted arXiv LaTeX (.tex) source into terminology-locked Chinese/bilingual LaTeX while locking all \\cite, \\ref, \\label, and math environments verbatim.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "tex_path": {"type": "string", "description": "Workspace-relative .tex path (e.g. ref-papers/1706.03762/main.tex)."},
                "tex_source": {"type": "string", "description": "Inline LaTeX source when tex_path is omitted."},
                "glossary": {"type": "object", "description": "Terminology mapping {EnglishTerm: ChineseTerm}."},
                "compile_pdf": {"type": "boolean", "description": "Also compile the saved _zh.tex with XeLaTeX in the typesetter container."},
            },
        },
    },
]

_TOOL_ALIASES = {
    "academic_search": "paper_search",
    "search_papers": "paper_search",
    "verify_doi_bibtex": "citation_verify",
}


def _public_query(query):
    """Use the native search privacy gate. Keep standalone publication IDs intact."""
    from .query_privacy import public_query

    if not query:
        raise ValueError("query is required")
    if len(query) > 300:
        raise ValueError("检索词不得超过 300 字符")
    public = public_query(query)["sanitizedQuery"]
    if not public:
        raise ValueError("检索词只包含本地私有信息，请使用公开主题词")
    return public


def _provider_request(url, raw, host):
    headers = {"User-Agent": "SCIAuto-Research-MCP/2.0 (MIT; Academic Research Workbench)"}
    if not raw and host != "export.arxiv.org":
        headers["Accept"] = "application/json"
    # Strip ambient credentials for OpenReview public notes privacy
    req = Request(url, headers=headers)
    if urlsplit(url).netloc=="api.core.ac.uk" and os.environ.get("CORE_API_KEY"):
        req.add_unredirected_header("Authorization","Bearer "+os.environ["CORE_API_KEY"])
    return req


def _default_fetch(url: str, raw: bool = False):
    opener = build_opener() if use_system_proxy(default=False) else build_opener(ProxyHandler({}))
    host = urlsplit(url).hostname
    req = _provider_request(url, raw, host)
    with (nullcontext() if raw else respect_backoff(url)), opener.open(req, timeout=15) as resp:
        status = getattr(resp, "status", None)
        data = resp.read(52 * 1024 * 1024)
    if raw:
        return data
    check_markup(data, status)
    if host == "export.arxiv.org":
        return {"xml": data.decode("utf-8", errors="replace")}
    try:
        return json.loads(data.decode("utf-8-sig"))
    except ValueError as exc:
        raise ResponseError(status) from exc


def _call_fetcher(fetcher, url: str, *, raw: bool = False):
    if not raw:
        # A response parser's own TypeError must never replay a search request.
        return fetcher(url)
    try:
        return fetcher(url, raw=raw)
    except TypeError:
        out = fetcher(url)
        if raw and isinstance(out, str):
            return out.encode("utf-8")
        return out


def _norm_title_key(title: str) -> str:
    t = unicodedata.normalize("NFKC", str(title or "")).casefold()
    return re.sub(r"[^a-z0-9\u4e00-\u9fff]+", "", t)


def _norm_doi(val: str) -> str:
    return re.sub(r"^(?:https?://(?:dx\.)?doi\.org/|doi:\s*)", "", str(val or "").strip(), flags=re.I).lower()


def _parse_sources(raw_sources) -> list[str]:
    if raw_sources in (None, "", "default"):
        return list(DEFAULT_SEARCH_SOURCES)
    if raw_sources == "all":
        return list(SUPPORTED_ACADEMIC_SOURCES)
    if isinstance(raw_sources, str):
        parts = [p.strip().lower() for p in raw_sources.split(",") if p.strip()]
    elif isinstance(raw_sources, (list, tuple, set)):
        parts = [str(p).strip().lower() for p in raw_sources if str(p).strip()]
    else:
        raise ValueError("请提供文献检索来源名称")
    return _source_names(parts)


def _source_names(parts):
    alias_map = {"semantic": "semantic_scholar", "s2": "semantic_scholar",
                 "semantic scholar": "semantic_scholar", "europe pmc": "europepmc"}
    resolved = [alias_map.get(p, p) for p in parts]
    if not resolved or any(not re.fullmatch(r"[a-z0-9_-]{1,48}", name) for name in resolved):
        raise ValueError("请提供文献检索来源名称，不能使用 URL 或路径")
    return list(dict.fromkeys(resolved))

