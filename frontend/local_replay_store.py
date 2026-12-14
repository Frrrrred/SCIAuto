"""Project-bound execution ledger and revocable, task-specific subscriptions."""
from contextlib import contextmanager
import hashlib
import json
import secrets
import time
from uuid import UUID, uuid4

from local_replay_device import continue_checkpoint, issue_scope
from local_goal_store import dump, event, validate_lease
from workbench.identity import current_process, definitely_exited
from workbench.jobs import Jobs
from workbench.turns import exists


DDL = (
    """CREATE TABLE IF NOT EXISTS replay_tasks(
    id TEXT PRIMARY KEY,chat TEXT,actor TEXT,generation INTEGER,intent TEXT,inputs TEXT,
    state TEXT,source TEXT,owner TEXT,port INTEGER,UNIQUE(chat,actor,generation,intent))""",
    """CREATE TABLE IF NOT EXISTS replay_events(
    task TEXT,seq INTEGER,event TEXT,PRIMARY KEY(task,seq))""",
    """CREATE TABLE IF NOT EXISTS replay_objects(
    task TEXT,version TEXT,mime TEXT,body BLOB,PRIMARY KEY(task,version))""",
    """CREATE TABLE IF NOT EXISTS replay_grants(
    task TEXT PRIMARY KEY,digest TEXT,device TEXT,expires REAL,cursor INTEGER,delivered INTEGER)""",
)


def sha(data):
    return hashlib.sha256(data).hexdigest()


def latest(db,task):
    return db.execute("SELECT coalesce(max(seq),0) FROM replay_events WHERE task=?",(task,)).fetchone()[0]


def append(db,task,kind,detail):
    buffer={"events":[]}
    event(buffer,kind,detail)
    item=buffer["events"][0]
    item["sequence"]=latest(db,task)+1
    db.execute("INSERT INTO replay_events VALUES(?,?,?)",(task,item["sequence"],dump(item)))
    return item["sequence"]


def read_page(db,task,cursor,limit):
    end=latest(db,task)
    if type(cursor) is not int or not 0<=cursor<=end:
        raise ValueError("订阅位置超出任务记录")
    if type(limit) is not int or not 1<=limit<=100:
        raise ValueError("每次读取 1 至 100 个事件")
    rows=db.execute("SELECT event FROM replay_events WHERE task=? AND seq>? ORDER BY seq LIMIT ?",(task,cursor,limit))
    return {"task":task,"events":[json.loads(r[0]) for r in rows],"last":end}


def object_read(db,task,version):
    import base64
    row=db.execute("SELECT mime,body FROM replay_objects WHERE task=? AND version=?",(task,version)).fetchone()
    if not row:raise KeyError("找不到此任务的产物版本")
    if sha(row["body"])!=version:raise ValueError("产物摘要不符")
    return {"version":version,"type":row["mime"],"size":len(row["body"]),"data":base64.b64encode(row["body"]).decode("ascii")}


def active_port(row):
    if row["port"] and row["owner"] and not definitely_exited(*json.loads(row["owner"])):
        return row["port"]
    return None


