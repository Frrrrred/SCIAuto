"""Desktop-owned loopback capability for one person's selected manuscript."""
from contextlib import contextmanager
from dataclasses import dataclass
from http.server import ThreadingHTTPServer
import json
import secrets
from threading import RLock, Thread
from time import time

import local_document_versions as versions
from local_replay_protocol import Handler
from workbench.project import Busy


@dataclass
class Grant:
    project: str
    chat: str
    kind: str
    device: str
    scope: str
    digest: str
    sid: str
    generation: int
    expires: float
    cursor: int = 0
    delivered: int = 0


class DocumentHandler(Handler):
    @property
    def max_body(self):
        return 6 * (16 << 20) + 65536 if self.path == "/submit" else 512 * 1024

    def do_POST(self):
        try:
            args = self.parameters()
            reply = self.server.hub.request(self.path[1:], self.headers["Authorization"][7:], args)
        except PermissionError:
            return self.reply(403, {"error":"设备未获此文稿访问权限"})
        except Busy as error:
            return self.reply(409, {"accepted":False,"error":str(error),"code":"file_changed","proposed":args.get("source")})
        except OSError:
            return self.reply(503, {"error":"未能保存工作区文稿，请保留草稿后重试"})
        except KeyError:
            return self.reply(404, {"error":"版本或操作不存在"})
        except (TypeError, ValueError, OverflowError):
            return self.reply(400, {"error":"文稿参数或操作标识无效"})
        self.reply(409 if reply.get("accepted") is False else 200, reply)


def address(project, chat, kind):
    return versions.digest(json.dumps([project,chat,kind]))


def allowed(grant, token):
    return grant and grant.expires > time() and secrets.compare_digest(grant.digest,versions.digest(token))


def check_device(device, scope):
    if not isinstance(device,str) or not 0 < len(device.strip()) <= 80:
        raise ValueError("请输入设备名称")
    if scope not in ("read","edit"):
        raise ValueError("未知的文稿权限")
    return device.strip()


class Devices:
    def __init__(self, library):
        self.library = library
        self.lock = RLock()
        self.server = self.thread = None
        self.closed = False
        self.grants = {}

    def listener(self):
        if self.closed:
            raise PermissionError("桌面已关闭")
        if self.server is None:
            self.server = ThreadingHTTPServer(("127.0.0.1",0),DocumentHandler)
            self.server.hub = self
            self.thread = Thread(target=self.server.serve_forever,daemon=True)
            self.thread.start()
        return self.server.server_port

    def close(self):
        with self.lock:
            self.closed = True
            self.grants.clear()
            server,thread = self.server,self.thread
            self.server = self.thread = None
        if server:
            server.shutdown()
            server.server_close()
            thread.join()

    @contextmanager
    def desk(self, project, chat):
        from local_research import Desk
        with self.library.selected(project) as selected:
            yield Desk(selected,self.library.member_key,chat)

    def issue(self, desk, kind, doc, args):
        scope = args.get("scope","read")
        device = check_device(args.get("device"),scope)
        with desk.transaction(True) as db:
            desk.project.authorize(db,desk.lease,"manage")
            if not db.execute("SELECT 1 FROM manuscripts WHERE chat=? AND kind=? LIMIT 1",(desk.chat,kind)).fetchone():
                raise ValueError("请先保存一个文稿版本")
        port = self.listener()
        token = secrets.token_urlsafe(32)
        grant = Grant(desk.project.id,desk.chat,kind,device,scope,versions.digest(token),desk.lease.sid,desk.lease.generation,time()+900)
        self.grants[doc] = grant
        return {"document":doc,"port":port,"token":token,"device":device,"scope":scope,"expires":grant.expires}

    def owner(self, project, chat, kind, op, args):
        if kind != "tex":
            raise ValueError("请选择 LaTeX 源稿")
        doc = address(project,chat,kind)
        with self.desk(project,chat) as desk:
            if op in ("versions","read"):
                with desk.transaction() as db:
                    if op=="read":return versions.version(db,chat,kind,args["rev"])
                    return {"events":versions.journal(db,chat,kind,args.get("cursor",0))}
            if op == "submit":
                with desk.transaction(True) as db:
                    return versions.commit(desk,db,kind,"owner:"+desk.lease.sid,"owner",None,args,queue=args.get("queue") is True)
            with self.lock:
                return self.manage(desk,kind,doc,op,args)

    def manage(self, desk, kind, doc, op, args):
        with desk.transaction() as db:
            desk.project.authorize(db,desk.lease,"manage")
        if op == "grant":
            return self.issue(desk,kind,doc,args)
        if op == "revoke":
            self.grants.pop(doc,None)
        elif op != "status":
            raise ValueError("未知的设备操作")
        grant = self.grants.get(doc)
        if grant and grant.expires > time():
            return {"active":True,"device":grant.device,"scope":grant.scope,"expires":grant.expires}
        return {"active":False}

    def request(self, op, token, args):
        with self.lock:
            grant = self.grants.get(args.get("document"))
            if not allowed(grant, token):
                raise PermissionError()
            with self.desk(grant.project,grant.chat) as desk:
                with desk.transaction(op=="submit") as db:
                    if (desk.lease.sid,desk.lease.generation)!=(grant.sid,grant.generation):
                        raise PermissionError()
                    return delegated(desk,db,grant,op,args)


def delegated(desk, db, grant, op, args):
    if op == "submit":
        if grant.scope != "edit":
            raise PermissionError()
        return versions.commit(desk,db,grant.kind,grant.digest,"device",grant.device,args)
    if op == "read":
        rev = args.get("rev")
        if type(rev) is not int or rev < 1:
            raise ValueError("文稿版本无效")
        return versions.version(db,grant.chat,grant.kind,rev)
    if op == "ack":
        return acknowledge(grant,args.get("sequence"))
    if op != "events":
        raise KeyError(op)
    events = versions.journal(db,grant.chat,grant.kind,grant.cursor)
    if events:
        grant.delivered = max(grant.delivered,events[-1]["sequence"])
    return {"cursor":grant.cursor,"events":events}


def acknowledge(grant, seq):
    if type(seq) is not int or not 0 <= seq <= grant.delivered:
        raise ValueError("尚未交付该事件")
    grant.cursor = max(seq,grant.cursor)
    return {"cursor":grant.cursor}
