"""CC Switch default ChatGPT Official. Codex owns login, route and inference."""
from contextlib import ExitStack
import json
import os
from pathlib import Path
import re
import stat
import threading
import time
import tomllib

from sciauto.catalog import PublishedModel
from . import cc_switch_client as cc, codex_locator, codex_stdio, official_context, official_inputs, official_tools, official_session
from .codex_stdio import Unavailable
from . import cc_native
from .model_effort import declared_levels, wire_effort

_ENV = frozenset("LOCALAPPDATA APPDATA PROGRAMDATA USERPROFILE TEMP TMP PATH SYSTEMROOT SYSTEMDRIVE WINDIR "
                 "COMSPEC PATHEXT HOMEPATH HOMEDRIVE HOME CODEX_HOME LANG LC_ALL".split())
_OFF = ("shell_tool hooks apps plugins memories multi_agent image_generation browser_use computer_use "
        "unified_exec js_repl").split()
_CACHE = {}
_LOCK = threading.Lock()


def _command(cfg, binary):
    flags = ["check_for_update_on_startup=false", "project_doc_max_bytes=0", "include_environment_context=false",
             'web_search="disabled"', "notify=[]", 'history.persistence="none"', "analytics.enabled=false",
             "feedback.enabled=false", "features.skip_host_skill_discovery=true"]
    flags.extend(f"features.{feature}=false" for feature in _OFF)
    # Codex merges tables recursively. An empty mcp_servers table would not clear user entries.
    servers = cfg.get("mcp_servers", {})
    if not isinstance(servers, dict):
        raise Unavailable("config_invalid")
    for name in servers:
        if not re.fullmatch(r"[a-zA-Z_0-9-]+", name):
            raise Unavailable("config_invalid")
        flags.append(f"mcp_servers.{name}.enabled=false")
    return [binary, "app-server", "--stdio", *(arg for flag in flags for arg in ("-c", flag))]


def _codex_home():
    return Path(os.environ.get("CODEX_HOME") or Path.home()/".codex").expanduser().resolve()


def _check_provider(cfg, conn):
    providers = cfg.get("model_providers", {})
    if not isinstance(providers, dict) or not isinstance(providers.get("openai", {}), dict):
        raise Unavailable("config_invalid")
    provider = providers.get("openai", {})
    if (cfg.get("model_provider","openai") != "openai" or cfg.get("profile") or
            cfg.get("openai_base_url") != conn.base_url+"/v1" or
            provider.get("model_catalog_url") or provider.get("base_url") or os.getenv("OPENAI_BASE_URL")):
        raise Unavailable("route_mismatch")


def _configuration():
    try:
        path = _codex_home()/"config.toml"
        stamp = path.stat().st_mtime_ns
        return path, stamp, tomllib.loads(path.read_text(encoding="utf-8-sig"))
    except FileNotFoundError:
        raise Unavailable("config_missing") from None
    except PermissionError:
        raise Unavailable("config_denied") from None
    except (OSError, ValueError, RuntimeError, RecursionError):
        raise Unavailable("config_invalid") from None


def runtime(conn):
    if isinstance(conn, cc_native.Binding):
        return cc_native.runtime(conn)
    if conn.official_home != (Path.home()/".cc-switch").resolve() or conn.host != "127.0.0.1":
        raise Unavailable("route_mismatch")
    codex_stdio.checkpoint("cli")
    binary, source = codex_locator.locate()
    codex_stdio.checkpoint("config", source=source)
    path, stamp, cfg = _configuration()
    _check_provider(cfg,conn)
    env = {k:v for k,v in os.environ.items() if k.upper() in _ENV}
    # app-server starts in a private temporary directory. A relative override
    # must still resolve to the exact home whose route we verified.
    env["CODEX_HOME"] = str(path.parent)
    command = _command(cfg, binary) + ["-c", 'model_provider="openai"', "-c",
                               "openai_base_url="+json.dumps(conn.base_url+"/v1")]
    key = None if cfg.get("model_catalog_json") else (conn.binding, path, stamp, command[0])
    return command, env, key


def _visible(row):
    slug = row.get("model")
    if row.get("hidden") or "text" not in row.get("inputModalities", ["text"]):
        return None
    if not isinstance(slug,str) or not re.fullmatch(r"[a-zA-Z0-9][a-zA-Z0-9_.:-]{0,127}", slug):
        return None
    if slug.startswith(("ccs-", "hub-")):
        return None
    return PublishedModel(slug, slug+" · ChatGPT Official", effort_levels=declared_levels(row))


