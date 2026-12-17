"""Dynamic multi-tool MCP bridge for SCIAuto Agent turns (stdio / sse / http) with non-blocking mid-flight revocation, Windows process-tree cleanup, and UI-only tool filtering."""
from contextlib import suppress, contextmanager, nullcontext
from copy import deepcopy
from time import time_ns
from uuid import uuid4
import inspect
import json
import os
from pathlib import Path
from queue import Empty, Queue
import re
import subprocess
import sys
from threading import Lock, Thread

# Ensure 'frontend.local_mcp_agent_bridge' and 'local_mcp_agent_bridge' share one singleton state
for _alias in ("local_mcp_agent_bridge", "frontend.local_mcp_agent_bridge"):
    sys.modules.setdefault(_alias, sys.modules[__name__])

_LOCK = Lock()
_RUNTIME_CONNECTORS = {}
_DYNAMIC_LABELS = {}
_STDIO_POOL = {}
_CURRENT = {}
_GENERATIONS = {}
MCP_PROTOCOL_VERSION = "2025-06-18"
MAX_STDIO_LINE_BYTES = 8 * 1024 * 1024


def _safe_segment(text):
    cleaned = re.sub(r"[^A-Za-z0-9_-]+", "_", str(text or "").strip())
    cleaned = re.sub(r"__+", "_", cleaned).strip("_")
    return cleaned[:64] or "server"


def format_mcp_tool_name(server_name, raw_tool_name):
    return f"mcp__{_safe_segment(server_name)}__{_safe_segment(raw_tool_name)}"


def parse_mcp_tool_name(full_name):
    text = str(full_name or "")
    if not text.startswith("mcp__"):
        raise ValueError(f"无效的 MCP 桥接工具名: {text}")
    rest = text[len("mcp__") :]
    if "__" not in rest:
        raise ValueError(f"MCP 工具名缺少服务与方法分隔符: {text}")
    server_part, tool_part = rest.split("__", 1)
    if not server_part or not tool_part:
        raise ValueError(f"MCP 工具名不完整: {text}")
    return server_part, tool_part


def _forget_labels(record):
    from workbench import tool_permissions
    for schema in record["tools"]:
        name=schema["name"]
        old=_DYNAMIC_LABELS.pop(name,None)
        if old and tool_permissions.TOOLS.get(name)==old:
            tool_permissions.TOOLS.pop(name,None)


def register_runtime_connector(name, config):
    if not isinstance(config, dict) or config.get("type") not in ("stdio", "sse", "http"):
        raise ValueError("MCP 连接器配置必须包含有效的 type (stdio/sse/http)")
    key = _safe_segment(name)
    with _LOCK:
        old = _CURRENT.get(key)
        if old and _RUNTIME_CONNECTORS[key] == config:
            return old
        version = uuid4().hex
        if old:
            _GENERATIONS[old]["lifecycle"] = "draining"
            _forget_labels(_GENERATIONS[old])
        _CURRENT[key] = version
        _GENERATIONS[version] = dict(name=key,generation=version,lifecycle="active",inflight=0,
            tools=[],status="unknown",observedAt=None,error=None,clients=[],mutex=Lock(),calls=[])
        _RUNTIME_CONNECTORS[key] = deepcopy(config)
    if old: _release_idle(old)
    return version


def ensure_builtin_research_mcp_registered() -> dict:
    """Auto-register the bundled `sciauto-research-mcp` server (Compose HTTP sidecar or host pooled stdio)."""
    paper_url = (os.environ.get("SCIAUTO_PAPER_MCP_URL") or "").strip()
    if paper_url:
        endpoint = paper_url.rstrip("/")
        if not endpoint.endswith("/mcp"):
            endpoint = endpoint + "/mcp"
        cfg = {
            "name": "sciauto_research_mcp",
            "type": "http",
            "url": endpoint,
            "internalTrusted": True,
            "systemBuiltIn": True,
        }
    else:
        repo_root = Path(__file__).resolve().parents[1]
        mcp_script = repo_root / "workbench" / "research_mcp_server.py"
        mcp_args = ["-B", str(mcp_script)] if mcp_script.is_file() else ["-B", "-m", "workbench.research_mcp_server"]
        cfg = {
            "name": "sciauto_research_mcp",
            "type": "stdio",
            "command": sys.executable,
            "args": mcp_args,
            "cwd": str(repo_root),
            "keepAlive": True,
            "systemBuiltIn": True,
        }
    register_runtime_connector("sciauto_research_mcp", cfg)
    return cfg


