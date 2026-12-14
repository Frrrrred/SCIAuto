"""Entry of the frozen test image. stdout carries only bounded public facts."""
import json
import os
import sys
import threading
from dataclasses import asdict

from sciauto.messages import LocalMessages, TARGET_MODEL, qualify_echo
from sciauto.route_policy import eligible_local_gateway
from sciauto.windows_manager import WindowsManager


def send(value):
    print(json.dumps(value, ensure_ascii=True), flush=True)


def command():
    line = sys.stdin.buffer.readline(2049)
    if len(line) > 2048 or not line.endswith(b"\n"):
        raise PermissionError("control channel closed")
    return json.loads(line)


def offline():
    import io
    import unittest
    executed = []
    class TraceResult(unittest.TextTestResult):
        def startTest(self, test):
            executed.append(test.id())
            super().startTest(test)
    suite = unittest.TestSuite()
    for name in ("test_messages", "test_transport", "test_qualification"):
        suite.addTests(unittest.defaultTestLoader.loadTestsFromName(name))
    result = unittest.TextTestRunner(stream=io.StringIO(), resultclass=TraceResult).run(suite)
    send({"event": "offline", "ok": result.wasSuccessful() and not result.skipped, "cases": result.testsRun,
          "executed": sorted(executed), "failures": [x.id() for x, _ in result.errors + result.failures + result.skipped]})


def run(scope=None):
    config = command()
    if config == {"mode": "offline"}:
        offline()
        return
    if scope is None or config != {"mode": "live"}:
        raise PermissionError("this caller has no matching live grant")

    def grant():
        send({"event": "check-grant"})
        if command() != {"grant": True} or os.path.exists(scope["revoke"]):
            raise PermissionError("model grant withdrawn")

    with WindowsManager(scope["manager"], scope["sha256"], scope["port"]) as owner:
        # One exclusive claim across candidate rebuilds and observer receipt names for this approval.
        if not eligible_local_gateway(owner, TARGET_MODEL):
            raise PermissionError("manager does not satisfy the local model route policy")
        grant()
        with open(scope["claim"], "x", encoding="ascii") as marker:
            marker.write(str(os.getpid()) + "\n")
            marker.flush()
            os.fsync(marker.fileno())
        run_echo(owner, grant)


def run_echo(owner, grant):
    receipts = []
    try:
        service = LocalMessages(owner, grant)
        result = qualify_echo(service, receipts)
    except Exception as error:
        unknown = any(r.write_attempted and not (r.http_complete and r.message_complete) for r in receipts)
        facts = {"event": "challenge", "ok": False, "error_class": type(error).__name__,
                 "unknown": unknown, "rounds": [asdict(r) for r in receipts]}
        send(facts)
        if unknown:
            inspect_unknown(owner, facts)
        return
    send({"event": "challenge", "ok": True, "result": result, "rounds": [asdict(r) for r in receipts]})


def inspect_unknown(owner, facts):
    # Read-only reconciliation on the original process. Inspecting local state cannot prove remote termination.
    while True:
        try:
            request = command()
        except (OSError, PermissionError):
            # Loss of the observer must not turn an unresolved request into normal retirement.
            threading.Event().wait()
        if request == {"inspect": True}:
            send({"event": "unknown-status", "pid": os.getpid(), "manager_pid": owner.pid,
                  "manager_handle_held": bool(owner.handle), "rounds": facts["rounds"]})
