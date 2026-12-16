"""GitHub-hosted Windows acceptance of an installed wheel and CC Switch 4.0.56.

The actual Windows CC Switch binary owns the aggregate listener. Only its
Anthropic upstream is simulated. No existing user profile or API key is used.
"""
import json
import os
import socket
import sqlite3
import subprocess
import sys
import time
from contextlib import closing
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from threading import Thread

LOOP = "127.0.0.1"
MODEL = "claude-lab-sample"
EXPECTED = "ccs-claude-lab--" + MODEL
LABEL = "sciauto-guest-claude"


def check(value, purpose):
    if not value:
        raise RuntimeError(purpose)


def report(event, **fields):
    print(json.dumps(dict(event=event, **fields)), flush=True)


def exercise(client, service):
    from sciauto.messages import parse_chunks

    check(client.check_bridge(), "host-pair")
    settings = client.host_providers_action("status_live")["ccSwitch"]
    settings_ids = [m["id"] for m in settings["localProxyModels"]]
    models = client.catalog()
    report("catalog", settings=len(settings_ids), count=len(models),
           status=settings["localProxyStatus"], expected=EXPECTED in settings_ids)
    check(settings_ids == [EXPECTED] == [row["id"] for row in models], "expected model")
    row = models[0]
    check(row["sciautoProtocol"] == "messages" and row["sciautoRouteSha256"], "protocol")
    check(not service.posts, "no dispatch before explicit request")
    class Sink:
        data = bytearray()
        def sendall(self, chunk):
            self.data.extend(chunk)

    sink = Sink()
    body = dict(model=EXPECTED, max_tokens=64, stream=True,
                messages=[{"role":"user", "content":"What is 23 + 19?"}])
    client.messages(body, sink, expected_route=row["sciautoRouteSha256"])
    header, _, content = bytes(sink.data).partition(b"\r\n\r\n")
    report("dispatch", http=header[9:12].decode("ascii", "replace"),
           upstream_posts=len(service.posts), correct_mapping=service.posts == [True])
    check(service.posts == [True], "one correctly mapped upstream POST")
    check(header.startswith(b"HTTP/1.1 200 "), "paired response")
    reason, blocks = parse_chunks([content], EXPECTED, lambda *_: None, strict_model=True)
    check(reason == "end_turn" and [b.get("text") for b in blocks] == ["42"], "streamed result")
    report("stream", answer=42, strict_model=True, stop=reason)
    def change(step, payload, wanted):
        result = client.host_providers_action("configure_ccswitch", payload)
        shown = [m["id"] for m in result["gateway"]["localProxyModels"]]
        actual = [m["id"] for m in client.catalog()]
        report("settings", step=step, gui=len(shown), catalog=len(actual))
        check(shown == actual == wanted, step)
    change("disable", {"enabled":False}, [])
    change("manual", {"baseUrl":str(service.cc_port), "enabled":True}, [EXPECTED])
    change("auto", {"reset":True}, [EXPECTED])
    check(service.posts == [True], "no inference during configuration")


class Upstream(BaseHTTPRequestHandler):
    def log_message(self, *_):
        pass

    def do_POST(self):
        length = int(self.headers.get("content-length", "0"))
        if not 0 < length <= 65536:
            self.send_error(400)
            return
        request = json.loads(self.rfile.read(length))
        valid = (self.path.split("?")[0] == "/v1/messages" and request.get("model") == MODEL
                 and request.get("stream") is True and "23 + 19" in json.dumps(request.get("messages")))
        self.server.posts.append(valid)
        if not valid:
            self.send_error(422)
            return
        start = dict(id="msg_local_lab", type="message", model=MODEL, role="assistant", content=[],
                     stop_reason=None, stop_sequence=None, usage=dict(input_tokens=10, output_tokens=0))
        events = [
            ("message_start", dict(message=start)),
            ("content_block_start", dict(index=0, content_block=dict(type="text", text=""))),
            ("content_block_delta", dict(index=0, delta=dict(type="text_delta", text="4"))),
            ("content_block_delta", dict(index=0, delta=dict(type="text_delta", text="2"))),
            ("content_block_stop", dict(index=0)),
            ("message_delta", dict(delta=dict(stop_reason="end_turn", stop_sequence=None),
                                   usage=dict(output_tokens=1))),
            ("message_stop", {}),
        ]
        self.send_response(200)
        self.send_header("Content-Type", "text/event-stream")
        self.send_header("Connection", "close")
        self.end_headers()
        for name, event in events:
            raw = json.dumps(dict(type=name, **event))
            self.wfile.write(f"event: {name}\ndata: {raw}\n\n".encode())
            self.wfile.flush()


