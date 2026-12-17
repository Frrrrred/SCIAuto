"""Per-source observations shared by the research MCP, review and public desk."""
import re
import xml.etree.ElementTree as ET
from itertools import islice, zip_longest
from .schemas_and_sources import MAX_SEARCH_ITEMS, _call_fetcher, _norm_doi, _norm_title_key
from .search_diagnostics import source_error


def _nested(obj, path):
    for part in path.split("."):
        if not isinstance(obj,dict):
            return None
        obj=obj.get(part)
    return obj


_WINDOW_FIELDS = {
    "openalex": ("results", "meta.count"), "base": ("results", "meta.count"),
    **dict.fromkeys(("crossref", "acm", "biorxiv", "medrxiv"), ("message.items", "message.total-results")),
    "semantic_scholar": ("data", "total"),
    **dict.fromkeys(("pubmed", "pmc"), ("esearchresult.idlist", "esearchresult.count")),
    "europepmc": ("resultList.result", "hitCount"), "openreview": ("notes", "count"),
    "dblp": ("result.hits.hit", "result.hits.@total"), "zenodo": ("hits.hits", "hits.total"),
    "hal": ("response.docs", "response.numFound"), "iacr": ("results", "total"),
    "chemrxiv": ("itemHits", "totalCount"),
}
_ALTERNATE_ROWS = {"hal": "results", "iacr": "papers", "chemrxiv": "results"}


def _json_window(source, raw):
    path, total = _WINDOW_FIELDS.get(source, ("results", "totalHits"))
    rows = _nested(raw, path)
    if source in _ALTERNATE_ROWS and (rows is None or rows == []):
        alternate = _nested(raw, _ALTERNATE_ROWS[source])
        if isinstance(alternate, list) or rows is None:
            rows = alternate
    return rows, _nested(raw, total), path


def response_window(source,url,raw):
    if source=="arxiv":
        xml=raw.get("xml") if isinstance(raw,dict) else raw
        feed=ET.fromstring(xml)
        if feed.tag!="{http://www.w3.org/2005/Atom}feed":
            raise ValueError("unexpected arXiv response")
        entries=feed.findall("{*}entry")
        if any(e.findtext("{*}title","").lower()=="error" for e in entries):
            raise ValueError("arXiv returned an error")
        return len(entries),feed.findtext("{*}totalResults")
    if not isinstance(raw,dict) or raw.get("error") or raw.get("status") in ("error","failed"):
        raise ValueError("invalid provider response")
    if source in ("pubmed","pmc") and "esummary" in url:
        if not isinstance(raw.get("result"),dict):
            raise ValueError("missing publication summaries")
        return None,None
    rows,amount,path=_json_window(source,raw)
    if rows is None and str(amount)=="0":
        rows=[]
    if not isinstance(rows,list):
        raise ValueError("missing provider result collection: "+path)
    if isinstance(amount,dict):
        amount=amount.get("value") if amount.get("relation", "eq") == "eq" else None
    return len(rows),amount


def failed_source(exc, calls):
    details = source_error(exc)
    if calls:
        calls[-1].update(details)
    return [], "failed", details["error"], details["retryAfter"], calls


def observe_source(adapter,source,query,limit,year,fetcher):
    from .extended_sources import _year_bounds

    bounds = _year_bounds(year)
    calls=[]
    def fetch(url,*,raw=False):
        request={"url":url,"rawCount":None,"reportedTotal":None}
        calls.append(request)
        response=_call_fetcher(fetcher,url,raw=raw)
        n,total=response_window(source,url,response)
        request.update(rawCount=n,reportedTotal=total)
        return response
    try:
        items=adapter(source,query,limit,year,fetch)
    except (OSError,ValueError,TypeError,KeyError,RuntimeError,ET.ParseError) as exc:
        return failed_source(exc, calls)
    if bounds:
        items = [row for row in items if str(row.get("year", "")).isdigit()
                 and bounds[0] <= int(row["year"]) <= bounds[1]]
    window = next((q for q in calls if q["rawCount"] is not None), {})
    state = _window_state(window.get("rawCount", len(items)), window.get("reportedTotal"), len(items))
    return items, state, None, None, calls


