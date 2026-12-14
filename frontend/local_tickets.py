"""Queue personal support tickets and submit each intent once to the local inbox."""
import base64
from contextlib import contextmanager
import hashlib
import json
import re

import local_ticket_inbox as receiver
from local_upload import check_name


FILE_LIMIT = 10 * 1024 * 1024
MAX_FILES = 5
MAX_TITLE = 200
MAX_CONTENT = 10_000
TYPES = {"usage":"使用咨询", "feedback":"意见反馈", "enterprise":"企业服务"}
HTTP_LIMIT = MAX_FILES * (4 * ((FILE_LIMIT + 2) // 3)) + 100_000


class DeliveryUnavailable(OSError):
    """The client may retry with the original intent."""


def identifier(value):
    if not isinstance(value,str) or not re.fullmatch("[a-f0-9]{32}", value):
        raise ValueError("工单标识无效")
    return value


def text(value, limit):
    if not isinstance(value,str) or not 0 < len(value.strip()) <= limit:
        raise ValueError("工单文字长度无效")
    return value.strip()


def unpack(item):
    if not isinstance(item, dict):
        raise ValueError("附件格式无效")
    name = item.get("name")
    check_name(name)
    encoded = item.get("data")
    if not isinstance(encoded,str) or len(encoded) > 4 * ((FILE_LIMIT + 2) // 3):
        raise ValueError("附件格式或大小无效")
    data = base64.b64decode(encoded,validate=True)
    if len(data) > FILE_LIMIT:
        raise ValueError(f"附件不能超过 {FILE_LIMIT} 字节")
    return receiver.metadata(name,data),data


def decode(item):
    return unpack(item)[0]


def attachments(files):
    if not isinstance(files,list) or len(files)>MAX_FILES:
        raise ValueError(f"最多可添加 {MAX_FILES} 个附件")
    return files


def parse(draft):
    if not isinstance(draft,dict):
        raise ValueError("工单内容无效")
    kind = draft.get("type")
    if not isinstance(kind,str) or kind not in TYPES:
        raise ValueError("工单类型无效")
    files = attachments(draft.get("attachments"))
    fields = {"type":kind,"title":text(draft.get("title"),MAX_TITLE),"content":text(draft.get("content"),MAX_CONTENT),
              "attachments":[decode(item) for item in files]}
    return json.dumps(fields,ensure_ascii=False),json.dumps([item["data"] for item in files])


@contextmanager
def queue(library, key, write=False):
    with library.selected(key) as (project,lease,_), project.transaction(write=write) as db:
        project.authorize(db,lease,"write" if write else "read")
        if write:
            db.execute("""CREATE TABLE IF NOT EXISTS support_outbox (
                project TEXT NOT NULL, intent TEXT NOT NULL, message TEXT NOT NULL,
                payload TEXT NOT NULL, receipt TEXT, seq INTEGER, PRIMARY KEY(project,intent))""")
        yield db


def options(library, project):
    with queue(library, project):
        return dict(types=[dict(id=k,label=v) for k,v in TYPES.items()], maxFiles=MAX_FILES,
                    maxFileBytes=FILE_LIMIT, maxTitle=MAX_TITLE, maxContent=MAX_CONTENT)


def prepare(library, project, intent, draft):
    identifier(intent)
    message, payload = parse(draft)
    with queue(library,project,True) as db:
        saved = db.execute("SELECT message,receipt FROM support_outbox WHERE project=? AND intent=?", (project,intent)).fetchone()
        if not saved:
            db.execute("INSERT INTO support_outbox VALUES(?,?,?,?,NULL,NULL)", (project,intent,message,payload))
        elif saved[0] != message:
            raise ValueError("同一提交的工单内容已变化")
        elif not saved[1]:
            # An identical retry can repair a damaged local payload, never a delivered ticket.
            db.execute("UPDATE support_outbox SET payload=? WHERE project=? AND intent=? AND payload<>?",
                       (payload,project,intent,payload))
    return {"intent":intent}


def listing(library, project):
    with queue(library,project) as db:
        if not db.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='support_outbox'").fetchone():
            return []
        rows = db.execute("SELECT intent,message,receipt,seq FROM support_outbox WHERE project=? ORDER BY rowid DESC",(project,))
        return [json.loads(message) | {"intent":intent,"id":receipt,"seq":seq,"status":"open" if receipt else "pending"}
                for intent,message,receipt,seq in rows]


def send(library, project, intent):
    identifier(intent)
    # Receiver commits separately. If the acknowledgement is lost, it returns the same receipt on retry.
    with receiver.inbox(library) as inbox, queue(library,project,True) as db:
        row = db.execute("SELECT message,payload,receipt,seq FROM support_outbox WHERE project=? AND intent=?", (project,intent)).fetchone()
        if row is None:
            raise KeyError("没有该工单")
        message,payload,receipt,seq = row
        if receipt:
            return {"id":receipt,"seq":seq}
        result = receiver.receive(inbox,project,intent,hashlib.sha256(message.encode()).hexdigest(),message,json.loads(payload))
        inbox.commit()
        db.execute("UPDATE support_outbox SET receipt=?,seq=?,payload='[]' WHERE project=? AND intent=?",
                   (result["id"],result["seq"],project,intent))
        return result


def file(library, project, receipt, index):
    identifier(receipt)
    with receiver.inbox(library) as db, queue(library,project):
        return receiver.attachment(db,project,receipt,index)

