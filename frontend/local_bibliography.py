"""Public catalogue queries and publisher downloads. Only service-built URLs enter fetch()."""
from datetime import datetime,timezone,timedelta
from email.utils import parsedate_to_datetime
from hashlib import sha256
import json,re
import http.client
import local_public_http as public
from urllib.parse import parse_qsl,urlencode,urlsplit

def utcnow():return datetime.now(timezone.utc)
def stamp():return utcnow().isoformat()

def normalized_doi(value):
    doi=re.sub(r"^https?://(?:dx\.)?doi\.org/","",str(value or "").strip(),flags=re.I).lower()
    return doi if re.fullmatch(r"10\.\d{4,9}/[^\s<>?#]{1,190}",doi) else ""

def fetch(url,limit):
    try:
        return public.read_public(url,limit,packet)
    except public.DestinationError as error:
        return {"url":url,"date":stamp(),"status":0,"error":str(error)},b""
    except (OSError,http.client.HTTPException) as error:
        return {"url":url,"date":stamp(),"status":0,"error":type(error).__name__},b""

def final_address(address):
    parsed=urlsplit(address)
    query=""
    if parsed.netloc=="journals.plos.org" and parsed.path.endswith("/article/file"):
        fields=[(k,v) for k,v in parse_qsl(parsed.query) if k in ("id","type")]
        query=urlencode(sorted(fields))
    elif parsed.netloc in ("arxiv.org","www.ebi.ac.uk","europepmc.org"):
        fields=[(k,v) for k,v in parse_qsl(parsed.query) if k in ("id","doi","type","format")]
        query=urlencode(sorted(fields))
    return parsed._replace(query=query,fragment="").geturl()

def packet(url,reply,limit,final=None):
    body=reply.read(limit+1)
    if len(body)>limit:raise ValueError("公开资源超过本机保存上限")
    header=reply.headers
    destination=final_address(final if final is not None else reply.geturl())
    return {"url":url,"final":destination,"status":reply.status,"date":stamp(),"sha256":sha256(body).hexdigest(),
            "mime":header.get_content_type(),"etag":header.get("ETag"),"modified":header.get("Last-Modified"),
            "retryAfter":header.get("Retry-After")},body

def record(service,identifier,doi,title,authors,year,license_url):
    return dict(source=service,id=identifier,doi=normalized_doi(doi),title=title or "",authors=authors,year=year,license=license_url)

def crossref(item):
    authors=[a.get("name") or " ".join(filter(None,(a.get("given"),a.get("family")))) for a in item.get("author",[])]
    years=(item.get("published") or {}).get("date-parts") or [[]]
    license_url=next((l["URL"] for l in item.get("license",[]) if l.get("content-version")=="vor"),"")
    return record("Crossref",item.get("DOI"),item.get("DOI"),next(iter(item.get("title",[])),""),authors,
                  next(iter(years[0]),None),license_url)

def alex(item):
    authors=[a["author"]["display_name"] for a in item.get("authorships",[]) if a.get("author")]
    return record("OpenAlex",item.get("id"),item.get("doi"),item.get("display_name"),authors,
                  item.get("publication_year"),(item.get("best_oa_location") or {}).get("license"))

def add_origin(work,item):
    origin={k:item[k] for k in ("source","id","license") if item.get(k)}
    if origin not in work["origins"]:work["origins"].append(origin)

def merge(items):
    works={}
    for item in items:
        doi=item["doi"]
        if not doi:continue
        work=works.setdefault(doi,{**item,"origins":[]})
        for origin in item.get("origins") or [item]:
            add_origin(work,origin)
    return list(works.values())

def query_sources(terms,scope):
    cross={"query.bibliographic":terms,"rows":20}
    if scope=="plos":
        cross["filter"]="type:journal-article,prefix:10.1371"
    elif scope!="all-types":
        cross["filter"]="type:journal-article"
    oa={"search":terms,"per_page":20,"select":"id,doi,display_name,authorships,publication_year,best_oa_location"}

    return [("Crossref","https://api.crossref.org/works?"+urlencode(cross)),
            ("OpenAlex","https://api.openalex.org/works?"+urlencode(oa))]

