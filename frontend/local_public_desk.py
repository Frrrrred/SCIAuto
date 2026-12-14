"""Conversation access to reproducible public searches and exact extractive evidence."""
import json
from uuid import UUID
from http.client import HTTPException
from local_research import Desk,engine,b64,paper
import local_public_library as store
import local_public_sources as sources
import local_bibliography as catalog
from local_public_library import verdict

def reading(doi):
    xmlmeta,xml=sources.download(doi,"manuscript",5<<20)
    article=sources.parse_article(xml,doi)
    pdfmeta,pdf=sources.download(doi,"printable",8<<20)
    if not pdf.startswith(b"%PDF-"):raise ValueError("出版下载未返回 PDF")
    indexed=engine("pages",{"data":b64(pdf)})
    from workbench.mcp_providers.source_harvesters import article_identity
    header = indexed.get("firstPageHeader", next(iter(indexed["pages"]), ""))
    metadata = indexed.get("metadataDoi", "")
    state, reason = article_identity(header, doi, article.get("title",""), metadata)
    if state != "verified":
        raise ValueError("PDF 与所选 DOI 身份待核: "+reason)
    rows=sources.bind_pages(article.pop("paragraphs"),indexed["pages"])
    oa,works=catalog.exact(doi)
    oa_work=next((w for w in works if w["doi"]==doi),None)
    meta=dict(xml=xmlmeta,pdf=pdfmeta,article=article,openalex=oa,openalexWork=oa_work,
              identityCheck={"version": 2, "doi": doi, "pdfSha": sources.digest(pdf),
                             "metadataDoi": metadata, "state": state})
    return pdf,xml,indexed,rows,meta

def insert_edition(db,work,values):
    pdf,xml,indexed,rows,meta=values
    pdfsha,xmlsha=map(sources.digest,(pdf,xml))
    identifier=store.identity(work["doi"],pdfsha,xmlsha)
    db.execute("INSERT OR IGNORE INTO research_pdfs VALUES(?,?,?,?,?)",(pdfsha,pdf,store.dump(indexed["pages"]),work["title"],", ".join(work["authors"])))
    db.execute("INSERT OR IGNORE INTO lit_editions VALUES(?,?,?,?,?,?,?)",(identifier,work["doi"],pdfsha,xmlsha,xml,store.dump(meta),store.dump(rows)))
    check = meta.get("identityCheck")
    if check:
        previous = store.one(db, "SELECT meta FROM lit_editions WHERE id=?", (identifier,))
        saved = json.loads(previous["meta"])
        if saved.get("identityCheck") != check:
            saved["identityCheck"] = check
            db.execute("UPDATE lit_editions SET meta=? WHERE id=?", (store.dump(saved),identifier))
    return identifier,pdfsha

def passage(row,n):
    rows=json.loads(row["paragraphs"])
    if type(n)!=int or not 1<=n<=len(rows):raise ValueError("原文段落位置无效")
    return rows[n-1]

def anchor(row,p):
    return store.identity(row["id"],row["doi"],p["number"],p["section"],p["hash"],p["page"])

def passage_view(row,p):
    return p|{"edition":row["id"],"anchor":anchor(row,p),"doi":row["doi"],"statements":store.statements(p["text"])}

def reference(work,p):
    names=work["authors"]
    author=", ".join(names[:3])+(" et al." if len(names)>3 else "")
    return f"{author} ({work['year']}). {work['title']}. doi:{work['doi']}. {p['section']}, ¶{p['number']}, PDF p. {p['page']}."

def view_note(db,chat,item,*,require_included=False):
    work=store.membership(db,chat,item["query"],item["doi"])
    row=store.one(db,"SELECT * FROM lit_editions WHERE id=? AND doi=?",(item["edition"],item["doi"]))
    p=passage(row,item["n"])
    if anchor(row,p)!=item["anchor"]:
        raise ValueError("存档引用或位置已变化")
    current_status=None
    if require_included:
        current=store.edition(db,chat,item["query"],item["doi"])
        if current["id"]!=row["id"]:
            current_status="来源待复核"
            for new in json.loads(current["paragraphs"]):
                if all(new.get(k)==p.get(k) for k in ("number","section","page","hash")):
                    current_status=None
                    break
    for edition in (row, current) if require_included else (row,):
        check = json.loads(edition["meta"]).get("identityCheck") or {}
        if (check.get("version"), check.get("state"), check.get("doi"), check.get("pdfSha")) != (
                2, "verified", edition["doi"], edition["sha"]):
            current_status = "来源待复核"
    return dict(id=item["id"],query=item["query"],claim=item["claim"],note=item["note"],status=current_status or verdict(item["claim"],p["text"]),
                reference=reference(work,p),passage=passage_view(row,p))

