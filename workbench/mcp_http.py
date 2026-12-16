"""Shared HTTP session, negotiation and receipt validation for registered MCP peers."""
from contextlib import closing, suppress
from http.client import HTTPException
import json
import re
from urllib.parse import urlsplit

from sciauto import route_policy
from . import mcp_stream as wire
from .tool_events import UnconfirmedToolResult


VERSION="2025-06-18"
LIMIT=8*1024*1024


_METADATA_HOSTS = frozenset(
    {
        "169.254.169.254",
        "100.100.100.200",
        "metadata.google.internal",
        "metadata.goog",
        "fd00:ec2::254",
    }
)


def _blocked_mcp_host(host: str | None) -> bool:
    if not host:
        return True
    low = host.strip().lower().strip("[]")
    if low in _METADATA_HOSTS or low.startswith("169.254.") or route_policy.paid(low):
        return True
    return False


def address(config):
    url=urlsplit(config.get("url",""))
    if not allowed_endpoint(url, config) or config["type"] not in ("sse","http"):
        raise wire.McpFailure("请选择已登记的本机回环或受控 HTTPS MCP 端点")
    if config["type"]=="http" and url.path.rstrip("/")!="/mcp":raise wire.McpFailure("HTTP 连接器需要 /mcp 端点")
    default_port = 443 if url.scheme == "https" else 80
    return ("127.0.0.1" if url.hostname=="localhost" and url.scheme=="http" else url.hostname, url.port or default_port, url.path or "/")


def local_endpoint(url):
    local=url.scheme in ("http", "https") and url.hostname in ("localhost","127.0.0.1","::1")
    return local and url.username is None and not url.query and not url.fragment


def allowed_endpoint(url, config=None):
    if url.username is not None or url.query or url.fragment or _blocked_mcp_host(url.hostname):
        return False
    if local_endpoint(url):
        return True
    if url.scheme == "https" and url.hostname:
        return True
    if url.scheme == "http" and isinstance(config, dict) and (config.get("allowRemote") is True or config.get("internalTrusted") is True) and url.hostname:
        return True
    return False

def envelope(response,request_id):
    kind=response.headers.get_content_type()
    if kind=="text/event-stream":
        try:return wire.response_message(response,request_id)
        except EOFError as error:raise wire.MissingReply("MCP 事件流缺少对应回执") from error
    if kind!="application/json":raise wire.McpFailure("MCP 服务返回了未知的格式")
    data=response.read(LIMIT+1)
    if len(data)>LIMIT:raise wire.McpFailure("MCP 响应超过显示上限")
    return wire.reply(wire.decode(data),request_id)



class Session:
    def __init__(self,config,guard,headers=None):
        self.scheme=urlsplit(config.get("url","")).scheme or "http"
        self.host,self.port,self.path=address(config)
        self.guard,self.sid,self.next_id=guard,None,1
        self.extra=headers or {}

    def _open_conn(self, deadline):
        return wire.connection(self.scheme, self.host, self.port, deadline)

    def exchange(self,method,params=None,notify=False):
        self.guard()
        seq=self.next_id;self.next_id+=1
        packet=wire.packet(seq,method,params,notify)
        deadline = wire.Deadline(wire.TIMEOUT)
        with closing(wire.exchange_io("connect",lambda: self._open_conn(deadline))) as conn:
            def send():
                with deadline.interrupt(conn.sock):
                    conn.request("POST",self.path,json.dumps(packet).encode(),self.headers())
                    return self.response(conn,method,notify,seq)
            return wire.exchange_io(method,send)


    def response(self,conn,method,notify,request_id):
        with conn.getresponse() as response:
            if notify and response.status==202:return
            if response.status!=200 or notify:wire.status(response.status)
            if method=="initialize":
                self.set_session_id(response.getheader("Mcp-Session-Id"))
            return envelope(response,request_id)

    def set_session_id(self,value):
        if value and not re.fullmatch(r"[!-~]{1,256}",value):
            self.sid=None
            raise ValueError("MCP 会话标识无效")
        self.sid=value

    def headers(self):
        headers={"Content-Type":"application/json","Accept":"application/json, text/event-stream"}
        if self.next_id>2:headers["MCP-Protocol-Version"]=VERSION
        if self.sid:headers["Mcp-Session-Id"]=self.sid
        return headers|self.extra

    def close(self):
        if self.sid:
            deadline = wire.Deadline(4)
            with closing(self._open_conn(deadline)) as conn, deadline.interrupt(conn.sock):
                conn.request("DELETE",self.path,headers=self.headers())
                with conn.getresponse() as response:
                    if response.status not in (200,202,204,404,405):raise ValueError("MCP 会话关闭未获确认")


def initialize(session):
    version=getattr(session,"protocol",VERSION)
    info=session.exchange("initialize",{"protocolVersion":version,"capabilities":{},"clientInfo":{"name":"SCIAuto","version":"2"}})
    if info.get("protocolVersion") not in {version,VERSION}:raise wire.McpFailure("MCP 协议版本不匹配")
    caps = info.get("capabilities")
    if not isinstance(caps,dict) or ("tools" in caps and not isinstance(caps["tools"],dict)):
        raise ValueError("MCP initialize 缺少有效的 capabilities")
    server=info.get("serverInfo",{})
    if not isinstance(server.get("name"),str):raise ValueError("MCP 服务缺少名称")
    session.exchange("notifications/initialized",notify=True)
    return server,info


