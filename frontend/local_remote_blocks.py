"""Incremental SSH project transfer. One bounded RPC step per client action."""
import base64
from contextlib import contextmanager, ExitStack
import hashlib
import json
import os
from pathlib import Path
import tempfile
from types import SimpleNamespace

import local_members
import local_project_migration as migration
import local_remote_project as projects
import local_ssh_transport as ssh
from remote_blocks import BLOCK, sha
from workbench.project import Busy

SCHEMA = """CREATE TABLE IF NOT EXISTS remote_transfer(
    intent TEXT NOT NULL, item TEXT NOT NULL, state TEXT NOT NULL, PRIMARY KEY(intent,item))"""
PLAN = """CREATE TABLE IF NOT EXISTS remote_upload_plan(
    intent TEXT NOT NULL, seq INTEGER NOT NULL, digest TEXT NOT NULL, path TEXT NOT NULL,
    byte_offset INTEGER NOT NULL, length INTEGER NOT NULL, PRIMARY KEY(intent,seq))"""
PAGE_PARTS=32
PAGES="""CREATE TABLE IF NOT EXISTS remote_download_pages(
    intent TEXT NOT NULL, item TEXT NOT NULL, page INTEGER NOT NULL, receipt TEXT NOT NULL,
    PRIMARY KEY(intent,item,page))"""


def scan_file(fd):
    keys, digest, size = [], hashlib.sha256(), 0
    with os.fdopen(fd,"rb",closefd=False) as stream:
        while raw := stream.read(BLOCK):
            digest.update(raw)
            keys.append(sha(raw))
            size += len(raw)
    return dict(size=size,sha256=digest.hexdigest(),blocks=keys)


def scan_tree(source, name, folders, files):
    with local_members.scoped(source,name) as (fd, _, directory, _):
        if not directory:
            files[name] = scan_file(fd)
            return
        if name:
            folders.append(name)
        members = migration.names(fd,not name)
    for child in members:
        scan_tree(source,"/".join(filter(None,(name,child))),folders,files)


def inventory(source,db):
    migration.check_quiet(db)
    files, folders = {}, []
    with migration.migration_guard(source), tempfile.TemporaryDirectory() as tmp, ExitStack() as handles:
        scan_tree(source,"",folders,files)
        manifest = dict(projects.records(db),source=source.id,title=source.path.name,directories=folders)
        migration.copy_instructions(source, SimpleNamespace(control=Path(tmp)), handles)
        instructions=Path(tmp)/"AGENTS.md"
        if instructions.exists():
            if instructions.stat().st_size>projects.LIMIT:
                raise ValueError("工程说明超过传输限制")
            manifest["instructions"]=base64.b64encode(instructions.read_bytes()).decode("ascii")
    result=dict(inventory=files,manifest=manifest)
    if len(json.dumps(result))>2*projects.LIMIT-4096:
        raise ValueError("工程文件清单过大，请拆分工程后同步")
    return result


def index(files):
    positions={}
    for path,item in files.items():
        for i,key in enumerate(item["blocks"]):
            offset=i*BLOCK
            positions.setdefault(key,(path,offset,min(item["size"]-offset,BLOCK)))
    return positions


def read_batch(source,positions,missing):
    blocks, size = {}, 0
    with migration.migration_guard(source):
        for key in missing:
            name, offset, length = positions[key]
            if size+length>BLOCK:
                break
            with local_members.scoped(source,name) as (fd, _, directory, _):
                if directory:
                    raise Busy("文件已变为目录，请重新同步")
                with os.fdopen(fd,"rb",closefd=False) as stream:
                    stream.seek(offset)
                    raw=stream.read(length)
            if sha(raw)!=key:
                raise Busy("同步期间文件内容改变，请新建同步")
            blocks[key]=base64.b64encode(raw).decode("ascii")
            size+=len(raw)
    return blocks,size


def load(db,intent,item):
    db.execute(SCHEMA)
    row=db.execute("SELECT state FROM remote_transfer WHERE intent=? AND item=?",(intent,item)).fetchone()
    return json.loads(row[0]) if row else None


