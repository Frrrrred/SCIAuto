"""Is a supported ego browser window currently receiving desktop input?"""
import ctypes as ct
import os
from pathlib import Path

from workbench.identity import function, kernel

if os.name == "nt":
    from ctypes import wintypes as wt


def _posix_foreground() -> bool:
    return False


def ego_foreground():
    if os.name != "nt":
        return _posix_foreground()
    user32 = ct.WinDLL("user32", use_last_error=True)
    window = function(user32, "GetForegroundWindow", [], wt.HWND)()
    pid = wt.DWORD()
    function(user32, "GetWindowThreadProcessId", [wt.HWND, ct.POINTER(wt.DWORD)], wt.DWORD)(window, ct.byref(pid))
    process = function(kernel, "OpenProcess", [wt.DWORD, wt.BOOL, wt.DWORD], wt.HANDLE)(0x1000, False, pid)
    if not process:
        return False
    try:
        path = ct.create_unicode_buffer(32768)
        count = wt.DWORD(len(path))
        query = function(kernel, "QueryFullProcessImageNameW", [wt.HANDLE, wt.DWORD, wt.LPWSTR, ct.POINTER(wt.DWORD)], wt.BOOL)
        return bool(query(process, 0, path, ct.byref(count))) and Path(path.value).name.casefold() in {"ego.exe", "egolite.exe"}
    finally:
        function(kernel, "CloseHandle", [wt.HANDLE], wt.BOOL)(process)
