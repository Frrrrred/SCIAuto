"""Coordinate an installed SCIAuto desktop within one Windows/POSIX login session."""
from contextlib import ExitStack, contextmanager
import ctypes as ct
import hashlib
import json
import os
from pathlib import Path
import subprocess
import tempfile
from threading import Event, Thread
import time

from workbench.identity import checked, close_handle, current_process, current_sid, function, kernel

if os.name == "nt":
    from ctypes import wintypes as wt
    create_mutex = function(kernel, "CreateMutexW", [ct.c_void_p, wt.BOOL, wt.LPCWSTR], wt.HANDLE)
    release_mutex = function(kernel, "ReleaseMutex", [wt.HANDLE])
    create_event = function(kernel, "CreateEventW", [ct.c_void_p, wt.BOOL, wt.BOOL, wt.LPCWSTR], wt.HANDLE)
    set_event = function(kernel, "SetEvent", [wt.HANDLE])
    wait_object = function(kernel, "WaitForSingleObject", [wt.HANDLE, wt.DWORD], wt.DWORD)
else:
    wt = None
    import fcntl as _fcntl


def acquired(handle, timeout):
    code = wait_object(handle, timeout)
    if code == 0x102:
        return False
    if code not in (0, 0x80):
        raise ct.WinError(ct.get_last_error())
    return True


@contextmanager
def mutex(name, timeout):
    if os.name != "nt":
        safe = hashlib.sha256(name.encode("utf-8")).hexdigest()[:32]
        lock_file = Path(tempfile.gettempdir()) / f".sciauto-mutex-{safe}.lock"
        fd = os.open(lock_file, os.O_RDWR | os.O_CREAT, 0o600)
        owner = False
        deadline = time.monotonic() + (max(0, timeout) / 1000.0)
        try:
            while True:
                try:
                    _fcntl.flock(fd, _fcntl.LOCK_EX | _fcntl.LOCK_NB)
                    owner = True
                    break
                except OSError:
                    if time.monotonic() >= deadline:
                        break
                    time.sleep(0.02)
            yield owner
        finally:
            if owner:
                try:
                    _fcntl.flock(fd, _fcntl.LOCK_UN)
                except OSError:
                    pass
            os.close(fd)
        return
    handle = checked(create_mutex(None, False, name))
    with ExitStack() as cleanup:
        cleanup.callback(close_handle, handle)
        owner = acquired(handle, timeout)
        if owner:
            cleanup.callback(release_mutex, handle)
        yield owner


class DesktopInstance(ExitStack):
    def __init__(self, root):
        super().__init__()
        location = str(root.resolve()).casefold().encode("utf8")
        key = hashlib.sha256(location).hexdigest()
        self.name = "Local\\SCIAuto." + current_sid() + "." + key
        self.stop = Event()
        self._posix_event = Event()

    def __enter__(self):
        if os.name != "nt":
            self.signal = None
            self.owner = self.enter_context(mutex(self.name, 0))
            return self
        with ExitStack() as opening:
            self.signal = checked(create_event(None, False, False, self.name + ".open"))
            opening.callback(close_handle, self.signal)
            self.owner = opening.enter_context(mutex(self.name, 0))
            self.enter_context(opening.pop_all())
        return self

    def show(self):
        if os.name != "nt":
            self._posix_event.set()
            return
        checked(set_event(self.signal))

    def claim(self):
        if not self.owner:
            with ExitStack() as attempt:
                self.owner = attempt.enter_context(mutex(self.name, 0))
                if self.owner:
                    self.enter_context(attempt.pop_all())
        return self.owner

    def listen(self, open_window):
        def receive():
            while not self.stop.is_set():
                if os.name != "nt":
                    if self._posix_event.wait(0.2) and not self.stop.is_set():
                        self._posix_event.clear()
                        open_window()
                else:
                    if acquired(self.signal, 200) and not self.stop.is_set():
                        open_window()
        thread = Thread(target=receive, name="SCIAuto desktop activation", daemon=True)
        thread.start()
        self.callback(thread.join)
        self.callback(self.stop.set)


def watch_desktop(instance, args, server, url, product=None):
    from local_notification_registration import private_state
    from local_server import open_ego
    folder = private_state(args.root.resolve(), "desktop")
    tray = None
    if os.name == "nt" and product and (product / "release" / "SCIAutoTray.exe").is_file():
        from local_system_tray import attach
        tray = attach(instance, args, server, url, product, folder)
    pid, birth = current_process()
    if os.name == "nt":
        session = wt.DWORD()
        session_for = function(kernel, "ProcessIdToSessionId", [wt.DWORD, ct.POINTER(wt.DWORD)])
        checked(session_for(pid, ct.byref(session)))
        sess_val = session.value
    else:
        sess_val = os.getsid(0) if hasattr(os, "getsid") else 0
    state = dict(pid=pid, birth=birth, parent=os.getppid(), session=sess_val,
                 port=server.server_port, login=getattr(args, "login_startup", False))

    def record():
        draft = folder / "owner.tmp"
        draft.write_text(json.dumps(state), encoding="utf8")
        draft.replace(folder / "owner.json")

    def open_requested():
        try:
            state["space"] = tray.show() if tray else open_ego(url, receipt=True)
            if tray:
                state["window"] = tray.native.workspace.hwnd
            state.pop("error", None)
        except (OSError, RuntimeError, subprocess.SubprocessError) as exc:
            state["error"] = type(exc).__name__
        record()

    record()
    instance.listen(open_requested)
    return open_requested if tray else None
