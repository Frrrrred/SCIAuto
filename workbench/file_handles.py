"""Native handle operations for publishing files in a pinned directory."""
from contextlib import contextmanager, nullcontext
import ctypes as ct
import os

from . import scoped_handles as fs
from .identity import checked, function, private_security_descriptor

READ = 0x100081
DELETE = 0x10000
CREATE = 2
OPEN_IF = 3
DIRECTORY = 1
FILE = 0x40

if os.name == "nt":
    from ctypes import wintypes as wt
    import msvcrt

    create = function(fs.nt, "NtCreateFile", [ct.POINTER(wt.HANDLE), wt.ULONG, ct.POINTER(fs.ObjectAttributes),
        ct.POINTER(fs.IOStatus), ct.c_void_p, wt.ULONG, wt.ULONG, wt.ULONG, wt.ULONG, ct.c_void_p, wt.ULONG], ct.c_long)
    set_info = function(fs.nt, "NtSetInformationFile", [wt.HANDLE, ct.POINTER(fs.IOStatus), ct.c_void_p, wt.ULONG, wt.ULONG], ct.c_long)
    write_file = function(fs.kernel, "WriteFile", [wt.HANDLE, ct.c_void_p, wt.DWORD, ct.POINTER(wt.DWORD), ct.c_void_p])

    class Rename(ct.Structure):
        _fields_ = [("replace", wt.BOOLEAN), ("root", wt.HANDLE), ("length", wt.ULONG), ("name", wt.WCHAR * 1)]


def check_status(status):
    if status < 0:
        raise ct.WinError(fs.nt_error(status))


def open_at(parent, name, access, disposition, kind, share=3, *, security_descriptor=None):
    if os.name != "nt":
        nofollow = getattr(os, "O_NOFOLLOW", 0)
        if kind == DIRECTORY:
            if disposition == CREATE:
                os.mkdir(name, 0o700, dir_fd=parent)
            elif disposition == OPEN_IF:
                try:
                    os.mkdir(name, 0o700, dir_fd=parent)
                except FileExistsError:
                    pass
            fd = os.open(name, os.O_RDONLY | nofollow | getattr(os, "O_DIRECTORY", 0), dir_fd=parent)
            return fs.descriptor(fd)
        o_flags = (os.O_RDWR if (access & 2) else os.O_RDONLY) | nofollow
        if disposition == CREATE:
            o_flags |= os.O_CREAT | os.O_EXCL
        elif disposition == OPEN_IF:
            o_flags |= os.O_CREAT
        fd = os.open(name, o_flags, 0o600, dir_fd=parent)
        return fs.descriptor(fd)

    buf = ct.create_unicode_buffer(name)
    size = len(name.encode("utf-16-le"))
    text = fs.UnicodeString(size, size + 2, ct.cast(buf, ct.c_void_p))
    attrs = fs.ObjectAttributes(ct.sizeof(fs.ObjectAttributes), msvcrt.get_osfhandle(parent), ct.pointer(text), 64, security_descriptor, None)
    handle = wt.HANDLE()
    status = create(ct.byref(handle), access, ct.byref(attrs), ct.byref(fs.IOStatus()), None, 0, share,
                    disposition, 0x200020 | kind, None, 0)
    check_status(status)
    return fs.descriptor(handle.value)


@contextmanager
def private_new(path):
    """Create only. An elevated Windows token may default to a group owner."""
    with fs.path_fd(path.parent) as parent:
        with (private_security_descriptor() if os.name == "nt" else nullcontext()) as security:
            with open_at(parent, path.name, READ | 2, CREATE, FILE, share=0,
                         security_descriptor=security) as fd:
                yield fd


def info(fd, data, length, code):
    check_status(set_info(msvcrt.get_osfhandle(fd), ct.byref(fs.IOStatus()), ct.byref(data), length, code))


def rename_new(stage, parent, name):
    name_bytes = name.encode("utf-16-le")
    length = Rename.name.offset + len(name_bytes)
    buffer = ct.create_string_buffer(max(ct.sizeof(Rename), length))
    record = Rename.from_buffer(buffer)
    record.root = msvcrt.get_osfhandle(parent)
    record.length = len(name_bytes)
    ct.memmove(ct.addressof(buffer) + Rename.name.offset, name_bytes, len(name_bytes))
    info(stage, buffer, length, 10)  # FileRenameInformation


def write_bytes(fd, data):
    if os.name != "nt":
        view = memoryview(data)
        total = 0
        while total < len(data):
            written = os.write(fd, view[total:])
            if written <= 0:
                raise OSError("文件未完整写入")
            total += written
        return
    count = wt.DWORD()
    checked(write_file(msvcrt.get_osfhandle(fd), data, len(data), ct.byref(count), None))
    if count.value != len(data):
        raise OSError("文件未完整写入")


def discard_file(fd):
    info(fd, wt.BOOLEAN(1), 1, 13)


def restore_length(fd, size):
    if os.name == "nt":
        length = ct.c_longlong(size)
        info(fd, length, ct.sizeof(length), 20)  # FileEndOfFileInformation
    else:
        os.ftruncate(fd, size)