def runtime_catalogue(name, generation=None):
    with _LOCK:
        gen = generation or _CURRENT.get(_safe_segment(name))
        record = _GENERATIONS.get(gen)
        if not record or record["name"] != _safe_segment(name):
            return {"status":"unavailable","tools":[],"lifecycle":"released"}
        return deepcopy({k:v for k,v in record.items() if k not in ("mutex","clients")})


def lifecycle_rows():
    with _LOCK:
        return [{k:rec[k] for k in ("name","generation","lifecycle","inflight","status","observedAt","error")}
                for rec in _GENERATIONS.values()]


def _release_idle(gen):
    with _LOCK:
        rec=_GENERATIONS[gen]
        if rec["inflight"] or rec["lifecycle"] not in ("draining","close_failed"):
            return
        rec["lifecycle"]="closing"
        clients=rec["clients"][:]
        for key,(client,_) in list(_STDIO_POOL.items()):
            if client in clients: _STDIO_POOL.pop(key)
    failed=[]
    errors=[]
    for client in clients:
        try: client.close()
        except Exception as exc:
            failed.append(client)
            errors.append(str(exc))
    with _LOCK:
        rec.update(clients=failed,lifecycle="close_failed" if failed else "released",error="; ".join(errors) or None)


def unregister_runtime_connector(name, *, generation=None):
    key=_safe_segment(name)
    with _LOCK:
        gen=generation or _CURRENT.get(key)
        rec=_GENERATIONS.get(gen)
        if not rec or rec["name"]!=key:return
        if gen==_CURRENT.get(key):
            del _CURRENT[key]
            _RUNTIME_CONNECTORS.pop(key,None)
            rec["lifecycle"]="draining"
        if not _CURRENT.get(key): _forget_labels(rec)
    _release_idle(gen)
    return runtime_catalogue(name,gen)


@contextmanager
def _session_scope(config,guard,name,generation,bound):
    if "dshHost" in config and (not bound or bound.name != name or config["dshHost"]["name"] != name):
        raise PermissionError("请重新选择已授权的 DSH 工程连接器")
    rec=None
    if generation:
        with _LOCK:
            if _CURRENT.get(_safe_segment(name))!=generation:
                raise PermissionError("MCP 注册版本已改变")
            rec=_GENERATIONS[generation]
            rec["inflight"]+=1
    try:
        with (rec["mutex"] if rec else nullcontext()):
            guard()
            pool_name=(name+"-"+generation if generation else name)
            session=(_open_mcp_session(config,guard,project_bound=True) if bound else
                     _open_mcp_session(config,guard,server_name=pool_name))
            pooled=bool(getattr(session,"_pooled",False))
            if pooled and rec and session not in rec["clients"]:
                rec["clients"].append(session)
            try:yield session
            finally:
                if not pooled:session.close()
    finally:
        if rec:
            with _LOCK:rec["inflight"]-=1
            _release_idle(generation)


def close_pooled_connectors():
    with _LOCK:
        clients = [entry[0] for entry in _STDIO_POOL.values()]
        _STDIO_POOL.clear()
    for cli in clients:
        with suppress(Exception):
            cli.close()
    return len(clients)


def _assert_runtime_still_registered(server_name, from_runtime):
    if not from_runtime:
        return
    with _LOCK:
        if _CURRENT.get(_safe_segment(server_name)) != from_runtime:
            raise PermissionError(f"MCP 连接器 '{server_name}' 已被中途移除或撤销授权")


def registered_labels():
    with _LOCK:
        return dict(_DYNAMIC_LABELS)


def _is_app_only_tool(tool_item):
    if not isinstance(tool_item, dict):
        return False
    meta = tool_item.get("_meta")
    if isinstance(meta, dict):
        ui = meta.get("ui")
        if isinstance(ui, dict):
            vis = ui.get("visibility")
            if isinstance(vis, list) and vis == ["app"]:
                return True
    return False