def seed(home, port, listen=None):
    # v4.0.56 database/schema.rs:58, mode/state.rs:120, mode/controller.rs:1964.
    # CC Switch creates the remaining tables and supplies the real proxy contract.
    home.mkdir()
    env = dict(ANTHROPIC_BASE_URL=f"http://{LOOP}:{port}", ANTHROPIC_MODEL=MODEL,
               ANTHROPIC_API_KEY="local-fixture-no-credential")
    with closing(sqlite3.connect(home/"cc-switch.db")) as db, db:
        if listen is not None:
            # New synthetic v4.0.56 profile. No CC Switch install or user database is reused.
            db.execute("""CREATE TABLE proxy_config(
                app_type TEXT PRIMARY KEY, listen_address TEXT DEFAULT '127.0.0.1',
                listen_port INTEGER DEFAULT 15721, proxy_enabled INTEGER DEFAULT 0,
                enable_logging INTEGER DEFAULT 1, enabled INTEGER DEFAULT 0,
                auto_failover_enabled INTEGER DEFAULT 0, max_retries INTEGER DEFAULT 0,
                streaming_first_byte_timeout INTEGER DEFAULT 60, streaming_idle_timeout INTEGER DEFAULT 120,
                non_streaming_timeout INTEGER DEFAULT 600, circuit_failure_threshold INTEGER DEFAULT 4,
                circuit_success_threshold INTEGER DEFAULT 2, circuit_timeout_seconds INTEGER DEFAULT 60,
                circuit_error_rate_threshold REAL DEFAULT 0.6, circuit_min_requests INTEGER DEFAULT 10,
                default_cost_multiplier TEXT DEFAULT '1', pricing_model_source TEXT DEFAULT 'response',
                created_at TEXT DEFAULT CURRENT_TIMESTAMP, updated_at TEXT DEFAULT CURRENT_TIMESTAMP)""")
            db.execute("INSERT INTO proxy_config(app_type, listen_port) VALUES ('claude',?)",(listen,))
        db.execute("""CREATE TABLE providers(
            id TEXT NOT NULL, app_type TEXT NOT NULL, name TEXT NOT NULL,
            settings_config TEXT NOT NULL, website_url TEXT, category TEXT, created_at INTEGER,
            sort_index INTEGER, notes TEXT, icon TEXT, icon_color TEXT, meta TEXT NOT NULL DEFAULT '{}',
            is_current BOOLEAN NOT NULL DEFAULT 0, in_failover_queue BOOLEAN NOT NULL DEFAULT 0,
            PRIMARY KEY(id, app_type))""")
        db.execute("""INSERT INTO providers (id,app_type,name,settings_config,category,is_current)
                      VALUES (?, 'claude', 'Local Lab', ?, 'custom', 1)""",
                   (LABEL, json.dumps(dict(env=env))))
    stack = dict(enabled=True, members=[LABEL], keys={"lab": LABEL})
    app = dict(mode="proxy", proxy_route=LABEL, stack=stack)
    (home/"live-state.json").write_text(json.dumps(dict(version=1, apps=dict(claude=app))), "utf8")
    (home/"settings.json").write_text(json.dumps(dict(silentStartup=True, enableStackMode=True)), "utf8")


def wait_for_cc(home, pid, process):
    # Only the newly created sandbox instance may answer. Inspect listener ownership
    # separately from connectivity so a blocked localhost can be retried in place.
    deadline = time.monotonic() + 75
    previous = None
    while time.monotonic() < deadline:
        if process is not None and process.poll() is not None:
            report("cc-exited", exit=process.returncode)
            raise RuntimeError("CC Switch startup")
        try:
            live = json.loads((home/"live-state.json").read_bytes())["apps"]["claude"]
            attached = live.get("attached") and live.get("proxy_route") == LABEL and live["stack"]["enabled"]
            with closing(sqlite3.connect((home/"cc-switch.db").as_uri()+"?mode=ro", uri=True, timeout=1)) as db:
                _, port = db.execute("""SELECT listen_address, listen_port FROM proxy_config
                                        WHERE app_type='claude' AND listen_address='127.0.0.1'""").fetchone()
            table = subprocess.check_output([str(Path(os.environ["SystemRoot"])/"System32/netstat.exe"),
                                             "-ano", "-p", "tcp"], timeout=5)
            bound = any(len(f) == 5 and f[1] == f"{LOOP}:{port}".encode() and f[2] == b"0.0.0.0:0"
                        and f[-1] == str(pid).encode() for f in map(bytes.split, table.splitlines()))
            state = (bool(attached), bound, port)
            if state != previous:
                report("cc-state", attached=bool(attached), pid=pid, bound=bound, port=port)
                previous = state
            if attached and bound:
                with socket.create_connection((LOOP, port), timeout=1):
                    report("cc-ready", port=port, pid=pid)
                    return port
        except (OSError, KeyError, ValueError, TypeError, sqlite3.Error):
            pass
        time.sleep(1)
    raise RuntimeError("verified CC Switch loopback unavailable")


