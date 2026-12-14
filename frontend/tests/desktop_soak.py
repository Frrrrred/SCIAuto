"""Windows only. Run python -B -m frontend.tests.desktop_soak --seconds 3600.
Uses the installed .NET compiler, WebView2, Windows counters and an isolated temporary library.
"""
import argparse
from collections import Counter
from concurrent.futures import ThreadPoolExecutor
from http.client import HTTPConnection
from itertools import groupby
from statistics import median
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
from threading import Lock, Thread
import threading
import time
from types import SimpleNamespace
from unittest.mock import Mock, patch

from ._paths import REPO_ROOT
from local_assets import open_shell_files
from local_backend import Library
from local_server import WorkbenchHandler, server_for
from sciauto.messages import TARGET_MODEL
from workbench.models import Catalogue, Endpoint, PublishedModel

WORKSPACES = ("/skills", "/lab", "/manuscript", "/settings", "/agents", "/images",
              "/hosts", "/mission-control", "/")


PROFILE_COUNTERS = ("before", "used", "documents", "nodes", "listeners")
HEAP_TAIL = 16
FIRST_PROFILE = 4


def _validate_counters(rows):
    if any(type(r.get(key)) is not int or r[key] < 0 for r in rows for key in PROFILE_COUNTERS):
        raise ValueError("Missing or invalid WebView counters")


def _profile_pass(rows):
    if [r.get("path") for r in rows] != list(WORKSPACES):
        raise ValueError("Missing or out-of-order workspace profile")
    _validate_counters(rows)
    return {r["path"]: r for r in rows}


def page_deltas(passes):
    if len(passes) != 2:
        raise ValueError("Expected initial and final workspace profiles")
    early, late = map(_profile_pass, passes)
    return {path: {k: late[path][k] - early[path][k] for k in PROFILE_COUNTERS} for path in WORKSPACES}


def heap_tail(status):
    """Compare post-GC measurements on the same workspace, once per completed cycle."""
    rows, n = status.get("heapTail"), status["cycles"]
    start = max(FIRST_PROFILE, n - HEAP_TAIL + 1)
    if n <= FIRST_PROFILE or not isinstance(rows, list) or len(rows) != n - start + 1:
        raise ValueError("Incomplete post-warmup heap history")
    for i, row in enumerate(rows, start):
        if (not isinstance(row, dict) or row.get("path") != "/" or
                type(row.get("cycle")) is not int or row["cycle"] != i):
            raise ValueError("Out-of-order heap sample or wrong workspace")
    _validate_counters(rows)
    first, last = map(_profile_pass, status["profiles"])
    for row, point in ((rows[0], first["/"] if start == FIRST_PROFILE else None), (rows[-1], last["/"])):
        if point and any(row[k] != point[k] for k in PROFILE_COUNTERS):
            raise ValueError("Heap sample disagrees with page profile")
    return rows


def build(root, seconds, profile_pages=False):
    compiler = Path(os.environ["WINDIR"]) / "Microsoft.NET/Framework64/v4.0.30319/csc.exe"
    for dll in (REPO_ROOT / "third_party/webview2").glob("*.dll"):
        shutil.copyfile(dll, root / dll.name)
    exe = root / "DesktopSoak.exe"
    from release.desktop.windows_package import desktop_dependencies
    refs = ["System.Core.dll", "System.Drawing.dll", "System.Windows.Forms.dll", "System.Web.Extensions.dll"]
    subprocess.run([compiler, "/nologo", "/platform:x64", "/codepage:65001", "/main:DesktopSoak", "/out:" + str(exe),
                    *["/r:" + ref for ref in refs], *["/r:" + str(dll) for dll in root.glob("Microsoft.*.dll")],
                    *desktop_dependencies(), REPO_ROOT / "release/desktop/Desktop.cs", REPO_ROOT / "release/tests/DesktopSoak.cs"], check=True)
    script = Path(__file__).with_name("desktop_cycle.js").read_text(encoding="utf8")
    script = script.replace("__WORKSPACES__", json.dumps(WORKSPACES)).replace("__PROFILE_PAGES__", json.dumps(profile_pages))
    script = script.replace("__HEAP_TAIL__", str(HEAP_TAIL)).replace("__FIRST_PROFILE__", str(FIRST_PROFILE))
    (root / "cycle.js").write_text(script.replace("__DURATION_MS__", str(seconds * 1000)), encoding="utf8")
    for path, contents in open_shell_files().items():
        target = root / "site" / path
        target.parent.mkdir(exist_ok=True, parents=True)
        target.write_bytes(contents)
    return exe