def note_label(item,db,chat):
    try:return view_note(db,chat,item,require_included=True)
    except (ValueError,KeyError):return {"id":item["id"],"claim":item["claim"],"note":item["note"],"status":"来源待复核"}

def queued_sources(terms,scope):
    return [dict(service=name,url=url,date=catalog.stamp(),status=None,queued=True)
            for name,url in catalog.query_sources(terms,scope)]


def retryable(own,attempt,initial):
    if type(attempt) is not int or not own or len(own)!=attempt:
        return False
    if own[-1].get("queued"):
        return True
    return not initial and catalog.retryable(store.receipt_info(own[-1]))


def save_events(db,key,events):
    db.execute("UPDATE lit_queries SET receipts=? WHERE id=?",(store.dump(events),key))


def reserve(db,q,service,limit):
    events=json.loads(q["receipts"])
    slot=dict(service=service,status=None,date=catalog.stamp(),
              url=dict(catalog.query_sources(q["terms"],q["scope"]))[service],pending=True)
    queued=next((i for i,row in enumerate(events) if row.get("queued") and row["service"]==service),None)
    if queued is None:
        if limit:return None
        events.append(slot)
    else:
        events[queued]=limit | {"deferredUrl":slot["url"]} if limit else slot
    save_events(db,q["id"],events)
    return None if limit else slot


from local_paper_shelf import PaperShelf

from local_supplements import SupplementDesk

from local_pdf_markup import MarkupDesk

from local_project_reading import ProjectReading

from local_review_evidence import ReviewDesk

