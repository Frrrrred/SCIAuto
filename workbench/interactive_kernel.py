"""One attached, offline Jupyter container per active project Notebook."""
import json
import queue
import subprocess
import threading
import time
from pathlib import Path
from uuid import uuid4

from . import execution_policy
from .column_notebook import create_container, resolve_notebook_runtime
from .plot_data import ContainerUnavailable, DataError

DRIVER = Path(__file__).with_name("notebook_bridge.py")
LIMIT = 32 * 1024 * 1024


def docker(*args, cli=None):
    eff_cli = list(cli or resolve_notebook_runtime()["cli"])
    try:
        result = subprocess.run([*eff_cli, *args], capture_output=True, timeout=20)
    except (OSError, subprocess.TimeoutExpired) as error:
        raise DataError("Docker 内核控制超时或不可用") from error
    if result.returncode:
        raise DataError("Docker 未确认工程内核操作")


def remove_container(identity, cli=None):
    eff_cli = list(cli or resolve_notebook_runtime()["cli"])
    try:
        if cli is not None:
            docker("rm", "-f", identity, cli=eff_cli)
        else:
            docker("rm", "-f", identity)
    except DataError:
        # An exited --rm container may already be gone. Confirm against the same daemon.
        check = subprocess.run([*eff_cli, "ps", "-aq", "--no-trunc", "--filter", "id=" + identity],
                               capture_output=True, timeout=20)
        if check.returncode or check.stdout.strip():
            raise


def security_epoch(root):
    """Invalidate retained execution state at every blind-lock policy transition."""
    import sqlite3
    from contextlib import closing
    db_path = Path(root) / ".sciauto" / "provenance.sqlite3"
    version = execution_policy.generation(execution_policy.directory(root))
    if not db_path.exists():
        return version, ()
    with closing(sqlite3.connect(db_path.as_uri()+"?mode=ro", uri=True)) as db:
        return version, tuple(db.execute("SELECT path,locked,updated_ms FROM blind_locks ORDER BY path"))


class Kernel:
    def __init__(self):
        self.epoch = uuid4().hex
        self.security_epoch = None
        self.control = None
        self.marker = None
        self.identity = None
        self.process = None
        self.events = queue.Queue()
        self.executing = threading.Event()

    def bind(self, root, epoch):
        self.control = execution_policy.directory(root)
        self.security_epoch = epoch

    def start(self, guard):
        import tempfile
        from . import runtime_paths

        guard()
        rt = resolve_notebook_runtime()
        self._cli = list(rt["cli"])
        self._host_mode = False
        self._host_workdir = None
        parts = [DRIVER.with_name("notebook_png.py"), DRIVER.with_name("notebook_widget_channel.py"), DRIVER]
        driver_src = "\n".join(p.read_text("utf-8-sig") for p in parts)
        has_blind_locks = bool(self.security_epoch and self.security_epoch[1])
        try:
            self.identity = create_container(driver_src, auto_remove=True, runtime=rt)
        except (OSError, ValueError, DataError) as error:
            if not rt.get("hostFallbackAllowed", True) or has_blind_locks:
                if isinstance(error, FileNotFoundError):
                    raise ContainerUnavailable("未找到 Docker 命令，无法创建笔记本内核") from error
                raise
            self._host_mode = True
            self._host_workdir = tempfile.TemporaryDirectory(prefix="sciauto-nb-host-")
            py_exe = runtime_paths.locate_science_python()
            cflags = getattr(subprocess, "CREATE_NO_WINDOW", 0)
            guard()
            self.process = subprocess.Popen(
                [py_exe, "-I", "-u", "-c", driver_src],
                cwd=self._host_workdir.name,
                stdin=subprocess.PIPE,
                stdout=subprocess.PIPE,
                stderr=subprocess.DEVNULL,
                creationflags=cflags,
            )
        else:
            if self.control is not None:
                self.marker = execution_policy.registration(self.control, self.identity)
                self.marker.touch(exist_ok=False)
            guard()
            try:
                self.process = subprocess.Popen(
                    [*self._cli, "start", "-ai", self.identity],
                    stdin=subprocess.PIPE,
                    stdout=subprocess.PIPE,
                    stderr=subprocess.DEVNULL,
                )
            except FileNotFoundError as error:
                raise ContainerUnavailable("未找到 Docker 命令，无法启动笔记本内核") from error
        threading.Thread(target=self.read, daemon=True).start()
        if self.next(time.monotonic() + 40, guard).get("event") != "ready":
            raise DataError("Notebook 内核未就绪")

    def read(self):
        with self.process.stdout as stream:
            while line := stream.readline(LIMIT + 1):
                if len(line) > LIMIT:
                    break
                self.events.put(line)
        self.events.put(None)

    def next(self, deadline, guard):
        while time.monotonic() < deadline:
            guard()
            try:
                line = self.events.get(timeout=.35)
            except queue.Empty:
                continue
            if line is None:
                raise DataError("Notebook 内核连接已结束，执行未确认")
            return json.loads(line)
        raise DataError("Notebook 内核响应超时，执行未确认")

    def execute(self, code, guard, timeout=None):
        if self.control is not None:
            guard = execution_policy.live_guard(self.control, self.security_epoch[0], guard)
        guard()
        if self.process is None:
            self.start(guard)
        deadline = time.monotonic() + (100 if timeout is None else timeout)
        command = code if timeout is None else {"op":"execute","source":code,"timeout":timeout}
        guard()
        self.process.stdin.write(json.dumps(command).encode("ascii") + b"\n")
        self.process.stdin.flush()
        result = self.next(deadline, guard)
        if result["event"] == "executing":
            self.executing.set()
            result = self.next(deadline, guard)
        if result["event"] != "result":
            raise DataError("Notebook 内核回执无效")
        guard()
        return result

    def interrupt(self):
        if not self.executing.is_set():
            raise DataError("当前单元尚未进入内核运行")
        if getattr(self, "_host_mode", False) and self.process is not None:
            self.process.terminate()
            return
        bound_cli = getattr(self, "_cli", None)
        if bound_cli is not None:
            docker("kill", "--signal=USR1", self.identity, cli=bound_cli)
        else:
            docker("kill", "--signal=USR1", self.identity)

    def close(self):
        self.executing.clear()
        is_host = getattr(self, "_host_mode", False)
        if self.identity is None and not is_host:
            return
        if self.identity is not None:
            bound_cli = getattr(self, "_cli", None)
            if bound_cli is not None:
                remove_container(self.identity, cli=bound_cli)
            else:
                remove_container(self.identity)
            self.identity = None
        self._host_mode = False
        if self.marker is not None:
            self.marker.unlink(missing_ok=True)
            self.marker = None
        if self.process:
            try:
                if self.process.stdin:
                    self.process.stdin.close()
            except (BrokenPipeError, OSError):
                pass
            try:
                self.process.wait(timeout=10)
            except subprocess.TimeoutExpired:
                self.process.kill()
                self.process.wait(timeout=10)
            self.process = None
        host_wd = getattr(self, "_host_workdir", None)
        if host_wd is not None:
            try:
                host_wd.cleanup()
            except OSError:
                pass
            self._host_workdir = None
