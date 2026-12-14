"""Durable receiver for the current user's self-hosted support desk."""
import base64
from contextlib import closing, contextmanager
import hashlib
import json
import sqlite3
import uuid


@contextmanager
def inbox(library):
    # The personal profile also verifies the current Windows owner.
    library.personal_id()
    path = library.personal_path / ".sciauto" / "support-inbox.sqlite3"
    with closing(sqlite3.connect(path, timeout=10)) as db, db:
        db.execute("""CREATE TABLE IF NOT EXISTS tickets (
            seq INTEGER PRIMARY KEY, id TEXT NOT NULL UNIQUE, project TEXT NOT NULL,
            intent TEXT NOT NULL, digest TEXT NOT NULL, message TEXT NOT NULL, UNIQUE(project,intent))""")
        db.execute("""CREATE TABLE IF NOT EXISTS attachments (
            ticket TEXT NOT NULL, slot INTEGER NOT NULL, name TEXT NOT NULL,
            body BLOB NOT NULL, PRIMARY KEY(ticket,slot))""")
        yield db


def metadata(name, data):
    return {"name":name,"size":len(data),"sha256":hashlib.sha256(data).hexdigest()}


def checked_download(row, index):
    name, data, message = row
    files = json.loads(message)["attachments"]
    if not 0 <= index < len(files) or files[index] != metadata(name, data):
        raise ValueError("工单附件与原始记录不符")
    return {"name":name, "data":base64.b64encode(data).decode("ascii"), "sha256":files[index]["sha256"]}


def _attachment_rows(ticket, files, payload):
    for slot,(meta,encoded) in enumerate(zip(files,payload,strict=True)):
        data = base64.b64decode(encoded, validate=True)
        if meta != metadata(meta["name"],data):
            raise ValueError("待投递的附件内容与原始记录不符")
        yield ticket, slot, meta["name"], data


def receive(db, project, intent, digest, message, attachment_data):
    db.execute("BEGIN IMMEDIATE")
    row = db.execute("SELECT id,seq,digest FROM tickets WHERE project=? AND intent=?", (project,intent)).fetchone()
    if row:
        if row[2] != digest:
            raise ValueError("同一提交的工单内容已变化")
        return {"id":row[0],"seq":row[1]}
    ticket = uuid.uuid4().hex
    seq = db.execute("INSERT INTO tickets(id,project,intent,digest,message) VALUES(?,?,?,?,?)",
                     (ticket,project,intent,digest,message)).lastrowid
    files = json.loads(message)["attachments"]
    db.executemany("INSERT INTO attachments VALUES(?,?,?,?)", _attachment_rows(ticket, files, attachment_data))
    return {"id":ticket,"seq":seq}


def attachment(db, project, receipt, index):
    if type(index) is not int:
        raise ValueError("附件序号无效")
    row = db.execute("""SELECT a.name,a.body,t.message FROM attachments a JOIN tickets t ON a.ticket=t.id
        WHERE t.project=? AND t.id=? AND a.slot=?""", (project,receipt,index)).fetchone()
    if row is None:
        raise KeyError("没有该附件")
    return checked_download(row, index)