def _rows(client, deadline, *, images=False):
    found = []
    params = {"limit":100, "includeHidden":False, "modelProvider":"openai"}
    for _ in range(10):
        page = client.call("model/list", params, deadline)
        if not isinstance(page.get("data"), list) or not all(isinstance(row,dict) for row in page["data"]):
            raise Unavailable("protocol_error")
        for row in page["data"]:
            model = _visible(row)
            if model and (not images or "image" in row.get("inputModalities", [])):
                found.append(row)
        if not page.get("nextCursor"):
            return found
        params["cursor"] = page["nextCursor"]
    raise Unavailable()


def _models(client, deadline, *, images=False):
    return tuple({row["model"]:_visible(row) for row in _rows(client,deadline,images=images)}.values())


def _select(client, deadline, slug, images):
    matches = [row for row in _rows(client,deadline,images=images) if row["model"] == slug]
    return matches[0] if len(matches) == 1 else None


def _directory(conn, refresh):
    # Keep the contention budget short even on a cold Windows launch. Five
    # directory probes (3s each) plus 17s fit the 35s host catalogue budget.
    start = time.monotonic()
    deadline = start + 9
    command, env, key = runtime(conn)
    remaining = deadline - time.monotonic()
    if remaining <= 0:
        raise Unavailable("startup_timeout")
    if not _LOCK.acquire(timeout=remaining):
        raise Unavailable("busy")
    try:
        if time.monotonic() >= deadline:
            raise Unavailable("startup_timeout")
        cache = _CACHE.get(key)
        if cache and not refresh and time.monotonic() < cache[0]:
            codex_stdio.checkpoint("catalog")
            return cache[1]
        _CACHE.clear()
        if refresh or os.name == "nt":
            deadline = start + 17
        codex_stdio.checkpoint("launch")
        with codex_stdio.session(command, env, conn.base_url+"/v1", deadline) as client:
            codex_stdio.checkpoint("catalog")
            choices = _models(client, deadline)
        if key and choices:
            _CACHE[key] = (time.monotonic()+30, choices)
        return choices
    finally:
        _LOCK.release()


def discover(conn, *, refresh=False, details=None):
    progress = details if details is not None else {}
    with codex_stdio.probe(progress):
        codex_stdio.checkpoint("config")
        try:
            choices = _directory(conn, refresh)
            return ("ready" if choices else "no_models"), choices
        except Unavailable as exc:
            # Keep the original two-tuple contract for background catalogue readers.
            if details is None and not refresh and exc.status in ("busy", "startup_timeout"):
                return "unavailable", ()
            return exc.status, ()
        except TimeoutError:
            return ("catalog_timeout" if progress["stage"] == "catalog" else "startup_timeout"), ()
        except PermissionError:
            return "cli_denied", ()
        except OSError:
            return ("launch_failed" if progress["stage"] == "launch" else "cli_exited"), ()
        except (ValueError, TypeError, AttributeError, KeyError, RecursionError):
            return "protocol_error", ()


def _text(content):
    if isinstance(content,str):
        return content
    if not isinstance(content,list) or any(block.get("type") != "text" for block in content):
        raise Unavailable()
    return "\n".join(block["text"] for block in content)


def isolated(result):
    home = _codex_home()
    sources = [Path(p) for p in result["instructionSources"]]
    allowed = ([], [home/"AGENTS.md"], [home/"AGENTS.override.md"])
    return (sources in allowed and result["thread"].get("ephemeral") is True and
            result.get("approvalPolicy") == "never" and result["sandbox"]["type"] == "readOnly")


def _start(client, slug, body, deadline, tools):
    base = _text(body.get("system") or "Answer the user's message directly.")
    result = client.call("thread/start", {
        "cwd":client.cwd, "ephemeral":True, "modelProvider":"openai", "model":slug,
        "allowProviderModelFallback":False, "approvalPolicy":"never", "sandbox":"read-only",
        "environments":[], "selectedCapabilityRoots":[], "useSearchMcp":False, "dynamicTools":tools.specs,
        "baseInstructions":base, "developerInstructions":tools.guidance(),
    }, deadline)
    if result["model"] != slug or result["modelProvider"] != "openai" or not isolated(result):
        raise Unavailable("route_mismatch")
    return result["thread"]["id"]