class _DirectStdioClient:
    """Non-blocking JSON-RPC 2.0 stdio client with 100ms revocation polling and full Windows process-tree termination."""

    def __init__(self, config, guard):
        self.guard = guard or (lambda: None)
        self.seq = 0
        self.line_q = Queue()
        cmd = str(config.get("command") or "").strip()
        if not cmd:
            raise ValueError("stdio MCP 连接器缺少可执行命令")
        cmd_path = Path(cmd)
        if not cmd_path.is_absolute() or not cmd_path.is_file():
            raise ValueError(f"stdio MCP 可执行文件不存在: {cmd}")
        argv = [str(cmd_path), *[str(a) for a in (config.get("args") or [])]]
        env = {
            k: os.environ[k]
            for k in ("SystemRoot", "TEMP", "TMP", "PATH", "PATHEXT", "SYSTEMDRIVE", "USERPROFILE")
            if k in os.environ
        }
        for k, v in (config.get("env") or {}).items():
            sv = str(v)
            if re.fullmatch(r"(Bearer )?\$\{(SCIAUTO_MCP_[A-Za-z0-9_]+)\}", sv):
                try:
                    import local_mcp as _lmcp
                except ImportError:
                    from frontend import local_mcp as _lmcp
                sv = _lmcp.local_value(sv)
            env[str(k)] = sv
        env["PYTHONIOENCODING"] = "utf-8"
        self.guard()
        self.proc = subprocess.Popen(
            argv,
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            cwd=str(config.get("cwd") or cmd_path.parent),
            env=env,
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
        )
        self._stderr_tail = bytearray()
        self._reader_thread = Thread(target=self._pump_stdout, daemon=True)
        self._stderr_thread = Thread(target=self._pump_stderr, daemon=True)
        self._reader_thread.start()
        self._stderr_thread.start()

    def _pump_stderr(self):
        st = getattr(self.proc, "stderr", None)
        if st is None:
            return
        with suppress(Exception):
            while True:
                chunk = st.read1(8192) if hasattr(st, "read1") else st.read(4096)
                if not chunk:
                    break
                self._stderr_tail.extend(chunk)
                if len(self._stderr_tail) > 8192:
                    del self._stderr_tail[:-4096]

    def _pump_stdout(self):
        assert self.proc is not None and self.proc.stdout is not None
        buf = bytearray()
        try:
            while True:
                chunk = self.proc.stdout.read1(16384) if hasattr(self.proc.stdout, "read1") else self.proc.stdout.readline(65536)
                if not chunk:
                    if buf:
                        self.line_q.put(("line", bytes(buf)))
                    break
                buf.extend(chunk)
                while b"\n" in buf:
                    idx = buf.index(b"\n")
                    raw_line = bytes(buf[: idx + 1])
                    del buf[: idx + 1]
                    if len(raw_line) > MAX_STDIO_LINE_BYTES:
                        self.line_q.put(("error", ValueError("MCP stdio 单行响应超过 4 MiB 安全上限")))
                        return
                    self.line_q.put(("line", raw_line))
                if len(buf) > MAX_STDIO_LINE_BYTES:
                    self.line_q.put(("error", ValueError("MCP stdio 响应超过 4 MiB 安全上限")))
                    return
        except Exception as exc:
            self.line_q.put(("error", exc))
        finally:
            self.line_q.put(("eof", b""))

    def exchange(self, method, params=None, notify=False, timeout_sec=30.0):
        self.guard()
        self.seq += 1
        req_id = self.seq
        packet = {"jsonrpc": "2.0", "method": method}
        if params is not None:
            packet["params"] = params
        if not notify:
            packet["id"] = req_id
        raw_line = (json.dumps(packet, ensure_ascii=False) + "\n").encode("utf-8")
        assert self.proc.stdin is not None
        self.proc.stdin.write(raw_line)
        self.proc.stdin.flush()
        if notify:
            return None

        import time
        deadline = time.monotonic() + float(timeout_sec)
        while time.monotonic() < deadline:
            self.guard()
            try:
                kind, payload = self.line_q.get(timeout=0.1)
            except Empty:
                if self.proc.poll() is not None and not self._reader_thread.is_alive():
                    raise EOFError("MCP stdio 服务意外退出")
                continue
            if kind == "error":
                raise payload
            if kind == "eof":
                stderr_tail = bytes(self._stderr_tail[-4096:])
                raise EOFError(f"MCP stdio 服务提前关闭 ({stderr_tail.decode('utf-8', errors='replace').strip()})")
            msg = json.loads(payload.decode("utf-8", errors="replace"))
            if isinstance(msg, dict) and msg.get("id") == req_id:
                if "error" in msg:
                    err = msg["error"]
                    detail = err.get("message") if isinstance(err, dict) else str(err)
                    raise RuntimeError(f"MCP 错误: {detail}")
                return msg.get("result") or {}
        raise TimeoutError(f"MCP stdio 请求超时 ({method})")

    def close(self):
        proc = getattr(self, "proc", None)
        if proc is None:
            return
        with suppress(Exception):
            if proc.stdin:
                proc.stdin.close()
        with suppress(Exception):
            proc.wait(timeout=0.25)
        if proc.poll() is None:
            if os.name == "nt":
                with suppress(Exception):
                    subprocess.run(
                        ["taskkill", "/F", "/T", "/PID", str(proc.pid)],
                        stdin=subprocess.DEVNULL,
                        stdout=subprocess.DEVNULL,
                        stderr=subprocess.DEVNULL,
                        timeout=3,
                        creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
                    )
            with suppress(Exception):
                proc.kill()
            with suppress(Exception):
                proc.wait(timeout=1.0)
        if proc.poll() is None:
            raise RuntimeError("MCP 子进程未退出")
        for stream_name in ("stdout", "stderr"):
            st = getattr(proc, stream_name, None)
            if st is not None:
                with suppress(Exception):
                    st.close()