class Transfer:
    def __init__(self,profile,lease,row,source,user,record,password,item):
        self.profile,self.lease,self.row=profile,lease,row
        self.source,self.user,self.record=source,user,record
        self.password,self.item=password,item
        self.intent=record["intent"]
        self.scope=stamp([lease.sid,lease.generation,user.sid,user.generation,
                          row["version"],record["generation"]])

    @contextmanager
    def checked(self):
        with self.profile.transaction(write=True) as db, self.source.transaction() as src:
            projects.check_scope(self.profile,self.lease,db,self.row,self.source,self.user,src,self.record,"transfer")
            yield db,src

    def exchange(self,op,**extra):
        args=projects.request_for(op,self.record)
        args["_streamScope"]=self.scope
        args.update(extra)
        return ssh.project_request(self.row,self.password,args)

    def receipts(self,state):
        """Expand the short cursor only at publication or invalidation."""
        if not state.get("pages"):
            return state
        parts,proofs=[],{}
        with self.checked() as (db,_):
            rows=db.execute("""SELECT page,receipt FROM remote_download_pages
                               WHERE intent=? AND item=? ORDER BY page""",(self.intent,self.item))
            for expected,(number,raw) in enumerate(rows):
                if number!=expected:
                    raise Busy("取回记录有变化，请刷新进度")
                receipt=json.loads(raw)
                parts.extend(receipt["parts"])
                proofs.update(receipt["proofs"])
        return dict(state,parts=parts+state["parts"],proofs={**proofs,**state.get("proofs",{})})

    def page(self,db,old,state):
        if not self.item:
            return state
        pages=(old or {}).get("pages",0)
        if state is None:
            if pages:
                db.execute("DELETE FROM remote_download_pages WHERE intent=? AND item=?",(self.intent,self.item))
            return None
        if len(state["parts"])>=PAGE_PARTS:
            db.execute(PAGES)
            raw=json.dumps(dict(parts=state["parts"],proofs=state["proofs"]),separators=(",",":"))
            db.execute("INSERT INTO remote_download_pages VALUES(?,?,?,?)",(self.intent,self.item,pages,raw))
            return dict(state,parts=[],proofs={},pages=pages+1)
        return dict(state,pages=pages)

    def commit(self,old,state,publish=None,plan=None):
        with self.checked() as (db,_):
            if load(db,self.intent,self.item)!=old:
                raise Busy("同步进度已更新，请继续上一次传输")
            if publish:
                publish()
            state=self.page(db,old,state)
            if not self.item and (plan is not None or state is None):
                db.execute(PLAN)
                db.execute("DELETE FROM remote_upload_plan WHERE intent=?",(self.intent,))
                if plan is not None:
                    db.executemany("INSERT INTO remote_upload_plan VALUES(?,?,?,?,?,?)",plan)
            if state is None:
                db.execute("DELETE FROM remote_transfer WHERE intent=? AND item=?",(self.intent,self.item))
            else:
                db.execute("INSERT OR REPLACE INTO remote_transfer VALUES(?,?,?)",
                           (self.intent,self.item,json.dumps(dict(state,scope=self.scope),separators=(",",":"))))

    def step(self):
        with self.checked() as (db,src):
            state=load(db,self.intent,self.item)
        if state and state.get("scope")!=self.scope:
            if self.item:
                from local_remote_result import _discard
                expanded=self.receipts(state)
                self.commit(state,None)
                _discard(self,expanded)
                raise Busy("主机配置或工程授权已改变，请重新取回文件")
            raise Busy("主机配置或工程授权已改变，请新建同步")
        if not self.item and (not state or not state["missing"]):
            # Hashing may take minutes. Do not block writes to the user's profile.
            with self.source.transaction() as src:
                self.source.authorize(src,self.user,"manage")
                current=inventory(self.source,src)
            with self.checked():
                pass
        if self.item:
            from local_remote_result import receive
            result=receive(self,state)
        elif not state:
            result=self.plan(current)
        elif state["missing"]:
            result=self.send(state)
        else:
            result=self.finish(state,current)
        return dict(result,remoteId=self.intent)

    def plan(self,current,previous=None):
        files=current["inventory"]
        positions=index(files)
        reply=self.exchange("block-plan",source=self.source.id,keys=list(positions))
        missing=reply.get("missing")
        if not isinstance(missing,list) or len(set(missing))!=len(missing) or not set(missing)<=positions.keys():
            raise ValueError("远程文件清单不完整")
        total=sum(item["size"] for item in files.values())
        reused=total-sum(positions[k][2] for k in missing)
        state=dict(signature=stamp(current),cursor=0,missing=len(missing),total=total,reused=reused,sent=0)
        if previous:
            if not missing or previous.get("repair"):
                raise Busy("远端缓存反复丢失，请检查服务器可用空间后新建同步")
            state.update(repair=True,priorSent=previous["sent"])
        plan=((self.intent,i,key,*positions[key]) for i,key in enumerate(missing))
        self.commit(previous,state,plan=plan)
        return progress(state)

    def batch(self,state):
        if "files" in state:  # Finish transfers created by earlier versions.
            return read_batch(self.source,index(state["files"]),state["missing"])
        with self.checked() as (db,_):
            rows=db.execute("""SELECT digest,path,byte_offset,length FROM remote_upload_plan
                               WHERE intent=? AND seq>=? ORDER BY seq LIMIT 256""",
                            (self.intent,state["cursor"]))
            positions={key:(path,offset,size) for key,path,offset,size in rows}
        if not positions:
            raise Busy("缺少文件传输记录，请新建同步")
        return read_batch(self.source,positions,positions)

    def send(self,state):
        blocks,size=self.batch(state)
        ack=self.exchange("block-put",source=self.source.id,blocks=blocks)
        if ack.get("stored")!=list(blocks) or ack.get("bytes")!=size:
            raise ValueError("未确认同步进度，请继续传输")
        next_state=dict(state,sent=state["sent"]+size)
        if "files" in state:
            next_state["missing"]=state["missing"][len(blocks):]
        else:
            next_state.update(missing=state["missing"]-len(blocks),cursor=state["cursor"]+len(blocks))
        self.commit(state,next_state)
        return progress(next_state)

    def finish(self,state,current):
        if stamp(current)!=state["signature"]:
            raise Busy("同步期间工程已改变，请新建同步")
        result=self.exchange("block-finish",**current)
        if result.get("replan") is True:
            return self.plan(current,state)
        expected={p:item["sha256"] for p,item in current["inventory"].items()}
        if result.get("files")!=expected or result.get("recordsSha256")!=stamp(current["manifest"]):
            raise ValueError("远程文件或工程说明校验失败")
        self.commit(state,None)
        return dict(result,**progress(state,pending=False))


def stamp(obj):
    return sha(json.dumps(obj,sort_keys=True,separators=(",",":")).encode("ascii"))


def progress(state,pending=True):
    return dict(pending=pending,totalBytes=state["total"],doneBytes=state["sent"]+state["reused"],
                sentBytes=state["sent"]+state.get("priorSent",0),reusedBytes=state["reused"])
