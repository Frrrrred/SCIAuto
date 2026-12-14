"""Windows desktop soak telemetry. Query one process tree without optional packages."""
import ctypes as c
from ctypes import wintypes as w
import os
import time

kernel = c.WinDLL("kernel32", use_last_error=True)
_gui_resources = c.WinDLL("user32").GetGuiResources
kernel.OpenProcess.restype = kernel.CreateToolhelp32Snapshot.restype = w.HANDLE


class _Entry(c.Structure):
    _fields_ = [("size", w.DWORD), ("usage", w.DWORD), ("pid", w.DWORD), ("heap", c.c_void_p),
                ("module", w.DWORD), ("threads", w.DWORD), ("parent", w.DWORD),
                ("priority", w.LONG), ("flags", w.DWORD), ("exe", w.WCHAR * 260)]


class _Memory(c.Structure):
    _fields_ = [("size", w.DWORD), ("faults", w.DWORD), ("peak", c.c_size_t),
                ("rss", c.c_size_t), ("quota_and_pagefile", c.c_size_t * 6), ("private", c.c_size_t)]


class _Module(c.Structure):
    _fields_ = [("size", w.DWORD), ("id", w.DWORD), ("pid", w.DWORD), ("usage", w.DWORD * 2),
                ("address", c.c_void_p), ("bytes", w.DWORD), ("module", w.HMODULE),
                ("name", w.WCHAR * 256), ("path", w.WCHAR * 260)]


def _snapshot(flags, pid, entry_type, first, advance, project):
    for _ in range(4):
        snapshot = w.HANDLE(kernel.CreateToolhelp32Snapshot(flags, pid))
        if snapshot.value != w.HANDLE(-1).value:
            break
        if c.get_last_error() != 24:  # ERROR_BAD_LENGTH while the module list changes
            raise c.WinError(c.get_last_error())
    else:
        raise c.WinError(24)
    try:
        entry = entry_type(size=c.sizeof(entry_type))
        values = []
        more = first(snapshot, c.byref(entry))
        while more:
            values.append(project(entry))
            more = advance(snapshot, c.byref(entry))
        if c.get_last_error() != 18:  # ERROR_NO_MORE_FILES
            raise c.WinError(c.get_last_error())
        return values
    finally:
        kernel.CloseHandle(snapshot)


def _processes():
    return dict(_snapshot(2, 0, _Entry, kernel.Process32FirstW, kernel.Process32NextW,
                          lambda e: (e.pid, (e.parent, e.threads))))


def _components(names):
    names = [name.casefold() for name in names]
    return dict(window_modules=len(names), ime_modules=sum(n.endswith(".ime") for n in names),
                text_input="textinputframework.dll" in names, ui_automation="uiautomationcore.dll" in names)


def _window_components(pid):
    # Only the test window. Never emit a module name or filesystem path.
    try:
        return _components(_snapshot(8, pid, _Module, kernel.Module32FirstW, kernel.Module32NextW,
                                     lambda e: e.name))
    except OSError as error:
        if _read(pid) is None:
            raise ProcessLookupError(pid) from error
        if error.winerror in (24, 299):  # Loader starting or changing. Missing is distinct from zero.
            return dict(window_modules=None, ime_modules=None, text_input=None, ui_automation=None)
        raise


def _read(pid):
    # Query limited information, read working set and test liveness without waiting.
    handle = w.HANDLE(kernel.OpenProcess(0x1000 | 0x10 | 0x100000, False, pid))
    if not handle:
        if c.get_last_error() == 87:  # PID disappeared between snapshot and open.
            return None
        raise c.WinError(c.get_last_error())
    try:
        if kernel.WaitForSingleObject(handle, 0) == 0:
            return None
        times = [c.c_ulonglong() for _ in range(4)]
        mem = _Memory(size=c.sizeof(_Memory))
        count = w.DWORD()
        if not (kernel.GetProcessTimes(handle, *map(c.byref, times))
                and kernel.K32GetProcessMemoryInfo(handle, c.byref(mem), mem.size)
                and kernel.GetProcessHandleCount(handle, c.byref(count))):
            error = c.get_last_error()
            if kernel.WaitForSingleObject(handle, 0) == 0:
                return None
            raise c.WinError(error)
        return times[0].value, mem.rss, count.value, _gui_resources(handle, 0), _gui_resources(handle, 1), mem.private
    finally:
        kernel.CloseHandle(handle)


def sample(window_pid):
    host_pid = os.getpid()
    rows = _processes()
    host = _read(host_pid)
    window = _read(window_pid)
    if window is None:
        raise ProcessLookupError(window_pid)
    components = _window_components(window_pid)
    children, counters = set(), []
    parents = {window_pid: window[0]}
    queue = [window_pid]
    for parent in queue:
        for pid, (ppid, _) in rows.items():
            if ppid != parent or pid in parents:
                continue
            info = _read(pid)
            if info and info[0] >= parents[parent]:
                parents[pid] = info[0]
                queue.append(pid)
                children.add((pid, info[0]))
                counters.append(dict(pid=pid, birth=info[0], rss=info[1], handles=info[2], private=info[5]))
    return dict(host_handles=host[2], threads=rows[host_pid][1], host_mib=round(host[1] / 2**20),
                window_handles=window[2], window_mib=round(window[1] / 2**20),
                window_threads=rows.get(window_pid, (0, 0))[1], window_gdi=window[3], window_user=window[4],
                host_private_mib=round(host[5] / 2**20), window_private_mib=round(window[5] / 2**20),
                webview_processes=len(children), children=counters,
                webview_private_mib=round(sum(c["private"] for c in counters) / 2**20),
                webview_mib=round(sum(c["rss"] for c in counters) / 2**20), **components), children


def survivors(children, timeout):
    deadline = time.monotonic() + timeout
    while True:
        children = {(pid, birth) for pid, birth in children if (info := _read(pid)) and info[0] == birth}
        if not children or time.monotonic() >= deadline:
            return children
        time.sleep(0.2)
