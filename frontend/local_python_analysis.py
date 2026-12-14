"""Explicit user-initiated Python cells and immutable, conversation-scoped execution records."""
from hashlib import sha256
import json
import subprocess

from local_bibliography import stamp
from local_data_clean import check_rows,encode,source_row,sources,version
from local_sav_dictionary import scope
from local_vectors import identifier
from workbench import python_analysis,r_analysis,turns
from workbench.plot_data import DataError
from workbench.project import Busy

TABLE="""CREATE TABLE IF NOT EXISTS {table}(
    chat TEXT,intent TEXT,request TEXT,code TEXT,code_sha TEXT,input TEXT,started TEXT,ended TEXT,
    result TEXT,result_sha TEXT,image TEXT,driver TEXT,PRIMARY KEY(chat,intent))"""


def digest(text):
    return sha256(text.encode("utf8")).hexdigest()


def validate(code,n,source):
    if not isinstance(code,str) or not code.strip():
        raise DataError("请输入分析代码")
    if len(code.encode("utf8"))>32768:
        raise DataError("分析代码最多 32 KiB")
    if source=="":
        if n is not None:raise DataError("独立运行不能指定数据版本")
        return
    if not isinstance(source,str) or type(n) is not int or n<0:
        raise DataError("请选择有效的输入和版本")


def input_data(db,chat,key,n,typed=False):
    if not key:
        values=[[],[],[],{}]+([[]] if typed else [])
        return {"path":"","version":None,"rows":0,"dataSha":digest("[]")},values
    src=source_row(db,chat,key)
    record=version(db,key,n)
    rows=check_rows(record)
    if sha256(src["raw"]).hexdigest()!=src["sha"]:
        raise DataError("原始文件快照摘要不符")
    fields=json.loads(src["fields"])
    info=dict(id=key,path=src["path"],version=n,rows=len(rows),sourceSha=src["sha"],
              dataSha=record["digest"],fieldsSha=digest(src["fields"]))
    values=[[f["name"] for f in fields],[r[0] for r in rows],[r[1:] for r in rows],info]
    if typed:values.append([f["storage"] for f in fields])
    if len(encode(values).encode())>16<<20:
        raise DataError("本次内核输入超过 16 MiB")
    return info,values


def one(db,table,chat,intent):
    return db.execute(f"SELECT * FROM {table} WHERE chat=? AND intent=?",(chat,intent)).fetchone()


def detail(row):
    if digest(row["code"])!=row["code_sha"]:
        raise DataError("历史代码摘要不符")
    if row["result"] is not None and digest(row["result"])!=row["result_sha"]:
        raise DataError("历史结果摘要不符")
    return dict(intent=row["intent"],code=row["code"],codeSha=row["code_sha"],input=json.loads(row["input"]),
                started=row["started"],ended=row["ended"],image=row["image"],driver=row["driver"],
                result=json.loads(row["result"]) if row["result"] else None,resultSha=row["result_sha"])


def choices(db,chat):
    available=sources(db,chat)
    for source in available:
        query="SELECT n,size,digest FROM clean_versions WHERE source=? ORDER BY n"
        source["versions"]=[dict(r) for r in db.execute(query,(source["id"],))]
    return available


def records(db,table,chat):
    if not turns.exists(db,table):
        return []
    query=f"SELECT intent,started,ended FROM {table} WHERE chat=? ORDER BY rowid DESC"
    return [dict(row) for row in db.execute(query,(chat,))]


class Analysis:
    table="python_cells"
    engine=python_analysis
    typed=False

    def __init__(self,context,chat):
        self.context=context
        self.chat=chat

    def db(self,write=False):
        return scope(*self.context,self.chat,write)

    def catalog(self):
        with self.db() as db:
            return dict(sources=choices(db,self.chat),records=records(db,self.table,self.chat))

    def open(self,intent):
        with self.db() as db:
            if not turns.exists(db,self.table):raise KeyError(intent)
            row=one(db,self.table,self.chat,intent)
            if not row:raise KeyError(intent)
            return detail(row)

    def reserve(self,key,n,code,intent):
        identifier(intent);validate(code,n,key)
        request=digest(encode([key,n,code]))
        with self.db(True) as db:
            db.execute(TABLE.format(table=self.table))
            prior=one(db,self.table,self.chat,intent)
            if prior:
                if prior["request"]!=request:raise Busy("同一运行标识已用于其他代码或输入")
                return None
            info,data=input_data(db,self.chat,key,n,self.typed)
            db.execute(f"INSERT INTO {self.table} VALUES(?,?,?,?,?,?,?,NULL,NULL,NULL,?,?)",
                       (self.chat,intent,request,code,digest(code),encode(info),stamp(),self.engine.IMAGE,self.engine.PROFILE))
            return data

    def guard(self):
        project,lease,_=self.context
        project.check(lease,"write")

    def run(self,key,n,code,intent):
        data=self.reserve(key,n,code,intent)
        if data is None:return self.open(intent)
        try:
            result=self.engine.run(data,code,self.guard)
        except (ValueError,RuntimeError,OSError,subprocess.SubprocessError) as error:
            if isinstance(error,PermissionError):raise
            result=dict(status="unconfirmed",message=str(error)[:600])
        payload=encode(result)
        with self.db(True) as db:
            db.execute(f"UPDATE {self.table} SET ended=?,result=?,result_sha=? WHERE chat=? AND intent=?",
                       (stamp(),payload,digest(payload),self.chat,intent))
            return detail(one(db,self.table,self.chat,intent))


class RAnalysis(Analysis):
    table="r_cells"
    engine=r_analysis
    typed=True
