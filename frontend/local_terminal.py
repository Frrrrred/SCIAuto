"""Local interactive ConPTY / POSIX PTY lifetime, ordered keyboard input and bounded replay."""
from codecs import getincrementaldecoder
from collections import deque
from contextlib import ExitStack, suppress
import hmac
import json
import os
from pathlib import Path
import secrets
import shutil
import struct
import subprocess
from threading import Lock, Thread
from time import monotonic
from uuid import UUID

import local_office_process as jobs
from workbench.project import Busy

_NO_WINDOW = getattr(subprocess, "CREATE_NO_WINDOW", 0)


def dimensions(cols, rows):
    if type(cols) is not int or type(rows) is not int or not (2 <= cols <= 500 and 1 <= rows <= 300):
        raise ValueError("终端尺寸无效")


def command(cols, rows):
    resources = Path(os.environ.get("SCIAUTO_PTY_RESOURCES") or (Path(os.environ["LOCALAPPDATA"]) / "Programs/@clawsgodesktop/resources"))
    node = resources / "node/node.exe"
    addon = resources / "daemon/node_modules/node-pty"
    if not node.is_file() or not (addon / "package.json").is_file():
        raise FileNotFoundError("本机终端运行组件不可用")
    shell = Path(os.environ["SystemRoot"]) / "System32/cmd.exe"
    return [str(node), str(Path(__file__).with_name("terminal-helper.cjs")), str(addon), str(shell), str(cols), str(rows)]


class Session:
    def __init__(self, cols, rows, program=None, *, environment=None):
        self.reader = None
        self._pty_master = None
        source = os.environ if environment is None else environment
        env = {k: v for k, v in source.items() if k.upper() not in {"NODE_OPTIONS", "NODE_PATH"}}
        self._remote_pipe = False
        env["TERM"] = "xterm-256color"
        with ExitStack() as resources:
            self.job = jobs.new_job(resources)
            if os.name == "nt":
                self._start_helper(resources, cols, rows, program, env)
            else:
                self._start_pty(resources, cols, rows, program, env)
            self.input_key = secrets.token_bytes(32)
            self.lock = Lock()
            self.parts = deque()
            self.index = self.size = self.sequence = 0
            self.last_input = None
            self.touched = monotonic()
            reader = Thread(target=self.collect, daemon=True)
            reader.start()
            self.reader = reader
            self.resources = resources.pop_all()

    def _start_helper(self, resources, cols, rows, program, env):
        try:
            launch = command(cols, rows)
        except FileNotFoundError:
            # OpenSSH -tt allocates a PTY on the server even on a standalone Windows install.
            if not program or "-tt" not in program:
                raise
            launch = program
            self._remote_pipe = True
        self.proc = subprocess.Popen(launch, stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                                     stderr=subprocess.STDOUT if self._remote_pipe else subprocess.DEVNULL,
                                     cwd=Path.home(), env=env,
                                     creationflags=_NO_WINDOW)
        resources.callback(self._close_pipes)
        try:
            jobs.checked(jobs.assign(self.job, int(self.proc._handle)))
        except BaseException:
            # The child does not belong to the job yet.
            self.proc.kill()
            self.proc.wait(timeout=4)
            raise
        resources.callback(self._reap, int(self.proc._handle))
        if not self._remote_pipe:
            self.send({"kind": "start", "program": program or [launch[3], "/d", "/q"]})

    def _close_pipes(self):
        # The running reader owns stdout. Closing its buffered stream here can block job cleanup.
        if self.reader is None or not self.reader.is_alive():
            self.proc.stdout.close()
        with suppress(OSError):
            self.proc.stdin.close()

    def _start_pty(self, resources, cols, rows, program, env):
        import fcntl
        import pty
        import termios

        master, slave = pty.openpty()
        self._pty_master = master
        resources.callback(os.close, master)
        try:
            fcntl.ioctl(slave, termios.TIOCSWINSZ, struct.pack("HHHH", rows, cols, 0, 0))
            self.proc = subprocess.Popen(program or [shutil.which("bash") or "/bin/sh"],
                                         stdin=slave, stdout=slave, stderr=slave, cwd=Path.home(),
                                         env=env, start_new_session=True, close_fds=True)
            resources.callback(self._reap, self.proc)
        finally:
            os.close(slave)

    def _reap(self, process):
        try:
            jobs.stop_job(self.job, process)
        finally:
            self.proc.wait(timeout=4)
            if self.reader is not None:
                self.reader.join(timeout=3)

    def _append_chunk(self, value: str):
        with self.lock:
            self.index += 1
            self.parts.append((self.index, value))
            self.size += len(value)
            while self.size > 200000 and len(self.parts) > 1:
                self.size -= len(self.parts.popleft()[1])

    def _pty_text(self, fd):
        decode = getincrementaldecoder("utf-8")(errors="replace").decode
        with suppress(OSError):
            while raw := os.read(fd, 4096):
                yield decode(raw)
        yield decode(b"", final=True)

    def collect(self):
        if self._remote_pipe:
            with self.proc.stdout as stream:
                for text in self._pty_text(stream.fileno()):
                    if text:
                        self._append_chunk(text)
        elif os.name == "nt":
            with self.proc.stdout as stream:
                for line in stream:
                    self._append_chunk(json.loads(line))
        else:
            for text in self._pty_text(self._pty_master):
                if text:
                    self._append_chunk(text)

    def output(self, cursor):
        with self.lock:
            if type(cursor) is not int or not 0 <= cursor <= self.index:
                raise ValueError("终端输出位置无效")
            self.touched = monotonic()
            return {"cursor": self.index, "text": "".join(s for i, s in self.parts if i > cursor),
                    "truncated": bool(self.parts and cursor + 1 < self.parts[0][0]), "closed": not self.reader.is_alive()}

    def send(self, data):
        if os.name != "nt":
            if self._pty_master is None:
                return
            kind = data.get("kind")
            if kind == "input":
                pending = memoryview(data["text"].encode("utf-8"))
                while pending:
                    written = os.write(self._pty_master, pending)
                    if not written:
                        raise BrokenPipeError("终端输入未写入")
                    pending = pending[written:]
            elif kind == "resize":
                import fcntl
                import termios

                winsz = struct.pack("HHHH", int(data["rows"]), int(data["cols"]), 0, 0)
                with suppress(OSError):
                    fcntl.ioctl(self._pty_master, termios.TIOCSWINSZ, winsz)
            self.touched = monotonic()
            return
        if self._remote_pipe:
            if data.get("kind") != "input":
                return
            self.proc.stdin.write(data["text"].encode("utf-8"))
        else:
            self.proc.stdin.write((json.dumps(data) + "\n").encode())
        self.proc.stdin.flush()
        self.touched = monotonic()

    def input(self, sequence, text):
        if type(sequence) is not int or not isinstance(text, str) or not 0 < len(text) <= 8192:
            raise ValueError("终端输入无效")
        with self.lock:
            signature = hmac.digest(self.input_key, text.encode("utf8"), "sha256")
            if sequence == self.sequence and signature == self.last_input:
                return {"sequence": sequence}
            if sequence != self.sequence + 1:
                raise Busy("终端输入次序已改变")
            self.send({"kind": "input", "text": text})
            self.sequence, self.last_input = sequence, signature
            return {"sequence": sequence}

    def stop(self):
        self.resources.close()


