"""Find only the private ego Space created by this desktop instance (Win32 / POSIX stub)."""
import ctypes as ct
import os
from pathlib import Path
from workbench.identity import function, kernel

if os.name == "nt":
    from ctypes import wintypes as wt

    user = ct.WinDLL("user32", use_last_error=True)
    callback_type = ct.WINFUNCTYPE(wt.BOOL, wt.HWND, wt.LPARAM)
    enumerate_windows = function(user, "EnumWindows", [callback_type, wt.LPARAM], wt.BOOL)
    get_title = function(user, "GetWindowTextW", [wt.HWND, wt.LPWSTR, ct.c_int], ct.c_int)
    get_class = function(user, "GetClassNameW", [wt.HWND, wt.LPWSTR, ct.c_int], ct.c_int)
    get_pid = function(user, "GetWindowThreadProcessId", [wt.HWND, ct.POINTER(wt.DWORD)], wt.DWORD)
    open_process = function(kernel, "OpenProcess", [wt.DWORD, wt.BOOL, wt.DWORD], wt.HANDLE)
    exe_name = function(kernel, "QueryFullProcessImageNameW", [wt.HANDLE, wt.DWORD, wt.LPWSTR, ct.POINTER(wt.DWORD)], wt.BOOL)
    close_handle = function(kernel, "CloseHandle", [wt.HANDLE], wt.BOOL)
    show = function(user, "ShowWindowAsync", [wt.HWND, ct.c_int], wt.BOOL)
    focus = function(user, "SetForegroundWindow", [wt.HWND], wt.BOOL)
    is_minimized = function(user, "IsIconic", [wt.HWND], wt.BOOL)


def window_text(read, handle):
    buffer = ct.create_unicode_buffer(512)
    read(handle, buffer, len(buffer))
    return buffer.value


def ego_process(window):
    pid = wt.DWORD()
    get_pid(window, ct.byref(pid))
    handle = open_process(0x1000, False, pid.value)
    if not handle:
        return False
    try:
        path = ct.create_unicode_buffer(32768)
        size = wt.DWORD(len(path))
        return bool(exe_name(handle, 0, path, ct.byref(size))) and Path(path.value).name.casefold() in {"ego.exe", "egolite.exe"}
    finally:
        close_handle(handle)


def handles():
    if os.name != "nt":
        return set()
    rows = []

    @callback_type
    def inspect(hwnd, unused):
        rows.append(hwnd)
        return True

    enumerate_windows(inspect, 0)
    return set(rows)


def matches(hwnd, title):
    if os.name != "nt":
        return False
    return bool(hwnd and window_text(get_title, hwnd) == title and window_text(get_class, hwnd) == "Chrome_WidgetWin_1" and ego_process(hwnd))


class EgoWindow:
    def __init__(self):
        self.hwnd = None

    def bind(self, title, before):
        if os.name != "nt":
            self.hwnd = 0
            return
        found = [hwnd for hwnd in handles() - before if matches(hwnd, title)]
        if len(found) != 1:
            raise RuntimeError("ego 未提供唯一的新桌面窗口")
        self.hwnd = found[0]

    def act(self, title, action):
        if not matches(self.hwnd, title):
            return False
        window_action(self.hwnd, action)
        return True


def window_action(hwnd, action):
    if os.name != "nt":
        return
    if action == "show":
        show(hwnd, 9 if is_minimized(hwnd) else 5)
        focus(hwnd)
    elif action == "hide":
        show(hwnd, 0)
