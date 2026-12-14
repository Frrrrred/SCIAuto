"""Attach operations to the explicit editing round inside their own transaction."""
import hashlib
import json
from uuid import uuid4
from workbench import turns

TABLE="editing_rounds"
SCOPE="chat=? AND actor=? AND generation=?"
ROUND="""CREATE TABLE IF NOT EXISTS editing_rounds(
 id TEXT PRIMARY KEY,chat TEXT NOT NULL REFERENCES chats(id),actor TEXT NOT NULL,generation INTEGER NOT NULL,
 started TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,closed TEXT)"""
ACTIVE="CREATE UNIQUE INDEX IF NOT EXISTS one_editing_round ON editing_rounds(chat,actor,generation) WHERE closed IS NULL"
EVENT="""CREATE TABLE IF NOT EXISTS editing_round_events(
 id INTEGER PRIMARY KEY,round TEXT NOT NULL REFERENCES editing_rounds(id),action TEXT NOT NULL,
 ref TEXT NOT NULL,label TEXT NOT NULL,meta TEXT NOT NULL,started TEXT DEFAULT CURRENT_TIMESTAMP,
 result TEXT,digest TEXT,UNIQUE(round,action,ref))"""


def scope(desk):
    return desk.chat,desk.lease.sid,desk.lease.generation


def encode(value):
    return json.dumps(value,separators=(",",":"),sort_keys=True,ensure_ascii=False)


def digest(text):
    return hashlib.sha256(text.encode("utf8")).hexdigest()


def active(db,desk):
    if not turns.exists(db,TABLE):return None
    row=db.execute("SELECT id FROM editing_rounds WHERE "+SCOPE+" AND closed IS NULL",scope(desk)).fetchone()
    return row[0] if row else None


def attach(db,desk,action,ref,label,meta=None):
    return append(db,active(db,desk),action,ref,label,meta)


def append(db,round_id,action,ref,label,meta=None):
    if round_id is None:return None
    db.execute("INSERT OR IGNORE INTO editing_round_events(round,action,ref,label,meta) VALUES(?,?,?,?,?)",
               (round_id,action,ref,label,encode(meta() if meta else None)))
    return round_id,action,ref


def edition(kind,rev,source,package):
    return {"kind":kind,"rev":rev,"sourceSha":digest(encode([source,package]))}


def source_saved(db,desk,kind,rev,source,package):
    attach(db,desk,"source",f"{kind}:{rev}",f"{kind} · v{rev}",lambda:edition(kind,rev,source,package))


def pending(db,desk):
    return {"ok":False,"pending":True,"editingRound":active(db,desk)}


def build_owner(db,desk,queue):
    if queue is None:return active(db,desk)
    identity=queue.get("editingRound")
    if not identity:return None
    match=db.execute("SELECT id FROM editing_rounds WHERE "+SCOPE+" AND id=?",(*scope(desk),identity)).fetchone()
    return match[0] if match else None


def build_started(db,desk,kind,rev,source,package,clean,queue=None):
    label=f"{kind} · v{rev}"+(" · 清理构建" if clean else "")
    return append(db,build_owner(db,desk,queue),"build",uuid4().hex,label,lambda:edition(kind,rev,source,package))


def build_finished(db,token,output):
    if token is None:return
    result=encode({k:v for k,v in output.items() if k!="sync"})
    db.execute("UPDATE editing_round_events SET result=?,digest=? WHERE round=? AND action=? AND ref=? AND result IS NULL",
               (result,digest(result),*token))
