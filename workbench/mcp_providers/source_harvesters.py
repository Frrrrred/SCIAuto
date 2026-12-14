"""20-source bibliographic harvesters, PDF binary verification, and safe arXiv LaTeX extraction (`workbench/mcp_providers/source_harvesters.py`)."""
from __future__ import annotations

import gzip
import io
from itertools import islice
from pathlib import Path
import re
import tarfile
import unicodedata
from urllib.parse import quote, urlencode
import xml.etree.ElementTree as ET

from workbench import agent_tools
from workbench.mcp_providers import extended_sources
from workbench.mcp_providers.extended_sources import (
    _authors, _doi, _published, _text, _values, _year_bounds,
)
from workbench.mcp_providers.schemas_and_sources import (
    SUPPORTED_ACADEMIC_SOURCES,
    _call_fetcher,
    _norm_doi,
    _norm_title_key,
)

from workbench.mcp_providers.search_coverage import _json_window, _nested


def _objects(value):
    return (obj for obj in _values(value) if isinstance(obj, dict))


def _first(rows, key, wanted, path):
    options = (_text(_nested(row, path)) for row in _objects(rows) if row.get(key) == wanted)
    return next(filter(None, options), "")


def _id(value):
    if type(value) is int:
        return str(value)
    return value.strip() if isinstance(value, str) else ""


def _count(value):
    text = _id(value)
    return int(text) if re.fullmatch(r"[0-9]{1,19}", text) else None


def _paper(source, title, authors, doi, year, link="", **fields):
    title = _text(title)
    if not title:
        return None
    return dict(source=source, title=title, authors=list(islice(filter(None, authors), 8)),
                doi=_doi({"doi": doi}), year=year, openAccessUrl=_text(link), **fields)


def _openalex(source, row):
    return _paper(source, _text(row.get("title")) or row.get("display_name"), _authors(row),
                  row.get("doi"), _published(row, ("publication_year",)), _nested(row, "open_access.oa_url"),
                  id=_id(row.get("id")), citedByCount=_count(row.get("cited_by_count")))


def _semantic(source, row):
    return _paper(source, row.get("title"), _authors(row), _nested(row, "externalIds.DOI"),
                  _published(row, ("year",)), _nested(row, "openAccessPdf.url"),
                  id=_id(row.get("paperId")), citedByCount=_count(row.get("citationCount")))


def _europe(source, row):
    names = (a.strip() for a in _text(row.get("authorString")).split(","))
    pmcid = _text(row.get("pmcid"))
    pdf = "https://europepmc.org/backend/ptpmcrender.fcgi?accid=" + quote(pmcid, safe="") + "&blobtype=pdf"
    return _paper(source, _text(row.get("title")).rstrip("."), names, row.get("doi"),
                  _published(row, ("pubYear",)), pdf if pmcid else "",
                  id=pmcid, citedByCount=_count(row.get("citedByCount")))


def _date_parts(row, field):
    for key in (field, "issued"):
        parts = _nested(row, key + ".date-parts")
        if isinstance(parts, list) and parts and isinstance(parts[0], list) and parts[0]:
            return _published({"year": parts[0][0]}, ("year",))


def _crossref_link(source, row, doi):
    if source == "acm" and doi.startswith("10.1145/"):
        return "https://dl.acm.org/doi/pdf/" + quote(doi, safe="/")
    # A shared DOI prefix alone does not identify the preprint server.
    if source in _PREPRINTS and doi.startswith("10.1101/"):
        primary = _text(_nested(row, "resource.primary.URL"))
        if re.match(rf"https?://(?:www\.)?{source}\.org/", primary, re.I):
            return f"https://www.{source}.org/content/{quote(doi, safe='/')}.full.pdf"
    return ""


def _crossref(source, row):
    names = (_text(a.get("name")) or " ".join(filter(None, (_text(a.get("given")), _text(a.get("family")))))
             for a in _objects(row.get("author")))
    year = _date_parts(row, "posted" if source in _PREPRINTS else "published")
    doi = _doi({"doi": row.get("DOI")})
    return _paper(source, row.get("title"), names, doi, year, _crossref_link(source, row, doi))


def _openreview(source, row):
    def value(key):
        field = _nested(row, "content." + key)
        return field.get("value") if isinstance(field, dict) else field
    note = _id(row.get("id"))
    names = map(_text, _values(value("authors")))
    pdf = "https://openreview.net/pdf?" + urlencode({"id":note}) if note else ""
    return _paper(source, value("title"), names, "", None, pdf, id=note)


def _dblp(source, row):
    info = row.get("info")
    if isinstance(info, dict):
        authors = _values(_nested(info, "authors.author"))
        names = (_text(a.get("text") if isinstance(a, dict) else a) for a in authors)
        return _paper(source, _text(info.get("title")).rstrip("."), names, info.get("doi"),
                      _published(info, ("year",)), info.get("ee"), id=_id(info.get("key")))


