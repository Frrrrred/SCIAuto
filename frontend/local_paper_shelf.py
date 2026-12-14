"""Conversation library of exact paper versions, evidence and cached original PDFs."""
from contextlib import contextmanager
from hashlib import sha256
from uuid import UUID, uuid4
import json,re,unicodedata
import local_bibliography as catalog
from local_paper_ids import identify
from local_paper_sources import observe,resolve,checked
from local_public_library import dump,one
from local_fulltext_rights import publication_rights, same_source, Unavailable
from local_research import b64,engine

TABLES={
    "paper_versions":"(id TEXT PRIMARY KEY,metadata TEXT NOT NULL)",
    "paper_members":"(chat TEXT,id TEXT,PRIMARY KEY(chat,id))",
    "paper_batches":"(chat TEXT,intent TEXT,inputs TEXT,PRIMARY KEY(chat,intent))",
    "paper_events":"(chat TEXT,intent TEXT,seq INTEGER,input TEXT,status TEXT,id TEXT,date TEXT,detail TEXT,receipts TEXT,PRIMARY KEY(chat,intent,seq))",
    "paper_raw":"(sha TEXT PRIMARY KEY,data BLOB)",
    "paper_edges":"(pre TEXT,pub TEXT,source TEXT,sha TEXT,PRIMARY KEY(pre,pub,source,sha))",
    "paper_files":"(id TEXT PRIMARY KEY,sha TEXT,data BLOB,pages INTEGER,receipt TEXT)",
    "paper_acquisitions":"(chat TEXT,id TEXT,date TEXT,status TEXT,detail TEXT,sha TEXT,rights TEXT,sources TEXT)"
}

@contextmanager
def transaction(desk,write=False):
    from workbench import turns
    with desk.transaction(write) as db:
        turns.ensure_tables(db,write,TABLES)
        yield db

def member(db,chat,key):
    row=one(db,"SELECT metadata FROM paper_versions JOIN paper_members USING(id) WHERE chat=? AND id=?",(chat,key))
    return json.loads(row[0])

def lines(text):
    checked(isinstance(text,str) and len(text)<=8192,"请每行填一个标识，总长度最多 8192 字符")
    rows=[row.strip() for row in text.splitlines() if row.strip()]
    checked(1<=len(rows)<=30,"一次可输入 1 至 30 个标识")
    return rows

def new_batch(db,chat,intent,inputs):
    request=dump(inputs)
    cur=db.execute("INSERT OR IGNORE INTO paper_batches VALUES(?,?,?)",(chat,intent,request))
    old=one(db,"SELECT inputs FROM paper_batches WHERE chat=? AND intent=?",(chat,intent))
    checked(old[0]==request,"同一导入请求的输入已变化")
    if cur.rowcount:
        db.executemany("INSERT INTO paper_events VALUES(?,?,?,?,?,?,?,?,?)",
                       [(chat,intent,i,text,"等待处理",None,catalog.stamp(),"","[]") for i,text in enumerate(inputs)])
    return bool(cur.rowcount)

def store_raw(db,observations):
    metas=[]
    for meta,raw in observations:
        if meta.get("sha256"):
            db.execute("INSERT OR IGNORE INTO paper_raw VALUES(?,?)",(meta["sha256"],raw))
        metas.append(meta)
    return dump(metas)

def visible_events(db,chat):
    rows=db.execute("SELECT intent,seq,input,status,id,date,detail,receipts FROM paper_events WHERE chat=? ORDER BY rowid",(chat,))
    return [dict(row)|{"receipts":json.loads(row["receipts"])} for row in rows]

def visible_works(db,chat):
    sql="""SELECT metadata,sha,pages,receipt FROM paper_members JOIN paper_versions USING(id)
           LEFT JOIN paper_files USING(id) WHERE chat=? ORDER BY paper_members.rowid"""
    works=[json.loads(r["metadata"])|{"file":file_info(r)} for r in db.execute(sql,(chat,))]
    bind_edges(works,db.execute("SELECT pre,pub,source,sha FROM paper_edges ORDER BY rowid"))
    return works

def series_key(key):
    return re.sub(r"v[1-9]\d*$","",key.replace("arxiv:","arxiv-series:",1))

def bind_edges(works,edges):
    groups={}
    for work in works:
        work["evidence"]=[]
        key=work["id"];groups.setdefault(key,[]).append(work)
        if key.startswith("arxiv:"):groups.setdefault(series_key(key),[]).append(work)
    for pre,pub,source,sha in edges:
        for a in groups.get(pre,[]):
            for b in groups.get(pub,[]):
                a["evidence"].append(dict(id=b["id"],source=source,sha=sha,pre=pre,pub=pub))
                b["evidence"].append(dict(id=a["id"],source=source,sha=sha,pre=pre,pub=pub))

