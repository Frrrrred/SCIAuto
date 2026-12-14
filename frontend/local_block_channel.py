"""A short-lived pool for verified block RPCs, with one request per checked-out pipe."""
import atexit
from collections import OrderedDict
import hashlib
import hmac
import json
import os
import secrets
import subprocess
from threading import Lock, Thread, Timer

import gui_askpass
from local_subagents import InvalidProfile

_lock = Lock()
_idle = OrderedDict()
_salt = secrets.token_bytes(32)
MAX_IDLE = 4
IDLE_SECONDS = 25


def identity(row,password,scope,request):
    fields=[row,scope,password,request["intent"],request["credential"],request["expected"],
            request.get("artifact")]
    return hmac.digest(_salt,json.dumps(fields,sort_keys=True).encode(),"sha256")


class Pipe:
    def __init__(self,argv,env,command):
        self.error=bytearray()
        self.proc=subprocess.Popen([*argv,command],stdin=subprocess.PIPE,stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,env=gui_askpass.once(env),creationflags=getattr(subprocess,"CREATE_NO_WINDOW",0))
        self.drain=Thread(target=self._drain,daemon=True)
        self.drain.start()
        self.fresh=True

    def _drain(self):
        while raw:=self.proc.stderr.read(4096):
            if len(self.error)<65536:
                self.error.extend(raw)

    def close(self):
        if self.proc.poll() is None:
            self.proc.kill()
        self.proc.wait(timeout=5)
        self.drain.join(timeout=1)
        for stream in (self.proc.stdin,self.proc.stdout,self.proc.stderr):
            try:
                stream.close()
            except OSError:
                pass

    def exchange(self,program,request,timeout,limit):
        watchdog=Timer(timeout,self.proc.kill)
        watchdog.daemon=True
        watchdog.start()
        try:
            if self.fresh:
                self.proc.stdin.write(str(len(program)).encode()+b"\n"+program)
                self.fresh=False
            self.proc.stdin.write(json.dumps(request,separators=(",",":")).encode()+b"\n")
            self.proc.stdin.flush()
            raw=self.proc.stdout.readline(limit+1)
            if not raw or len(raw)>limit or not raw.endswith(b"\n"):
                raise InvalidProfile("文件传输连接已中断，请从上次进度继续。")
            return raw
        finally:
            watchdog.cancel()


def _expire(key,pipe):
    with _lock:
        if key not in _idle or _idle[key][0] is not pipe:
            return
        _idle.pop(key)
    pipe.close()


def _take(key):
    with _lock:
        pair=_idle.pop(key,None)
    if pair:
        pipe,timer=pair
        timer.cancel()
        if pipe.proc.poll() is None:
            return pipe
        pipe.close()


def _return(key,pipe):
    timer=Timer(IDLE_SECONDS,_expire,args=(key,pipe))
    timer.daemon=True
    with _lock:
        old=_idle.pop(key,None)
        if len(_idle)>=MAX_IDLE:
            old=_idle.popitem(last=False)[1]
        _idle[key]=(pipe,timer)
        timer.start()
    if old:
        old[1].cancel()
        old[0].close()


def close_block_channels():
    with _lock:
        pairs=list(_idle.values())
        _idle.clear()
    for pipe,timer in pairs:
        timer.cancel()
        pipe.close()


atexit.register(close_block_channels)


def transfer(ssh,row,password,scope,request,program,command,timeout):
    key=identity(row,password,scope,request)
    pipe=_take(key) or Pipe(*ssh.arguments(row,password),command+" --transfer")
    try:
        raw=pipe.exchange(program,request,timeout,ssh.PROJECT_REPLY_LIMIT)
        result=ssh.project_reply(request,raw)
    except BaseException as exc:
        pipe.close()
        if isinstance(exc,(OSError,InvalidProfile)) and pipe.error:
            raise ssh.connection_error(pipe.error) from exc
        if isinstance(exc,OSError):
            raise InvalidProfile("传输已中断，请继续传输。") from exc
        raise
    done=request["op"]=="block-finish" or (request["op"]=="block-get" and (
        result.get("changed") or request["offset"]+(4<<20)>=result.get("size",0)))
    if done:
        pipe.close()
    else:
        _return(key,pipe)
    return result