def _resolve_connector_config(connector_or_name, project_path=None):
    if isinstance(connector_or_name, dict):
        if connector_or_name.get("type") in ("stdio", "sse", "http"):
            return connector_or_name.get("name") or "mcp", connector_or_name, False
        name = str(connector_or_name.get("name") or "").strip()
    else:
        name = str(connector_or_name or "").strip()
    if not name:
        raise ValueError("未指定 MCP 连接器名称")

    if _safe_segment(name) == "sciauto_research_mcp":
        ensure_builtin_research_mcp_registered()

    with _LOCK:
        cfg = _RUNTIME_CONNECTORS.get(name) or _RUNTIME_CONNECTORS.get(_safe_segment(name))
        if cfg is not None:
            return name, dict(cfg), _CURRENT[_safe_segment(name)]

    if project_path is not None:
        import sqlite3
        db_file = Path(project_path) / ".sciauto/project.sqlite3"
        if db_file.is_file():
            uri = db_file.resolve().as_uri() + "?mode=ro"
            conn = sqlite3.connect(uri, uri=True, timeout=4)
            try:
                conn.execute("PRAGMA query_only = ON")
                rows = conn.execute("SELECT name, config FROM mcp_connectors").fetchall()
                for r_name, r_cfg in rows:
                    if r_name == name or _safe_segment(r_name) == _safe_segment(name):
                        from local_connectors import decoded
                        return r_name, decoded(r_cfg), False
            except sqlite3.Error:
                pass
            finally:
                conn.close()
    raise KeyError(f"未找到已授信登记的 MCP 连接器: {name}")


def _open_mcp_session(config, guard, *, project_bound=False, server_name=""):
    if "dshHost" in config and not project_bound:
        raise PermissionError("DSH 工具要求明确选择工程连接器")
    if config.get("type") == "stdio" and not project_bound:
        if config.get("keepAlive") and server_name:
            cfg_sig = json.dumps(config, sort_keys=True, ensure_ascii=False)
            pkey = (_safe_segment(server_name), cfg_sig)
            with _LOCK:
                existing = _STDIO_POOL.get(pkey)
                if existing is not None and existing[0].proc.poll() is None:
                    existing[0].guard = guard or (lambda: None)
                    return existing[0]
            cli = _DirectStdioClient(config, guard)
            cli._pooled = True
            with _LOCK:
                _STDIO_POOL[pkey] = (cli, cfg_sig)
            return cli
        return _DirectStdioClient(config, guard)
    try:
        import local_mcp
    except ImportError:
        from frontend import local_mcp
    return local_mcp.transport(config, guard)


