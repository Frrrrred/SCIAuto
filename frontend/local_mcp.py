"""Gate registered MCP sessions on project identity, version and host consent."""
from http.client import HTTPException
import json
import os
import re

from workbench import mcp_stream as wire, turns
from workbench.mcp_http import (
    LIMIT, VERSION, Session, address, allowed_endpoint, call_tool_session,
    checked_tool_result, directory, envelope, initialize, local_endpoint,
    page_names, run_session, tool_pages,
)
from workbench.project import AccessDenied, Busy
from workbench.tool_events import UnconfirmedToolResult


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
                return decoded(row[0],name)
    raise Busy("连接器已改变，请刷新")

def approved(config,trust):
    if config["type"]=="stdio" or config.get("headers") or "dshHost" in config:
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
    if "dshHost" in config:
        from workbench.dsh_transport import PairedSession
        return PairedSession(config,guard)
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
    return run_session(session, check, operation)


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

