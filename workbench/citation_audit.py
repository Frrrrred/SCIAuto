"""Compare supplied citation fields with identified provider records (CrossRef, OpenAlex, arXiv, PubMed), preserving uncertainty."""
import hashlib
import json
import re
import unicodedata
from urllib.parse import quote, urlencode
import xml.etree.ElementTree as ET

# Earlier receipts could label contradictory registries as corroborating.
AUDIT_VERSION = 3
FIELDS = ("doi", "title", "authors", "year", "journal", "volume", "issue", "locator")
_JOURNAL_STOPWORDS = frozenset({"of", "the", "in", "and", "on", "for", "at", "to", "a", "an", "&"})


def _strip_latex(value: str) -> str:
    s = str(value or "")
    # Strip BibTeX protective braces and simple LaTeX formatting commands (\textbf{...}, \emph{...})
    s = re.sub(r"\\(?:textbf|textit|emph|textrm|mathrm|mathbf)\{([^{}]*)\}", r"\1", s)
    s = s.replace("{", "").replace("}", "")
    return s


def norm(value):
    text = unicodedata.normalize("NFKC", _strip_latex(str(value or ""))).casefold().strip()
    return " ".join(text.replace("–", "-").replace("—", "-").replace("--", "-").split())


def doi(value):
    return re.sub(r"^(?:https?://(?:dx\.)?doi\.org/|doi:\s*)", "", norm(value))


def _parse_author_parts(raw_author: str) -> tuple[list[str], str]:
    raw = _strip_latex(str(raw_author or "")).strip()
    if not raw:
        return [], ""
    if "," in raw:
        fam_raw, giv_raw = raw.split(",", 1)
        family = norm(fam_raw)
        given_str = norm(giv_raw)
    else:
        tokens = norm(raw).split()
        if len(tokens) <= 1:
            return [], (tokens[0] if tokens else "")
        family = tokens[-1]
        given_str = " ".join(tokens[:-1])
    given_tokens = [t.rstrip(".") for t in re.split(r"[\s.\-]+", given_str) if t.rstrip(".")]
    return given_tokens, family


def _single_author_match(loc: str, rem: str) -> bool:
    if norm(loc) == norm(rem):
        return True
    lg, lf = _parse_author_parts(loc)
    rg, rf = _parse_author_parts(rem)
    if not lf or lf != rf:
        return False
    if not lg and not rg:
        return True
    if not lg or not rg:
        return False
    # Compare given-name tokens in order up to shorter prefix when initials are used
    for lt, rt in zip(lg, rg):
        if lt == rt:
            continue
        if (len(lt) == 1 and rt.startswith(lt)) or (len(rt) == 1 and lt.startswith(rt)):
            continue
        return False
    return True


def _authors_match(local_list: list, remote_list: list) -> bool:
    if len(local_list) != len(remote_list):
        return False
    return all(_single_author_match(l_item, r_item) for l_item, r_item in zip(local_list, remote_list))


def _journal_match(local_j: str, remote_j: str) -> bool:
    nl, nr = norm(local_j), norm(remote_j)
    if nl == nr:
        return True
    if not nl or not nr:
        return False
    # Support standard ISO-4 journal abbreviations (e.g. "Nat. Commun." == "Nature Communications")
    l_raw_tokens = [t for t in nl.replace(":", " ").split() if t.rstrip(".") not in _JOURNAL_STOPWORDS]
    r_raw_tokens = [t for t in nr.replace(":", " ").split() if t.rstrip(".") not in _JOURNAL_STOPWORDS]
    if not l_raw_tokens or len(l_raw_tokens) != len(r_raw_tokens):
        return False
    for lt, rt in zip(l_raw_tokens, r_raw_tokens):
        lc, rc = lt.rstrip("."), rt.rstrip(".")
        if lc == rc:
            continue
        if lt.endswith(".") and len(lc) >= 2 and rc.startswith(lc):
            continue
        if rt.endswith(".") and len(rc) >= 2 and lc.startswith(rc):
            continue
        return False
    return True


def crossref(msg):
    years = []
    for key in ("published", "published-print", "published-online", "issued"):
        dates = (msg.get(key) or {}).get("date-parts") or [[]]
        if dates[0] and str(dates[0][0]) not in years:
            years.append(str(dates[0][0]))
    return dict(
        doi=msg.get("DOI"),
        title=next(iter(msg.get("title") or []), ""),
        authors=[a.get("name") or " ".join(filter(None, (a.get("given"), a.get("family")))) for a in msg.get("author") or []],
        year=years,
        journal=next(iter(msg.get("container-title") or []), ""),
        volume=msg.get("volume"),
        issue=msg.get("issue"),
        page=msg.get("page"),
        articleNumber=msg.get("article-number"),
        locator=[str(v) for v in (msg.get("page"), msg.get("article-number")) if v],
        recordType=msg.get("type"),
    )


