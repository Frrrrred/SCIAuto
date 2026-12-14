"""Versioned publisher attachments in the selected conversation's project database."""
from contextlib import contextmanager
from hashlib import sha256
import json
import local_bibliography as catalog
import local_public_library as library
import local_supplement_sources as publisher
from local_research import b64
from workbench.plot_data import DataError

SCHEMA={
    "sup_pages":"(chat TEXT,doi TEXT,manifest TEXT,PRIMARY KEY(chat,doi))",
    "sup_originals":"(sha TEXT PRIMARY KEY,data BLOB)",
    "sup_versions":"(chat TEXT,doi TEXT,url TEXT,sha TEXT,rev INTEGER,info TEXT,PRIMARY KEY(chat,doi,url,sha),UNIQUE(chat,doi,url,rev))",
    "sup_events":"(seq INTEGER PRIMARY KEY,chat TEXT,doi TEXT,event TEXT)",
}

def ensure_tables(db,write):
    from workbench import turns
    turns.ensure_tables(db,write,SCHEMA)

@contextmanager
def scope(desk,key,doi,write=False):
    with library.transaction(desk,write) as db:
        library.membership(db,desk.chat,key,doi)
        ensure_tables(db,write)
        yield db

def record(db,pair,status,**attrs):
    event=dict(date=catalog.stamp(),status=status,doi=pair[1],**attrs)
    db.execute("INSERT INTO sup_events(chat,doi,event) VALUES(?,?,?)",(*pair,library.dump(event)))

def manifest(db,pair):
    row=db.execute("SELECT manifest FROM sup_pages WHERE chat=? AND doi=?",pair).fetchone()
    if row:
        return json.loads(row[0])
    return stored_manifest(db,pair)

def stored_manifest(db,pair):
    sql="""SELECT e.meta,e.xmlsha FROM lit_editions e JOIN lit_screen s ON s.edition=e.id
           JOIN lit_queries q ON s.query=q.id WHERE q.chat=? AND e.doi=? ORDER BY e.rowid DESC LIMIT 1"""
    row=db.execute(sql,pair).fetchone()
    if not row:
        return dict(links=[])
    meta=json.loads(row["meta"])
    links=[publisher.plos_link(pair[1],x) for x in meta["article"]["supplements"]]
    return dict(source=meta["xml"]["url"],sourceSha=row["xmlsha"],license=meta["article"]["license"],links=links)

def legacy_versions(db,pair):
    sql="""SELECT DISTINCT e.id,e.meta AS edition,e.xmlsha,s.identifier,s.meta,length(s.data) AS size
           FROM lit_supplements s JOIN lit_editions e ON e.id=s.edition
           JOIN lit_screen ls ON ls.edition=e.id JOIN lit_queries q ON q.id=ls.query WHERE q.chat=? AND e.doi=?"""
    found=[]
    for row in db.execute(sql,pair):
        edition=json.loads(row["edition"])
        items={x["id"]:x for x in edition["article"]["supplements"]}
        if row["identifier"] in items:
            found.append(legacy_info(pair[1],row,items[row["identifier"]],edition))
    return found

def legacy_info(doi,row,item,edition):
    meta=json.loads(row["meta"])
    link=publisher.plos_link(doi,item)
    name=meta["final"].split("/")[-1]
    return dict(**link,doi=doi,sha=meta["sha256"],rev=0,legacy=row["id"],bytes=row["size"],name=name,
                kind="."+name.rsplit(".",1)[-1],sourceFile=name,receipt=meta,source=edition["xml"]["url"],sourceSha=row["xmlsha"])

def find_link(current,url):
    for item in current["links"]:
        if item["url"]==url:return item
    raise DataError("该附件链接不在所选论文的出版社清单内")

def add_blob(db,sha,data):
    db.execute("INSERT OR IGNORE INTO sup_originals VALUES(?,?)",(sha,data))

def add_version(db,pair,entry,data):
    key=(*pair,entry["url"])
    existing=db.execute("SELECT info FROM sup_versions WHERE chat=? AND doi=? AND url=? AND sha=?",(*key,entry["sha"])).fetchone()
    if existing:return json.loads(existing[0]),"内容相同"
    last=db.execute("SELECT COALESCE(MAX(rev),0) FROM sup_versions WHERE chat=? AND doi=? AND url=?",key).fetchone()[0]
    info=entry|{"rev":last+1}
    add_blob(db,info["sha"],data)
    db.execute("INSERT INTO sup_versions VALUES(?,?,?,?,?,?)",(*key,info["sha"],info["rev"],library.dump(info)))
    return info,"已保存"

