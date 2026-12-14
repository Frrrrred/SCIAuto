"""Handle-relative filesystem access shared by the workbench and desktop frontend."""
from contextlib import contextmanager
import ctypes as ct
import errno
import os
import struct

from .identity import close_handle, function, kernel

REPARSE = 0x400
DIRECTORY = 0x10


class ProtectedMember(PermissionError):
    """A control, linked or independently authorized member."""


if os.name == "nt":
    from ctypes import wintypes as wt
    import msvcrt

    class UnicodeString(ct.Structure):
        _fields_ = [("length", wt.USHORT), ("maximum", wt.USHORT), ("buffer", ct.c_void_p)]

    class ObjectAttributes(ct.Structure):
        _fields_ = [("length", wt.ULONG), ("parent", wt.HANDLE), ("name", ct.POINTER(UnicodeString)),
                    ("flags", wt.ULONG), ("security", ct.c_void_p), ("qos", ct.c_void_p)]

    class IOStatus(ct.Structure):
        _fields_ = [("status", ct.c_void_p), ("information", ct.c_size_t)]

    nt = ct.WinDLL("ntdll", winmode=0x800)
    relative_open = function(nt, "NtOpenFile", [ct.POINTER(wt.HANDLE), wt.ULONG, ct.POINTER(ObjectAttributes),
                             ct.POINTER(IOStatus), wt.ULONG, wt.ULONG], ct.c_long)
    nt_error = function(nt, "RtlNtStatusToDosError", [ct.c_long], wt.ULONG)
    root_open = function(kernel, "CreateFileW", [wt.LPCWSTR, wt.DWORD, wt.DWORD, ct.c_void_p,
                         wt.DWORD, wt.DWORD, wt.HANDLE], wt.HANDLE)
    query_info = function(kernel, "GetFileInformationByHandleEx", [wt.HANDLE, ct.c_int, ct.c_void_p, wt.DWORD])
    final_path = function(kernel, "GetFinalPathNameByHandleW", [wt.HANDLE, wt.LPWSTR, wt.DWORD, wt.DWORD], wt.DWORD)
else:
    wt = None
    msvcrt = None
    nt = None


@contextmanager
def descriptor(handle):
    if os.name != "nt":
        try:
            yield handle
        finally:
            os.close(handle)
        return
    try:
        fd = msvcrt.open_osfhandle(handle, os.O_RDONLY | os.O_BINARY)
    except BaseException:
        close_handle(handle)
        raise
    try:
        yield fd
    finally:
        os.close(fd)


def path_fd(path):
    if os.name != "nt":
        flags = os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0) | getattr(os, "O_DIRECTORY", 0)
        fd = os.open(str(path), flags)
        return descriptor(fd)
    handle = root_open(str(path), 0x100081, 3, None, 3, 0x02200000, None)
    if handle == wt.HANDLE(-1).value:
        raise ct.WinError(ct.get_last_error())
    return descriptor(handle)


def child_fd(parent, name, share=1):
    if os.name != "nt":
        flags = os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0) | getattr(os, "O_NONBLOCK", 0)
        try:
            fd = os.open(name, flags, dir_fd=parent)
        except OSError as exc:
            if exc.errno in (errno.ELOOP, getattr(errno, "EMLINK", errno.ELOOP)):
                raise ProtectedMember("受保护的工程成员") from exc
            raise
        return descriptor(fd)
    data = ct.create_unicode_buffer(name)
    length = len(name.encode("utf-16-le"))
    text = UnicodeString(length, length + 2, ct.cast(data, ct.c_void_p))
    attrs = ObjectAttributes(ct.sizeof(ObjectAttributes), msvcrt.get_osfhandle(parent), ct.pointer(text), 64, None, None)
    handle = wt.HANDLE()
    status = relative_open(ct.byref(handle), 0x100081, ct.byref(attrs), ct.byref(IOStatus()), share, 0x200020)
    if status < 0:
        raise ct.WinError(nt_error(status))
    return descriptor(handle.value)


def entries(fd):
    if os.name != "nt":
        dup_fd = os.dup(fd)
        os.lseek(dup_fd, 0, os.SEEK_SET)
        with descriptor(dup_fd), os.scandir(dup_fd) as it:
            for entry in it:
                flags = 0
                if entry.is_symlink():
                    flags |= REPARSE
                elif entry.is_dir(follow_symlinks=False):
                    flags |= DIRECTORY
                yield entry.name, flags
        return
    handle = msvcrt.get_osfhandle(fd)
    buf = ct.create_string_buffer(65536)
    mode = 15  # FileFullDirectoryRestartInfo, then FileFullDirectoryInfo
    while query_info(handle, mode, buf, len(buf)):
        mode = 14
        offset = 0
        while True:
            step, = struct.unpack_from("<I", buf, offset)
            flags, size = struct.unpack_from("<II", buf, offset + 56)
            name = buf.raw[offset + 68:offset + 68 + size].decode("utf-16-le")
            yield name, flags
            if not step:
                break
            offset += step
    if ct.get_last_error() != 18:  # ERROR_NO_MORE_FILES
        raise ct.WinError(ct.get_last_error())