def file_info(row):
    if row["sha"]:
        return dict(sha=row["sha"],pages=row["pages"],receipt=json.loads(row["receipt"]))
    return None

def register_edges(db,record,seen):
    # Registry relations for the series stay distinct from the pinned arXiv page declaration.
    key=record["id"];pairs=[]
    if seen:
        source=seen[-1][0]
        pairs.extend((key,target,source) for target in record.get("related",[]))
        pairs.extend((pre,key,source) for pre in record.get("preprints",[]))
        targets=record.get("seriesRelated",[])
        if targets:
            series=series_key(key)
            registry="https://api.datacite.org/dois/10.48550/arxiv."+series.split(":",1)[1]
            source=next(meta for meta,_ in seen if meta["url"]==registry)
            pairs.extend((series,target,source) for target in targets)
    db.executemany("INSERT OR IGNORE INTO paper_edges VALUES(?,?,?,?)",
                   [(pre,pub,src["url"],src["sha256"]) for pre,pub,src in pairs if pre!=pub])

def save_member(db,chat,record):
    key=record["id"]
    db.execute("INSERT OR IGNORE INTO paper_versions VALUES(?,?)",(key,dump(record)))
    added=db.execute("INSERT OR IGNORE INTO paper_members VALUES(?,?)",(chat,key))
    return "新增" if added.rowcount else "归入已有版本"

def pdf_result(db,key,record=None):
    row=db.execute("SELECT * FROM paper_files WHERE id=?",(key,)).fetchone()
    if row:
        checked(sha256(row["data"]).hexdigest()==row["sha"],"保存的 PDF 摘要不符")
        if record and key.startswith("doi:") and json.loads(row["receipt"]).get("doiIdentityVersion") != 2:
            indexed = engine("pages", {"data":b64(row["data"]), "allowScan":True})
            check_page(record,indexed.get("firstPageHeader", indexed["pages"][0]),indexed.get("metadataDoi",""))
        return {"id":key,"pdf":b64(row["data"]),**file_info(row)}
    return None

def title_key(text):
    return "".join(c for c in unicodedata.normalize("NFKC",text).casefold() if c.isalnum())

def check_page(record,first,metadata_doi=""):
    key=record["id"].split(":",1)[1].casefold()
    checked(title_key(record["title"]) in title_key(first),"PDF 首页与已登记标题不符")
    if record["id"].startswith("arxiv:"):
        markers=re.findall(r"\barxiv:\s*([\w./-]+v[1-9]\d*)\b",first,re.I)
        checked(not markers or key in [m.casefold() for m in markers],"PDF 预印本版本号不符")
        return
    from workbench.mcp_providers.source_harvesters import article_identity
    state,reason=article_identity(first,key,record["title"],metadata_doi)
    checked(state=="verified","PDF 首页与出版 DOI 不符或待核：" + reason)

def publication_file(record):
    observations=record["_observations"]
    doi=record["id"].split(":",1)[1]
    def read(url):
        meta,body=catalog.fetch(url,2<<20)
        observations.append((meta,body))
        checked(meta["status"]==200,"出版许可来源 HTTP "+str(meta["status"]))
        checked(same_source(url,meta["final"],doi),"出版许可最终地址不符")
        return body
    url,rights=publication_rights(doi,read)
    observed = {meta["url"]:meta["sha256"] for meta,_ in observations}
    record["_rights"]=rights | {"sourceSha":observed[rights["source"]],
                                "pdfSourceSha":observed[rights.get("pdfSource",rights["source"])]}
    return url

def fetch_pdf(record):
    url=publication_file(record) if record["id"].startswith("doi:") else checked(record.get("pdf"),"此版本缺少 PDF 来源")
    meta,raw=catalog.fetch(url,16<<20)
    if "_rights" in record:
        meta=meta | {"rights":record["_rights"],"bytes":len(raw)}
        record["_observations"].append((meta,b""))
    checked(meta.get("status")==200 and raw.startswith(b"%PDF-"),"当前版本未取得 PDF")
    checked(same_source(url,meta["final"],record["id"].split(":",1)[1]),"PDF 最终地址与所选版本不符")
    record["_candidate"]=(meta,raw)
    indexed=engine("pages",{"data":b64(raw),"allowScan":True})
    pages=indexed["pages"]
    check_page(record,indexed.get("firstPageHeader", pages[0]),indexed.get("metadataDoi",""))
    meta = dict(meta, doiIdentityVersion=2, metadataDoi=indexed.get("metadataDoi",""))
    return raw,len(pages),meta