def directory(session, *, include_schemas=False):
    server,info=initialize(session)
    tools=[]
    tool_schemas=[]
    if "tools" in info.get("capabilities",{}):
        if include_schemas:
            tool_schemas = tool_pages(
                session,
                lambda item: {
                    "name": item["name"],
                    "description": str(item.get("description") or ""),
                    "inputSchema": item.get("inputSchema") if isinstance(item.get("inputSchema"), dict) else {"type": "object", "properties": {}},
                },
            )
            tools = [t["name"] for t in tool_schemas]
        else:
            tools=tool_pages(session)
    out = {"server":server["name"],"version":str(server.get("version","")),"tools":tools}
    if include_schemas:
        out["toolSchemas"] = tool_schemas
    return out


def call_tool_session(session, tool_name: str, arguments: dict | None = None):
    if not isinstance(tool_name, str) or not 1 <= len(tool_name) <= 256:
        raise ValueError("MCP 工具名称无效")
    if arguments is not None and not isinstance(arguments, dict):
        raise ValueError("MCP 工具调用参数须为 JSON 对象")
    _, info = initialize(session)
    if "tools" not in info.get("capabilities", {}):
        raise ValueError("连接器没有工具能力")
    available = set(tool_pages(session))
    if tool_name not in available:
        raise ValueError(f"连接器未暴露工具: {tool_name}")
    reply = session.exchange("tools/call", {"name": tool_name, "arguments": arguments or {}})
    return checked_tool_result(tool_name, reply)


def _nonempty_fields(item, *keys):
    return all(isinstance(item.get(key), str) and item[key] for key in keys)


def _valid_block(item):
    if not isinstance(item, dict):
        return False
    kind = item.get("type")
    if kind == "text":
        return isinstance(item.get("text"), str)
    if kind in ("image", "audio"):
        return _nonempty_fields(item, "data", "mimeType")
    if kind == "resource":
        resource = item.get("resource")
        return isinstance(resource, dict) and _nonempty_fields(resource, "uri") and any(
            isinstance(resource.get(key), str) for key in ("text","blob"))
    if kind == "resource_link":
        return _nonempty_fields(item, "uri", "name")
    return False


def checked_tool_result(tool_name, reply):
    """An invalid result after dispatch leaves execution uncertain. Never retry it here."""
    if not isinstance(reply, dict) or "error" in reply:
        raise UnconfirmedToolResult("MCP 工具回执无效，请先核对执行状态")
    content = reply.get("content", [])
    structured = reply.get("structuredContent")
    failed = reply.get("isError", False)
    if not isinstance(failed, bool) or not isinstance(content, list) or not all(map(_valid_block, content)):
        raise UnconfirmedToolResult("MCP 工具回执格式无效，请先核对执行状态")
    if structured is not None and not isinstance(structured, dict):
        raise UnconfirmedToolResult("MCP 工具结构化结果无效，请先核对执行状态")
    if not content and structured is None and not failed:
        raise UnconfirmedToolResult("MCP 工具回执为空，请先核对执行状态")
    return {"tool":tool_name, "isError":failed, "content":content, "structuredContent":structured}


def tool_pages(session, extract=None):
    cursor=None
    seen=set()
    tool_names=set()
    tools=[]
    for _ in range(16):
        page=session.exchange("tools/list",{"cursor":cursor} if cursor else {})
        names=page_names(page,1024-len(tools))
        if set(names)&tool_names or len(names)!=len(set(names)):raise ValueError("MCP 目录含重复工具")
        tool_names.update(names)
        if any(not isinstance(row.get("inputSchema"),dict) or row["inputSchema"].get("type")!="object" for row in page["tools"]):
            raise ValueError("MCP 工具缺少可用的 inputSchema")
        tools.extend([extract(t) for t in page["tools"]] if extract else names)
        cursor=page.get("nextCursor")
        if cursor is None:return tools
        if not isinstance(cursor,str) or not cursor or cursor in seen:raise ValueError("MCP 分页游标无效")
        seen.add(cursor)
    raise ValueError("MCP 分页数量超过上限")


def page_names(page,remaining):
    items=page.get("tools")
    if not isinstance(items,list) or len(items)>remaining:
        raise ValueError("MCP 工具数量或格式无效")
    names=[]
    for item in items:
        name=item.get("name") if isinstance(item,dict) else None
        if not isinstance(name,str) or not 1<=len(name)<=256:
            raise ValueError("MCP 工具缺少有效名称")
        names.append(name)
    return names


def run_session(session, check, operation):
    try:
        result=operation(session)
        check()
    except BaseException:
        with suppress(OSError,HTTPException,ValueError):session.close()
        raise
    try:session.close()
    except (OSError,HTTPException,ValueError):
        return result|{"closeWarning":"已收到服务结果，未确认连接正常关闭。"}
    return result