def lookup(url,service,single=False):
    meta,raw=fetch(url,3<<20)
    meta.update(service=service,raw=raw.decode("utf8","replace"))
    if meta["status"]==429 and service=="OpenAlex":
        meta.update(limit_reason(raw))
    if meta["status"]!=200:return meta,[]
    try:
        doc=json.loads(raw)
        if single:
            return meta,[alex(doc)]
        rows,meta["reportedTotal"]=parse_catalogue(doc,service,url)
        return meta,rows
    except INVALID_RESPONSE:
        return meta | {"error":"invalid-catalogue-response"}, []


def limit_reason(raw):
    try:
        reason=json.loads(raw).get("reason")
    except (ValueError, AttributeError):
        return {}
    return {"reason":reason} if reason=="daily_budget" else {}


INVALID_RESPONSE=(ValueError,KeyError,TypeError,AttributeError,IndexError,RecursionError)

def parse_catalogue(doc,service,url):
    from workbench.mcp_providers.search_coverage import response_window
    count,total=response_window(service.lower(),url,doc)
    if service=="OpenAlex":
        rows=[alex(i) for i in doc["results"]]
    else:
        rows=[crossref(i) for i in doc["message"]["items"]]
    return rows,result_total(total,count)

def result_total(total,count):
    if total is None:
        return None
    if isinstance(total,str) and total.isdecimal():
        total=int(total)
    if type(total) is not int or total<(count or 0):
        raise ValueError("invalid catalogue total")
    return total

def retryable(receipt):
    status=receipt.get("status")
    return bool(receipt.get("error")) or status in (408,429) or (type(status) is int and 500<=status<600)

def retry_deadline(receipt):
    """Honor the service clock; use a one-minute pause for an unspecified delay."""
    at = datetime.fromisoformat(receipt["date"])
    header = str(receipt.get("retryAfter") or "").strip()
    if header.isascii() and header.isdigit():
        try:
            return at + timedelta(seconds=int(header))
        except (OverflowError, ValueError):
            return datetime.max.replace(tzinfo=timezone.utc)
    try:
        deadline = parsedate_to_datetime(header)
        return max(at, deadline.astimezone(timezone.utc))
    except (TypeError, ValueError, OverflowError):
        if receipt.get("reason")=="daily_budget":
            utc=at.astimezone(timezone.utc)
            return (utc+timedelta(days=1)).replace(hour=0,minute=0,second=0,microsecond=0)
        return at + timedelta(seconds=60)


def remaining(receipt, now):
    if receipt.get("status") == 429:
        deadline = retry_deadline(receipt)
        if now < deadline:
            return deadline.isoformat()
    return None


def active_limits(receipts, now):
    limits = {}
    for receipt in receipts:
        deadline = remaining(receipt, now)
        if deadline:
            service = receipt["service"]
            if service not in limits or deadline > limits[service]["retryAt"]:
                limits[service] = {"service":service, "status":429, "date":receipt["date"],
                                   "retryAfter":receipt.get("retryAfter"), "retryAt":deadline,
                                   "reason":receipt.get("reason"), "deferred":True}
    return limits


def retry_window(receipts,now):
    return active_limits(receipts,now).get("OpenAlex")


def scoped(rows, scope):
    if scope == "plos":
        return [row for row in rows if row["doi"].startswith("10.1371/")]
    return rows

def screenable(rows,scope):
    valid=[row for row in rows if row["doi"]]
    retained=scoped(valid,scope)
    return retained,dict(rawCount=len(rows),missingDoi=len(rows)-len(valid),outOfScope=len(valid)-len(retained))


def search(terms,scope,backoff=None,*,before=None):
    limits = backoff or {}
    if "status" in limits:
        limits = {limits.get("service","OpenAlex"):limits}
    receipts,rows=[],[]
    for service,url in query_sources(terms,scope):
        if service in limits:
            receipts.append(limits[service] | {"deferredUrl":url})
            continue
        if before:before()
        receipt,found=lookup(url,service)
        receipts.append(receipt);rows.extend(found)
    return receipts,merge(scoped(rows,scope))


def exact(doi):
    return lookup("https://api.openalex.org/works/https://doi.org/"+doi,"OpenAlex",True)
