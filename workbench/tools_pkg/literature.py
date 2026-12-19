"""Read-only provider requests. The conversation owner alone checks the lease."""
from concurrent.futures import FIRST_COMPLETED, ThreadPoolExecutor, wait
from functools import partial
import re
from time import monotonic
from urllib.error import HTTPError
from urllib.parse import quote, urlencode
import xml.etree.ElementTree as ET

from workbench.mcp_providers.schemas_and_sources import _norm_doi
from workbench.mcp_providers.search_coverage import _json_window, _window_state, coverage_status
from workbench.mcp_providers.search_diagnostics import respect_backoff, source_error


SEARCH_SECONDS = 15
# DNS resolution can outlive a socket timeout. Bound outstanding work across chats.
_POOL = ThreadPoolExecutor(max_workers=8, thread_name_prefix="sciauto-literature")
EUROPE_PMC = "https://www.ebi.ac.uk/europepmc/webservices/rest/"
ARXIV = re.compile(
    r"(?:arxiv:\s*)?((?:[0-9]{2}(?:0[1-9]|1[012])\.[0-9]{4,5}|[a-z][a-z0-9.-]+/[0-9]{7})(?:v[1-9][0-9]*)?)",
    re.I,
)


def _crossref(item):
    years = (item.get("published") or {}).get("date-parts") or [[]]
    names = [" ".join(filter(None, (a.get("given"), a.get("family")))) for a in item.get("author", [])[:6]]
    return dict(source="Crossref", doi=(item.get("DOI") or "").lower(),
                title=next(iter(item.get("title") or []), ""), authors=names, year=next(iter(years[0]), None))


def _openalex(item):
    location = item.get("best_oa_location") or {}
    names = [a["author"]["display_name"] for a in item.get("authorships", [])[:6] if a.get("author")]
    return dict(source="OpenAlex", doi=_norm_doi(item.get("doi")), title=item.get("display_name", ""),
                authors=names, year=item.get("publication_year"), oaUrl=location.get("pdf_url") or location.get("landing_page_url"))


def _europe(item):
    names = [x.strip() for x in (item.get("authorString") or "").split(",") if x.strip()][:6]
    return dict(source="EuropePMC", doi=(item.get("doi") or "").lower(), pmcid=item.get("pmcid") or "",
                title=item.get("title") or "", authors=names, abstract=(item.get("abstractText") or "")[:900],
                year=int(item["pubYear"]) if str(item.get("pubYear", "")).isdigit() else None)


def europe_url(query, limit):
    return EUROPE_PMC + "search?" + urlencode(dict(query=query, format="json", resultType="core", pageSize=limit))


def request(fetch, url):
    with respect_backoff(url):
        return fetch(url)


def _records(fetch, url, source, parse, limit):
    data = request(fetch, url)
    raw, total, _ = _json_window(source, data)
    if not isinstance(raw, list):
        raise ValueError("Invalid provider results")
    rows = [parse(item) for item in raw[:limit]]
    if any(not row["title"] for row in rows):
        raise ValueError("Missing title")
    return rows, len(raw), total


def _requests(query, limit, fetch, arxiv, doi):
    exact = {"filter": "doi:" + doi} if doi else {}
    cr = "https://api.crossref.org/works?" + urlencode({**(exact or {"query.bibliographic": query}), "rows": limit})
    oa = "https://api.openalex.org/works?" + urlencode({
        **(exact or {"search": query}), "per_page": limit,
        "select": "id,doi,display_name,authorships,publication_year,best_oa_location"})
    epmc = europe_url(f'DOI:"{doi}"' if doi else query, limit)
    return {
        "Crossref": partial(_records, fetch, cr, "crossref", _crossref, limit),
        "OpenAlex": partial(_records, fetch, oa, "openalex", _openalex, limit),
        "EuropePMC": partial(_records, fetch, epmc, "europepmc", _europe, limit),
        "arXiv": partial(arxiv, doi or query, limit),
    }


def _exact_rows(operation, doi, source):
    rows, count, total = operation()
    if source == "arXiv":
        # A free-text match can also refer to a different paper's DOI.
        rows = [row for row in rows if _norm_doi(row.get("doi")) == doi]
    for row in rows:
        _check_doi(row, doi)
        row["doi"] = doi
    return rows, count, total


def failure(exc):
    try:
        return {k: v for k, v in source_error(exc).items() if v is not None}
    finally:
        if isinstance(exc, HTTPError):
            exc.close()


def _attempt(request, deadline):
    start = monotonic()
    try:
        if start >= deadline:
            raise TimeoutError()
        rows, count, total = request()
        state = _window_state(count, total, len(rows))
        info = dict(state=state, rawCount=count)
        if re.fullmatch(r"[0-9]{1,19}", str(total)):
            info["reportedTotal"] = int(total)
        if state == "complete" and not rows:
            info["state"] = "empty"
    except Exception as exc:
        rows = []
        info = failure(exc)
        info["state"] = info["errorCode"]
    return rows, dict(info, elapsedMs=round(1000 * (monotonic() - start)))


def _gather(guard, requests):
    deadline = monotonic() + SEARCH_SECONDS
    jobs = {}
    try:
        for source, request in requests.items():
            guard()
            jobs[source] = _POOL.submit(_attempt, request, deadline)
        pending = set(jobs.values())
        while pending and (left := deadline - monotonic()) > 0:
            _, pending = wait(pending, timeout=min(0.5, left), return_when=FIRST_COMPLETED)
            guard()
        timeout = dict(failure(TimeoutError()), state="timeout", elapsedMs=round(1000 * SEARCH_SECONDS))
        return {name: ([], timeout) if job in pending else job.result() for name, job in jobs.items()}
    finally:
        for job in jobs.values():
            job.cancel()


