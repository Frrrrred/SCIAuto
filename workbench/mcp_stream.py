"""Bounded UTF-8 JSON-RPC and SSE frames used by local MCP transports."""
from contextlib import contextmanager, suppress
from http.client import HTTPConnection, HTTPSConnection, HTTPException
import socket
from threading import Timer
import json
from time import monotonic
from workbench.tool_events import UnconfirmedToolResult

LIMIT=8*1024*1024
TIMEOUT=30


class Deadline:
    """Interrupt an in-flight HTTP header or body read at the operation deadline."""
    def __init__(self, seconds):
        self.end = monotonic() + seconds

    def remaining(self):
        left = self.end - monotonic()
        if left <= 0:
            raise TimeoutError("MCP 请求超时")
        return left

    @contextmanager
    def interrupt(self, sock):
        def stop_read():
            with suppress(OSError):
                sock.shutdown(socket.SHUT_RDWR)
        budget = self.remaining()
        previous = sock.gettimeout()
        # Winsock can leave an already blocked recv asleep after shutdown.
        # Bound the read itself as well, preserving a shorter caller timeout.
        shorten = previous is None or previous > budget
        if shorten:
            sock.settimeout(budget)
        timer = Timer(budget, stop_read)
        timer.daemon = True
        timer.start()
        try:
            yield
        finally:
            timer.cancel()
            timer.join()
            if shorten:
                with suppress(OSError):
                    sock.settimeout(previous)
            self.remaining()


def connection(scheme, host, port, deadline):
    factory = HTTPSConnection if scheme == "https" else HTTPConnection
    conn = factory(host, port, timeout=deadline.remaining())
    try:
        conn.connect()
        deadline.remaining()
        return conn
    except BaseException:
        conn.close()
        raise

class McpFailure(ValueError):
    pass

class MissingReply(McpFailure):
    """The peer never supplied a correlated final JSON-RPC response."""

def decode(data):
    try:return json.loads(data)
    except (ValueError,UnicodeError) as error:raise MissingReply("MCP 回执不完整") from error

def status(code):
    if code in (401,403):raise McpFailure(f"MCP 认证失败（HTTP {code}），请核对连接器授权")
    raise McpFailure(f"MCP 连接器返回 HTTP {code}")

def packet(seq,method,params,notify):
    value={"jsonrpc":"2.0","method":method}
    if params is not None:value["params"]=params
    if not notify:value["id"]=seq
    return value

def reply(value,seq):
    if not isinstance(value,dict) or value.get("jsonrpc")!="2.0" or type(value.get("id")) is not int or value["id"]!=seq:
        raise MissingReply("MCP 响应标识不符")
    result=value.get("result")
    if not isinstance(result,dict) or "error" in value:raise McpFailure("MCP 服务拒绝请求或响应格式错误")
    return result

def events(stream):
    total=0;event="message";data=[];deadline=monotonic()+TIMEOUT
    while total<LIMIT:
        if monotonic()>deadline:raise TimeoutError()
        raw=stream.readline(LIMIT-total+1)
        if not raw:raise EOFError()
        total+=len(raw)
        if total>LIMIT:break
        line=raw.decode("utf8").rstrip("\r\n")
        if not line:
            if data:yield event,"\n".join(data)
            event,data="message",[]
        elif line.startswith("event:"):event=line[6:].lstrip(" ")
        elif line.startswith("data:"):data.append(line[5:].removeprefix(" "))
    raise McpFailure("MCP 事件超出读取上限")

def response_message(stream,seq):
    for kind,data in events(stream):
        if kind=="message":
            value=decode(data)
            if isinstance(value,dict) and value.get("id")==seq:return reply(value,seq)

def failure(error):
    if isinstance(error,TimeoutError):return "MCP 连接超时"
    return "MCP 连接已断开"

def exchange_io(method,operation):
    try:return operation()
    except (OSError,HTTPException,EOFError,MissingReply) as error:
        message=failure(error)
        if method=="tools/call":raise UnconfirmedToolResult(message+"，已发送的只读调用未取得回执") from error
        raise McpFailure(message) from error