def openalex(msg):
    bib = msg.get("biblio") or {}
    pages = [str(bib[k]) for k in ("first_page", "last_page") if bib.get(k)]
    locator = "-".join(dict.fromkeys(pages))
    return dict(
        doi=msg.get("doi"),
        title=msg.get("title") or msg.get("display_name"),
        authors=[(a.get("author") or {}).get("display_name") or "" for a in msg.get("authorships") or []],
        year=[str(msg["publication_year"])] if msg.get("publication_year") else [],
        journal=((msg.get("primary_location") or {}).get("source") or {}).get("display_name"),
        volume=bib.get("volume"),
        issue=bib.get("issue"),
        page=locator,
        articleNumber=None,
        locator=[locator] if locator else [],
        recordType=msg.get("type"),
    )


def arxiv_atom(xml_payload):
    xml_text = xml_payload.get("xml") if isinstance(xml_payload, dict) else (
        xml_payload.decode("utf-8", errors="replace") if isinstance(xml_payload, (bytes, bytearray)) else str(xml_payload or "")
    )
    if not xml_text:
        return {}
    root = ET.fromstring(xml_text)
    ns = {"a": "http://www.w3.org/2005/Atom"}
    entry = root.find("a:entry", ns)
    if entry is None:
        return {}
    title = (entry.findtext("a:title", default="", namespaces=ns) or "").strip()
    pub = (entry.findtext("a:published", default="", namespaces=ns) or "")[:4]
    authors = [(au.findtext("a:name", default="", namespaces=ns) or "").strip() for au in entry.findall("a:author", ns)]
    raw_id = (entry.findtext("a:id", default="", namespaces=ns) or "").strip().rsplit("/abs/", 1)[-1]
    clean_id = re.sub(r"v\d+$", "", raw_id)
    return dict(
        doi=f"10.48550/arXiv.{clean_id}" if clean_id else None,
        title=title,
        authors=[a for a in authors if a],
        year=[pub] if pub.isdigit() else [],
        journal="arXiv",
        volume=None,
        issue=None,
        page=None,
        articleNumber=clean_id or None,
        locator=[clean_id] if clean_id else [],
        recordType="preprint",
    )


def pubmed_summary(reply, pmid: str):
    res = (reply.get("result") or {}).get(str(pmid)) if isinstance(reply, dict) else None
    if not isinstance(res, dict):
        return {}
    pubdate = str(res.get("pubdate") or "")
    yr_m = re.search(r"\b(19|20)\d{2}\b", pubdate)
    doi_val = ""
    for aid in res.get("articleids") or ():
        if isinstance(aid, dict) and aid.get("idtype") == "doi":
            doi_val = str(aid.get("value") or "")
            break
    pages = str(res.get("pages") or "")
    return dict(
        doi=doi_val or None,
        title=str(res.get("title") or "").rstrip("."),
        authors=[str(a.get("name") or "") for a in (res.get("authors") or ()) if isinstance(a, dict) and a.get("name")],
        year=[yr_m.group(0)] if yr_m else [],
        journal=str(res.get("fulljournalname") or res.get("source") or ""),
        volume=str(res.get("volume") or "") or None,
        issue=str(res.get("issue") or "") or None,
        page=pages or None,
        articleNumber=None,
        locator=[pages] if pages else [],
        recordType="journal-article",
    )


_ARXIV_ID = re.compile(r"(?:arxiv:\s*)?(\d{4}\.\d{4,5}|[a-z-]+/\d{7})(?:v[1-9]\d*)?", re.I)


def _extract_arxiv_id(entry: dict) -> str | None:
    """Return the work ID, an empty string if absent, or None for invalid or conflicting IDs."""
    candidates = [str(entry[k]).strip() for k in ("arxivId", "arxivid", "arxiv_id") if entry.get(k)]
    identifier = doi(entry.get("doi"))
    if identifier.startswith("10.48550/arxiv."):
        candidates.append(identifier.removeprefix("10.48550/arxiv."))
    eprint = str(entry.get("eprint") or "").strip()
    archive = norm(entry.get("archiveprefix") or entry.get("archivePrefix") or entry.get("eprinttype") or entry.get("eprintType"))
    if eprint and (archive == "arxiv" or eprint.casefold().startswith("arxiv:")
                   or (not archive and _ARXIV_ID.fullmatch(eprint))):
        candidates.append(eprint)
    work_id = ""
    for candidate in candidates:
        match = _ARXIV_ID.fullmatch(candidate)
        if not match or (work_id and work_id != match[1].lower()):
            return None
        work_id = match[1].lower()
    return work_id


def publication_years(raw):
    values = raw if isinstance(raw, list) else [raw]
    return {str(year).strip() for year in values if re.fullmatch(r"[1-9][0-9]{3}", str(year).strip())}