class Store:
    def __init__(self,project,lease,chat):
        self.project,self.lease,self.chat=project,lease,chat

    @contextmanager
    def db(self,write=False):
        with self.project.transaction(write=write) as db:
            self.project.authorize(db,self.lease,"write" if write else "read")
            Jobs._chat(db,self.lease,self.chat)
            yield db

    def create(self,intent,inputs):
        intent=UUID(intent).hex
        with self.db(True) as db:
            for statement in DDL:db.execute(statement)
            keys=(self.chat,self.lease.sid,self.lease.generation,intent)
            row=db.execute("SELECT id,inputs FROM replay_tasks WHERE chat=? AND actor=? AND generation=? AND intent=?",keys).fetchone()
            if row:
                if json.loads(row["inputs"])!=inputs:raise ValueError("请求标识已用于其他输入")
                return row["id"],False
            task=uuid4().hex
            db.execute("INSERT INTO replay_tasks VALUES(?,?,?,?,?,?,'queued',?,NULL,NULL)",(task,*keys,dump(inputs),dump(current_process())))
            append(db,task,"已提交",inputs)
            return task,True

    @contextmanager
    def access(self,task,write=False):
        with self.db(write) as db:
            row=db.execute("SELECT * FROM replay_tasks WHERE id=? AND chat=?",(task,self.chat)).fetchone()
            validate_lease(self.lease,row)
            yield db,row

    def listing(self):
        with self.db() as db:
            if not exists(db,"replay_tasks"):return []
            keys=(self.chat,self.lease.sid,self.lease.generation)
            return [dict(r) for r in db.execute("SELECT id,state,port FROM replay_tasks WHERE chat=? AND actor=? AND generation=? ORDER BY rowid DESC",keys)]

    def claim(self,task,port):
        with self.access(task,True) as (db,row):
            if row["state"]!="queued":return False
            owner=current_process()
            db.execute("UPDATE replay_tasks SET state='running',owner=?,port=? WHERE id=?",(dump(owner),port,task))
            append(db,task,"工作节点开始",{"process":owner})
            return True

    def page(self,task,cursor,limit):
        with self.access(task) as (db,row):
            return read_page(db,task,cursor,limit)|{"state":row["state"]}

    def grant(self,task,device,scope="read"):
        if scope not in ("read","resume"):raise ValueError("未知的设备权限")
        if not isinstance(device,str) or not 0<len(device.strip())<=80:raise ValueError("请输入设备名称")
        token=secrets.token_urlsafe(32)
        with self.access(task,True) as (db,_):
            self.project.authorize(db,self.lease,"manage")
            digest=sha(token.encode())
            db.execute("INSERT OR REPLACE INTO replay_grants VALUES(?,?,?,?,0,0)",(task,digest,device.strip(),time.time()+900))
            issue_scope(db,task,digest,scope)
        return token

    def revoke(self,task):
        with self.access(task,True) as (db,_):
            self.project.authorize(db,self.lease,"manage")
            db.execute("UPDATE replay_grants SET expires=min(expires,?) WHERE task=?",(time.time(),task))

    @contextmanager
    def delegated(self,task,token,write=False):
        with self.access(task,write) as (db,_):
            row=db.execute("SELECT * FROM replay_grants WHERE task=? AND expires>?",(task,time.time())).fetchone()
            if not row or not secrets.compare_digest(row["digest"],sha(token.encode())):
                raise PermissionError("设备授权无效或已撤销")
            yield db,row

    def subscribe(self,task,token,cursor,limit):
        with self.delegated(task,token,True) as (db,row):
            result=read_page(db,task,row["cursor"] if cursor is None else cursor,limit)
            seq=max((e["sequence"] for e in result["events"]),default=0)
            start=row["cursor"] if cursor is None else cursor
            if start<=row["delivered"]:
                db.execute("UPDATE replay_grants SET delivered=max(delivered,?) WHERE task=?",(seq,task))
            return result

    def ack(self,task,token,seq):
        with self.delegated(task,token,True) as (db,row):
            if type(seq) is not int or not 0<=seq<=row["delivered"]:raise ValueError("未交付的订阅位置")
            db.execute("UPDATE replay_grants SET cursor=max(cursor,?) WHERE task=?",(seq,task))
            return {"cursor":max(seq,row["cursor"])}

    def resume(self,task,db):
        row=db.execute("SELECT state FROM replay_tasks WHERE id=?",(task,)).fetchone()
        if row[0]=="paused":
            db.execute("UPDATE replay_tasks SET state='finishing' WHERE id=?",(task,))
            append(db,task,"恢复",{"checkpoint":"核对产物"})
        return {"accepted":row[0] in ("paused","finishing","complete")}

    def device_resume(self,task,token,operation):
        with self.delegated(task,token,True) as (db,grant):
            return continue_checkpoint(db,task,grant,operation,append)

    def begin_tool(self,task,name):
        with self.access(task,True) as (db,row):
            if json.loads(row["owner"])!=list(current_process()):raise PermissionError("执行者已改变")
            db.execute("CREATE TABLE IF NOT EXISTS replay_calls(task TEXT,tool TEXT,PRIMARY KEY(task,tool))")
            db.execute("INSERT INTO replay_calls VALUES(?,?)",(task,name))
            append(db,task,"工具开始",{"tool":name})

    def receiver_port(self,task):
        with self.access(task) as (_,row):return active_port(row)

    def claim_archive(self,task,port):
        with self.access(task,True) as (db,row):
            if row["state"] not in ("complete","failed","detached") or active_port(row):return False
            db.execute("UPDATE replay_tasks SET owner=?,port=? WHERE id=?",(dump(current_process()),port,task))
            return True

    def idle(self,task,cutoff):
        with self.access(task,True) as (db,row):
            if db.execute("SELECT 1 FROM replay_grants WHERE task=? AND expires>?",(task,cutoff)).fetchone():
                return False
            if row["owner"]==dump(current_process()):
                db.execute("UPDATE replay_tasks SET port=NULL WHERE id=?",(task,))
            return True

    def publish(self,task,kind,detail,objects=(),state="running"):
        with self.access(task,True) as (db,row):
            if json.loads(row["owner"])!=list(current_process()):raise PermissionError("工作节点身份已改变")
            for mime,body in objects:
                db.execute("INSERT OR IGNORE INTO replay_objects VALUES(?,?,?,?)",(task,sha(body),mime,body))
            append(db,task,kind,detail)
            db.execute("UPDATE replay_tasks SET state=? WHERE id=?",(state,task))