class _Text:
    def __init__(self, reply, final_only):
        self.reply = reply
        self.parts = {}
        self.commentary = False
        self.final_only = final_only
        self.final = []

    def append(self, key, text):
        if not text:
            return
        if not self.final_only and self.parts and key not in self.parts:
            self.reply.append("text", "\n\n")
        self.parts.setdefault(key, []).append(text)
        if not self.final_only:
            self.reply.append("text", text)

    def complete(self, item):
        if item["type"] != "agentMessage":
            return
        self.commentary = item.get("phase") == "commentary"
        if item.get("phase") == "final_answer":
            self.final.append(item["id"])
        key = item["id"]
        prior = "".join(self.parts.get(key, []))
        if not item["text"].startswith(prior):
            raise Unavailable()
        self.append(key, item["text"][len(prior):])

    def finish(self, turn):
        if turn["status"] != "completed" or self.commentary:
            raise Unavailable()
        if self.final_only:
            keys = self.final or list(self.parts)
            if len(keys) != 1:
                raise Unavailable()
            self.reply.append("text","".join(self.parts[keys[0]]))
        self.reply.finish(True)


def _events(client, thread, turn):
    deadline = time.monotonic()+110
    while True:
        frame = client.notification(deadline)
        data = frame.get("params") or {}
        if frame.get("method") == "item/tool/call":
            if data.get("threadId") != thread or data.get("turnId") != turn:
                raise Unavailable("invalid_tool")
        if data.get("threadId") != thread or data.get("turnId",turn) != turn:
            continue
        yield frame.get("method"), data
        if frame.get("method") == "item/agentMessage/delta":
            deadline = time.monotonic()+110


_PING_SECONDS = 30


def _frame(output, reply, event, data):
    if event == "item/agentMessage/delta":
        output.append(data["itemId"], data["delta"])
    elif event == "item/completed":
        output.complete(data["item"])
        return data["item"]["type"]=="contextCompaction"
    elif event == "thread/tokenUsage/updated":
        snapshot = data.get("tokenUsage")
        usage = snapshot.get("last") if isinstance(snapshot, dict) else None
        if isinstance(usage, dict):
            reply.tokens(usage.get("inputTokens"), usage.get("outputTokens"),
                         cached=usage.get("cachedInputTokens"), estimated=usage.get("estimated", False))
    return event=="thread/compacted"


def _finish(output, turn, tools, capture):
    if tools.required:
        raise Unavailable("invalid_tool")
    output.finish(turn)
    if capture is not None and len(output.parts)==1:
        capture.append("".join(next(iter(output.parts.values()))))


def _output(client, thread, turn, reply, tools, final_only, capture=None):
    # Keep the host bridge alive even while a plan buffers its final JSON.
    sent = time.monotonic()
    def heartbeat():
        nonlocal sent
        now = time.monotonic()
        if now - sent >= _PING_SECONDS:
            reply.emit("ping")
            sent = now
    client.heartbeat = heartbeat
    output = _Text(reply, final_only)
    for event, data in _events(client, thread, turn):
        if event == "item/tool/call":
            return tools.resolve(data)
        if event == "turn/completed" and data["turn"]["id"] == turn:
            _finish(output,data["turn"],tools,capture)
            return
        if _frame(output,reply,event,data):
            capture = None


def _still_current(conn):
    if isinstance(conn, cc_native.Binding):
        return conn.active()
    live = cc._discovered_proxy(conn.official_home)
    return any(c.profile == "codex" and c.official_home and c.binding == conn.binding
               and c.stack_revision == conn.stack_revision
               for c in (live, *live.peers))


def _check_dispatch(conn, key, deadline, cancelled):
    if cancelled() or time.monotonic() >= deadline or not _still_current(conn):
        raise Unavailable("route_mismatch")
    if key and runtime(conn)[2] != key:
        raise Unavailable("route_mismatch")


def _verified_client(stack, conn, slug, images, deadline, cancelled, body):
    settings = runtime(conn)
    command, env, key = settings
    native = isinstance(conn, cc_native.Binding)
    url = None if native else conn.base_url+"/v1"
    original_stack = stack.enter_context(ExitStack())
    standard = original_stack.enter_context(codex_stdio.session(command,env,url,deadline,cancelled))
    if native:
        cc_native.check_account(standard, conn, deadline)
    def selected(client, limit):
        return _select(client, limit, slug, images)
    original = selected(standard,deadline)
    if not original:
        raise Unavailable("image_unavailable" if images else "no_models")
    wire_effort(body, "official", declared_levels(original))
    _check_dispatch(conn,key,deadline,cancelled)
    if native:
        return standard, key
    optional = stack.enter_context(ExitStack())
    client = official_context.choose(optional, standard, settings, original, selected, url, deadline, cancelled)
    if client is standard:
        optional.close()
    else:
        original_stack.close()
        _check_dispatch(conn,key,deadline,cancelled)
    return client, key


