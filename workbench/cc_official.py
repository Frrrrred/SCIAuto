"""CC Switch default ChatGPT Official. Codex owns login, route and inference."""
from contextlib import ExitStack
import json
import os
from pathlib import Path
import re
import shutil
import threading
import time
import tomllib

from sciauto.catalog import PublishedModel
from . import cc_switch_client as cc, codex_stdio, official_context, official_inputs, official_tools
from .codex_stdio import Unavailable

_ENV = frozenset("LOCALAPPDATA APPDATA PROGRAMDATA USERPROFILE TEMP TMP PATH SYSTEMROOT SYSTEMDRIVE WINDIR "
                 "COMSPEC PATHEXT HOMEPATH HOMEDRIVE HOME CODEX_HOME LANG LC_ALL".split())
_OFF = ("shell_tool hooks apps plugins memories multi_agent image_generation browser_use computer_use "
        "unified_exec js_repl").split()
_CACHE = {}
_LOCK = threading.Lock()


def _command(cfg):
    binary = shutil.which("codex")
    if os.name == "nt":
        local = Path(os.getenv("LOCALAPPDATA","")) / "Programs/OpenAI/Codex/bin/codex.exe"
        binary = str(local) if local.is_absolute() and local.is_file() else shutil.which("codex.exe")
    if not binary or not Path(binary).is_absolute():
        raise Unavailable("unavailable")
    flags = ["check_for_update_on_startup=false", "project_doc_max_bytes=0", "include_environment_context=false",
             'web_search="disabled"', "notify=[]", 'history.persistence="none"', "analytics.enabled=false",
             "feedback.enabled=false", "features.skip_host_skill_discovery=true"]
    flags.extend(f"features.{feature}=false" for feature in _OFF)
    # Codex merges tables recursively. An empty mcp_servers table would not clear user entries.
    for name in cfg.get("mcp_servers", {}):
        if not re.fullmatch(r"[a-zA-Z_0-9-]+", name):
            raise Unavailable()
        flags.append(f"mcp_servers.{name}.enabled=false")
    return [binary, "app-server", "--stdio", *(arg for flag in flags for arg in ("-c", flag))]


def _codex_home():
    return Path(os.environ.get("CODEX_HOME") or Path.home()/".codex").expanduser().resolve()


def _check_provider(cfg, conn):
    provider = cfg.get("model_providers", {}).get("openai", {})
    if (cfg.get("model_provider","openai") != "openai" or cfg.get("profile") or
            cfg.get("openai_base_url") != conn.base_url+"/v1" or
            provider.get("model_catalog_url") or provider.get("base_url") or os.getenv("OPENAI_BASE_URL")):
        raise Unavailable("route_mismatch")


def runtime(conn):
    if conn.official_home != (Path.home()/".cc-switch").resolve() or conn.host != "127.0.0.1":
        raise Unavailable("route_mismatch")
    path = _codex_home()/"config.toml"
    stamp = path.stat().st_mtime_ns
    cfg = tomllib.loads(path.read_text(encoding="utf-8-sig"))
    _check_provider(cfg,conn)
    env = {k:v for k,v in os.environ.items() if k.upper() in _ENV}
    command = _command(cfg) + ["-c", 'model_provider="openai"', "-c",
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
    return PublishedModel(slug, slug+" · ChatGPT Official")


def _rows(client, deadline, *, images=False):
    found = []
    params = {"limit":100, "includeHidden":False, "modelProvider":"openai"}
    for _ in range(10):
        page = client.call("model/list", params, deadline)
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
    command, env, key = runtime(conn)
    with _LOCK:
        cache = _CACHE.get(key)
        if cache and not refresh and time.monotonic() < cache[0]:
            return cache[1]
        _CACHE.clear()
        deadline = time.monotonic()+9
        with codex_stdio.session(command, env, conn.base_url+"/v1", deadline) as client:
            choices = _models(client, deadline)
        if key and choices:
            _CACHE[key] = (time.monotonic()+30, choices)
        return choices


def discover(conn, *, refresh=False):
    try:
        choices = _directory(conn, refresh)
        return ("ready" if choices else "no_models"), choices
    except Unavailable as exc:
        return exc.status, ()
    except (OSError, ValueError, TypeError, AttributeError, KeyError, RecursionError):
        return "unavailable", ()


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


def _output(client, thread, turn, reply, tools, final_only):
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
        elif event == "item/agentMessage/delta":
            output.append(data["itemId"], data["delta"])
        elif event == "item/completed":
            output.complete(data["item"])
        elif event == "thread/tokenUsage/updated":
            snapshot = data.get("tokenUsage")
            usage = snapshot.get("last") if isinstance(snapshot, dict) else None
            if isinstance(usage, dict):
                reply.tokens(usage.get("inputTokens"), usage.get("outputTokens"),
                             cached=usage.get("cachedInputTokens"), estimated=usage.get("estimated", False))
        elif event == "turn/completed" and data["turn"]["id"] == turn:
            if tools.required:
                raise Unavailable("invalid_tool")
            output.finish(data["turn"])
            return


def _still_current(conn):
    live = cc._discovered_proxy(conn.official_home)
    return any(c.profile == "codex" and c.official_home and c.binding == conn.binding
               for c in (live, *live.peers))


def _check_dispatch(conn, key, deadline, cancelled):
    if cancelled() or time.monotonic() >= deadline or not _still_current(conn):
        raise Unavailable("route_mismatch")
    if key and runtime(conn)[2] != key:
        raise Unavailable("route_mismatch")


def _verified_client(stack, conn, slug, images, deadline, cancelled):
    settings = runtime(conn)
    command, env, key = settings
    url = conn.base_url+"/v1"
    original_stack = stack.enter_context(ExitStack())
    standard = original_stack.enter_context(codex_stdio.session(command,env,url,deadline,cancelled))
    def selected(client, limit):
        return _select(client, limit, slug, images)
    original = selected(standard,deadline)
    if not original:
        raise Unavailable("image_unavailable" if images else "no_models")
    _check_dispatch(conn,key,deadline,cancelled)
    optional = stack.enter_context(ExitStack())
    client = official_context.choose(optional, standard, settings, original, selected, url, deadline, cancelled)
    if client is standard:
        optional.close()
    else:
        original_stack.close()
        _check_dispatch(conn,key,deadline,cancelled)
    return client, key


def stream(route, body, reply, cancelled):
    from . import telemetry
    inputs = official_inputs.turn_input(body)
    images = any(part["type"] == "image" for part in inputs)
    tools = official_tools.Offered(body)
    conn = route.connection
    deadline = time.monotonic()+25
    with ExitStack() as stack:
        client, key = _verified_client(stack,conn,route.upstream,images,deadline,cancelled)
        thread = _start(client, route.upstream, body, deadline, tools)
        _check_dispatch(conn,key,deadline,cancelled)
        turn = client.call("turn/start", {
            "threadId":thread, "environments":[], "model":route.upstream,
            "input":inputs,
        }, deadline)
        telemetry.record_dispatch("cc_switch", route.row["id"])
        call = _output(client,thread,turn["turn"]["id"],reply,tools,body.get("sciautoFinalOnly") is True)
    if call:
        if cancelled() or not _still_current(conn):
            raise Unavailable("route_mismatch")
        reply.tool(*call)
        reply.finish(True)