class Terminals:
    def __init__(self):
        self.lock = Lock()
        self.sessions = {}
        self.connections = {}
        self.number = 0
        self.shutdown = False

    def _new(self, cols, rows, intent=None, factory=None):
        dimensions(cols, rows)
        if self.shutdown or len(self.sessions) >= 4:
            raise Busy("终端不可用或窗口已达上限")
        session = (factory or Session)(cols, rows)
        self.number += 1
        session.number = self.number
        session.intent = intent
        session.connection = None
        key = secrets.token_urlsafe(24)
        self.sessions[key] = session
        return key

    def open(self, cols, rows):
        with self.lock:
            return {"session": self._new(cols, rows)}

    def create(self, intent, cols, rows, *, factory=None):
        if not isinstance(intent, str) or UUID(hex=intent).hex != intent:
            raise ValueError("终端创建标识无效")
        with self.lock:
            for key, session in self.sessions.items():
                if session.intent == intent:
                    return {"session": key}
            return {"session": self._new(cols, rows, intent, factory)}

    def inventory(self):
        with self.lock:
            return self._listing()

    def _listing(self):
        return {"sessions": [{"id": key, "number": s.number} for key, s in self.sessions.items()]}

    def workspace(self, cols, rows):
        with self.lock:
            if not self.number:
                self._new(cols, rows, "initial")
            return self._listing()

    def reorder(self, key, after):
        with self.lock:
            if key == after:
                raise ValueError("终端不能排在自身之后")
            if key not in self.sessions or (after is not None and after not in self.sessions):
                raise KeyError("终端列表已改变")
            order = [item for item in self.sessions if item != key]
            position = 0 if after is None else order.index(after) + 1
            order.insert(position, key)
            self.sessions = {item: self.sessions[item] for item in order}
            return self._listing()

    def attach(self, key):
        with self.lock:
            session = self.sessions[key]
            self.connections.pop(session.connection, None)
            session.connection = secrets.token_urlsafe(24)
            self.connections[session.connection] = session
            return {"connection": session.connection, "sequence": session.sequence}

    def detach(self, connection):
        with self.lock:
            self.connections.pop(connection, None)
        return {"detached": True}

    def _channel(self, key):
        if key in self.connections:
            return self.connections[key]
        session = self.sessions[key]
        if session.connection is not None:
            raise KeyError("终端连接已变更")
        return session

    def read(self, key, cursor):
        with self.lock:
            return self._channel(key).output(cursor)

    def write(self, key, sequence, text):
        with self.lock:
            return self._channel(key).input(sequence, text)

    def resize(self, key, cols, rows):
        dimensions(cols, rows)
        with self.lock:
            session = self._channel(key)
            with session.lock:
                if session.reader.is_alive() and session.proc.poll() is None:
                    session.send({"kind": "resize", "cols": cols, "rows": rows})
        return {"cols": cols, "rows": rows}

    def close(self, key):
        with self.lock:
            session = self.sessions.pop(key, None)
            if session:
                self.connections.pop(session.connection, None)
        if session:
            session.stop()
        return {"closed": True}

    def close_all(self):
        with self.lock:
            self.shutdown = True
            sessions = list(self.sessions.values())
            self.sessions.clear()
            self.connections.clear()
        with ExitStack() as closing:
            for session in reversed(sessions):
                closing.callback(session.stop)
