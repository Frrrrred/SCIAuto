"""Launch an explicitly host-registered stdio server as a request-owned job (Win32 / POSIX)."""
from contextlib import ExitStack
import ctypes
import json
import os
from pathlib import Path
from queue import Queue, Empty
import subprocess
from tempfile import TemporaryDirectory
from threading import Thread

if os.name == "nt":
    import _winapi
    import msvcrt

import local_office_process as process
import local_mcp_stream as wire


def pipe(stack):
    r, w = os.pipe()
    return tuple(stack.enter_context(os.fdopen(fd, mode, buffering=0)) for fd, mode in ((r, "rb"), (w, "wb")))


def startup(stack, streams):
    handles = []
    for stream in streams:
        handle = msvcrt.get_osfhandle(stream.fileno())
        duplicate = _winapi.DuplicateHandle(
            _winapi.GetCurrentProcess(), handle, _winapi.GetCurrentProcess(), 0, True, _winapi.DUPLICATE_SAME_ACCESS
        )
        stack.callback(_winapi.CloseHandle, duplicate)
        handles.append(duplicate)
    si = subprocess.STARTUPINFO(lpAttributeList={"handle_list": handles})
    si.dwFlags |= subprocess.STARTF_USESTDHANDLES
    si.hStdInput, si.hStdOutput, si.hStdError = handles
    return si


def local_executable(command):
    if os.name != "nt":
        # POSIX preserves a double leading slash for implementation-defined
        # network roots. Reject those before any filesystem access.
        return command.anchor == "/" and command.is_file() and os.access(command, os.X_OK)
    if not command.is_absolute() or len(command.drive) != 2 or command.suffix.lower() != ".exe":
        return False
    return ctypes.windll.kernel32.GetDriveTypeW(str(command.anchor)) == 3 and command.is_file()


def launch(stack, config, env):
    command = Path(config["command"])
    if not local_executable(command):
        raise wire.McpFailure("stdio 需要已在主机登记的本地可执行文件绝对路径")
    folder = stack.enter_context(TemporaryDirectory(prefix="sciauto-mcp-"))
    inp, out = pipe(stack)
    reader, writer = pipe(stack)
    job = process.new_job(stack)
    if os.name != "nt":
        proc = subprocess.Popen(
            [str(command), *config.get("args", [])],
            stdin=inp,
            stdout=writer,
            stderr=subprocess.DEVNULL,
            cwd=folder,
            env=env,
            start_new_session=True,
            close_fds=True,
        )
        stack.callback(process.stop_job, job, proc)
        inp.close()
        writer.close()
        return out, reader, proc

    with ExitStack() as child:
        err = child.enter_context(open(os.devnull, "wb"))
        si = startup(child, [inp, writer, err])
        pid = process.launch(stack, job, [str(command), *config.get("args", [])], folder, startup=si, env=env)
    inp.close()
    writer.close()
    return out, reader, pid


def bounded(fn):
    result = Queue(maxsize=1)

    def worker():
        try:
            result.put((True, fn()))
        except Exception as error:
            result.put((False, error))

    thread = Thread(target=worker, daemon=True)
    thread.start()
    try:
        ok, value = result.get(timeout=wire.TIMEOUT)
    except Empty:
        raise TimeoutError() from None
    if not ok:
        raise value
    return value


class Stdio:
    def __init__(self, config, guard, env):
        self.guard = guard
        self.seq = 0
        self.stack = ExitStack()
        try:
            self.out, self.reader, self.pid = launch(self.stack, config, env)
        except BaseException:
            self.stack.close()
            raise

    def exchange(self, method, params=None, notify=False):
        self.guard()
        self.seq += 1
        data = json.dumps(wire.packet(self.seq, method, params, notify)).encode() + b"\n"
        return wire.exchange_io(method, lambda: bounded(lambda: self.roundtrip(data, notify)))

    def roundtrip(self, data, notify):
        self.out.write(data)
        if notify:
            return
        budget = wire.LIMIT
        while budget > 0:
            line = self.reader.readline(budget + 1)
            if not line:
                raise EOFError()
            budget -= len(line)
            if budget < 0:
                break
            message = wire.decode(line)
            if isinstance(message, dict) and "id" in message:
                return wire.reply(message, self.seq)
        raise wire.McpFailure("MCP stdio 响应超过读取上限")

    def close(self):
        with self.stack:
            self.out.close()
            if os.name == "nt":
                _winapi.WaitForSingleObject(self.pid, 350)
            else:
                try:
                    self.pid.wait(timeout=0.35)
                except subprocess.TimeoutExpired:
                    pass
