"""Paired DSH MCP sessions. Only the host opens its registered loopback endpoint."""
from http.client import HTTPException
import os
from pathlib import Path
import re

from . import mcp_http as mcp
from .tool_events import UnconfirmedToolResult


_ENDPOINT = re.compile(r"http://(?:127\.0\.0\.1|localhost):([1-9][0-9]{0,4})/mcp")
_INVALID = "DSH 连接器配置已改变，请重新扫描并确认。"


def supported(config):
    if not isinstance(config, dict) or set(config) != {"type", "url"}:
        return False
    if config["type"] != "http" or not isinstance(config["url"], str):
        return False
    match = _ENDPOINT.fullmatch(config["url"])
    return bool(match and int(match[1]) <= 65535)


def binding(config):
    from .dsh_catalog import mcp_fingerprint
    ref = config.get("dshHost")
    if not isinstance(ref, dict) or set(ref) != {"name", "fingerprint"}:
        raise ValueError(_INVALID)
    name = ref["name"]
    if not isinstance(name, str) or not re.fullmatch(r"[A-Za-z0-9_-]{1,32}", name):
        raise ValueError(_INVALID)
    plain = {k:v for k,v in config.items() if k != "dshHost"}
    if not supported(plain) or ref["fingerprint"] != mcp_fingerprint(name, plain):
        raise ValueError(_INVALID)
    return ref


def _present(tool):
    meta = tool.get("_meta")
    ui = meta.get("ui") if isinstance(meta, dict) else None
    return not isinstance(ui, dict) or ui.get("visibility") != ["app"]


def _offered(session):
    server, info = mcp.initialize(session)
    rows = mcp.tool_pages(session, extract=dict) if "tools" in info["capabilities"] else []
    return server, [{"name": row["name"], "description": str(row.get("description") or ""),
                     "inputSchema": row["inputSchema"]} for row in rows if _present(row)]


def serve(config, action, tool="", arguments=None):
    """Called after host-side resolution of the pin. Never accept a remote command."""
    if not supported(config) or action not in ("list", "call"):
        raise ValueError(_INVALID)
    if arguments is not None and not isinstance(arguments, dict):
        raise ValueError("MCP 工具参数须为对象")
    def perform(session):
        server, schemas = _offered(session)
        names = [s["name"] for s in schemas]
        if action == "list":
            return {"server":server["name"], "version":str(server.get("version") or ""),
                    "tools":names, "toolSchemas":schemas}
        if tool not in names:
            raise ValueError("DSH 工具清单已改变，请重新探测")
        reply = session.exchange("tools/call", {"name": tool, "arguments": arguments or {}})
        return mcp.checked_tool_result(tool, reply)

    # The host accepted only the registered, credential-free loopback address above.
    return mcp.run_session(mcp.Session(config, lambda: None), lambda: None, perform)


class PairedSession:
    """A fresh host session per operation keeps the tool check next to dispatch."""

    def __init__(self, config, guard):
        from .host_pair import HostPair
        ref = binding(config)
        self.name, self.pin = ref["name"], ref["fingerprint"]
        self.guard = guard
        self.catalog = None
        folder = os.environ.get("SCIAUTO_HOST_PAIR")
        if not folder:
            raise PermissionError("请先连接 DSH 所在的配对宿主机")
        guard()
        self.pair = HostPair(Path(folder))

    def _initialize(self):
        result = self.pair.dsh_mcp(self.name, self.pin, "list")
        self.guard()
        if not isinstance(result, dict) or not isinstance(result.get("toolSchemas"), list):
            raise ValueError("宿主机未返回 DSH 工具清单")
        self.catalog = result["toolSchemas"]
        return {"protocolVersion":mcp.VERSION, "capabilities":{"tools":{}},
                "serverInfo":{"name":result.get("server"), "version":result.get("version")}}

    def _invoke(self, params):
        tool = params.get("name")
        if tool not in [row["name"] for row in self.catalog]:
            raise ValueError("请重新探测 DSH 工具清单")
        self.catalog = None
        try:
            reply = self.pair.dsh_mcp(self.name, self.pin, "call", tool, params.get("arguments"))
        except PermissionError:
            raise
        except (OSError, HTTPException, ValueError, RuntimeError) as exc:
            raise UnconfirmedToolResult("DSH 工具回执未确认，请核对结果，勿重复提交") from exc
        self.guard()
        if not isinstance(reply, dict) or reply.get("tool") != tool:
            raise UnconfirmedToolResult("DSH 工具回执不匹配")
        return reply

    def exchange(self, method, params=None, notify=False):
        self.guard()
        if method == "initialize":
            return self._initialize()
        if self.catalog is None:
            raise ValueError("请先获取 DSH 工具清单")
        if method == "notifications/initialized" and notify:
            return None
        if method == "tools/list":
            return {"tools":self.catalog}
        if method == "tools/call":
            return self._invoke(params)
        raise ValueError("不支持此 DSH MCP 操作")

    def close(self):
        self.catalog = None