def rpc(server, url, action, **payload):
    origin, token = url.split("/#")
    conn = HTTPConnection(*server.server_address, timeout=12)
    try:
        conn.request("POST", "/local/" + action, json.dumps(payload),
                     {"Content-Type": "application/json", "Authorization": "Bearer " + token, "Origin": origin})
        reply = conn.getresponse()
        result = json.loads(reply.read())
        if reply.status != 200:
            raise RuntimeError((action, reply.status))
        return result
    finally:
        conn.close()


LIMITS = dict(host_handles=32, window_handles=48, threads=12, host_mib=64, window_mib=64, webview_mib=192)


def _growth(first, last):
    keys = [*LIMITS, "host_private_mib", "window_private_mib", "webview_private_mib"]
    return {k: median(s[k] for s in last) - median(s[k] for s in first)
            for k in keys if all(k in s for s in first + last)}


def _component_periods(samples):
    def state(row):
        return row.get("ime_modules"), row.get("text_input"), row.get("ui_automation")

    previous = None
    for key, rows in groupby(samples, state):
        period = list(rows)
        first = period[0]
        if previous is not None:
            print("component change at", first["seconds"], state(previous), "->", key,
                  "handle change", first["window_handles"] - previous["window_handles"])
        previous = period[-1]
        yield period


def _process_roles(lines):
    roles = {}
    for line in lines:
        prefix, pid, birth, role = line.split()
        key = int(pid), int(birth)
        if prefix != "process" or roles.setdefault(key, role) != role:
            raise ValueError("Invalid or conflicting WebView process role")
    return roles


def _role_bytes(sample, roles):
    totals = Counter()
    for proc in sample["children"]:
        role = roles.get((proc["pid"], proc["birth"]), "Unknown")
        totals[role] += proc["private"]
    return totals


def role_usage(samples, lines, warmup):
    """Sum simultaneous private bytes per role before comparing the two sample windows."""
    roles = _process_roles(lines)
    window = [row for row in samples if row["seconds"] >= warmup]
    if len(window) < 8:
        return {}
    rows = [_role_bytes(s, roles) for s in window[:4] + window[-4:]]
    report = {}
    for role in sorted(set().union(*rows)):
        first, last = (median(row[role] for row in part) / 2**20 for part in (rows[:4], rows[-4:]))
        report[role] = dict(firstMiB=round(first, 3), lastMiB=round(last, 3), deltaMiB=round(last-first, 3))
    return report


def check_resources(samples, warmup):
    window = [row for row in samples if row["seconds"] >= warmup]
    if len(window) < 8:
        raise RuntimeError("Insufficient independent resource samples")
    if warmup > 30:
        print("early-to-final median delta", _growth(samples[3:7], window[-4:]))
    delta = _growth(window[:4], window[-4:])
    print("warm-to-final median delta", delta, "baseline begins at", window[0]["seconds"])
    exceeded = {key for key, limit in LIMITS.items() if delta[key] > limit}
    # Keep the whole-run gate, even when a component appeared or disappeared.
    for period in _component_periods(samples):
        steady = [row for row in period if row["seconds"] >= warmup]
        if len(steady) >= 8 and len(steady) < len(window):
            change = _growth(steady[:4], steady[-4:])
            print("same components", steady[0]["seconds"], "to", steady[-1]["seconds"], change)
            exceeded.update(key for key, limit in LIMITS.items() if change[key] > limit)
    if exceeded:
        raise RuntimeError("Resource growth exceeds test limits: " + ", ".join(sorted(exceeded)))


