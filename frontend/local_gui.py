"""A single RFB byte stream from an explicitly selected, owner-authorized SSH project."""
import base64
from contextlib import contextmanager,suppress
import json
from pathlib import Path
import queue
import secrets
import shlex
import subprocess
from threading import Lock,Thread,Event
from time import monotonic

import gui_askpass
import local_remote_project as copies
import local_ssh
import local_ssh_transport as ssh
from local_subagents import InvalidProfile
from workbench.project import Busy


_NO_WINDOW = getattr(subprocess, "CREATE_NO_WINDOW", 0)


def frame(record,op,session="",allow_general=False):
    program=Path(__file__).with_name("desktop_peer.py").read_bytes()
    payload=dict(op=op,project=record["intent"],owner=record["owner_key"],session=session)
    if allow_general:
        payload["allowGeneral"]=True
    args=json.dumps(payload).encode()
    return str(len(program)).encode()+b"\n"+program+args+b"\n"


LOADER="python3 -I -B -c "+shlex.quote("import sys; r=sys.stdin.buffer; exec(compile(r.read(int(r.readline())), '<SCIAuto desktop>', 'exec'))")


def result(line):
    if not line or len(line)>8192:raise InvalidProfile("SSH 图形桌面未返回有效回执")
    reply=json.loads(line)
    if "error" in reply:
        raise InvalidProfile("远端桌面未就绪 · "+reply["error"]+" "+reply.get("reason",""))
    return reply


class Stream:
    def __init__(self,row,password,record,op,session="",allow_general=False):
        args,env=ssh.arguments(row,password)
        self.proc=subprocess.Popen([*args,LOADER],env=gui_askpass.once(env),stdin=subprocess.PIPE,stdout=subprocess.PIPE,
                    stderr=subprocess.DEVNULL,bufsize=0,creationflags=_NO_WINDOW)
        self.closed=Event()
        self.queue=queue.Queue(16)
        self.writes=Lock()
        self.last=monotonic()
        receipt=queue.Queue(1)
        Thread(target=self.collect,args=(receipt,),daemon=True).start()
        try:
            self.send(frame(record,op,session,allow_general=allow_general))
            self.receipt=result(receipt.get(timeout=55))
        except BaseException:
            self.close()
            raise

    def collect(self,receipt):
        try:
            receipt.put(self.proc.stdout.readline(8193))
            while not self.closed.is_set():
                raw=self.proc.stdout.read(65536)
                if not raw:break
                while not self.closed.is_set():
                    try:self.queue.put(raw,timeout=.25);break
                    except queue.Full:continue
        except (OSError,ValueError):pass
        finally:self.closed.set()

    def receive(self):
        self.last=monotonic()
        try:data=self.queue.get(timeout=.35)
        except queue.Empty:return {"data":"","end":self.closed.is_set()}
        return {"data":base64.b64encode(data).decode(),"end":False}

    def send(self,data):
        with self.writes:
            if self.closed.is_set():raise ConnectionError("桌面连接已关闭")
            chunk=memoryview(data)
            while chunk:
                sent=self.proc.stdin.write(chunk)
                if not sent:raise ConnectionError("桌面连接已关闭")
                chunk=chunk[sent:]
            self.proc.stdin.flush()
        self.last=monotonic()

    def close(self):
        self.closed.set()
        with suppress(OSError):self.proc.stdin.close()
        try:self.proc.wait(timeout=2)
        except subprocess.TimeoutExpired:
            self.proc.kill()
            self.proc.wait(timeout=4)
        with suppress(OSError):self.proc.stdout.close()


class Views:
    def __init__(self):
        self.lock=Lock()
        self.items={}
        self.stopped=False

    def publish(self,scope,stream):
        with self.lock:
            if self.stopped:raise Busy("桌面正在退出")
            if len(self.items)>=4:raise Busy("图形桌面连接数已达上限")
            key=secrets.token_urlsafe(32)
            self.items[key]=(scope,stream)
        Thread(target=self.expire,args=(key,scope,stream),daemon=True).start()
        return key

    def expire(self,key,scope,stream):
        from time import sleep
        while True:
            sleep(5)
            with self.lock:
                if key not in self.items:return
                if monotonic()-stream.last<30:continue
            self.remove(key,scope)
            return

    def selected(self,key,scope):
        with self.lock:
            actual,stream=self.items[key]
            if actual!=scope:raise PermissionError("桌面连接归属已改变")
            return stream

    def remove(self,key,scope):
        with self.lock:
            item=self.items.get(key)
            if item and item[0]==scope:self.items.pop(key)
            else:return
        item[1].close()

    def invalidate(self,version):
        with self.lock:items=list(self.items.items())
        for key,(scope,_) in items:
            if scope[1]==version:self.remove(key,scope)

    def close_all(self):
        with self.lock:
            self.stopped=True
            keys=[(key,scope) for key,(scope,_) in self.items.items()]
        for key,scope in keys:self.remove(key,scope)


def authorized(lib,scope):
    alias,version,project=scope
    with lib.remote_source(project) as (source,user),lib.profile_scope(None) as (profile,owner):
        with source.transaction() as db:source.authorize(db,user,"manage")
        with profile.transaction(write=True) as db:
            profile.authorize(db,owner,"manage")
            row=local_ssh.selected(db,alias,version)
            return row,copies.binding(db,source.id,row,"desktop")


def open_view(lib,scope,row,record,password,op,allow_general=False):
    try:stream=Stream(row,password,record,op,allow_general=allow_general)
    except queue.Empty as error:raise InvalidProfile("远端桌面启动超时，请核对会话状态") from error
    try:
        with lib.remote_terminals.lock:
            authorized(lib,scope)
            key=lib.gui_views.publish(scope,stream)
        return dict(stream.receipt,channel=key)
    except BaseException:
        stream.close()
        raise


def transfer(views,scope,op,args):
    key=args["channel"]
    if op=="detach":
        views.remove(key,scope)
        return {"detached":True}
    stream=views.selected(key,scope)
    if op=="read":return stream.receive()
    if op!="write":raise ValueError("未知图形桌面操作")
    raw=base64.b64decode(args["data"],validate=True)
    if not 0<len(raw)<=32768:raise ValueError("桌面输入长度无效")
    stream.send(raw)
    return {"sent":len(raw)}


def finish_view(views,scope,row,record,args):
    stream=Stream(row,args["password"],record,"finish",args["session"])
    try:reply=stream.receipt
    finally:stream.close()
    with views.lock:
        keys=[key for key,(target,s) in views.items.items() if target==scope and s.receipt["session"]==reply["session"]]
    for key in keys:views.remove(key,scope)
    return reply


def desktop(lib,alias,version,project,op,args):
    scope=(alias,version,project)
    row,record=authorized(lib,scope)
    if op in ("open","reconnect"):return open_view(lib,scope,row,record,args["password"],op,allow_general=bool(args.get("allowGeneral")))
    if op=="finish":return finish_view(lib.gui_views,scope,row,record,args)
    return transfer(lib.gui_views,scope,op,args)
