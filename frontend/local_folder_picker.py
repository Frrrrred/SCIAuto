"""Open the native directory picker on Windows STA or POSIX Zenity/headless fallback."""
from contextlib import contextmanager
import ctypes as ct
from enum import IntEnum
import os
import shutil
import subprocess
from uuid import UUID

PTR = ct.c_void_p
UINT = ct.c_uint32
GUID = ct.c_ubyte * 16
HRESULT = ct.c_long
CANCELLED = 0x800704C7

if os.name == "nt":
    FILE_DIALOG = GUID.from_buffer_copy(UUID("dc1c5a9c-e88a-4dde-a5a1-60f82a20aef7").bytes_le)
    DIALOG_INTERFACE = GUID.from_buffer_copy(UUID("42f85136-db7e-439c-85f1-e4075d135fc8").bytes_le)
    ITEM_INTERFACE = GUID.from_buffer_copy(UUID("43826d1e-e718-42ee-bc55-a1e261c37bfe").bytes_le)
    ole = ct.WinDLL("ole32", winmode=0x800)
    shell = ct.WinDLL("shell32", winmode=0x800)


class Method(IntEnum):
    RELEASE = 2
    SHOW = 3
    SET_OPTIONS = 9
    GET_OPTIONS = 10
    SET_FOLDER = 12
    SET_TITLE = 17
    GET_RESULT = 20


def check(status):
    if status < 0:
        raise OSError(f"Windows 目录选择器错误 0x{status & 0xffffffff:08x}")


def call(interface, slot, types=(), args=()):
    table = ct.cast(interface, ct.POINTER(ct.POINTER(PTR))).contents
    method = ct.WINFUNCTYPE(HRESULT, PTR, *types)(table[slot])
    return method(interface, *args)


@contextmanager
def owned(pointer):
    try:
        yield pointer
    finally:
        call(pointer, Method.RELEASE)


def start_folder(dialog, initial):
    item = PTR()
    status = shell.SHCreateItemFromParsingName(ct.c_wchar_p(initial), None, ct.byref(ITEM_INTERFACE), ct.byref(item))
    if status >= 0:
        with owned(item):
            check(call(dialog, Method.SET_FOLDER, (PTR,), (item,)))


def result_path(dialog):
    item = PTR()
    check(call(dialog, Method.GET_RESULT, (ct.POINTER(PTR),), (ct.byref(item),)))
    with owned(item):
        text = PTR()
        check(call(item, 5, (UINT, ct.POINTER(PTR)), (0x80058000, ct.byref(text))))
        try:
            return ct.wstring_at(text)
        finally:
            ole.CoTaskMemFree(text)


def show(dialog, initial):
    flags = UINT()
    check(call(dialog, Method.GET_OPTIONS, (ct.POINTER(UINT),), (ct.byref(flags),)))
    check(call(dialog, Method.SET_OPTIONS, (UINT,), (flags.value | 0x02000868,)))
    check(call(dialog, Method.SET_TITLE, (ct.c_wchar_p,), ("SCIAuto · 选择下载目录",)))
    if initial:
        start_folder(dialog, initial)
    status = call(dialog, Method.SHOW, (PTR,), (None,))
    if status & 0xffffffff == CANCELLED:
        return ""
    check(status)
    return result_path(dialog)


def _posix_pick_directory(initial):
    preset = os.environ.get("SCIAUTO_DEFAULT_DOWNLOAD_DIR", "").strip()
    if preset:
        return preset
    if os.environ.get("DISPLAY") or os.environ.get("WAYLAND_DISPLAY"):
        zenity = shutil.which("zenity")
        if zenity:
            cmd = [zenity, "--file-selection", "--directory", "--title=SCIAuto · 选择下载目录"]
            if initial:
                cmd.append(f"--filename={initial}/")
            res = subprocess.run(cmd, capture_output=True, text=True, timeout=120, check=False)
            if res.returncode == 0:
                return res.stdout.strip()
    return ""


def pick_directory(initial):
    if os.name != "nt":
        return _posix_pick_directory(initial)
    check(ole.CoInitializeEx(None, 2))
    try:
        dialog = PTR()
        check(ole.CoCreateInstance(ct.byref(FILE_DIALOG), None, 1, ct.byref(DIALOG_INTERFACE), ct.byref(dialog)))
        with owned(dialog):
            return show(dialog, initial)
    finally:
        ole.CoUninitialize()
