"""One-shot handoff of an idle, ephemeral Official client. No transcript store."""
from contextlib import contextmanager
from dataclasses import dataclass
from hashlib import sha256
import json
import re
import threading
import time


FIELD = "sciautoContinuation"
IDLE_SECONDS = 90
MAX_IDLE = 2
MAX_TURNS = 6


def _digest(value):
    return sha256(json.dumps(value, sort_keys=True, ensure_ascii=False,
                             separators=(",",":"), allow_nan=False).encode()).digest()


def _literal(content):
    if isinstance(content,list) and len(content)==1 and isinstance(content[0],dict):
        block = content[0]
        if block.get("type")=="text" and set(block)=={"type","text"}:
            content = block["text"]
    return content if isinstance(content,str) and content.strip() else None


def _plain(row, role):
    if isinstance(row,dict) and set(row) == {"role","content"} and row["role"] == role:
        return _literal(row["content"])


def plain_dialogue(rows):
    if not isinstance(rows,list) or len(rows)%2!=1:
        return
    texts = [_plain(row,"assistant" if i%2 else "user") for i,row in enumerate(rows)]
    if None not in texts:
        return texts


def ticket(body):
    mark = body.get(FIELD)
    if not isinstance(mark,dict) or set(mark)!={"scope","order"}:
        return None
    token, n = mark["scope"], mark["order"]
    if not isinstance(token,str) or not re.fullmatch("[0-9a-f]{64}",token):
        return None
    return (token,n) if type(n) is int and 0 < n < 2**63 else None


@dataclass(frozen=True)
class Request:
    token: str
    order: int
    options: bytes
    history: bytes

    def successor(self, body, answer):
        return Request(self.token,self.order+1,self.options,_digest([*plain_dialogue(body["messages"]),answer]))


def request(body, mark, stamp):
    texts = plain_dialogue(body["messages"])
    if not texts or not stamp:
        return None
    settings = {k:v for k,v in body.items() if k not in ("messages", FIELD)}
    return Request(*mark,_digest([settings,stamp]),_digest(texts[:-1]))


def retain(save,request,body,stack,client,thread,count,capture):
    if not save or not capture or count>=MAX_TURNS:
        return
    client.heartbeat = None
    client.cancelled = lambda: False
    expected = request.successor(body,capture[0])
    save(Idle(expected,stack.pop_all(),client,thread,count))


@dataclass
class Idle:
    expected: Request
    stack: object
    client: object
    thread: str
    turns: int
    timer: object = None
    until: float = 0

    def close(self):
        if self.timer:
            self.timer.cancel()
        self.stack.close()


class Pool:
    """A gateway owns the pool. Leases are exclusive, including while revalidating."""
    def __init__(self):
        self.lock = threading.Lock()
        self.idle = {}
        self.active = set()
        self.closed = False

    def close(self):
        with self.lock:
            self.closed = True
            pending,self.idle = self.idle,{}
        for item in pending.values():
            item.close()

    def _expire(self, token, item):
        with self.lock:
            if self.idle.get(token) is not item:
                return
            self.idle.pop(token)
        item.close()

    @contextmanager
    def borrow(self, request):
        if request is None:
            yield None,None
            return
        token = request.token
        with self.lock:
            busy = self.closed or token in self.active
            if not busy:
                self.active.add(token)
                item = self.idle.pop(token,None)
        if busy:
            yield None,None
            return
        try:
            if item:
                item.timer.cancel()
                if item.expected != request or time.monotonic() >= item.until:
                    item.close()
                    item = None
            yield item,self._save
        finally:
            if item:
                item.close()
            with self.lock:
                self.active.discard(token)

    def _save(self, item):
        token = item.expected.token
        victim = None
        item.until = time.monotonic()+IDLE_SECONDS
        item.timer = threading.Timer(IDLE_SECONDS, self._expire, args=(token,item))
        item.timer.daemon = True
        with self.lock:
            if self.closed:
                victim = item
            else:
                if len(self.idle)>=MAX_IDLE:
                    victim = self.idle.pop(next(iter(self.idle)))
                self.idle[token] = item
                try:
                    item.timer.start()
                except RuntimeError:
                    self.idle.pop(token)
                    item.close()
        if victim:
            victim.close()
