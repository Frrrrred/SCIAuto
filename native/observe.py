"""Observe one approved P1 process from its original Windows pipes through handle closure."""
import ctypes as ct
from ctypes import wintypes as wt
from contextlib import contextmanager
import hashlib
import json
import os
from pathlib import Path
import subprocess
import sys
from threading import Event, Thread

sys.path.insert(0, str(Path(__file__).resolve().parent))
from build import identity


def load_build(path, digest):
    data = path.read_bytes()
    if hashlib.sha256(data).hexdigest() != digest:
        raise ValueError("qualification build record changed")
    build = json.loads(data)
    if Path(build["entry"]).resolve().parent != path.resolve().parent:
        raise ValueError("unexpected executable location")
    return build


@contextmanager
def hold_image(build):
    kernel = ct.WinDLL("kernel32", use_last_error=True, winmode=0x800)
    kernel.CreateFileW.argtypes = [wt.LPCWSTR, wt.DWORD, wt.DWORD, ct.c_void_p, wt.DWORD, wt.DWORD, wt.HANDLE]
    kernel.CreateFileW.restype = wt.HANDLE
    kernel.CloseHandle.argtypes = [wt.HANDLE]
    entry = Path(build["entry"])
    handle = kernel.CreateFileW(str(entry), 0x80000000, 1, None, 3, 0x00200000, None)
    if handle == wt.HANDLE(-1).value:
        raise ct.WinError(ct.get_last_error())
    try:
        if identity(entry) != build["exe"]:
            raise ValueError("qualification executable changed")
        yield entry
    finally:
        if not kernel.CloseHandle(handle):
            raise ct.WinError(ct.get_last_error())


def record(journal, value):
    journal.write(json.dumps(value, ensure_ascii=True) + "\n")
    journal.flush()
    os.fsync(journal.fileno())


def public_rounds(frame):
    rounds = frame["rounds"]
    if not isinstance(rounds, list) or len(rounds) > 2:
        raise ValueError("unexpected number of rounds")
    flags = ("write_attempted", "http_complete", "message_complete")
    if any(type(item[key]) is not bool for item in rounds for key in flags):
        raise ValueError("non-boolean round receipt")
    return [{key: item[key] for key in flags} for item in rounds]


def public_failure(frame):
    names = ("MessageError", "CompleteReplyMismatch", "ProviderTerminalError", "ServiceResponseError", "CatalogError",
             "PermissionError", "ConnectionError", "OSError", "TimeoutError", "ValueError", "UnicodeDecodeError")
    kind = frame.get("error_class")
    rounds = public_rounds(frame)
    unknown = any(r["write_attempted"] and not (r["http_complete"] and r["message_complete"]) for r in rounds)
    if frame["unknown"] is not unknown:
        raise ValueError("unknown flag does not match round evidence")
    return {"event": "challenge", "ok": False, "unknown": unknown, "rounds": rounds,
            "error_class": kind if kind in names else "OtherError"}


def public_challenge(frame):
    if frame["ok"] is False:
        return public_failure(frame)
    result = {"messages_sent": 2, "tool_calls": 1, "round_tool_counts": [1, 0], "answer_matched": True}
    rounds = public_rounds(frame)
    if frame["ok"] is not True or frame["result"] != result or len(rounds) != 2 or not all(all(r.values()) for r in rounds):
        raise ValueError("incomplete challenge evidence")
    return {"event": "challenge", "ok": True, "result": result, "rounds": rounds}


class Conversation:
    def __init__(self, receipt, process, assets, journal, withdrawn, tests=()):
        self.receipt, self.process, self.assets = receipt, process, assets
        self.journal, self.withdrawn = journal, withdrawn
        self.tests = tests

    def send(self, value):
        self.process.stdin.write((json.dumps(value) + "\n").encode("ascii"))
        self.process.stdin.flush()

    def ready(self, frame):
        if self.receipt["source_ready"] or frame["pid"] != self.process.pid or frame["observer_pid"] != os.getpid():
            raise ValueError("invalid source owner")
        if frame["assets"] != self.assets:
            raise ValueError("invalid source count")
        self.receipt["source_ready"] = True
        self.send({"mode": "withdrawn" if self.receipt.get("supervision_error") else self.receipt["mode"]})

    def grant(self, frame):
        if self.receipt["mode"] != "live" or self.receipt["result"] is not None:
            raise ValueError("unexpected grant check")
        self.receipt["checks"] += 1
        self.send({"grant": not self.receipt.get("supervision_error") and not self.withdrawn.exists()})

    def result(self, frame):
        mode = self.receipt["mode"]
        if self.receipt["result"] is not None or frame["event"] != {"offline": "offline", "live": "challenge"}[mode]:
            raise ValueError("unexpected qualification result")
        public = public_challenge(frame) if mode == "live" else offline_result(frame, self.tests)
        self.receipt["result"] = public
        record(self.journal, public)
        print(json.dumps(public), flush=True)
        if public.get("unknown") is True:
            self.send({"inspect": True})

    def inspect(self, frame):
        if (self.receipt["result"] or {}).get("unknown") is not True or frame["pid"] != self.process.pid:
            raise ValueError("unexpected reconciliation")
        facts = {"event": "unknown-status", "pid": self.process.pid, "manager_handle_held": frame["manager_handle_held"] is True,
                 "manager_pid": int(frame["manager_pid"]), "rounds": public_rounds(frame)}
        record(self.journal, facts)
        print(json.dumps(facts), flush=True)

    def release(self, frame):
        if self.receipt["result"] is None or self.receipt["source_released"] or frame["retained"] != 0:
            raise ValueError("invalid source release")
        self.receipt["source_released"] = True

    def process_frame(self, line):
        dispatch = {"check-grant": self.grant, "offline": self.result, "challenge": self.result,
                    "unknown-status": self.inspect, "source-released": self.release}
        if len(line) > 4096:
            raise ValueError("public frame is too long")
        frame = json.loads(line)
        if frame["event"] == "source-ready":
            self.ready(frame)
        elif self.receipt["source_ready"] and not self.receipt["source_released"]:
            dispatch[frame["event"]](frame)
        else:
            raise ValueError("qualification frame out of order")

    def consume(self):
        for line in self.process.stdout:
            try:
                self.process_frame(line)
            except (OSError, ValueError, KeyError, TypeError):
                self.receipt["supervision_error"] = True
                if not self.receipt["source_ready"]:
                    self.process.stdin.close()