def _window_state(raw_count, total, normalized_count):
    if raw_count != normalized_count:
        return "partial"
    if not re.fullmatch(r"[0-9]{1,19}", str(total)) or int(total) < raw_count:
        return "unknown"
    return "partial" if int(total) > raw_count else "complete"


def coverage_status(states):
    states = list(states)
    if not states or all(s == "unknown" for s in states):
        return "unknown"
    if all(s == "complete" for s in states):
        return "complete"
    if all(s in {"failed", "unsupported"} for s in states):
        return "failed"
    return "partial"


def _identity(row, provider, position):
    doi = _norm_doi(row.get("doi"))
    if doi:
        return ("doi", doi)
    identifier = row.get("id")
    if identifier:
        return ("record", provider, identifier)
    # A title alone cannot distinguish editions or unrelated same-name records.
    title = _norm_title_key(row.get("title"))
    if title and row.get("year") and row.get("authors"):
        return ("metadata", title, row["year"], tuple(row["authors"]))
    return ("unidentified", position)


def source_window(items, limit):
    """Keep existing order unless capped, then rotate in source order preserving local rank."""
    if len(items) <= limit:
        return items
    groups = {}
    for item in items:
        groups.setdefault(item.get("source"), []).append(item)
    ranked = (item for batch in zip_longest(*groups.values()) for item in batch if item is not None)
    return list(islice(ranked, limit))


def _failure_metadata(state, requests):
    if state == "unsupported":
        return {"errorCode": "unsupported"}
    if state != "failed":
        return {}
    detail = requests[-1] if requests else {}
    return dict(errorCode=detail.get("errorCode", "provider_error"), httpStatus=detail.get("httpStatus"),
                skippedDuringBackoff=detail.get("skippedDuringBackoff", False),
                retryAfterSeconds=detail.get("retryAfterSeconds"))


def _attempt(search_id, source, limit, response):
    provider = "crossref" if source in {"acm", "medrxiv", "biorxiv"} else ("openalex" if source=="base" else source)
    rows, state, error, retry, requests = response
    detail = _failure_metadata(state, requests)
    if detail.get("skippedDuringBackoff"):
        requests = requests[:-1]
    count = next((r["rawCount"] for r in requests if r["rawCount"] is not None), len(rows))
    return dict(id=f"{search_id}/{source}", source=source, provider=provider,
                state=state, requests=requests, rawCount=count, normalizedCount=len(rows),
                limit=limit, error=error, retryAfter=retry, **detail)


def search_result(query, sources, limit, year, responses, search_id, started):
    attempts, works, errors = [], {}, {}
    for source in sources:
        attempt = _attempt(search_id, source, limit, responses[source])
        attempts.append(attempt)
        if attempt["error"]:
            errors[source] = attempt["error"]
        provider = attempt["provider"]
        for row in responses[source][0]:
            key = _identity(row, provider, len(works))
            work = works.setdefault(key, dict(row, source=source, origins=[]))
            origin = dict(source=source, provider=provider, attemptId=attempt["id"])
            if origin not in work["origins"]:
                work["origins"].append(origin)
    items = source_window(list(works.values()), MAX_SEARCH_ITEMS)
    omitted = len(works) - len(items)
    state = coverage_status(a["state"] for a in attempts)
    coverage = dict(searchId=search_id, startedNs=started, status="partial" if omitted else state,
                    attempts=attempts, query=query, year=year, maxResults=limit,
                    uniqueCount=len(works), omittedCount=omitted,
                    truncated=bool(omitted) or any(a["state"]=="partial" for a in attempts))
    return dict(ok=bool(attempts) and state != "failed", query=query, sourcesQueried=sources,
                count=len(items), items=items, sourceErrors=errors, cached=False, coverage=coverage)
