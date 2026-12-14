"""Conversation-scoped raw datasets, immutable cleaning decisions and independently replayable versions."""
import json
import zlib
from hashlib import sha256
from pathlib import Path

from local_bibliography import stamp
from local_data_figures import member
from local_research import b64
from local_sav_dictionary import scope
from local_vectors import identifier
from workbench import data_clean, plot_data, research_engine, sav_clean_driver, turns
from workbench.project import Busy

PROFILE=plot_data.IMAGE+"/"+sha256(Path(data_clean.__file__).read_bytes()+Path(sav_clean_driver.__file__).read_bytes()+Path(plot_data.__file__).read_bytes()).hexdigest()
SOURCE="CREATE TABLE IF NOT EXISTS clean_sources(id TEXT PRIMARY KEY,chat TEXT,path TEXT,sha TEXT,profile TEXT,fields TEXT,raw BLOB)"
VERSION="""CREATE TABLE IF NOT EXISTS clean_versions(
    source TEXT REFERENCES clean_sources(id),n INTEGER,intent TEXT,rule TEXT,at TEXT,size INTEGER,
    digest TEXT,affected TEXT,data BLOB,PRIMARY KEY(source,n),UNIQUE(source,intent))"""
HEADER="n,rule,at,size,digest,affected"


def encode(value):
    return json.dumps(value,ensure_ascii=False,allow_nan=False,separators=(",",":"),sort_keys=True)


def decode(path,raw):
    if path.lower().endswith(".sav"):
        return research_engine.run("sav-clean",dict(data=b64(raw)))
    names,values=plot_data.csv_table(raw)
    return dict(fields=[dict(name=name,storage="string",missing=[]) for name in names],
                rows=[[i,*row] for i,row in enumerate(values,1)])


def table_digest(rows):
    payload=encode(rows).encode("utf8")
    return sha256(payload).hexdigest(),zlib.compress(payload)


def check_rows(row):
    content=zlib.decompress(row["data"])
    if sha256(content).hexdigest()!=row["digest"]:
        raise ValueError("已保存的清洗版本摘要不符")
    return json.loads(content)


def version(db,source,n):
    row=db.execute("SELECT * FROM clean_versions WHERE source=? AND n=?",(source,n)).fetchone()
    if not row:
        raise ValueError("找不到所选清洗版本")
    return row


def header(row):
    return dict(n=row["n"],rule=json.loads(row["rule"]),at=row["at"],size=row["size"],
                digest=row["digest"],count=len(json.loads(row["affected"])))


def history(db,key):
    return [header(r) for r in db.execute(f"SELECT {HEADER} FROM clean_versions WHERE source=? ORDER BY n",(key,))]


def source_row(db,chat,key):
    record=db.execute("SELECT * FROM clean_sources WHERE id=? AND chat=?",(key,chat)).fetchone()
    if not record:
        raise KeyError("当前会话中找不到该数据源")
    return record


def save_version(db,key,n,intent,rule,rows,affected):
    digest,blob=table_digest(rows)
    db.execute("INSERT INTO clean_versions VALUES(?,?,?,?,?,?,?,?,?)",
               (key,n,intent,encode(rule),stamp(),len(rows),digest,encode(affected),blob))


def sources(db,chat):
    if not turns.exists(db,"clean_sources"):
        return []
    return [dict(r) for r in db.execute("SELECT id,path,sha FROM clean_sources WHERE chat=? ORDER BY rowid",(chat,))]


