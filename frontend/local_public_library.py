"""SQLite records for a conversation's queries, screening, source versions and citations."""
import json,re
import local_bibliography as catalog
from contextlib import contextmanager
from hashlib import sha256

DDL=[
 "CREATE TABLE IF NOT EXISTS lit_queries(id TEXT PRIMARY KEY,chat TEXT NOT NULL,question TEXT,terms TEXT,scope TEXT,date TEXT,receipts TEXT,works TEXT)",
 "CREATE TABLE IF NOT EXISTS lit_editions(id TEXT PRIMARY KEY,doi TEXT,sha TEXT,xmlsha TEXT,xml BLOB,meta TEXT,paragraphs TEXT)",
 "CREATE TABLE IF NOT EXISTS lit_screen(query TEXT,doi TEXT,status TEXT,reason TEXT,edition TEXT,PRIMARY KEY(query,doi))",
 "CREATE TABLE IF NOT EXISTS lit_citations(id TEXT PRIMARY KEY,chat TEXT,query TEXT,doi TEXT,edition TEXT,n INTEGER,anchor TEXT,claim TEXT,note TEXT)",
 "CREATE TABLE IF NOT EXISTS lit_supplements(edition TEXT,identifier TEXT,meta TEXT,data BLOB,PRIMARY KEY(edition,identifier))"]

def dump(v):return json.dumps(v,ensure_ascii=False,separators=(",",":"))

def identity(*parts):return sha256(dump(parts).encode()).hexdigest()

@contextmanager
def transaction(desk,write=False):
    from workbench import turns
    with desk.transaction(write) as db:
        turns.ensure_tables(db,write,DDL)
        yield db

def one(db,sql,args):
    row=db.execute(sql,args).fetchone()
    if row is None:raise KeyError("文献记录不存在")
    return row

def query(db,chat,key):return one(db,"SELECT * FROM lit_queries WHERE chat=? AND id=?",(chat,key))

def recent_receipts(db,chat):
    # Project queries can be retried out of insertion order. Read only cooldown metadata.
    sql = """SELECT json_extract(j.value,'$.service'),json_extract(j.value,'$.date'),
                    json_extract(j.value,'$.retryAfter'),json_extract(j.value,'$.reason')
             FROM lit_queries q,json_each(q.receipts) j
             WHERE q.chat=? AND json_extract(j.value,'$.status')=429"""
    return [dict(service=service,date=date,retryAfter=header,reason=reason,status=429)
            for service,date,header,reason in db.execute(sql,(chat,))]

def membership(db,chat,key,doi):
    q=query(db,chat,key)
    for w in json.loads(q["works"]):
        if w["doi"]==doi:return w
    raise KeyError("所选 DOI 不属于本次检索")

def screen(db,key,doi):
    row=db.execute("SELECT * FROM lit_screen WHERE query=? AND doi=?",(key,doi)).fetchone()
    return dict(row) if row else {"status":"待筛选","reason":"","edition":None}

def save_screen(db,key,doi,status,reason,edition):
    db.execute("INSERT INTO lit_screen VALUES(?,?,?,?,?) ON CONFLICT(query,doi) DO UPDATE SET status=excluded.status,reason=excluded.reason,edition=excluded.edition",(key,doi,status,reason,edition))

def legacy_counts(value,scope):
    # Older searches kept the provider body, sometimes only its aggregate fields.
    doc=json.loads(value["raw"])
    service=value["service"]
    cross=service=="Crossref"
    payload=doc.get("message",{}) if cross else doc.get("meta",{})
    if ("items" in payload if cross else "results" in doc):
        rows,total=catalog.parse_catalogue(doc,service,value.get("url",""))
        _,counts=catalog.screenable(rows,scope)
        return counts|{"reportedTotal":total}
    total=payload.get("total-results" if cross else "count")
    return {"reportedTotal":catalog.result_total(total,value.get("rawCount"))}

def receipt_info(value,scope="all"):
    result = {k:v for k,v in value.items() if k!="raw"}
    if value.get("raw") and value.get("status")==200 and "missingDoi" not in value and not value.get("error"):
        try:
            result.update(legacy_counts(value,scope))
        except catalog.INVALID_RESPONSE:
            result["error"]="invalid-catalogue-response"
    if value.get("status")==429:
        result["retryAt"] = catalog.retry_deadline(value).isoformat()
    return result

def coverage_state(source):
    if any(source.get(key) for key in ("queued","pending","deferred")):
        return "pending"
    if source.get("status")!=200 or source.get("error"):
        return "failed"
    count,total=source.get("rawCount"),source.get("reportedTotal")
    if source.get("missingDoi"):
        return "partial"
    if count is None or total is None:
        return "unknown"
    return "partial" if total>count else "complete"

def source_state(attempts):
    latest = {}
    for attempt in attempts:
        service = attempt.get("service")
        count = latest.get(service, {}).get("attempt", 0) + 1
        latest[service] = attempt | {"attempt":count,"source":service,"state":coverage_state(attempt),
                                     "retryable":catalog.retryable(attempt)}
    return list(latest.values())

def screened_work(db,key,work):
    item=work|screen(db,key,work["doi"])
    if item["edition"]:
        row=one(db,"SELECT meta FROM lit_editions WHERE id=?",(item["edition"],))
        exact=json.loads(row["meta"])["openalexWork"]
        if exact:item["verifiedRecord"]=exact["id"]
    return item

def search_view(db,chat,key):
    q=query(db,chat,key)
    works=[screened_work(db,key,w) for w in json.loads(q["works"])]
    attempts=[receipt_info(row,q["scope"]) for row in json.loads(q["receipts"])]
    from workbench.mcp_providers.search_coverage import coverage_status
    sources = source_state(attempts)
    return {"coverage":{"searchId":key, "status":coverage_status(s["state"] for s in sources), "attempts":sources},
            "id":key,"question":q["question"],"terms":q["terms"],"scope":q["scope"],"date":q["date"],
            "sources":sources,"attempts":attempts,"works":works}

def edition(db,chat,key,doi):
    membership(db,chat,key,doi)
    s=screen(db,key,doi)
    if s["status"]!="纳入":raise ValueError("文献尚未纳入或已排除")
    return one(db,"SELECT * FROM lit_editions WHERE id=? AND doi=?",(s["edition"],doi))

def text_field(value,limit):
    if not isinstance(value,str) or not 0<len(value.strip())<=limit:raise ValueError("请输入限定长度的内容")
    return value.strip()

def statements(quote):
    return [s for s in re.split(r"(?<=[.!?])\s+(?=[A-Z])",quote) if len(s)>=24 and s.endswith((".","!","?"))]

def verdict(claim,quote):
    if claim.strip()==quote.strip():return "原文支持"
    return "原文支持" if claim.strip() in statements(quote) else "证据不足"