def versions(db,pair):
    rows=[json.loads(r[0]) for r in db.execute("SELECT info FROM sup_versions WHERE chat=? AND doi=? ORDER BY rowid",pair)]
    return legacy_versions(db,pair)+rows

def original(db,pair,url,sha,edition):
    sql="""SELECT v.info,b.data FROM sup_versions v JOIN sup_originals b ON v.sha=b.sha
           WHERE v.chat=? AND v.doi=? AND v.url=? AND v.sha=?"""
    row=db.execute(sql,(*pair,url,sha)).fetchone()
    if row and edition is None:return json.loads(row[0]),row[1]
    for item in legacy_versions(db,pair):
        if (item["url"],item["sha"])==(url,sha) and edition in (None,item["legacy"]):
            sql="SELECT data FROM lit_supplements WHERE edition=? AND json_extract(meta,'$.sha256')=? AND identifier IN (?,?)"
            return item,library.one(db,sql,(item["legacy"],sha,item["identifier"],"info:doi/"+item["identifier"]))[0]
    raise DataError("该原件版本不属于所选论文")

class SupplementDesk:
    def attachment_state(self,key,doi):
        pair=(self.chat,doi)
        with scope(self,key,doi) as db:
            events=[json.loads(r[0]) for r in db.execute("SELECT event FROM sup_events WHERE chat=? AND doi=? ORDER BY seq",pair)]
            return manifest(db,pair)|dict(versions=versions(db,pair),events=events)

    def attachment_discover(self,key,doi):
        with scope(self,key,doi) as db:self.project.authorize(db,self.lease,"write")
        seen=[]
        try:
            links,source,license_name=publisher.discover(doi,seen)
        except (ValueError,OSError,KeyError) as exc:
            self._attachment_failure(key,doi,"发现失败","",exc,[m for m,_ in seen])
            raise DataError(str(exc)) from exc
        pair=(self.chat,doi)
        doc=dict(source=source,sourceSha=seen[-1][0]["sha256"],license=license_name,links=links)
        with scope(self,key,doi,True) as db:
            for meta,data in seen:add_blob(db,meta["sha256"],data)
            db.execute("INSERT OR REPLACE INTO sup_pages VALUES(?,?,?)",(*pair,library.dump(doc)))
            record(db,pair,"已发现",source=source,sourceSha=doc["sourceSha"],count=len(links),sources=[m for m,_ in seen])
        return self.attachment_state(key,doi)

    def _attachment_failure(self,key,doi,status,url,exc,observations):
        with scope(self,key,doi,True) as db:
            record(db,(self.chat,doi),status,url=url,detail=str(exc),sources=observations)

    def attachment_save(self,key,doi,url):
        pair=(self.chat,doi)
        with scope(self,key,doi) as db:
            self.project.authorize(db,self.lease,"write")
            current=manifest(db,pair)
            item=find_link(current,url)
        observations=[]
        try:
            meta,data=catalog.fetch(url,publisher.LIMIT)
            observations.append(meta)
            fields=publisher.file_record(doi,item,meta,data)
        except (OSError,ValueError) as exc:
            self._attachment_failure(key,doi,"获取失败",url,exc,observations)
            raise DataError(str(exc)) from exc
        with scope(self,key,doi,True) as db:
            if manifest(db,pair)!=current:raise DataError("论文的补充材料清单已变化，请重新选择")
            entry=dict(**item,**fields,doi=doi,sha=sha256(data).hexdigest(),receipt=meta,
                       source=current["source"],sourceSha=current["sourceSha"],license=current["license"])
            result,status=add_version(db,pair,entry,data)
            record(db,pair,status,url=url,rev=result["rev"],sha=result["sha"],sourceSha=current["sourceSha"],sources=observations)
            return result|{"size":len(data)}

    def attachment_open(self,key,doi,url,sha,edition=None):
        with scope(self,key,doi) as db:
            info,data=original(db,(self.chat,doi),url,sha,edition)
            if sha256(data).hexdigest()!=sha:raise DataError("工程附件原件与已保存的摘要不符")
            return info|{"data":b64(data)}
