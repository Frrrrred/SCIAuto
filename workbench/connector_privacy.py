"""Credential policy shared by connector registration and project database backups."""
import json
import re
from urllib.parse import urlsplit
from .project import Busy


def ensure(condition,message):
    if not condition:
        raise ValueError(message)


REFERENCE = re.compile(r"(?:Bearer )?\$\{SCIAUTO_MCP_[A-Za-z0-9_]+\}")


def checked_config(config):
    if not isinstance(config,dict) or config.get("type") not in ("http","sse","stdio"):
        raise ValueError("MCP 配置无效")
    if "dshHost" in config:
        from .dsh_transport import binding
        binding(config)
        return config
    allowed = {"type","command","args","env"} if config["type"] == "stdio" else {"type","url","headers"}
    ensure(config.keys() <= allowed, "未知的 MCP 字段")
    if "url" in config:
        url = urlsplit(config["url"])
        ensure(url.username is None and not url.query and not url.fragment,
                        "MCP URL 不能包含身份、查询或片段")
    for field in ("env","headers"):
        ensure(isinstance(config.get(field,{}),dict), "MCP 配置无效")
    for name,value in config.get("headers",{}).items():
        ensure(name.lower() in ("authorization","x-api-key"), "仅支持认证请求头")
    for field in ("headers","env"):
        for value in config.get(field,{}).values():
            ensure(REFERENCE.fullmatch(value), "请使用专用的 SCIAUTO_MCP_ 环境变量引用")
    return config


def backup_ready(db):
    if db.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='mcp_cleanup'").fetchone():
        if db.execute("SELECT 1 FROM mcp_cleanup").fetchone():
            raise Busy("请先完成旧 MCP 登记清理")
    if db.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='mcp_connectors'").fetchone():
        for (encoded,) in db.execute("SELECT config FROM mcp_connectors"):
            try:
                checked_config(json.loads(encoded))
            except (TypeError, ValueError):
                raise Busy("备份前请重新登记含有旧配置的 MCP 连接器") from None