class PublicDesk(ReviewDesk,ProjectReading,MarkupDesk,SupplementDesk,PaperShelf,Desk):
    def search(self,question,terms,scope,intent):
        question=store.text_field(question,400);terms=store.text_field(terms,240)
        if scope not in ("plos","all"):raise ValueError("未知检索范围")
        key=store.identity(self.chat,str(UUID(intent)),question,terms,scope)
        queued=queued_sources(terms,scope)
        with store.transaction(self,True) as db:
            created=db.execute("INSERT OR IGNORE INTO lit_queries VALUES(?,?,?,?,?,?,?,?)",
                               (key,self.chat,question,terms,scope,catalog.stamp(),store.dump(queued),"[]"))
            if not created.rowcount:return store.search_view(db,self.chat,key)
        for source in queued:
            self._dispatch(key,source["service"],1,True)
        with store.transaction(self) as db:
            return store.search_view(db,self.chat,key)

    def retry(self,key,service,attempt):
        self._dispatch(key,service,attempt,False)
        with store.transaction(self) as db:
            return store.search_view(db,self.chat,key)

    def _dispatch(self,key,service,attempt,initial):
        with store.transaction(self,True) as db:
            q=store.query(db,self.chat,key)
            own=[r for r in json.loads(q["receipts"]) if r.get("service")==service]
            if not retryable(own,attempt,initial):return
            limits=catalog.active_limits(store.recent_receipts(db,self.chat),catalog.utcnow())
            slot=reserve(db,q,service,limits.get(service))
        if slot:
            try:
                response,rows=catalog.lookup(slot["url"],service)
            except (ValueError, OSError, HTTPException) as error:
                response = dict(service=service, url=slot["url"], date=catalog.stamp(),
                                status=None, error=str(error) if isinstance(error, ValueError) else type(error).__name__)
                rows = []
            self._record(key,slot,response,rows)

    def _record(self,key,slot,response,rows):
        with store.transaction(self,True) as db:
            q=store.query(db,self.chat,key)
            events=json.loads(q["receipts"])
            retained,counts=catalog.screenable(rows,q["scope"])
            events[events.index(slot)]=response|counts
            works=catalog.merge(json.loads(q["works"])+retained)
            db.execute("UPDATE lit_queries SET receipts=?,works=? WHERE id=?",(store.dump(events),store.dump(works),key))

    def state(self,key):
        with store.transaction(self) as db:
            cases=[dict(r) for r in db.execute("SELECT id,question FROM lit_queries WHERE chat=? ORDER BY rowid DESC",(self.chat,))]
            key=key or next((r["id"] for r in cases),None)
            current=store.search_view(db,self.chat,key) if key else None
            notes=[note_label(r,db,self.chat) for r in db.execute("SELECT * FROM lit_citations WHERE chat=? AND query=? ORDER BY rowid",(self.chat,key))]
            return {"searches":cases,"current":current,"notes":notes}

    def screen_pdf(self,key,doi,reason):
        document=self.paper_open(self.shelf_key(doi))
        with store.transaction(self,True) as db:
            store.membership(db,self.chat,key,doi)
            store.save_screen(db,key,doi,"纳入",reason,None)
            return store.screen(db,key,doi)|{"paperKey":document["id"]}

    def refresh(self,key,doi,reason):
        return self.screen(key,doi,True,reason,refresh=True)

    def screen(self,key,doi,include,reason,*,refresh=False):
        reason=store.text_field(reason,600)
        if type(include)!=bool:raise ValueError("筛选决定无效")
        with store.transaction(self) as db:
            self.project.authorize(db,self.lease,"write")
            work=store.membership(db,self.chat,key,doi)
            previous=store.screen(db,key,doi)
        if include and not sources.plos_journal(doi):
            return self.screen_pdf(key,doi,reason)
        identifier=previous["edition"]
        values=reading(doi) if include and (refresh or not identifier) else None
        with store.transaction(self,True) as db:
            if store.screen(db,key,doi)!=previous:
                raise ValueError("筛选版本已更新，请重新打开后重试")
            if values:
                identifier,sha=insert_edition(db,work,values)
                db.execute("INSERT OR IGNORE INTO research_library VALUES(?,?,?)",(self.chat,sha,doi+".pdf"))
            store.save_screen(db,key,doi,"纳入" if include else "排除",reason,identifier)
            return store.screen(db,key,doi)

    def passages(self,key,doi,query):
        term=store.text_field(query,160).casefold()
        with store.transaction(self) as db:
            row=store.edition(db,self.chat,key,doi)
            meta=json.loads(row["meta"])
            hits=[passage_view(row,p) for p in json.loads(row["paragraphs"]) if term in p["text"].casefold()]
            return {"hits":hits[:60],"total":len(hits),"license":meta["article"]["license"],"supplements":meta["article"]["supplements"],
                    "openalex":meta["openalexWork"],"recordStatus":meta["openalex"]["status"]}

    def supplement(self,key,doi,identifier):
        with store.transaction(self) as db:
            self.project.authorize(db,self.lease,"write")
            row=store.edition(db,self.chat,key,doi)
            listed=json.loads(row["meta"])["article"]["supplements"]
            if identifier not in [r["id"] for r in listed]:raise ValueError("附件不属于此原文")
        url=sources.publisher_url(doi,"supplementary",identifier.removeprefix("info:doi/"))
        return self.attachment_save(key,doi,url)

    def cite(self,key,doi,n,token,claim,note):
        claim=store.text_field(claim,12000)
        if note!="":note=store.text_field(note,1500)
        with store.transaction(self,True) as db:
            row=store.edition(db,self.chat,key,doi);p=passage(row,n)
            if not p["page"] or token!=anchor(row,p):raise ValueError("原文页或段落引用无效")
            identity=store.identity(self.chat,key,token,claim,note)
            db.execute("INSERT OR IGNORE INTO lit_citations VALUES(?,?,?,?,?,?,?,?,?)",(identity,self.chat,key,doi,row["id"],n,token,claim,note))
            return view_note(db,self.chat,store.one(db,"SELECT * FROM lit_citations WHERE id=?",(identity,)))

    def reopen(self,identity):
        with store.transaction(self) as db:
            item=store.one(db,"SELECT * FROM lit_citations WHERE id=? AND chat=?",(identity,self.chat))
            result=view_note(db,self.chat,item,require_included=True);row=store.one(db,"SELECT * FROM lit_editions WHERE id=? AND doi=?",(item["edition"],item["doi"]))
            return self.original(db,row,result)

    def original(self,db,row,result,origin=None):
        pdf=paper(db,origin or self.chat,row["sha"])["data"]
        if sources.digest(pdf)!=row["sha"] or sources.digest(row["xml"])!=row["xmlsha"]:raise ValueError("保存的出版原件与引文版本不符")
        article=sources.parse_article(row["xml"],row["doi"])
        p=result["passage"];fresh=article["paragraphs"][p["number"]-1]
        if fresh["text"]!=p["text"] or fresh["section"]!=p["section"]:raise ValueError("原始段落已变化")
        return result|{"pdf":b64(pdf),"pdfSha":row["sha"],"xmlSha":row["xmlsha"],"url":json.loads(row["meta"])["xml"]["url"]}
