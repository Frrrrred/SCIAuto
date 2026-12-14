"""Project-scoped support replies, attachment versions and read positions."""
from contextlib import contextmanager
from datetime import datetime, timezone
import json
import uuid

import local_tickets as tickets
import local_ticket_inbox as inbox


def schema(db):
    db.execute("""CREATE TABLE IF NOT EXISTS support_messages(
        n INTEGER PRIMARY KEY, id TEXT NOT NULL UNIQUE, ticket TEXT NOT NULL, intent TEXT NOT NULL,
        role TEXT NOT NULL, status TEXT NOT NULL, message TEXT NOT NULL, created TEXT NOT NULL,
        UNIQUE(ticket,role,intent))""")
    db.execute("""CREATE TABLE IF NOT EXISTS support_parts(message TEXT NOT NULL,slot INTEGER NOT NULL,
        name TEXT NOT NULL,body BLOB NOT NULL,PRIMARY KEY(message,slot))""")
    db.execute("CREATE TABLE IF NOT EXISTS support_read(ticket TEXT PRIMARY KEY, through INTEGER NOT NULL)")


@contextmanager
def scoped(library, project, receipt, write=False):
    tickets.identifier(receipt)
    with inbox.inbox(library) as db, tickets.queue(library,project,write):
        schema(db)
        db.execute("BEGIN IMMEDIATE" if write else "BEGIN")
        if not db.execute("SELECT 1 FROM tickets WHERE project=? AND id=?",(project,receipt)).fetchone():
            raise KeyError("当前工程没有该工单")
        yield db


def message(content, files, *, parts=None):
    tickets.attachments(files)
    if not isinstance(content,str) or len(content)>tickets.MAX_CONTENT:
        raise ValueError("回复长度无效")
    if not content.strip() and not files:
        raise ValueError("请输入回复或添加附件")
    items = [tickets.unpack(f) for f in files]
    if parts is not None:
        parts.extend((meta["name"],data) for meta,data in items)
    info = {"content":content.strip(),"attachments":[meta for meta,_ in items]}
    return json.dumps(info,ensure_ascii=False)


def existing(db,receipt,role,intent,body,status):
    row = db.execute("SELECT id,message,status FROM support_messages WHERE ticket=? AND role=? AND intent=?",
                     (receipt,role,intent)).fetchone()
    if row and (row[1],row[2]) != (body,status):
        raise ValueError("该回复标识已用于其他内容")
    return {"id":row[0]} if row else None


def append(library,project,receipt,intent,content,files,role,status):
    tickets.identifier(intent)
    if (role,status) not in (("admin","open"),("admin","closed"),("user","open")):
        raise ValueError("无效的回复身份或工单状态")
    parts = []
    body = message(content,files,parts=parts)
    with scoped(library,project,receipt,True) as db:
        previous = existing(db,receipt,role,intent,body,status)
        if previous:
            return previous
        key = uuid.uuid4().hex
        created = datetime.now(timezone.utc).isoformat()
        db.execute("INSERT INTO support_messages(id,ticket,intent,role,status,message,created) VALUES(?,?,?,?,?,?,?)",
                   (key,receipt,intent,role,status,body,created))
        db.executemany("INSERT INTO support_parts VALUES(?,?,?,?)",
                       ((key,i,name,data) for i,(name,data) in enumerate(parts)))
        return {"id":key}


def respond(library,project,receipt,intent,content,attachments):
    return append(library,project,receipt,intent,content,attachments,"user","open")


def detail(library,project,receipt):
    with scoped(library,project,receipt) as db:
        items = db.execute("SELECT id,role,status,message,created FROM support_messages WHERE ticket=? ORDER BY n",(receipt,))
        messages = [json.loads(body)|{"id":key,"role":role,"status":status,"created":created}
                    for key,role,status,body,created in items]
        return {"messages":messages,"status":messages[-1]["status"] if messages else "open"}


def mark(library,project,receipt,last):
    tickets.identifier(last)
    with scoped(library,project,receipt,True) as db:
        row = db.execute("SELECT n FROM support_messages WHERE ticket=? AND id=?",(receipt,last)).fetchone()
        if not row:
            raise KeyError("工单没有该条消息")
        db.execute("""INSERT INTO support_read VALUES(?,?) ON CONFLICT(ticket)
            DO UPDATE SET through=max(through,excluded.through)""",(receipt,row[0]))
    return {"seen":last}


def rows(library,project):
    result = tickets.listing(library,project)
    if not result:
        return result
    with inbox.inbox(library) as db:
        schema(db)
        meta = db.execute("""SELECT t.id, (SELECT status FROM support_messages m WHERE m.ticket=t.id
            ORDER BY m.n DESC LIMIT 1), EXISTS (SELECT 1 FROM support_messages m WHERE m.ticket=t.id
            AND m.role='admin' AND m.n>coalesce(r.through,0)) FROM tickets t LEFT JOIN support_read r
            ON t.id=r.ticket WHERE t.project=?""",(project,))
        states={k:{"status":state or "open","unread":bool(unread)} for k,state,unread in meta}
    return [item|states.get(item["id"],{"unread":False}) for item in result]


def file(library,project,receipt,reply,index):
    tickets.identifier(reply)
    if type(index) is not int:
        raise ValueError("附件序号无效")
    with scoped(library,project,receipt) as db:
        row=db.execute("""SELECT p.name,p.body,m.message FROM support_parts p JOIN support_messages m ON p.message=m.id
            WHERE m.ticket=? AND p.message=? AND p.slot=?""",(receipt,reply,index)).fetchone()
        if row is None:
            raise KeyError("该回复没有此附件")
        return inbox.checked_download(row,index)