def _selected(requests, options):
    if "sources" not in options:
        return requests
    names = {name.lower(): name for name in requests}
    selected = options["sources"]
    if not isinstance(selected, list) or not 1 <= len(selected) <= len(requests):
        raise ValueError("文献来源必须是非空列表")
    result = {}
    for item in selected:
        name = names.get(item.strip().lower()) if isinstance(item, str) else None
        if not name:
            raise ValueError("未知文献来源，请选择 " + "、".join(requests))
        result[name] = requests[name]
    return result


def search(guard, query, limit, fetch, arxiv, options):
    from workbench.joint_plan import DOI
    candidate = _norm_doi(query)
    doi = candidate if DOI.fullmatch(candidate) else ""
    requests = _selected(_requests(query, limit, fetch, arxiv, doi), options)
    if doi:
        requests = {name: partial(_exact_rows, op, doi, name) for name, op in requests.items()}
    responses = _gather(guard, requests)
    papers, attempts, warnings = [], [], []
    for name, (rows, info) in responses.items():
        papers.extend(rows)
        attempts.append(dict(info, source=name, count=len(rows)))
        if "errorCode" in info:
            warnings.append(f"{name}: {info['errorCode']}")
    states = ["failed" if "errorCode" in a else "complete" if a["state"] == "empty" else a["state"]
              for a in attempts]
    status = coverage_status(states)
    coverage = {"status": status, "attempts": attempts}
    if doi:
        # Count works separately from the original, per-provider evidence rows.
        coverage.update(uniqueCount=int(bool(papers)), sourcesMatched=[a["source"] for a in attempts if a["count"]])
    return dict(ok=status != "failed", query=query, count=len(papers), papers=papers, warnings=warnings,
                coverage=coverage)


def _check_doi(item, doi):
    if not isinstance(item, dict) or _norm_doi(item.get("doi")) != doi:
        raise ValueError("文献来源返回的 DOI 缺失或不匹配")


def _epmc_record(doi, fetch):
    data = request(fetch, europe_url(f'DOI:"{doi}"', 1))
    rows = data["resultList"]["result"]
    if not isinstance(rows, list):
        raise ValueError("Invalid Europe PMC response")
    if rows:
        _check_doi(rows[0], doi)
        return rows[0]
    return {}


def _epmc_text(pmcid, read_xml):
    excerpts = request(read_xml, EUROPE_PMC + pmcid + "/fullTextXML")
    if excerpts:
        return dict(source="EuropePMC-XML", pmcid=pmcid, excerpts=excerpts)


def _try_epmc(operation, warnings):
    try:
        return operation()
    except PermissionError:
        raise
    except (OSError, ValueError, LookupError, TypeError, ET.ParseError) as exc:
        warnings.append("EuropePMC: " + failure(exc)["error"])


def _epmc(doi, guard, fetch, read_xml, warnings):
    hit = _try_epmc(partial(_epmc_record, doi, fetch), warnings) or {}
    pmcid = hit.get("pmcid")
    if re.fullmatch(r"PMC[0-9]+", str(pmcid)):
        guard()
        xml = _try_epmc(partial(_epmc_text, pmcid, read_xml), warnings)
        if xml:
            return xml
    abstract = hit.get("abstractText")
    if isinstance(abstract, str) and abstract.strip():
        return dict(source="EuropePMC-Abstract", excerpts=[abstract[:2500]])


def _openalex_abstract(doi, fetch):
    record = request(fetch, "https://api.openalex.org/works/https://doi.org/" + quote(doi, safe="/"))
    _check_doi(record, doi)
    inverse = record.get("abstract_inverted_index") or {}
    words = sorted((pos, word) for word, positions in inverse.items() for pos in positions)
    abstract = " ".join(w for _, w in words)
    return dict(source="OpenAlex", title=record.get("display_name", ""), excerpts=[abstract] if abstract else [])


def read_doi(identifier, guard, fetch, read_xml):
    from workbench.joint_plan import DOI
    from workbench.mcp_providers.query_privacy import public_query
    doi = _norm_doi(identifier)
    if not DOI.fullmatch(doi) or public_query(doi)["redacted"]:
        raise ValueError("请提供有效的公开 DOI")
    warnings = []
    result = _epmc(doi, guard, fetch, read_xml, warnings)
    if not result:
        guard()
        result = _openalex_abstract(doi, fetch)
    return dict(result, ok=bool(result["excerpts"]), identifier=doi, warnings=warnings)


def web_page(identifier, needle, fetch):
    from workbench import public_search
    public_search.check_url(identifier)
    receipt = dict(ok=False, source="OpenAccess-Web", identifier=identifier, excerpts=[], untrusted=True)
    try:
        raw = request(fetch, identifier)
    except (OSError, ValueError) as exc:
        details = failure(exc)
        return dict(receipt, **details, needsHumanTakeover=details.get("httpStatus") in (401, 403))
    gate = public_search.check_gate(raw)
    if gate:
        return {**receipt, **gate}
    if raw.lstrip().startswith("%PDF-") or "\x00" in raw[:4096]:
        return dict(receipt, status="unsupported_content", error="请改用文献下载或文件读取工具")
    page = public_search.PageText(raw[:512 * 1024])
    if not public_search.has_body(page):
        return dict(receipt, status="empty_page", error="未找到静态正文，页面可能需要浏览器渲染")
    chunks = (page.body[i:i + 700] for i in range(0, min(len(page.body), 14000), 700))
    excerpts = [chunk for chunk in chunks if needle.casefold() in chunk.casefold()][:15]
    return dict(receipt, ok=bool(excerpts), excerpts=excerpts, title=page.title[:240])