def _file_identity(path, optional=False):
    try:
        info = path.lstat()
    except FileNotFoundError:
        if optional:
            return ()
        raise
    if not stat.S_ISREG(info.st_mode) or getattr(info,"st_file_attributes",0) & 1024:
        raise ValueError("identity unavailable")
    return info.st_dev, info.st_ino, info.st_size, info.st_mtime_ns


def _session_stamp(conn):
    # Keep only filesystem metadata. The client exclusively owns credentials and instructions.
    if (isinstance(conn, cc_native.Binding) or os.getenv("SCIAUTO_OFFICIAL_CONTINUATION","0")!="1" or
            os.getenv("SCIAUTO_OFFICIAL_CONTEXT","auto")!="auto"):
        return None
    try:
        command,_,key = runtime(conn)
        if not key:
            return None
        home = _codex_home()
        return (conn.binding,conn.stack_revision,str(home),str(key),_file_identity(Path(command[0])),
                _file_identity(home/"auth.json"),_file_identity(home/"AGENTS.md", True),
                _file_identity(home/"AGENTS.override.md", True))
    except (ValueError,OSError):
        return None


def _reuse(item, route, deadline, cancelled, body):
    """Before sending a delta, check the live unmodified catalog and the idle client."""
    conn = route.connection
    command, env, key = runtime(conn)
    with codex_stdio.session(command,env,conn.base_url+"/v1",deadline,cancelled) as standard:
        row = _select(standard, deadline, route.upstream, False)
        if not row:
            raise Unavailable("no_models")
        wire_effort(body, "official", declared_levels(row))
    client = item.client
    client.cancelled = cancelled
    try:
        status = client.call("getAuthStatus", {"includeToken":False, "refreshToken":False}, deadline)
        if status.get("authMethod")!="chatgpt":
            raise Unavailable("login_required")
        current = _select(client,deadline,route.upstream,False)
    except (Unavailable,OSError) as exc:
        if isinstance(exc,Unavailable) and exc.status in ("route_mismatch","login_required"):
            raise
        return None
    if official_context._same_model(row,current):
        return client,key


def _acquire(stack, item, route, body, tools, deadline, cancelled):
    if item:
        old = _reuse(item,route,deadline,cancelled,body)
        if old:
            stack.enter_context(item.stack.pop_all())
            current = official_inputs.turn_input({"messages":body["messages"][-1:]})
            return *old,item.thread,current,item.turns
        item.close()
    inputs = official_inputs.turn_input(body)
    images = any(part["type"] == "image" for part in inputs)
    client,key = _verified_client(stack,route.connection,route.upstream,images,deadline,cancelled,body)
    thread = _start(client,route.upstream,body,deadline,tools)
    return client,key,thread,inputs,0


def _dispatch(route, body, reply, cancelled, item, stack, stamp, capture):
    from . import telemetry
    tools = official_tools.Offered(body)
    conn = route.connection
    deadline = time.monotonic()+25
    client,key,thread,inputs,count = _acquire(stack,item,route,body,tools,deadline,cancelled)
    if isinstance(conn, cc_native.Binding):
        cc_native.check_account(client, conn, deadline)
    _check_dispatch(conn,key,deadline,cancelled)
    if stamp and stamp!=_session_stamp(conn):
        raise Unavailable("route_mismatch")
    effort = wire_effort(body, "official", route.row.get("sciautoEffortLevels"))
    turn = client.call("turn/start", {
        "threadId":thread, "environments":[], "model":route.upstream,
        "input":inputs,
        **({"effort":effort} if effort else {}),
    }, deadline)
    telemetry.record_dispatch("codex" if isinstance(conn, cc_native.Binding) else "cc_switch", route.row["id"])
    if count:
        reply.emit("ping",sciautoContinuation="delta")
    call = _output(client,thread,turn["turn"]["id"],reply,tools,body.get("sciautoFinalOnly") is True,capture)
    return call,client,thread,count+1


def stream(route, body, reply, cancelled, *, pool=None):
    conn = route.connection
    mark = official_session.ticket(body) if pool else None
    stamp = _session_stamp(conn) if mark else None
    request = official_session.request(body,mark,stamp) if stamp else None
    capture = []
    with (pool or official_session.Pool()).borrow(request) as (item,save), ExitStack() as stack:
        call,client,thread,count = _dispatch(route,body,reply,cancelled,item,stack,stamp,capture)
        if not call:
            official_session.retain(save,request,body,stack,client,thread,count,capture)
    if call:
        if cancelled() or not _still_current(conn):
            raise Unavailable("route_mismatch")
        reply.tool(*call)
        reply.finish(True)
