"""Resolve one OpenAlex citation hop without substituting a different work."""
import re
from urllib.parse import quote, urlencode

from .schemas_and_sources import _call_fetcher, _norm_doi
from .search_coverage import response_window

WORKS = "https://api.openalex.org/works/"


def _work_id(value):
    match = re.fullmatch(r"(?:https?://openalex\.org/)?(W[0-9]+)/?", str(value).strip(), re.I)
    return match[1].upper() if match else None


def _source_key(requested, doi):
    if not requested and not re.fullmatch(r"10\.\d{4,9}/\S+", doi):
        raise ValueError("identifier must be a DOI or OpenAlex work ID")
    return requested or "https://doi.org/" + quote(doi, safe="/")


def _resolve(fetcher, identifier):
    requested, doi = _work_id(identifier), _norm_doi(identifier)
    work = _call_fetcher(fetcher, WORKS + _source_key(requested, doi))
    if not isinstance(work, dict) or work.get("error") or work.get("status") in ("error", "failed"):
        raise ValueError("OpenAlex could not resolve the source work")
    actual = _work_id(work.get("id"))
    matches = actual == requested if requested else _norm_doi(work.get("doi")) == doi
    if not actual or not matches:
        raise ValueError("OpenAlex source identity could not be verified")
    return actual, work


def _references(work):
    rows = work.get("referenced_works")
    if not isinstance(rows, list):
        raise ValueError("OpenAlex did not supply a reference list")
    ids = list(dict.fromkeys(map(_work_id, rows)))
    if None in ids:
        raise ValueError("OpenAlex reference list includes an invalid work ID")
    return ids


def _batch(fetcher, params):
    url = WORKS.rstrip("/") + "?" + urlencode(params)
    data = _call_fetcher(fetcher, url)
    size, total = response_window("openalex", url, data)
    rows = data.get("results")
    if not isinstance(rows, list):
        raise ValueError("OpenAlex response is missing results")
    found = {}
    for row in rows:
        wid = _work_id(row.get("id")) if isinstance(row, dict) else None
        if wid:
            found[wid] = dict(openalexId=wid, title=row.get("title") or row.get("display_name") or "",
                              doi=_norm_doi(row.get("doi")), year=row.get("publication_year"),
                              citedByCount=row.get("cited_by_count"))
    return found, size, int(total) if str(total).isascii() and str(total).isdigit() else None


def _query(args):
    identifier = str(args.get("identifier") or "").strip()
    direction = str(args.get("direction", "citing")).strip().lower()
    limit = args.get("max_results", 10)
    if direction not in ("referenced", "citing") or type(limit) is not int or not 1 <= limit <= 25:
        raise ValueError("Expected citing or referenced and an integer max_results between 1 and 25")
    return identifier, direction, limit


def citation_graph(args, fetcher):
    identifier, direction, limit = _query(args)
    source, work = _resolve(fetcher, identifier)
    if direction == "referenced":
        refs = _references(work)
        keys = refs[:limit]
        found, size, _ = _batch(fetcher, {"filter":"openalex_id:" + "|".join(keys),
                                          "per_page":limit}) if keys else ({}, 0, 0)
        total = len(refs)
    else:
        found, size, total = _batch(fetcher, {"filter":"cites:" + source,
                                              "sort":"cited_by_count:desc", "per_page":limit})
        keys = list(found)[:limit]
    items = [found[key] for key in keys if key in found]
    missing = [key for key in keys if key not in found]
    coverage = _coverage(missing, size, total, limit, len(items))
    return dict(ok=True, identifier=identifier, openalexId=source, direction=direction,
                count=len(items), items=items, coverage=coverage)


def _coverage(missing, size, total, limit, count):
    truncated = total > limit if total is not None else size >= limit
    incomplete = missing or size != count or (total is not None and total != count)
    status = "partial" if incomplete else "unknown" if total is None else "complete"
    return dict(provider="openalex", status=status, reportedTotal=total, rawCount=size,
                missingIds=missing, truncated=truncated)
