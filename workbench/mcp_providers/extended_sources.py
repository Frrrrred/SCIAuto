"""Adapters for the extended open-access scholarly sources."""
from __future__ import annotations

from itertools import chain, islice
import os
import re
from typing import NamedTuple
from urllib.error import HTTPError
from urllib.parse import urlencode

from .schemas_and_sources import _norm_doi
from .search_coverage import _json_window, _nested


class _Provider(NamedTuple):
    endpoint: str
    query: str
    count: str
    years: tuple[str, ...]
    link: str
    titles: tuple[str, ...] = ("title",)


_PROVIDERS = {
    "core": _Provider("https://api.core.ac.uk/v3/search/works", "q", "limit",
                      ("yearPublished", "publication_year"), "downloadUrl"),
    "openaire": _Provider("https://api.openaire.eu/graph/v1/researchProducts", "search", "pageSize",
                          ("publicationDate", "publication_year"), "bestAccessRight.url", ("mainTitle", "title")),
    "hal": _Provider("https://api.archives-ouvertes.fr/search/", "q", "rows",
                     ("producedDateY_i", "year"), "fileMain_s", ("title_s", "title")),
    "iacr": _Provider("https://eprint.iacr.org/search", "q", "", ("year", "publication_year"), "pdfUrl"),
    "chemrxiv": _Provider("https://chemrxiv.org/engage/chemrxiv/public-api/v1/items", "term", "limit",
                          ("publishedDate", "year"), "asset.original.url"),
    # The existing BASE route is an OpenAlex OA fallback. search_result records both names.
    "base": _Provider("https://api.openalex.org/works", "search", "per-page",
                     ("publication_year",), "open_access.oa_url", ("title", "display_name")),
}
EXTENDED_SOURCES = tuple(_PROVIDERS)


def _url(source, query, limit, year):
    provider = _PROVIDERS[source]
    params = {provider.query: query}
    if provider.count:
        params[provider.count] = limit
    if source == "hal":
        params.update(wt="json", fl="title_s,authFullName_s,doiId_s,producedDateY_i,fileMain_s")
    elif source == "iacr":
        params["format"] = "json"
    elif source == "base":
        params["filter"] = "is_oa:true" + (f",publication_year:{year}" if year else "")
    return provider.endpoint + "?" + urlencode(params)


def _rows(source, url, fetch):
    try:
        raw = fetch(url)
    except HTTPError as exc:
        if source == "core" and exc.code in (401, 403) and not os.environ.get("CORE_API_KEY", "").strip():
            raise PermissionError("CORE requires credentials for this request") from exc
        raise
    rows, _, _ = _json_window(source, raw)
    return rows if isinstance(rows, list) else ()


def _values(value):
    return value if isinstance(value, (list, tuple)) else (value,)


def _text(value):
    return next((s.strip() for s in _values(value) if isinstance(s, str) and s.strip()), "")


def _author(value):
    if not isinstance(value, dict):
        return _text(value)
    name = _text(value.get("fullName")) or _text(value.get("name")) or _text(_nested(value, "author.display_name"))
    return name or " ".join(_text(value.get(k)) for k in ("firstName", "lastName")).strip()


def _authors(row):
    names = row.get("authFullName_s") or row.get("authors") or row.get("authorships")
    return list(islice(filter(None, map(_author, _values(names))), 8))


def _doi(row):
    pids = (_text(pid.get("value")) for pid in _values(row.get("pids"))
            if isinstance(pid, dict) and _text(pid.get("scheme")).lower() == "doi")
    for raw in chain(_values(row.get("doiId_s")), _values(row.get("doi")), pids):
        doi = _norm_doi(_text(raw))
        if re.fullmatch(r"10\.\d{4,9}/\S+", doi):
            return doi
    return ""


def _published(row, keys):
    for key in keys:
        value = row.get(key)
        text = str(value) if type(value) is int else _text(value)
        match = re.search(r"\b([1-9]\d{3})(?!\d)", text)
        if match:
            return int(match[1])
    return None


def _link(source, row):
    url = _text(_nested(row, _PROVIDERS[source].link))
    if source == "iacr" and not url:
        paper = _text(row.get("id"))
        if re.fullmatch(r"\d{4}/\d+", paper):
            return f"https://eprint.iacr.org/{paper}.pdf"
    return url


def _year_bounds(year):
    if not year:
        return None
    match = re.fullmatch(r"(\d{4})(?:-(\d{4}))?", year)
    if not match or match[1] > (match[2] or match[1]):
        raise ValueError("年份范围无效")
    return int(match[1]), int(match[2] or match[1])


def _record(source, row, bounds):
    if not isinstance(row, dict):
        return None
    if source == "chemrxiv" and isinstance(row.get("item"), dict):
        row = row["item"]
    provider = _PROVIDERS[source]
    title = _text([_text(row.get(key)) for key in provider.titles])
    year = _published(row, provider.years)
    if not title or (bounds and not bounds[0] <= (year or -1) <= bounds[1]):
        return None
    return dict(title=title, authors=_authors(row), doi=_doi(row), year=year,
                openAccessUrl=_link(source, row), source=source)


def search_extended_source(source: str, query: str, limit: int, year: str, call_fetcher) -> list[dict]:
    """Filter the returned window before capping usable hits. The observer keeps the original raw count."""
    if source not in _PROVIDERS or limit <= 0:
        return []
    bounds = _year_bounds(year)
    rows = _rows(source, _url(source, query, limit, year), call_fetcher)
    records = (_record(source, row, bounds) for row in rows)
    return list(islice(filter(None, records), limit))
