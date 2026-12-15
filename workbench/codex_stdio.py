"""A short-lived, isolated Codex stdio session. Never relay raw RPC errors or stderr."""
from collections import deque
from contextlib import contextmanager, suppress
import json
import os
from queue import Empty, Full, Queue
import subprocess
import tempfile
import threading
import time

from .identity import attach_win_job_kill_on_close, terminate_process_tree


class Unavailable(ValueError):
    def __init__(self, status="unsupported"):
        self.status = status
        super().__init__(status)


def _receive(pipe, messages, stop):
    try:
        while not stop.is_set():
            # turn/start can echo the complete inline image inputs.
            line = pipe.readline(32 << 20)
            if not line.endswith(b"\n"):
                break
            value = json.loads(line)
            if not isinstance(value, dict):
                break
            messages.put(value, timeout=2)
    except (Full, OSError, ValueError, RecursionError):
        pass
    finally:
        stop.set()


class Client:
    def __init__(self, proc, cwd, cancelled):
        self.proc, self.cwd, self.cancelled = proc, cwd, cancelled
        self.stop = threading.Event()
        self.queue = Queue(64)
        self.seq = 0
        self.awaiting_tool = False
        self.heartbeat = None
        self.pending = deque()
        self.reader = threading.Thread(target=_receive, args=(proc.stdout, self.queue, self.stop), daemon=True)
        self.reader.start()

    def send(self, message):
        raw = json.dumps(message, ensure_ascii=False, allow_nan=False).encode("utf8")
        try:
            self.proc.stdin.write(raw + b"\n")
            self.proc.stdin.flush()
        except OSError:
            raise Unavailable("unavailable") from None

    def next_message(self, deadline):
        while time.monotonic() < deadline:
            if self.cancelled():
                raise ConnectionAbortedError()
            if self.heartbeat:
                self.heartbeat()
            try:
                msg = self.queue.get(timeout=0.15)
            except Empty:
                if self.stop.is_set() and self.queue.empty():
                    break
                continue
            if msg.get("method") == "item/tool/call":
                self.awaiting_tool = True
                if type(msg.get("id")) not in (int,str):
                    raise Unavailable("invalid_tool")
            elif ("method" in msg and "id" in msg) or msg.get("method") == "model/rerouted":
                raise Unavailable()
            return msg
        raise Unavailable("unavailable")

    def notification(self, deadline):
        return self.pending.popleft() if self.pending else self.next_message(deadline)

    def call(self, method, params, deadline):
        self.seq += 1
        self.send({"id": self.seq, "method": method, "params": params})
        while True:
            msg = self.next_message(deadline)
            if "id" not in msg or "method" in msg:
                if "id" in msg and method != "turn/start":
                    raise Unavailable("invalid_tool")
                if method == "turn/start":
                    if len(self.pending) >= 64:
                        raise Unavailable()
                    self.pending.append(msg)
                continue
            if msg["id"] != self.seq or not isinstance(msg.get("result"), dict):
                raise Unavailable()
            return msg["result"]

    def verify(self, url, deadline):
        self.call("initialize", {
            "clientInfo": {"name":"sciauto", "title":"SCIAuto", "version":"1.0.0"},
            "capabilities": {"experimentalApi":True},
        }, deadline)
        self.send({"method":"initialized"})
        providers = self.call("modelProvider/list", {}, deadline)
        urls = [row.get("baseUrl") for row in providers["data"] if row.get("id") == "openai"]
        if providers.get("defaultProviderId") != "openai" or urls != [url]:
            raise Unavailable("route_mismatch")
        auth = self.call("getAuthStatus", {"includeToken":False, "refreshToken":False}, deadline)
        if auth.get("authMethod") != "chatgpt":
            raise Unavailable("login_required")


@contextmanager
def session(command, env, url, deadline, cancelled=lambda: False):
    with tempfile.TemporaryDirectory(prefix="sciauto-chat-", ignore_cleanup_errors=True) as cwd, subprocess.Popen(
        command, cwd=cwd, env=env, stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
        start_new_session=os.name != "nt", creationflags=getattr(subprocess,"CREATE_NO_WINDOW",0),
    ) as proc:
        job = attach_win_job_kill_on_close(proc)
        client = Client(proc, cwd, cancelled)
        try:
            client.verify(url, deadline)
            yield client
        finally:
            client.stop.set()
            # A client-disconnect response to a pending tool can cause a second model call.
            if not client.awaiting_tool:
                with suppress(OSError, subprocess.TimeoutExpired):
                    proc.stdin.close()
                    proc.wait(timeout=0.65)
            terminate_process_tree(proc, job_ctx=job)
            client.reader.join(timeout=1)
