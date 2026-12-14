"""Session-scoped file edits with durable, immutable before/after snapshots."""
from contextlib import contextmanager
import ctypes as ct
import os
import re

import local_edit_conflict as conflicts
import local_round_log as round_log
import local_members as members
import local_skill_store as handles
from workbench import file_diff, turns
from workbench.identity import function
from workbench.project import Busy

TABLE="session_file_changes"
HOST_TABLE="host_file_changes"
HOST_SCOPE=object()
SCHEMA="""CREATE TABLE IF NOT EXISTS {table}(
 id TEXT PRIMARY KEY, chat TEXT {required} REFERENCES chats(id), actor TEXT NOT NULL, generation INTEGER NOT NULL,
 path TEXT NOT NULL, filekey TEXT NOT NULL, before BLOB NOT NULL, after BLOB NOT NULL,
 oldsha TEXT NOT NULL, newsha TEXT NOT NULL, status TEXT NOT NULL)"""
DDL=SCHEMA.format(table=TABLE, required="NOT NULL")
HOST_DDL=SCHEMA.format(table=HOST_TABLE, required="")
PUBLIC="id,path,status,oldsha,newsha"

if os.name == "nt":
    from ctypes import wintypes as wt
    import msvcrt
    end_file=function(members.kernel,"SetEndOfFile",[wt.HANDLE])
    flush_file=function(members.kernel,"FlushFileBuffers",[wt.HANDLE])


def history(db,lease,chat):
    if not turns.exists(db,TABLE):return []
    return [dict(row) for row in db.execute("SELECT "+PUBLIC+" FROM session_file_changes "
            "WHERE chat=? AND actor=? AND generation=? ORDER BY rowid",(chat,lease.sid,lease.generation))]


def summary(row):
    return {field:row[field] for field in PUBLIC.split(",")}


def selected(project,lease,secret,item):
    with members.checked_member(project,lease,secret,item) as (fd,directory,stat):
        if directory:raise ValueError("请选择工程文本文件")
        key,_,_=members.member_info(fd,project)
        data=members.read_text(fd,stat,limit=file_diff.MAX_EDIT_BYTES)
        data.decode("utf8")
        return key,data


def write_bytes(fd,data):
    os.lseek(fd,0,os.SEEK_SET)
    if os.name != "nt":
        handles.write_bytes(fd,data)
        os.ftruncate(fd,len(data))
        os.fsync(fd)
        return
    handle=msvcrt.get_osfhandle(fd)
    handles.write_bytes(fd,data)
    members.checked(end_file(handle))
    members.checked(flush_file(handle))


def write_checked(fd,before,after):
    try:
        write_bytes(fd,after)
        os.lseek(fd,0,os.SEEK_SET)
        if os.read(fd,len(after)+1)!=after:raise OSError("工程文件写后核对失败")
    except OSError:
        write_bytes(fd,before)
        raise


def completed(db,identity,table=TABLE):
    db.execute(f"UPDATE {table} SET status='done' WHERE id=?",(identity,))


def snapshot(row,side):
    fields={"before":"oldsha","after":"newsha"}
    if side not in fields:raise ValueError("未知的文件版本")
    data=row[side]
    if file_diff.digest(data)!=row[fields[side]]:raise Busy("保存的文件快照摘要不符")
    return data


@contextmanager
def writable(project,path,key):
    parent,_,leaf=path.rpartition("/")
    members.parts(path)
    with members.scoped(project,parent,writable_directory=True) as (folder,_,_,_):
        with handles.open_at(folder,leaf,handles.READ|2,1,handles.FILE,share=0) as fd:
            current,_,stat=members.member_info(fd,project)
            members.exact_path(fd,path)
            if current!=key:raise conflicts.ChangedFile()
            yield fd,members.read_text(fd,stat,limit=file_diff.MAX_EDIT_BYTES)


def apply_bytes(project,row):
    before,after=snapshot(row,"before"),snapshot(row,"after")
    with writable(project,row["path"],row["filekey"]) as (fd,current):
        if current==after:return
        if current!=before:raise conflicts.ChangedFile()
        write_checked(fd,current,after)