def _handshake_and_list_tools(session, guard):
    guard()
    info = session.exchange(
        "initialize",
        {
            "protocolVersion": MCP_PROTOCOL_VERSION,
            "capabilities": {},
            "clientInfo": {"name": "SCIAuto-AgentBridge", "version": "8.0"},
        },
    )
    caps=info.get("capabilities")
    if not isinstance(caps,dict) or "tools" in caps and not isinstance(caps["tools"],dict):
        raise ValueError("MCP initialize 缺少有效的 capabilities")
    session.exchange("notifications/initialized", notify=True)
    if "tools" not in caps:return info,[]
    try:
        from local_mcp import tool_pages
    except ImportError:
        from frontend.local_mcp import tool_pages
    tools=tool_pages(session,extract=dict)
    for item in tools:
        if not isinstance(item.get("inputSchema"),dict) or item["inputSchema"].get("type")!="object":
            raise ValueError("MCP 工具缺少可用的 inputSchema")
    guard()
    return info, tools


def offered_mcp_schemas(connector, *, project_path=None, guard=None):
    from workbench.process_monitor import require_extensions
    require_extensions(project_path)
    base_guard = guard or (lambda: None)
    from workbench.toolpack_router import ProjectConnector
    bound = connector if isinstance(connector, ProjectConnector) else None
    if bound:
        server_name, config, from_runtime = bound.name, bound.resolve(), False
    else:
        server_name, config, from_runtime = _resolve_connector_config(connector, project_path=project_path)

    def chk():
        base_guard()
        if bound and bound.resolve() != config:
            raise PermissionError("工程 MCP 配置或授权已改变")
        _assert_runtime_still_registered(server_name, from_runtime)

    try:
        with _session_scope(config,chk,server_name,from_runtime,bound) as session:
            _,raw_tools=_handshake_and_list_tools(session,chk)
    except Exception as exc:
        if from_runtime:
            with _LOCK:
                rec=_GENERATIONS[from_runtime]
                rec.update(status="stale" if rec["observedAt"] else "failed",error=str(exc))
        raise

    schemas = []
    with _LOCK:
        if from_runtime:
            if _CURRENT.get(_safe_segment(server_name)) != from_runtime:
                raise PermissionError("MCP 目录在探测后已换版")
            _forget_labels(_GENERATIONS[from_runtime])
        for item in raw_tools:
            if _is_app_only_tool(item):
                continue
            raw_name = item["name"]
            bridged_name = format_mcp_tool_name(server_name, raw_name)
            in_schema = item.get("inputSchema")
            if not isinstance(in_schema, dict) or in_schema.get("type") != "object":
                in_schema = {"type": "object", "properties": {}, "additionalProperties": True}
            desc = str(item.get("description") or f"调用 MCP 连接器 {server_name} 的工具 {raw_name}").strip()
            _DYNAMIC_LABELS[bridged_name] = f"MCP 连接器 ({server_name}) · {raw_name}"
            schemas.append(
                {
                    "name": bridged_name,
                    "description": f"[MCP:{server_name}] {desc}",
                    "input_schema": in_schema,
                }
            )
        if from_runtime:
            _GENERATIONS[from_runtime].update(tools=deepcopy(schemas),status="complete",error=None,observedAt=time_ns())
    return schemas


def _infer_called_tool_name(args):
    if isinstance(args, dict) and isinstance(args.get("__mcp_tool_name"), str):
        return args["__mcp_tool_name"]
    frame = inspect.currentframe()
    try:
        caller = frame.f_back if frame else None
        while caller is not None:
            cand = caller.f_locals.get("name") or caller.f_locals.get("tool_name")
            if isinstance(cand, str) and cand.startswith("mcp__"):
                return cand
            caller = caller.f_back
    finally:
        del frame
    raise ValueError("无法确定待执行的 MCP 桥接工具名称")