def fixture_library(root):
    lib = Library(root / "projects", [], Endpoint(str(root / "fixture.exe"), "b"*64, 15721))
    model = PublishedModel(TARGET_MODEL, "Test model")
    lib.manager = SimpleNamespace(catalogue=lambda ep: Catalogue(ep, (45, 3), (model,)))
    return lib


def run(root, seconds, warmup, profile_pages=False):
    from . import win_metrics
    exe = build(root, seconds, profile_pages)
    lib = fixture_library(root)
    pid = lib.create("Soak")["id"]
    cid = lib.new_chat(pid)["id"]
    lib.choose(pid, cid, lib.models(pid, cid)["version"], TARGET_MODEL)
    server, url = server_for(root / "site", lib)
    counts = Counter()
    count_lock = Lock()
    class MeteredHandler(WorkbenchHandler):
        def send_response(self, code, message=None):
            with count_lock:
                counts[(self.path.split("?")[0], code)] += 1
            return super().send_response(code, message)
    from functools import partial
    server.RequestHandlerClass = partial(MeteredHandler, **server.RequestHandlerClass.keywords)
    server.handle_error = Mock(wraps=server.handle_error)
    worker = Thread(target=server.serve_forever, kwargs={"poll_interval": .05})
    worker.start()
    started = time.monotonic()
    samples = []
    children = set()
    title = ""
    try:
        with subprocess.Popen([exe], stdin=subprocess.PIPE, stdout=subprocess.PIPE, text=True,
                              encoding="utf8", creationflags=subprocess.CREATE_NO_WINDOW) as app, ThreadPoolExecutor(1) as pool:
            read = pool.submit(app.communicate, input=url+"\n", timeout=seconds+75)
            try:
                while not read.done():
                    elapsed = round(time.monotonic() - started, 1)
                    title = "soak-" + str(len(samples))
                    rpc(server, url, "edit-task", project=pid, chat=cid, title=title, pinned=True)
                    item = rpc(server, url, "navigation", query=title)["tasks"]
                    if len(item) != 1 or item[0]["id"] != cid or item[0]["title"] != title:
                        raise RuntimeError("Read-after-write mismatch")
                    try:
                        metrics, renderers = win_metrics.sample(app.pid)
                        children.update(renderers)
                        row = dict(seconds=elapsed, **metrics)
                        samples.append(row)
                        print(json.dumps(row), flush=True)
                    except ProcessLookupError:
                        if app.poll() is None:
                            raise
                    try:
                        read.result(timeout=10)
                    except TimeoutError:
                        if read.done():
                            raise
                lines = read.result()[0].splitlines()
            finally:
                if app.poll() is None:
                    app.kill()
            status = json.loads(lines[-1]) if lines else {}
            roles = list(dict.fromkeys(lines[:-1]))
            print("process identities", json.dumps(roles), flush=True)
            print("private by role", json.dumps(role_usage(samples, roles, warmup)), flush=True)
            print("webview", status, "samples", len(samples), flush=True)
            if profile_pages and status.get("done"):
                print("retained deltas", json.dumps(page_deltas(status.get("profiles", []))), flush=True)
                print("post-GC home samples", json.dumps(heap_tail(status)), flush=True)
            if (app.returncode or not status.get("done") or status.get("errors") != 0 or
                    not status.get("cycles") or status.get("guides") != status["cycles"] or
                    status.get("verifiedNotes") != status["cycles"] or
                    status["steps"] != len(WORKSPACES) * status["cycles"]):
                raise RuntimeError("Native desktop cycle failed")
    finally:
        server.shutdown()
        server.server_close()
        worker.join(10)
        print("responses", sum(counts.values()), "endpoints", len(counts), "errors",
              [(path, code, n) for (path,code),n in counts.items() if code >= 400][:16], flush=True)
    if server.handle_error.called:
        raise RuntimeError("Unhandled server worker error")
    if any(code >= 400 for _, code in counts):
        raise RuntimeError("Local server returned an error")
    if any(path in {"/local/send-turn", "/local/send", "/local/start-home-turn"} for path, _ in counts):
        raise RuntimeError("Onboarding sent a message")
    # One initial overview, one visit and possible event refresh per cycle, plus fixture edits.
    snapshots = counts[("/local/mission-control", 200)]
    budget = 1 + 2 * status["cycles"] + counts[("/local/edit-task", 200)]
    print("mission snapshots, upper limit", snapshots, budget)
    if not status["cycles"] <= snapshots <= budget:
        raise RuntimeError("Missing or excessive mission-control requests")
    for action in ("open", "conversation", "models", "lab-resources", "navigation", "edit-task",
                   "terminal-attach", "terminal-read", "terminal-detach"):
        if not counts[("/local/" + action, 200)]:
            raise RuntimeError("Missing workbench request: " + action)
    leases, reads, releases = (counts[("/local/terminal-" + op, 200)] for op in ("attach", "read", "detach"))
    print("terminal connections, reads, releases", leases, reads, releases, flush=True)
    if leases != releases:
        raise RuntimeError("Terminal connections were not balanced")
    if worker.is_alive() or server.active_requests or server._automation_scheduler.is_alive():
        raise RuntimeError("Server work survived shutdown")
    if win_metrics.survivors(children, timeout=10):
        raise RuntimeError("WebView children survived shutdown")
    print("exited child processes", len(children))
    reopened = Library(lib.root, [])
    if reopened.open(pid)["chats"][0]["title"] != title:
        raise RuntimeError("Last write missing after reopen")
    notes = reopened.reading_history(pid, cid)["memos"]
    if len(notes) != 1 or notes[0]["value"] != "Desktop lifecycle memo":
        raise RuntimeError("Missing or duplicate memo after reopen")
    if reopened.conversation(pid, cid)["messages"]:
        raise RuntimeError("Unexpected message history after onboarding")
    print("last write recovered after shutdown")
    if seconds >= 120:
        check_resources(samples, warmup)
    else:
        print("smoke test only, no resource verdict")
    print("shutdown and persistence OK", round(time.monotonic() - started, 1), "seconds")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--seconds", type=int, default=3600)
    parser.add_argument("--warmup-seconds", type=int, default=30, help="Start of baseline within total duration")
    parser.add_argument("--profile-pages", action="store_true",
                        help="Collect post-GC counters for the initial and final passes, and a bounded history on the home page.")
    options = parser.parse_args()
    seconds, warmup = options.seconds, options.warmup_seconds
    if warmup < 0 or (seconds >= 120 and warmup > seconds - 90):
        parser.error("Allow at least 90 seconds of sampling after warmup")
    if seconds <= 0 or sys.platform != "win32":
        parser.error("Use a positive duration on Windows")
    def local_only(event, args):
        if event == "socket.connect" and isinstance(args[1], tuple) and args[1][0] not in ("127.0.0.1", "::1"):
            raise PermissionError("Desktop tests use loopback only")
    sys.addaudithook(local_only)
    with tempfile.TemporaryDirectory(prefix="sciauto-desktop-") as tmp:
        with patch.dict(os.environ, SCIAUTO_BIND_HOST="127.0.0.1", SCIAUTO_UI_MODE="open"), \
                patch.object(threading, "excepthook", wraps=threading.excepthook) as thread_failure:
            run(Path(tmp), seconds, warmup, options.profile_pages)
            if thread_failure.called:
                raise RuntimeError("Unhandled desktop thread error")
