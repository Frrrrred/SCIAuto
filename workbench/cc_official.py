"""CC Switch default ChatGPT Official. Codex owns login, route and inference."""
import json
import os
from pathlib import Path
import re
import shutil
import threading
import time
import tomllib

from sciauto.catalog import PublishedModel
from . import cc_switch_client as cc, codex_stdio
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
    command = _command(cfg)
    return command, env, (conn.binding, path, stamp, command[0])


def _visible(row):
    slug = row.get("model")
    if row.get("hidden") or "text" not in row.get("inputModalities", ["text"]):
        return None
    if not isinstance(slug,str) or not re.fullmatch(r"[a-zA-Z0-9][a-zA-Z0-9_.:-]{0,127}", slug):
        return None
    if slug.startswith(("ccs-", "hub-")):
        return None
    return PublishedModel(slug, slug+" · ChatGPT Official")


def _models(client, deadline):
    found = {}
    params = {"limit":100, "includeHidden":False, "modelProvider":"openai"}
    for _ in range(10):
        page = client.call("model/list", params, deadline)
        for row in page["data"]:
            model = _visible(row)
            if model:
                found[model.id] = model
        if not page.get("nextCursor"):
            return tuple(found.values())
        params["cursor"] = page["nextCursor"]
    raise Unavailable()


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


def _prompt(body):
    history = body["messages"]
    if not history or history[-1]["role"] != "user":
        raise Unavailable()
    text = _text(history[-1]["content"])
    if len(history) > 1:
        prior = [{"role":m["role"], "text":_text(m["content"])} for m in history[:-1]]
        return "Earlier messages (JSON):\n"+json.dumps(prior,ensure_ascii=False)+"\nCurrent user:\n"+text
    return text


def isolated(result):
    home = _codex_home()
    sources = [Path(p) for p in result["instructionSources"]]
    allowed = ([], [home/"AGENTS.md"], [home/"AGENTS.override.md"])
    return (sources in allowed and result["thread"].get("ephemeral") is True and
            result.get("approvalPolicy") == "never" and result["sandbox"]["type"] == "readOnly")


def _start(client, slug, body, deadline):
    base = _text(body.get("system") or "Answer the user's message directly.")
    result = client.call("thread/start", {
        "cwd":client.cwd, "ephemeral":True, "modelProvider":"openai", "model":slug,
        "allowProviderModelFallback":False, "approvalPolicy":"never", "sandbox":"read-only",
        "environments":[], "selectedCapabilityRoots":[], "useSearchMcp":False, "dynamicTools":[],
        "baseInstructions":base, "developerInstructions":"Text replies only. Do not use tools or access files.",
    }, deadline)
    if result["model"] != slug or result["modelProvider"] != "openai" or not isolated(result):
        raise Unavailable("route_mismatch")
    return result["thread"]["id"]


class _Text:
    def __init__(self, reply):
        self.reply = reply
        self.parts = {}
        self.commentary = False

    def append(self, key, text):
        if not text:
            return
        if self.parts and key not in self.parts:
            self.reply.append("text", "\n\n")
        self.parts.setdefault(key, []).append(text)
        self.reply.append("text", text)

    def complete(self, item):
        if item["type"] != "agentMessage":
            return
        self.commentary = item.get("phase") == "commentary"
        key = item["id"]
        prior = "".join(self.parts.get(key, []))
        if not item["text"].startswith(prior):
            raise Unavailable()
        self.append(key, item["text"][len(prior):])

    def finish(self, turn):
        if turn["status"] != "completed" or self.commentary:
            raise Unavailable()
        self.reply.finish(True)


def _events(client, thread, turn):
    deadline = time.monotonic()+110
    while True:
        frame = client.notification(deadline)
        data = frame.get("params") or {}
        if data.get("threadId") != thread or data.get("turnId",turn) != turn:
            continue
        yield frame.get("method"), data
        if frame.get("method") == "item/agentMessage/delta":
            deadline = time.monotonic()+110


def _output(client, thread, turn, reply):
    output = _Text(reply)
    for event, data in _events(client, thread, turn):
        if event == "item/agentMessage/delta":
            output.append(data["itemId"], data["delta"])
        elif event == "item/completed":
            output.complete(data["item"])
        elif event == "thread/tokenUsage/updated":
            usage = data["tokenUsage"]["last"]
            reply.tokens(usage.get("inputTokens"), usage.get("outputTokens"))
        elif event == "turn/completed" and data["turn"]["id"] == turn:
            output.finish(data["turn"])
            return


def _still_current(conn):
    live = cc._discovered_proxy(conn.official_home)
    return any(c.profile == "codex" and c.official_home and c.binding == conn.binding
               for c in (live, *live.peers))


def stream(route, body, reply, cancelled):
    from . import telemetry
    prompt = _prompt(body)
    conn = route.connection
    command, env, _ = runtime(conn)
    deadline = time.monotonic()+25
    with codex_stdio.session(command, env, conn.base_url+"/v1", deadline, cancelled) as client:
        if route.upstream not in {m.id for m in _models(client,deadline)} or not _still_current(conn):
            raise Unavailable()
        thread = _start(client, route.upstream, body, deadline)
        if not _still_current(conn) or cancelled():
            raise Unavailable("route_mismatch")
        turn = client.call("turn/start", {
            "threadId":thread, "environments":[], "model":route.upstream,
            "input":[{"type":"text","text":prompt}],
        }, deadline)
        telemetry.record_dispatch("cc_switch", route.row["id"])
        _output(client,thread,turn["turn"]["id"],reply)