def identity_conflicts(reference, other):
    """Missing evidence cannot establish a conflict or supply corroboration."""
    differences = {}
    for field, normalize in (("doi", doi), ("title", norm)):
        left, right = normalize(reference.get(field)), normalize(other.get(field))
        if left and right and left != right:
            differences[field] = {"reference": left, "reported": right}
    left_years, right_years = publication_years(reference.get("year")), publication_years(other.get("year"))
    if left_years and right_years and left_years.isdisjoint(right_years):
        differences["year"] = {"reference": sorted(left_years), "reported": sorted(right_years)}
    return differences


def _compare_registries(hits, requests):
    primary = next(((trace, row) for trace, row in hits if norm(row.get("title"))), None)
    if primary is None:
        return "unresolved", {}, requests, []
    primary_trace, reference = primary
    agreed = []
    for trace, record in hits:
        conflicts = identity_conflicts(reference, record)
        if conflicts:
            trace["conflicts"] = conflicts
        elif doi(reference.get("doi")) and doi(record.get("doi")) and norm(record.get("title")):
            # Two services may share the same upstream data. Count registry agreement only.
            provider = trace["provider"].split("-", 1)[0]
            if provider not in agreed:
                agreed.append(provider)
    return primary_trace["provider"], reference, requests, agreed


def lookup_all(entry, fetch):
    """Compare scholarly registry records without assuming independent provenance."""
    identifier = doi(entry.get("doi"))
    arxiv_id = _extract_arxiv_id(entry)
    if arxiv_id is None:
        return "unresolved", {}, [], []
    pmid = str(entry.get("pmid") or "").strip()
    requests = []
    urls = []
    if identifier:
        encoded = quote(identifier, safe="/")
        urls.extend(
            [
                ("crossref", "https://api.crossref.org/works/" + encoded),
                ("openalex", "https://api.openalex.org/works/https://doi.org/" + encoded),
            ]
        )
    if arxiv_id:
        urls.append(("arxiv", "https://export.arxiv.org/api/query?" + urlencode({"id_list": arxiv_id})))
        if not identifier:
            enc_arx = quote(f"10.48550/arXiv.{arxiv_id}", safe="/")
            urls.append(("openalex", "https://api.openalex.org/works/https://doi.org/" + enc_arx))
    if pmid.isdigit():
        urls.append(("pubmed", "https://eutils.ncbi.nlm.nih.gov/entrez/eutils/esummary.fcgi?" + urlencode({"db": "pubmed", "id": pmid, "retmode": "json"})))
    if not urls and entry.get("title"):
        urls.extend(
            [
                ("crossref-bibliographic", "https://api.crossref.org/works?" + urlencode({"query.bibliographic": _strip_latex(entry["title"]), "rows": 1})),
                ("openalex-search", "https://api.openalex.org/works?" + urlencode({"search": _strip_latex(entry["title"]), "per-page": 1})),
            ]
        )
    hits = []
    for source, url in urls:
        trace = {"provider": source, "url": url}
        requests.append(trace)
        try:
            reply = fetch(url)
            raw_for_hash = reply.decode("utf-8", errors="replace") if isinstance(reply, (bytes, bytearray)) else reply
            trace["responseJsonSha256"] = hashlib.sha256(
                json.dumps(raw_for_hash, sort_keys=True, ensure_ascii=False, separators=(",", ":")).encode()
            ).hexdigest()
            if source == "openalex":
                row = openalex(reply)
            elif source == "openalex-search":
                first = next(iter((reply.get("results") or []) if isinstance(reply, dict) else []), {})
                row = openalex(first) if first else {}
            elif source == "arxiv":
                row = arxiv_atom(reply)
            elif source == "pubmed":
                row = pubmed_summary(reply, pmid)
            else:
                message = reply.get("message") or {}
                if source == "crossref-bibliographic":
                    message = next(iter(message.get("items") or []), {})
                row = crossref(message)
        except (OSError, ValueError, TypeError, AttributeError, RuntimeError, ET.ParseError) as error:
            trace["error"] = str(error)[:200]
            continue
        if row.get("title") or row.get("doi"):
            hits.append((trace, row))
    return _compare_registries(hits, requests)


def lookup(entry, fetch):
    source, row, requests, _ = lookup_all(entry, fetch)
    return source, row, requests