class Cleaning:
    def __init__(self,context,chat):
        self.context=context
        self.chat=chat

    def db(self,write=False):
        return scope(*self.context,self.chat,write)

    def catalog(self):
        with self.db() as db:
            return sources(db,self.chat)

    def start(self,secret,item,checksum):
        with self.db():pass
        path,raw,sha=member(*self.context[:2],secret,item)
        if sha!=checksum:
            raise Busy("源文件自选择后已改变")
        key=sha256(encode([self.chat,path,sha,PROFILE]).encode()).hexdigest()
        with self.db() as db:
            if any(r["id"]==key for r in sources(db,self.chat)):
                return {"id":key}
        self.store_source(key,path,sha,raw,decode(path,raw))
        return {"id":key}

    def store_source(self,key,path,sha,raw,table):
        with self.db(True) as db:
            db.execute(SOURCE);db.execute(VERSION)
            query=db.execute("INSERT OR IGNORE INTO clean_sources VALUES(?,?,?,?,?,?,?)",
                             (key,self.chat,path,sha,PROFILE,encode(table["fields"]),raw))
            if query.rowcount:
                save_version(db,key,0,"source",dict(action="source",reason="原始工程文件"),table["rows"],[])

    def view(self,key,n,page):
        if type(page) is not int or page<0:
            raise ValueError("页码无效")
        with self.db() as db:
            src=source_row(db,self.chat,key)
            log=history(db,key)
            row=version(db,key,log[-1]["n"] if n is None else n)
            rows=check_rows(row)
            return dict(id=key,path=src["path"],sha=src["sha"],profile=src["profile"],fields=json.loads(src["fields"]),
                        versions=log,version=row["n"],page=page,rows=rows[page*100:(page+1)*100],
                        changed=json.loads(row["affected"]))

    def apply(self,key,base,intent,rule):
        identifier(intent)
        validate_rule(rule)
        with self.db(True) as db:
            src=source_row(db,self.chat,key)
            prior=db.execute("SELECT n,rule FROM clean_versions WHERE source=? AND intent=?",(key,intent)).fetchone()
            if prior:
                return repeat(prior,base,rule)
            latest=db.execute("SELECT MAX(n) FROM clean_versions WHERE source=?",(key,)).fetchone()[0]
            if type(base) is not int or base!=latest:
                raise Busy("清洗版本已改变，请重开最新版本")
            require_profile(src)
            current=check_rows(version(db,key,base))
            result,changed=next_rows(json.loads(src["fields"]),current,rule,lambda n:check_rows(version(db,key,n)))
            save_version(db,key,base+1,intent,rule,result,changed)
            return {"version":base+1}

    def replay(self,key,n):
        with self.db() as db:
            src=source_row(db,self.chat,key)
            end=version(db,key,n)
            require_profile(src)
            if sha256(src["raw"]).hexdigest()!=src["sha"]:
                raise ValueError("源快照摘要不符")
            fresh=decode(src["path"],src["raw"])
            if encode(fresh["fields"])!=src["fields"]:
                raise ValueError("重读的字段声明不同")
            recompute(db,key,n,fresh)
            return {"version":n,"digest":end["digest"],"size":end["size"]}


def require_profile(src):
    if src["profile"]!=PROFILE:
        raise ValueError("复算需要此数据版本登记的读取器和清洗规则版本")


def repeat(prior,base,rule):
    if prior["n"]!=base+1 or prior["rule"]!=encode(rule):
        raise Busy("同一操作标识已经用于其他清洗决定")
    return {"version":prior["n"]}


def validate_rule(rule):
    if not isinstance(rule,dict) or not isinstance(rule.get("action"),str):
        raise ValueError("清洗决定格式无效")
    data_clean.validate_reason(rule.get("reason"))
    if rule["action"]=="restore":
        if type(rule.get("target")) is not int or rule["target"]<0:
            raise ValueError("请选择可还原的版本")
    elif not isinstance(rule.get("field"),str):
        raise ValueError("请选择字段")
    if rule["action"]=="impute" and "value" not in rule:
        raise ValueError("请指定插补值")


def next_rows(fields,rows,rule,lookup):
    if rule["action"]=="restore":
        restored=lookup(rule["target"])
        return restored,data_clean.differences(rows,restored)
    return data_clean.transform(fields,rows,rule)


def verify_step(rows,changed,record):
    digest=sha256(encode(rows).encode()).hexdigest()
    if (digest,encode(changed),len(rows))!=(record["digest"],record["affected"],record["size"]):
        raise ValueError("逐步复算与保存的版本或行记录不同")


def recompute(db,key,n,table):
    rows=table["rows"]
    records=db.execute(f"SELECT {HEADER} FROM clean_versions WHERE source=? AND n<=? ORDER BY n",(key,n)).fetchall()
    targets={r["target"] for rec in records if (r:=json.loads(rec["rule"]))["action"]=="restore"}
    kept={}
    for rec in records:
        changed=[]
        if rec["n"]:
            rows,changed=next_rows(table["fields"],rows,json.loads(rec["rule"]),kept.__getitem__)
        verify_step(rows,changed,rec)
        if rec["n"] in targets:
            kept[rec["n"]]=rows