def _zenodo(source, row):
    md = row.get("metadata")
    if isinstance(md, dict):
        links = (_text(_nested(f,"links.self")) for f in _objects(row.get("files"))
                 if _text(f.get("key")).lower().endswith(".pdf"))
        names = (_text(a.get("name")) for a in _objects(md.get("creators")))
        return _paper(source, md.get("title"), names, _doi(row) or md.get("doi"),
                      _published(md, ("publication_date",)), next(filter(None,links),""), id=_id(row.get("id")))


def _doaj(source, row):
    bib = row.get("bibjson")
    if isinstance(bib, dict):
        names = (_text(a.get("name")) for a in _objects(bib.get("author")))
        return _paper(source, bib.get("title"), names, _first(bib.get("identifier"),"type","doi","id"),
                      _published(bib,("year",)), _first(bib.get("link"),"type","fulltext","url"), id=_id(row.get("id")))


_PREPRINTS = ("biorxiv", "medrxiv")
_CROSSREF = ("crossref", "acm", *_PREPRINTS)
_JSON = {
    **dict.fromkeys(_CROSSREF, ("https://api.crossref.org/works", "query", "rows", _crossref)),
    "openalex": ("https://api.openalex.org/works", "search", "per-page", _openalex),
    "europepmc": ("https://www.ebi.ac.uk/europepmc/webservices/rest/search", "query", "pageSize", _europe),
    "semantic_scholar": ("https://api.semanticscholar.org/graph/v1/paper/search", "query", "limit", _semantic),
    "openreview": ("https://api2.openreview.net/notes/search", "term", "limit", _openreview),
    "dblp": ("https://dblp.org/search/publ/api", "q", "h", _dblp),
    "zenodo": ("https://zenodo.org/api/records", "q", "size", _zenodo),
    "doaj": ("https://doaj.org/api/search/articles/", None, "pageSize", _doaj),
}


def _params(source, query, year):
    if source in _PREPRINTS:
        return {"query": f"{query} {source}", "filter":"prefix:10.1101"}
    if source == "acm":
        return {"filter":"prefix:10.1145"}
    if source in ("dblp", "europepmc"):
        return {"format":"json"}
    if source == "openalex" and year:
        return {"filter":"publication_year:" + year}
    if source == "semantic_scholar":
        return dict(fields="title,authors,year,externalIds,citationCount,openAccessPdf", **({"year":year} if year else {}))
    return {}


def _json_records(source, query, limit, year, fetch):
    url, key, count, parse = _JSON[source]
    params = {key:query} if key else {}
    if not key:
        url += quote(query, safe="")
    params[count] = limit
    params.update(_params(source, query, year))
    rows, _, _ = _json_window(source, fetch(url + "?" + urlencode(params)))
    for row in _objects(rows):
        yield parse(source, row)


def _ncbi(source, query, limit, fetch):
    base = "https://eutils.ncbi.nlm.nih.gov/entrez/eutils/"
    def lookup(action, **params):
        return fetch(base + action + ".fcgi?" + urlencode(dict(db=source, **params, retmode="json")))
    rows, _, _ = _json_window(source, lookup("esearch", term=query, retmax=limit))
    ids = {}
    for value in _values(rows):
        if _count(value) is not None:
            ids[_id(value)] = None
        if len(ids) == limit:
            break
    if not ids:
        return
    summary = lookup("esummary", id=",".join(ids))
    for pid in ids:
        row = _nested(summary, "result." + pid)
        if not isinstance(row, dict) or _id(row.get("uid", pid)) != pid:
            continue
        doi = _first(row.get("articleids"), "idtype", "doi", "value")
        pdf = f"https://www.ncbi.nlm.nih.gov/pmc/articles/PMC{pid}/pdf/" if source == "pmc" else ""
        yield _paper(source, _text(row.get("title")).rstrip("."), _authors(row), doi,
                     _published(row, ("pubdate",)), pdf, id=pid)


def _atom(query, limit, fetch):
    params = {"search_query": "all:" + query, "start":0, "max_results":limit}
    raw = fetch("https://export.arxiv.org/api/query?" + urlencode(params))
    feed = ET.fromstring(raw.get("xml") if isinstance(raw, dict) else raw)
    for entry in feed.findall("{http://www.w3.org/2005/Atom}entry"):
        published = entry.findtext("{*}published", "")
        raw_id = entry.findtext("{*}id", "").strip()
        match = re.fullmatch(r"(?:https?://(?:www\.)?arxiv\.org/abs/|arxiv:)?"
                             r"(\d{4}\.\d{4,5}|[a-z-]+/\d{7})(?:v[1-9]\d*)?", raw_id, re.I)
        aid = match[1] if match else ""
        names = (a.findtext("{*}name", "").strip() for a in entry.findall("{*}author"))
        title = " ".join(entry.findtext("{*}title", "").split())
        yield _paper("arxiv", title, names, "10.48550/arxiv." + aid if aid else "",
                     _published({"date":published}, ("date",)), f"https://arxiv.org/pdf/{aid}.pdf" if aid else "",
                     arxivId=aid, abstract=" ".join(entry.findtext("{*}summary", "").split())[:600],
                     texSourceUrl=f"https://arxiv.org/e-print/{aid}" if aid else "")