def compare(name, local, remote, record_type):
    if not local and not remote:
        if name in ("journal", "volume", "issue", "locator") and record_type in ("posted-content", "preprint", "book", "monograph", "dataset", "standard", "dissertation"):
            return "not_applicable"
        if name in ("volume", "issue") and record_type in ("proceedings-article", "conference-paper", "book-chapter", "book-section", "report"):
            return "not_applicable"
        if name == "issue" and record_type in ("journal-article", "article"):
            return "not_applicable"
    if not local or not remote or (name == "authors" and not all(remote)):
        return "missing"
    if name == "authors":
        equal = _authors_match(local, remote)
    elif name == "year":
        years = publication_years(remote)
        if not years or not publication_years(local):
            return "unresolved"
        equal = str(local).strip() in years
    elif name == "locator":
        equal = norm(local) in [norm(x) for x in remote]
    elif name == "doi":
        equal = doi(local) == doi(remote)
    elif name == "journal":
        equal = _journal_match(local, remote)
    else:
        equal = norm(local) == norm(remote)
    return "match" if equal else "mismatch"


def verify(entry, fetch):
    source, record, receipts, corroborated = lookup_all(entry, fetch)
    arxiv_id = _extract_arxiv_id(entry)
    local = dict(
        doi=entry.get("doi") or (f"10.48550/arXiv.{arxiv_id}" if arxiv_id else None),
        title=entry.get("title"),
        authors=re.split(r"\s+and\s+", entry["author"], flags=re.I) if entry.get("author") else [],
        year=entry.get("year"),
        journal=entry.get("journal") or entry.get("booktitle"),
        volume=entry.get("volume"),
        issue=entry.get("number") or entry.get("issue"),
        locator=entry.get("pages") or entry.get("eid") or entry.get("article-number"),
    )
    fields = {}
    for name in FIELDS:
        actual = record.get(name)
        fields[name] = {
            "submitted": local[name],
            "authority": actual,
            "status": compare(name, local[name], actual, record.get("recordType")),
        }
    for field, keys in (("issue", ("number", "issue")), ("locator", ("pages", "eid", "article-number")), ("journal", ("journal", "booktitle"))):
        values = {k: entry[k] for k in keys if entry.get(k)}
        if not values:
            continue
        checks = {}
        for key, value in values.items():
            authority = record.get(field)
            if field == "locator":
                authority = record.get("articleNumber")
                if key == "pages":
                    authority = record.get("page") or authority
                elif not authority and re.fullmatch(r"e[0-9]+", str(record.get("page") or ""), re.I):
                    authority = record["page"]
                authority = [str(authority)] if authority else []
            checks[key] = {
                "submitted": value,
                "authority": authority,
                "status": compare(field, value, authority, record.get("recordType")),
            }
        statuses = {v["status"] for v in checks.values()}
        fields[field].update(
            status=next((s for s in ("mismatch", "missing", "unresolved") if s in statuses), "match"),
            checks=checks,
        )
        if len(values) > 1:
            fields[field]["submitted"] = values
    aliases = {"author": "authors", "booktitle": "journal", "number": "issue", "pages": "locator", "eid": "locator", "article-number": "locator"}
    for key in entry.get("unresolvedFields", []):
        field = aliases.get(key, key)
        if field in fields:
            fields[field]["status"] = "unresolved"
    values = {x["status"] for x in fields.values()}
    conflicts = [r for r in receipts if r.get("conflicts")]
    if arxiv_id is None:
        fields["doi"]["status"] = "unresolved"
        status, label = "unverified_or_hallucinated", "Invalid or conflicting arXiv ID"
    elif not record:
        status, label = "unverified_or_hallucinated", "Unverifiable"
    elif conflicts:
        status, label = "metadata_mismatch", "Source conflict"
    elif "mismatch" in values:
        status, label = "metadata_mismatch", "Needs fix"
    elif values.intersection(("missing", "unresolved")):
        status, label = "incomplete", "Incomplete"
    else:
        status, label = "verified", "Verified"
    return dict(
        key=entry.get("key") or entry.get("id") or "ref",
        status=status,
        verificationStatus=label,
        authoritySource=source,
        doi=entry.get("doi") or record.get("doi") or "",
        remoteTitle=record.get("title") or "",
        remoteYear=next(iter(record.get("year") or []), ""),
        recordType=record.get("recordType"),
        fields=fields,
        receipts=receipts,
        corroboratedSources=corroborated,
        multiSourceCorroborated=not conflicts and len(corroborated) >= 2,
    )


def complete(result):
    rows = result.get("results") or []
    return (
        result.get("fieldAuditVersion") == AUDIT_VERSION
        and bool(rows)
        and result.get("ok") is True
        and result.get("total") == result.get("verifiedCount") == len(rows)
        and not result.get("flaggedKeys")
        and all(
            row.get("status") == "verified"
            and set(row.get("fields", {})) == set(FIELDS)
            and all(f.get("status") in ("match", "not_applicable") for f in row["fields"].values())
            and not any(r.get("conflicts") for r in row.get("receipts", []))
            and any(r.get("provider") == row.get("authoritySource") and r.get("responseJsonSha256")
                    for r in row.get("receipts", []))
            for row in rows
        )
    )