class Editor:
    def __init__(self,scope,secret,chat):
        self.project,self.lease,self.jobs=scope
        self.secret=secret
        self.chat=None if chat is HOST_SCOPE else chat
        self.table,self.ddl=(HOST_TABLE,HOST_DDL) if chat is HOST_SCOPE else (TABLE,DDL)

    @contextmanager
    def transaction(self,write=False):
        with self.project.transaction(write=write) as db:
            self.project.authorize(db,self.lease,"write" if write else "read")
            if self.table==TABLE:self.jobs._chat(db,self.lease,self.chat)
            yield db

    def row(self,db,identity):
        if not turns.exists(db,self.table):return None
        return db.execute(f"SELECT * FROM {self.table} WHERE id=? AND chat IS ? AND actor=? AND generation=?",
            (identity,self.chat,self.lease.sid,self.lease.generation)).fetchone()

    def required(self,db,identity):
        row=self.row(db,identity)
        if not row:raise KeyError("当前会话没有此文件变更")
        return row

    def source(self,item):
        with self.transaction():
            try:key,raw=selected(self.project,self.lease,self.secret,item)
            except members.ChangedReference as error:raise conflicts.ChangedFile() from error
            return {"sha":file_diff.digest(raw),"text":raw.decode("utf-8-sig"),"origin":conflicts.origin(self,item["path"],key)}

    def compare(self,path,origin,content):
        with self.transaction():
            return conflicts.compare(self,path,origin,content)

    def prepare(self,db,item,base,text,identity):
        prior=self.row(db,identity)
        if prior:
            if (prior["path"],prior["oldsha"],prior["after"])!=(item["path"],base,file_diff.encoded_large(prior["before"],text)):
                raise Busy("同一保存请求的内容已改变")
            return True
        try:key,before=selected(self.project,self.lease,self.secret,item)
        except members.ChangedReference as error:raise conflicts.ChangedFile() from error
        if file_diff.digest(before)!=base:raise conflicts.ChangedFile()
        after=file_diff.encoded_large(before,text)
        if before==after:return False
        db.execute(self.ddl)
        db.execute(f"INSERT INTO {self.table} VALUES (?,?,?,?,?,?,?,?,?,?,'pending')",
            (identity,self.chat,self.lease.sid,self.lease.generation,item["path"],key,before,after,base,file_diff.digest(after)))
        if self.table==TABLE:round_log.attach(db,self,"file",identity,item["path"])
        return True

    def stage(self,item,base,text,identity):
        if not isinstance(identity,str) or not re.fullmatch(r"[a-f0-9]{32}",identity):
            raise ValueError("无效的文件变更请求")
        with self.transaction(True) as db:
            if not self.prepare(db,item,base,text,identity):return {"id":None,"status":"unchanged"}
            row = self.required(db,identity)
            return summary(row)

    def save(self,item,base,text,identity):
        state = self.stage(item,base,text,identity)
        return self.apply(identity) if state["id"] else state

    def apply(self,identity):
        with self.transaction(True) as db:
            row=self.required(db,identity)
            status=row["status"]
            if status not in ("pending","done","conflict"):
                raise ValueError("文件变更状态未知，未写入")
            if status=="pending":
                try:apply_bytes(self.project,row)
                except (conflicts.ChangedFile,members.ChangedPath,FileNotFoundError):
                    db.execute(f"UPDATE {self.table} SET status='conflict' WHERE id=?",(identity,))
                    status="conflict"
                else:completed(db,identity,self.table)
        if status=="conflict":raise conflicts.ChangedFile()
        return dict(summary(row),status="done")

    def version(self,identity,side):
        with self.transaction() as db:
            row=self.required(db,identity)
            if side=="diff":return file_diff.changes(snapshot(row,"before"),snapshot(row,"after"))
            if side=="proposal":
                stored=db.execute("SELECT proposal,sha FROM review_proposals WHERE event=?",(identity,)).fetchone() if turns.exists(db,"review_proposals") else None
                raw=bytes(stored[0]) if stored else snapshot(row,"after")
                if stored and file_diff.digest(raw)!=stored[1]:raise ValueError("原提议版本校验失败")
            else:
                raw=snapshot(row,side)
            return {"text":raw.decode("utf8"),"sha":file_diff.digest(raw),"size":len(raw)}