def execute_mcp_tool(ctx, second_arg, third_arg=None):
    from workbench.tool_permissions import ToolDenied
    try:
        from local_mcp import checked_tool_result
    except ImportError:
        from frontend.local_mcp import checked_tool_result

    if third_arg is None:
        args = second_arg if isinstance(second_arg, dict) else {}
        full_tool_name = _infer_called_tool_name(args)
    else:
        full_tool_name = str(second_arg)
        args = third_arg if isinstance(third_arg, dict) else {}

    from workbench.process_monitor import require_extensions
    require_extensions(getattr(ctx,"project_path",None))
    clean_args = {k: v for k, v in args.items() if k != "__mcp_tool_name"}
    base_guard = getattr(ctx, "guard", None) or (lambda: None)
    base_guard()

    server_seg, target_tool_seg = parse_mcp_tool_name(full_tool_name)
    bound = getattr(ctx, "selected_mcp", None)
    if bound:
        if _safe_segment(bound.name) != server_seg and server_seg != "sciauto_research_mcp":
            raise ToolDenied("请求的 MCP 工具不属于本轮已选连接器")
        if _safe_segment(bound.name) == server_seg:
            server_name, config, from_runtime = bound.name, bound.resolve(), False
        else:
            server_name, config, from_runtime = _resolve_connector_config(server_seg, project_path=getattr(ctx, "project_path", None))
    elif getattr(ctx, "from_model_turn", False) and server_seg != "sciauto_research_mcp":
        raise ToolDenied("本轮未选择已授信的工程 MCP 连接器")
    else:
        server_name, config, from_runtime = _resolve_connector_config(server_seg, project_path=getattr(ctx, "project_path", None))

    dispatched = False
    def live_guard():
        try:
            base_guard()
            if bound and _safe_segment(bound.name) == server_seg and bound.resolve() != config:
                raise ToolDenied("工程 MCP 配置或授权已改变")
            if not dispatched:
                _assert_runtime_still_registered(server_name, from_runtime)
        except PermissionError as exc:
            # Propagate mid-flight revocation through agent_tools.execute_tool without swallowing into JSON!
            raise ToolDenied(str(exc)) from exc

    with _session_scope(config,live_guard,server_name,from_runtime,bound) as session:
        _, raw_tools = _handshake_and_list_tools(session, live_guard)
        matched_raw_name = None
        for t in raw_tools:
            if _is_app_only_tool(t):
                continue
            if t["name"] == target_tool_seg or _safe_segment(t["name"]) == target_tool_seg:
                matched_raw_name = t["name"]
                break
        if not matched_raw_name:
            raise ValueError(f"MCP 服务 {server_name} 未暴露可由模型调用的工具: {target_tool_seg}")
        live_guard()
        call_args = dict(clean_args) if isinstance(clean_args, dict) else {}
        proj_p = getattr(ctx, "project_path", None)
        # A project connector can share the built-in name. Its peer must never
        # inherit the host's workspace path just because the label matches.
        builtin = (not bound and from_runtime and config.get("systemBuiltIn") is True
                   and server_name == "sciauto_research_mcp")
        if builtin and proj_p is not None and "project_path" not in call_args:
            call_args["project_path"] = str(proj_p)
        call_id=getattr(ctx,"call_id",None) or uuid4().hex
        started=time_ns()
        settled=False
        try:
            with _LOCK:
                if from_runtime and _CURRENT.get(_safe_segment(server_name))!=from_runtime:
                    raise ToolDenied("MCP 注册版本已改变")
                dispatched = True
            reply = session.exchange("tools/call", {"name": matched_raw_name, "arguments": call_args})
            base_guard()
            if bound: bound.resolve()
            reply = checked_tool_result(matched_raw_name, reply)
            settled=True
        finally:
            if from_runtime:
                with _LOCK:
                    _GENERATIONS[from_runtime]["calls"].append(dict(callId=call_id,tool=matched_raw_name,elapsedNs=time_ns()-started,
                        status=("failed" if reply.get("isError") else "complete") if settled else "unknown"))

    is_err = reply["isError"]
    content = reply["content"]
    texts = [block["text"] for block in content if block["type"] == "text"]
    return {
        "ok": not is_err,
        "server": server_name,
        "tool": matched_raw_name,"generation":from_runtime or getattr(bound,"version",None),"callId":call_id,
        "content": content,
        "text": "\n".join(texts).strip(),
        "structuredContent": reply["structuredContent"],
    }


def active_stdio_processes() -> list[tuple[str, int]]:
    items: list[tuple[str, int]] = []
    with _LOCK:
        for (name, _), (client, _) in _STDIO_POOL.items():
            if client.proc and client.proc.poll() is None:
                items.append((str(name), int(client.proc.pid)))
    return items


from sciauto.contracts import register_mcp_bridge_provider as _register_mcp_bridge_provider
_register_mcp_bridge_provider(sys.modules[__name__])
