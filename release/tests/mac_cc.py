"""Drive the installed gateway through a synthetic CC Switch profile, strictly on loopback."""
from contextlib import closing, contextmanager, ExitStack
from http.server import ThreadingHTTPServer
from importlib.util import module_from_spec, spec_from_file_location
import json
import os
from pathlib import Path
import plistlib
import socket
import sqlite3
import sys
from tempfile import TemporaryDirectory
from threading import Thread
from unittest.mock import patch

from sciauto import messages, route_policy
from workbench import cc_switch_client as cc, models, wire
from workbench.provider_hub import ProviderHub


def require(ok, reason):
    if not ok:
        raise RuntimeError(reason)


@contextmanager
def isolated_network(ports):
    """Allow only the two ephemeral sockets allocated by this test."""
    lookup, connect = socket.getaddrinfo, socket.socket.connect
    blocked = []

    def check(host, port):
        if host != "127.0.0.1" or port not in ports:
            blocked.append(True)
            raise RuntimeError("Unexpected endpoint in CC Switch test")

    def resolve(host, port, *args, **kwargs):
        check(host, port)
        return lookup(host, port, *args, **kwargs)

    def dial(sock, address):
        check(*address[:2])
        return connect(sock, address)

    with patch.object(socket, "getaddrinfo", resolve), patch.object(socket.socket, "connect", dial):
        yield
        require(not blocked, "Unexpected endpoint swallowed by the gateway")


def handler():
    # Load just the shared HTTP fixture by filename. Never prepend the checkout
    # to sys.path, which would shadow workbench modules from the installed app.
    source = Path(__file__).resolve().parents[2] / "workbench/tests/test_cc_published_channels.py"
    spec = spec_from_file_location("switch_test_http", source)
    module = module_from_spec(spec)
    spec.loader.exec_module(module)
    return module.LocalSwitch


def fixture(home, proxy):
    contents = home / "Applications/CC Switch.app/Contents"
    binary = contents / "MacOS/cc-switch"
    binary.parent.mkdir(parents=True)
    binary.touch(mode=0o755)
    (contents / "Info.plist").write_bytes(plistlib.dumps({"CFBundleExecutable": binary.name}))
    require(cc.detect_cc_switch_binary() == str(binary), "Mac bundle discovery failed")

    proxy.sent, proxy.reads, proxy.offline = [], [], set()
    proxy.catalogues = {
        "claude": {"data": [{"type": "model", "id": "lab/orbit:free", "display_name": "Independent"}]},
        "claude-desktop": {"data": [{"type": "model", "id": "lab/orbit:free", "display_name": "Independent"}]},
        "codex": {"models": [{"slug": "custom/solver:trial", "display_name": "Independent"}]},
        "agy": {"models": [{"name": "models/custom-ion", "supportedGenerationMethods": ["generateContent"]}]},
    }
    profiles = home / ".cc-switch"
    profiles.mkdir()
    apps = {name: {"mode": "proxy", "stack": {"enabled": True}, "contract": {"key": "local-auth-" + name}}
            for name in proxy.catalogues}
    (profiles / "live-state.json").write_text(json.dumps({"apps": apps}), encoding="utf8")
    with closing(sqlite3.connect(profiles / "cc-switch.db")) as db, db:
        db.execute("CREATE TABLE proxy_config(app_type,enabled,listen_address,listen_port)")
        db.executemany("INSERT INTO proxy_config VALUES (?,1,'127.0.0.1',?)",
                       [(app, proxy.server_port) for app in apps])
    conn = cc.resolve_cc_switch_connection()
    require(conn and conn.port == proxy.server_port and conn.stack_enabled, "Aggregate proxy auto discovery failed")


def send(endpoint, model):
    chunks = []
    with models.Manager().connect(endpoint) as client:
        reason, _ = wire.streaming(client, models.message_body(model, [{"role": "user", "content": "fixture"}]),
                                   model, lambda start: start(), messages.Round(), lambda _, t: chunks.append(t),
                                   lambda: None, usage={})
    require((reason, "".join(chunks)) == ("end_turn", "success"), "Incomplete model stream")


def catalogue(hub, endpoint):
    status = hub.gateway_status(live_probe=True)
    items = models.Manager().catalogue(endpoint).items
    require("local-auth-" not in json.dumps(status), "Proxy secret appeared in the catalogue")
    require([row["id"] for row in status["localProxyModels"]] == [item.id for item in items],
            "Settings and model selection disagree")
    return items