def check_pair(app, state, service):
    from workbench.host_pair import HostPair
    setup = [sys.executable, "-IB", str(app/"local_setup.py")]
    args = ["--state", str(state)]
    try:
        result = subprocess.run(setup+["ensure-host-pair", "--runtime", str(app)]+args,
                                capture_output=True, check=True, timeout=60)
        pair = json.loads(result.stdout)
        check(pair["available"], "ensure-host-pair")
        client = HostPair(Path(pair["pairDir"]), host=LOOP)
        report("pair", port=client.port)
        exercise(client, service)
    finally:
        subprocess.run(setup+["stop-host-pair"]+args, check=True, capture_output=True, timeout=30)
        check(not (state/"host-pair-daemon.json").exists(), "host pair close")


def main():
    guest = Path.home().resolve()
    check(os.name == "nt" and os.environ.get("RUNNER_ENVIRONMENT") == "github-hosted"
          and os.environ.get("GITHUB_REPOSITORY") == "Frrrrred/SCIAuto", "hosted runner only")
    check(len(sys.argv) == 3, "usage: cc_real.py <installed app> <cc-switch.exe>")
    app, cc = (Path(x).resolve(strict=True) for x in sys.argv[1:])
    check(cc.name.lower() == "cc-switch.exe" and cc.is_file(), "CC Switch executable")
    check(not any(k.startswith("SCIAUTO_CC_SWITCH") for k in os.environ), "no override")
    home, state = guest/".cc-switch", guest/"sciauto-r9-cc-fixture"
    marker = state/"fixture.json"
    wheel = app/json.loads((app/"components.json").read_bytes())["wheel"]
    check(wheel.is_file() and wheel.parent == app, "installed wheel")
    sys.path.insert(0, str(wheel))
    # Re-entry only for this exact isolated fixture, never an existing CC Switch profile.
    prior = None
    if home.exists():
        check(marker.is_file() and home.resolve() == home and state.resolve() == state, "existing profile")
        prior = json.loads(marker.read_bytes())
        check(prior["exe"] == str(cc) and prior["test"] == LABEL, "unrelated fixture")
    else:
        state.mkdir()
    with ThreadingHTTPServer((LOOP, prior["port"] if prior else 0), Upstream) as service:
        service.posts = []
        process = None
        if not prior:
            with socket.socket() as candidate:
                candidate.bind((LOOP, 0))
                listen = candidate.getsockname()[1]
            seed(home, service.server_port, listen)
            info = subprocess.STARTUPINFO()
            info.dwFlags |= subprocess.STARTF_USESHOWWINDOW
            info.wShowWindow = subprocess.SW_HIDE
            process = subprocess.Popen([str(cc)], cwd=cc.parent, startupinfo=info,
                                       stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
            pid = process.pid
            marker.write_text(json.dumps(dict(exe=str(cc), test=LABEL, port=service.server_port, pid=pid, listen=listen)), "utf8")
        else:
            pid = prior["pid"]
        report("cc-start", pid=pid, upstream=service.server_port, resume=bool(prior))
        Thread(target=service.serve_forever, daemon=True).start()
        try:
            service.cc_port = wait_for_cc(home, pid, process)
            check(service.cc_port == (prior["listen"] if prior else listen), "non-default proxy port")
            check_pair(app, state, service)
        finally:
            service.shutdown()
        report("PASS", real_cc=True, upstream="synthetic", cc_pid=pid, pair_stopped=True)


if __name__ == "__main__":
    try:
        main()
    except Exception as error:
        import traceback
        frame = traceback.extract_tb(error.__traceback__)[-1]
        report("FAIL", kind=type(error).__name__, phase=frame.name, line=frame.lineno,
               reason=str(error) if type(error) is RuntimeError and frame.filename == __file__ else "")
        raise SystemExit(1)