def _search_single_source(source: str, query: str, limit: int, year: str, fetcher) -> list[dict]:
    if limit <= 0 or source not in SUPPORTED_ACADEMIC_SOURCES:
        return []
    def fetch(url):
        return _call_fetcher(fetcher, url)

    if source in extended_sources.EXTENDED_SOURCES:
        return extended_sources.search_extended_source(source, query, limit, year, fetch)
    bounds = _year_bounds(year)
    if source == "arxiv":
        rows = _atom(query, limit, fetch)
    elif source in ("pubmed", "pmc"):
        rows = _ncbi(source, query, limit, fetch)
    else:
        rows = _json_records(source, query, limit, year, fetch)
    usable = (r for r in rows if r and (not bounds or bounds[0] <= (r["year"] or 0) <= bounds[1]))
    return list(islice(usable, limit))


def _title_overlap_ratio(expected_title: str, extracted_text: str) -> float:
    exp_tokens = {
        t
        for t in re.findall(r"[a-z0-9]{3,}|[\u4e00-\u9fff]{2,}", unicodedata.normalize("NFKC", expected_title).casefold())
        if t not in {"the", "and", "for", "with", "from", "into", "using", "via", "based"}
    }
    if not exp_tokens:
        return 1.0
    hay = unicodedata.normalize("NFKC", extracted_text).casefold()
    matched = sum(1 for tok in exp_tokens if tok in hay)
    return matched / len(exp_tokens)


def article_identity(text, expected_doi, expected_title, metadata_doi=""):
    """Prefer publication metadata or an explicit article DOI in the title block."""
    front = re.split(r"(?im)^\s*(?:\d+[.、]?\s+)?(?:references|bibliography|参考文献)\b", text, maxsplit=1)[0]
    header = re.split(r"(?im)^\s*(?:abstract|introduction|摘要)\s*[:.]?\s*$", front, maxsplit=1)[0][:1600]
    doi_pattern = r"10\.\d{4,9}/[-._;()/:A-Z0-9]+"
    labeled = re.findall(r"(?:^|\n|[|·])\s*(?:doi\s*:\s*|https?://(?:dx\.)?doi\.org/)("+doi_pattern+r")",header,re.I)
    if re.fullmatch(doi_pattern,header.strip(),re.I):
        labeled.append(header.strip())
    if expected_title:
        for line in header.splitlines():
            match = re.fullmatch(r"(.+?)\s+(?:doi:\s*|https?://(?:dx\.)?doi\.org/)("+doi_pattern+r")[.]?\s*",line,re.I)
            if match and _norm_title_key(match[1]) == _norm_title_key(expected_title):
                labeled.append(match[2])
    printed = {_norm_doi(v).rstrip(".,;)") for v in labeled}
    metadata = {_norm_doi(v).rstrip(".,;)") for v in re.findall(doi_pattern, metadata_doi, re.I)}
    ids = printed | metadata
    wanted = _norm_doi(expected_doi)
    # A header citation without a known title can contradict metadata without
    # being sufficient on its own to establish the identity of this article.
    inline = {_norm_doi(v).rstrip(".,;)") for v in re.findall(
        r"(?:\bdoi\s*:\s*|https?://(?:dx\.)?doi\.org/)("+doi_pattern+r")", header, re.I)}
    if len(ids | inline) > 1 or (wanted and (ids | inline) and wanted not in (ids | inline)):
        return "conflict", f"article DOI mismatch: metadata={sorted(metadata)}, firstPage={sorted(printed | inline)}"
    if wanted and ids == {wanted} and text.strip():
        return "verified", "verified_doi"
    if not wanted and expected_title and _norm_title_key(expected_title) and _norm_title_key(expected_title) in _norm_title_key(header):
        return "verified", "verified_title"
    return "pending", "article identity unconfirmed"


