"""List tools advertised by a registered, local MCP endpoint on user request."""
from contextlib import closing, suppress
from http.client import HTTPException
import json
import re
from urllib.parse import urlsplit
import os
try:
    import local_mcp_stream as wire
except ImportError:
    from frontend import local_mcp_stream as wire
from sciauto import route_policy

from workbench.project import Busy
from workbench.project import AccessDenied
from workbench import turns
from workbench.tool_events import UnconfirmedToolResult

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
    from local_mcp_sse import Legacy
    version=Legacy.protocol if isinstance(session,Legacy) else VERSION
    info=session.exchange("initialize",{"protocolVersion":version,"capabilities":{},"clientInfo":{"name":"SCIAuto","version":"2"}})
    if info.get("protocolVersion") not in ({version,VERSION} if isinstance(session,Legacy) else {version}):raise wire.McpFailure("MCP 协议版本不匹配")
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


def registered(project,lease,name,version):
    from workbench.process_monitor import require_extensions
    require_extensions(project.path)
    with project.transaction() as db:
        project.authorize(db,lease,"manage")
        if turns.exists(db,"mcp_connectors"):
            row=db.execute("SELECT config FROM mcp_connectors WHERE name=? AND version=?",(name,version)).fetchone()
            if row:
                if turns.exists(db,"paper2agent_connector_artifacts"):
                    proof=db.execute("SELECT path,sha256 FROM paper2agent_connector_artifacts WHERE name=? AND version=?",(name,version)).fetchone()
                    if proof:
                        import hashlib
                        from workbench.agent_tools import resolve_workspace_path
                        artifact,_=resolve_workspace_path(project.path,proof[0])
                        if not artifact.is_file() or hashlib.sha256(artifact.read_bytes()).hexdigest()!=proof[1]:
                            raise Busy("已挂载 MCP 文件发生变化，请重新转换并确认工程连接器")
                from local_connectors import decoded
                return decoded(row[0])
    raise Busy("连接器已改变，请刷新")

def approved(config,trust):
    if config["type"]=="stdio" or config.get("headers"):
        if not trust or not trust(config):raise wire.McpFailure("请先在当前用户的主机连接器登记相同名称和完整配置")

def local_value(value):
    match=re.fullmatch(r"(Bearer )?\$\{(SCIAUTO_MCP_[A-Za-z0-9_]+)\}",value)
    if not match:raise wire.McpFailure("凭据须通过专用的 SCIAUTO_MCP_ 环境变量引用")
    secret=os.environ.get(match[2],"")
    if not secret:
        from workbench import ecosystem_hub
        secret = ecosystem_hub.resolve_mcp_secret(match[2])
    if not secret or not secret.isascii() or not secret.isprintable():raise wire.McpFailure("MCP 认证配置缺失或无效")
    return (match[1] or "")+secret

def request_headers(config):
    extra={}
    if isinstance(config, dict) and config.get("internalTrusted") is True:
        from workbench.container_rpc import resolve_shared_secret
        sec = resolve_shared_secret()
        if sec:
            extra["X-SCIAuto-Internal-Secret"] = sec
    for name,value in config.get("headers",{}).items():
        if name.lower() not in ("authorization","x-api-key"):raise wire.McpFailure("仅支持认证请求头")
        extra[name]=local_value(value)
    return extra

def transport(config,guard):
    if config["type"]=="stdio":
        from local_mcp_stdio import Stdio
        env={k:os.environ[k] for k in ("SystemRoot","TEMP","TMP") if k in os.environ}
        env.update({k:local_value(v) for k,v in config.get("env",{}).items()})
        return Stdio(config,guard,env)
    headers=request_headers(config)
    if config["type"]=="sse":
        from local_mcp_sse import Legacy
        return Legacy(config,guard,headers,address(config))
    return Session(config,guard,headers)

def with_session(get_config,trust,operation):
    def check():
        cfg=get_config()
        approved(cfg,trust)
        return cfg
    session=transport(check(),check)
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

def probe(project,lease,name,version,trust=None,*,include_schemas=False):
    import time
    def guard():
        cfg=registered(project,lease,name,version)
        approved(cfg,trust)
        return cfg
    guard()
    begun=time.time_ns()
    try:
        out=with_session(guard,trust,lambda s:directory(s,include_schemas=include_schemas))
        state="complete";error=None
    except (OSError,ValueError,HTTPException) as exc:
        out=None;state="failed";error=str(exc)
    guard()
    with project.transaction(write=True) as db:
        project.authorize(db,lease,"manage")
        db.execute("CREATE TABLE IF NOT EXISTS capability_catalogs(version,actor,generation,body,observed,attempt,status,error,PRIMARY KEY(version,actor,generation))")
        key=(version,lease.sid,lease.generation)
        row=db.execute("SELECT body,observed,attempt FROM capability_catalogs WHERE version=? AND actor=? AND generation=?",key).fetchone()
        if state=="failed" and row and row[0]:state="stale"
        if not row or begun>=row[2]:
            db.execute("INSERT OR REPLACE INTO capability_catalogs VALUES(?,?,?,?,?,?,?,?)",
                       (*key,json.dumps(out) if out is not None else row[0] if row else None,begun if out is not None else row[1] if row else None,begun,state,error))
    if out is None:raise ValueError(error)
    return dict(out,catalogStatus=state,registrationVersion=version)


def invoke_tool(project, lease, selection, tool_name, arguments, guard=None, trust=None):
    chk_guard = guard or (lambda: None)
    def config():
        chk_guard()
        return selected_config(project, lease, selection)
    return with_session(config, trust, lambda session: call_tool_session(session, tool_name, arguments))



SCIENCE_NAME="sciauto_column_summary"
SCIENCE_SCHEMA={"type":"object","properties":{"values":{"type":"array","items":{"type":"string"}}},
                "required":["values"],"additionalProperties":False}


def scientific_summary(session,values,expected):
    _,info=initialize(session)
    if "tools" not in info.get("capabilities",{}):
        raise ValueError("连接器没有工具能力")
    entries=tool_pages(session,lambda item:(item["name"],item.get("inputSchema")))
    if [schema for name,schema in entries if name==SCIENCE_NAME]!=[SCIENCE_SCHEMA]:
        raise ValueError("连接器未提供约定的数值统计协议")
    reply=session.exchange("tools/call",{"name":SCIENCE_NAME,"arguments":{"values":values}})
    return checked_statistics(reply,expected)


def checked_statistics(reply,expected):
    content=reply.get("content")
    if reply.get("isError") or not isinstance(content,list) or len(content)!=1:
        raise ValueError("连接器没有返回单一统计结果")
    block=content[0]
    if not isinstance(block,dict) or block.get("type")!="text" or not isinstance(block.get("text"),str):
        raise ValueError("连接器统计结果格式无效")
    result=json.loads(block["text"])
    if result!=expected or type(result["rows"]) is not int:
        raise ValueError("连接器计算结果与本机复算不符")
    return expected


def selected_config(project,lease,selection):
    if not isinstance(selection,dict) or selection.keys()!={"name","version"}:
        raise ValueError("请选择已登记的科研连接器")
    if not all(isinstance(value,str) for value in selection.values()):
        raise ValueError("科研连接器名称和版本无效")
    config=registered(project,lease,selection["name"],selection["version"])
    if config["type"]!="stdio":address(config)
    return config

def run_science(project,lease,selection,values,expected,guard,trust=None):
    def config():
        guard()
        return selected_config(project,lease,selection)
    return with_session(config,trust,lambda session:scientific_summary(session,values,expected))