def rejected(endpoint, selected, proxy, expected):
    before = len(proxy.sent)
    try:
        send(endpoint, selected)
    except (PermissionError, ValueError) as error:
        require("private-auth-value" not in str(error), "Proxy secret appeared in an error")
    else:
        raise RuntimeError("Unexpected success from a rejected model request")
    require(len(proxy.sent) == before + expected, "Rejected request replayed")


def exercise(proxy, hub, endpoint):
    items = catalogue(hub, endpoint)
    require(len(items) == len({item.id for item in items}) == 4, "Custom models collapsed or missing")
    for item in items:
        send(endpoint, item)
    paths = {path: body.get("model") for path, body, _ in proxy.sent}
    require(len(proxy.sent) == 4 and paths == {
        "/v1/messages": "lab/orbit:free", "/claude-desktop/v1/messages": "lab/orbit:free",
        "/v1/responses": "custom/solver:trial",
        "/agy/v1beta/models/custom-ion:streamGenerateContent?alt=sse": None,
    }, "Incorrect model or protocol")
    solver = next(item for item in items if "solver" in item.id)
    proxy.offline.add("codex")
    require(len(catalogue(hub, endpoint)) == 3, "Unavailable channel still listed")
    rejected(endpoint, solver, proxy, 0)
    proxy.offline.clear()
    require(solver in catalogue(hub, endpoint), "Channel did not recover")
    send(endpoint, solver)

    proxy.catalogues["codex"] = {"data": [{"object": "model", "id": "new/vendor:preview"}]}
    chat = next(item for item in catalogue(hub, endpoint) if "vendor" in item.id)
    send(endpoint, chat)
    path, body, _ = proxy.sent[-1]
    require((path, body["model"]) == ("/v1/chat/completions", "new/vendor:preview"), "Chat route mismatch")
    proxy.reject = True
    rejected(endpoint, chat, proxy, 1)
    proxy.reject = False
    disabled = hub.configure_ccswitch({"enabled": False})["gateway"]
    require(disabled["localProxyModelCount"] == 0, "Disconnect failed")
    hub.configure_ccswitch({"reset": True})
    require(chat in catalogue(hub, endpoint), "Automatic reconnect failed")
    send(endpoint, chat)
    return dict(mock=True, externalRequests=0, bundleDiscovery=True, autoDiscovery=True, syncedModels=len(items),
                aggregateApps=sorted({app for app, _, _ in proxy.reads}),
                protocols=["chat", "gemini", "messages", "responses"], streamed=True, restored=True, noReplay=True)


def simulate(home):
    env = dict(HOME=str(home), USERPROFILE=str(home), PATH="", SCIAUTO_CONTAINER_MODE="0")
    if os.name == "nt":
        env["SYSTEMROOT"] = os.environ["SYSTEMROOT"]
    with ExitStack() as stack:
        stack.enter_context(patch.dict(os.environ, env, clear=True))
        stack.enter_context(patch.object(route_policy, "_ADMITTED_CCSWITCH_MODELS", set()))
        if sys.platform != "darwin":
            stack.enter_context(patch.object(cc, "detect_cc_switch_binary", cc._macos_cc_switch_binary))
        proxy = stack.enter_context(ThreadingHTTPServer(("127.0.0.1", 0), handler()))
        fixture(home, proxy)
        Thread(target=proxy.serve_forever, args=(0.03,), daemon=True).start()
        stack.callback(proxy.shutdown)
        hub = ProviderHub(credentials_dir=home / "test-store")
        gateway, endpoint = models.start_gateway(provider_hub=hub)
        stack.enter_context(isolated_network({gateway.server_address[1], proxy.server_port}))
        stack.callback(gateway.server_close)
        stack.callback(gateway.shutdown)
        return exercise(proxy, hub, endpoint)


def verify(directory):
    with TemporaryDirectory(prefix="switch-fixture-", dir=directory) as tmp:
        result = simulate(Path(tmp).resolve())
    with (directory / "cc-switch-test.json").open("x", encoding="utf8") as output:
        json.dump(result, output, indent=2)
    print(json.dumps(result), flush=True)


if __name__ == "__main__":
    require(sys.flags.isolated and sys.prefix != sys.base_prefix, "Isolated installed venv required")
    for module in (cc, models, wire, messages, route_policy):
        require(Path(module.__file__).resolve().is_relative_to(Path(sys.prefix).resolve()),
                "Expected modules from the installed workbench")
    verify(Path.cwd())