def acquisition_rows(db,chat):
    events=db.execute("SELECT * FROM paper_acquisitions WHERE chat=? ORDER BY rowid",(chat,))
    return [dict(row)|{"rights":json.loads(row["rights"]),"sources":json.loads(row["sources"])} for row in events]

def save_acquisition(db,chat,record,status,detail,sha=None):
    sources=[]
    for meta,raw in record["_observations"]:
        if raw:
            store_raw(db,[(meta,raw)])
        sources.append(meta)
    db.execute("INSERT INTO paper_acquisitions VALUES(?,?,?,?,?,?,?,?)",
               (chat,record["id"],catalog.stamp(),status,detail,sha,dump(record.get("_rights")),dump(sources)))

class PaperShelf:
    def paper_state(self):
        with transaction(self) as db:
            return dict(works=visible_works(db,self.chat),events=visible_events(db,self.chat),acquisitions=acquisition_rows(db,self.chat))

    def paper_import(self,text,intent):
        inputs=lines(text);intent=str(UUID(intent))
        with transaction(self,True) as db:
            new_batch(db,self.chat,intent,inputs)
            pending = [r[0] for r in db.execute("""SELECT seq FROM paper_events WHERE chat=? AND intent=?
                AND status IN ('等待处理','已派发，结果待查') ORDER BY seq""", (self.chat,intent))]
        for seq in pending:
            self._import_one(intent,seq,inputs[seq])
        return self.paper_state()

    def shelf_key(self,doi):
        key="doi:"+doi
        with transaction(self) as db:
            if db.execute("SELECT 1 FROM paper_members WHERE chat=? AND id=?",(self.chat,key)).fetchone():
                return key
        intent=str(uuid4())
        result=self.paper_import(doi,intent)
        event=next(e for e in result["events"] if e["intent"]==intent)
        if event["id"]!=key:
            from workbench.plot_data import DataError
            raise DataError(event["detail"] or "未能核对出版 DOI")
        return key

    def _import_one(self,intent,seq,value):
        event=(self.chat,intent,seq)
        with transaction(self,True) as db:
            if not db.execute("""UPDATE paper_events SET status='已派发，结果待查' WHERE chat=? AND intent=? AND seq=?
                    AND status IN ('等待处理','已派发，结果待查')""",event).rowcount:
                return
        seen=[];record=None;error=""
        try:
            kind,key=identify(value)
            record=resolve(kind,key,lambda url:observe(url,seen))
        except (ValueError,KeyError,TypeError,IndexError,AttributeError,OSError) as exc:
            error=str(exc)[:250] or "书目来源格式无效"
        with transaction(self,True) as db:
            row = db.execute("SELECT status FROM paper_events WHERE chat=? AND intent=? AND seq=?",event).fetchone()
            if not row or row[0] != "已派发，结果待查":
                return
            status=save_member(db,self.chat,record) if record else "失败"
            if record:register_edges(db,record,seen)
            result=(status,record["id"] if record else None,catalog.stamp(),error,store_raw(db,seen))
            db.execute("UPDATE paper_events SET status=?,id=?,date=?,detail=?,receipts=? WHERE chat=? AND intent=? AND seq=?",result+event)

    def paper_open(self,key):
        with transaction(self) as db:
            record=member(db,self.chat,key)
            cached=pdf_result(db,key,record)
            if cached:return cached
            self.project.authorize(db,self.lease,"write")
        from workbench.plot_data import DataError
        record["_observations"]=[]
        try:
            data,pages,meta=fetch_pdf(record)
        except (ValueError,OSError,KeyError,IndexError,TypeError) as error:
            detail=str(error)[:350]
            status="未下载" if isinstance(error,Unavailable) else "获取失败"
            with transaction(self,True) as db:
                candidate=record.get("_candidate")
                if candidate:
                    observed,raw=candidate
                    db.execute("CREATE TABLE IF NOT EXISTS paper_candidates(chat,id,sha,data BLOB,reason,PRIMARY KEY(chat,id,sha))")
                    digest=sha256(raw).hexdigest()
                    db.execute("INSERT OR IGNORE INTO paper_candidates VALUES(?,?,?,?,?)",(self.chat,key,digest,raw,detail))
                    status="身份待核"
                save_acquisition(db,self.chat,record,status,detail,digest if candidate else None)
            raise DataError(detail) from error
        with transaction(self,True) as db:
            member(db,self.chat,key)
            added=db.execute("INSERT OR IGNORE INTO paper_files VALUES(?,?,?,?,?)",(key,meta["sha256"],data,pages,dump(meta)))
            if added.rowcount:
                save_acquisition(db,self.chat,record,"已保存","",meta["sha256"])
            return pdf_result(db,key)