def _verify_pdf_bytes(raw: bytes, *, expected_doi: str = "", expected_title: str = "") -> tuple[bool, str]:
    if not isinstance(raw, (bytes, bytearray)) or len(raw) < 64:
        return False, "Downloaded response is empty or not binary PDF"
    if not bytes(raw[:8]).startswith(b"%PDF-"):
        return False, "Downloaded response lacks %PDF- header (likely HTML login/challenge page)"
    if b"%%EOF" not in bytes(raw[-2048:]):
        return False, "Downloaded PDF is truncated (missing %%EOF trailer)"
    if len(raw) > 50 * 1024 * 1024:
        return False, "PDF exceeds 50 MiB limit"
    if not expected_doi and not expected_title:
        return True, "verified_structure"
    metadata_doi = ""
    try:
        import pypdf

        reader = pypdf.PdfReader(io.BytesIO(raw), strict=False)
        metadata_doi = " ".join(str(v) for k, v in (reader.metadata or {}).items() if k.lower() == "/doi")
        head_text = reader.pages[0].extract_text() or ""
    except ImportError:
        import shutil
        import subprocess
        parser = shutil.which("pdftotext")
        if not parser:
            return False, "article identity unconfirmed: first-page parser unavailable"
        try:
            parsed = subprocess.run([parser,"-f","1","-l","1","-enc","UTF-8","-","-"],
                                    input=raw,capture_output=True,timeout=15)
        except (OSError,subprocess.TimeoutExpired):
            return False, "article identity unconfirmed: first page could not be read"
        if parsed.returncode:
            return False, "article identity unconfirmed: first page could not be parsed"
        info = shutil.which("pdfinfo")
        if not info:
            return False, "article identity unconfirmed: metadata parser unavailable"
        try:
            meta = subprocess.run([info, "-custom", "-"], input=raw, capture_output=True, timeout=15)
        except (OSError, subprocess.TimeoutExpired):
            return False, "article identity unconfirmed: metadata could not be read"
        if meta.returncode:
            return False, "article identity unconfirmed: metadata could not be parsed"
        metadata_doi = " ".join(re.findall(r"(?im)^doi:\s*(.+)$", meta.stdout.decode("utf8", "replace")))
        head_text = parsed.stdout.decode("utf8","replace")
    except Exception as exc:
        return False, f"Corrupt PDF stream: {str(exc)[:140]}"

    status, detail = article_identity(head_text, expected_doi, expected_title, metadata_doi)
    return status == "verified", detail


def _safe_extract_arxiv_tex(archive_bytes: bytes, dest_dir: Path) -> list[str]:
    dest_dir.mkdir(parents=True, exist_ok=True)
    dest_resolved = dest_dir.resolve()
    saved: list[str] = []
    allowed_exts = {".tex", ".bib", ".bbl", ".sty", ".cls", ".txt"}

    try:
        with tarfile.open(fileobj=io.BytesIO(archive_bytes), mode="r:*") as tf:
            total_written = 0
            for member in tf.getmembers():
                if not member.isfile() or member.issym() or member.islnk():
                    continue
                rel = Path(member.name)
                if rel.is_absolute() or ".." in rel.parts:
                    continue
                if rel.suffix.lower() not in allowed_exts or member.size > 8 * 1024 * 1024:
                    continue
                if total_written + member.size > 25 * 1024 * 1024:
                    break
                target = (dest_resolved / rel).resolve()
                if dest_resolved not in target.parents and target != dest_resolved:
                    continue
                target.parent.mkdir(parents=True, exist_ok=True)
                src = tf.extractfile(member)
                if src is None:
                    continue
                data = src.read(8 * 1024 * 1024 + 1)
                target.write_bytes(data)
                total_written += len(data)
                saved.append(target.relative_to(dest_resolved).as_posix())
        return saved
    except tarfile.ReadError:
        # Single-file gzipped .tex submission on arXiv
        try:
            decompressed = gzip.decompress(archive_bytes)
        except OSError:
            decompressed = archive_bytes
        if b"\\documentclass" in decompressed or b"\\begin{document}" in decompressed or b"\\section" in decompressed:
            out_file = dest_resolved / "main.tex"
            out_file.write_bytes(decompressed[: 8 * 1024 * 1024])
            return ["main.tex"]
        raise ValueError("Archive is neither a valid tar bundle nor a LaTeX source file")


def _resolve_confined_mcp_dir(project_path: Path | None, raw_dir: str, default_rel: str) -> Path:
    rel_or_abs = str(raw_dir or default_rel).strip() or default_rel
    if project_path is not None:
        ws = Path(project_path).resolve()
        cand = Path(rel_or_abs)
        if cand.is_absolute():
            cand_res = cand.resolve()
            if ws not in cand_res.parents and cand_res != ws:
                raise PermissionError(f"MCP path escapes workspace root: {rel_or_abs}")
            rel_str = cand_res.relative_to(ws).as_posix()
        else:
            rel_str = rel_or_abs
        target, _ = agent_tools.resolve_workspace_path(ws, rel_str)
        return target
    return Path(rel_or_abs)