def offline_result(frame, expected):
    executed = frame.get("executed")
    matched = bool(expected) and executed == expected and frame.get("cases") == len(expected)
    passed = matched and frame.get("ok") is True and frame.get("failures") == []
    return {"event": "offline", "ok": passed, "cases": len(expected) if matched else 0,
            "executed": expected if matched else [], "failures": [key for key in expected if key in frame.get("failures", [])]}


def observe_process(entry, build, receipt, journal, path):
    env = {"SystemRoot": os.environ["SystemRoot"], "TEMP": str(path.parent), "TMP": str(path.parent)}
    process = subprocess.Popen([str(entry), "--qualification", str(os.getpid())], cwd=entry.parent, env=env,
                               stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                               creationflags=subprocess.CREATE_NO_WINDOW)
    try:
        record(journal, {"event": "process-start", "pid": process.pid})
    except OSError:
        receipt["supervision_error"] = True
    stderr = []
    def drain():
        data = process.stderr.read()
        stderr.append(len(data))
        if data and receipt["mode"] == "offline":
            print(data[:3000].decode(errors="replace"), file=sys.stderr)
    reader = Thread(target=drain)
    reader.start()
    grant = build.get("test_grant")
    withdrawn = Path(grant["scope"]["revoke"]) if grant else path.with_suffix(".revoked")
    dialogue = Conversation(receipt, process, len(build["assets"]), journal, withdrawn, build["offline_tests"])
    try:
        dialogue.consume()
    except OSError:
        receipt["supervision_error"] = True
    if receipt["mode"] == "live" and receipt["checks"] and not known_end(receipt):
        print(json.dumps({"event": "owner-retained", "pid": process.pid, "checks": receipt["checks"]}), flush=True)
        Event().wait()  # The original controller and held sources remain available for owner reconciliation.
    process.stdin.close()
    process.stdout.close()
    code = process.wait()
    reader.join()
    process.stderr.close()
    process._handle.Close()
    receipt.update(pid=process.pid, exit=code, stdout_eof=True, stderr_eof=True,
                   stderr_bytes=stderr[0], process_handle_closed=True)


def known_end(receipt):
    result = receipt.get("result")
    return result is not None and result.get("unknown") is not True


def run(build_file, digest, config, receipt_path):
    build = load_build(build_file, digest)
    receipt = {"mode": config["mode"], "build_sha256": digest, "entry_sha256": build["exe"]["sha256"],
               "source_ready": False, "source_released": False, "checks": 0, "result": None}
    with receipt_path.open("x", encoding="utf-8") as journal:
        with hold_image(build) as entry:
            record(journal, {"event": "observer-start", "mode": config["mode"], "build_sha256": digest})
            observe_process(entry, build, receipt, journal, receipt_path)
        receipt["entry_handle_closed"] = True
        receipt["ok"] = bool(receipt["result"] and receipt["result"]["ok"] and receipt["source_released"]
                             and not receipt.get("supervision_error") and receipt["exit"] == 0 and receipt["stderr_bytes"] == 0)
        record(journal, {"event": "observer-end", **receipt})
    return receipt["ok"]


if __name__ == "__main__":
    import argparse
    parser = argparse.ArgumentParser(description="Run an offline observation of an existing frozen build")
    parser.add_argument("mode", choices=("offline",))
    parser.add_argument("--build", type=Path, required=True)
    parser.add_argument("--build-sha256", required=True)
    parser.add_argument("--receipt", type=Path, required=True)
    args = parser.parse_args()
    raise SystemExit(0 if run(args.build, args.build_sha256, {"mode": args.mode}, args.receipt) else 1)
