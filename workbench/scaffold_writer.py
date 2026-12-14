"""Pinned-directory operations used by the scaffold controller."""
from contextlib import ExitStack, nullcontext
import ctypes
import hashlib
import json
import os
from pathlib import Path
import subprocess
import sys

from . import exclusive_files, file_handles, rule_files, scoped_handles as fs


def stamp(data):
    return hashlib.sha256(data).hexdigest()


def version(item):
    return [item[0], stamp(item[1])] if item is not None else None


class Writer:
    def __init__(self, root, dirs, check):
        self.root = root
        self.dirs = dirs
        self.check = check
        if os.name != "nt" and self._linux({"op": "ready"}) != rule_files.identity(os.fstat(root)):
            raise PermissionError("骨架写入进程未绑定工程根目录")

    def reference(self, path):
        return [path.split("/") if path else [], rule_files.identity(os.fstat(self.dirs[path]))]

    def _linux(self, command, data=b""):
        command["size"] = len(data)
        head = json.dumps(command, ensure_ascii=True).encode() + b"\n"
        worker = Path(__file__).with_name("scaffold_linux.py").absolute()
        run = subprocess.run([sys.executable, "-I", "-S", "-B", str(worker), str(self.root)],
                             input=head + data, stdout=subprocess.PIPE, stderr=subprocess.PIPE, env={},
                             cwd="/", close_fds=True, pass_fds=(self.root,), timeout=30)
        if run.returncode:
            raise OSError("受限的 Linux 文件写入进程未完成")
        result = json.loads(run.stdout)
        if "error" in result:
            raise OSError(result["errno"], result["error"])
        return result["id"]

    def preflight(self, prefix, model=None):
        self.check(prefix)
        if os.name != "nt":
            source = [self.reference(model[0]), model[1], model[2]] if model else None
            self._linux({"op": "preflight", "parent": self.reference(prefix), "name": "candidate", "model": source})
        elif model:
            parent, name, expected = model
            from .scaffold_files import read_regular
            flags = file_handles.READ | file_handles.DELETE | 0x20000
            with file_handles.open_at(self.dirs[parent], name, flags, 1, file_handles.FILE, share=1) as fd:
                if version((rule_files.identity(os.fstat(fd)), read_regular(fd))) != expected:
                    raise PermissionError("手记已改变")
                _check_windows_streams(fd)

    def mkdir(self, prefix, name, *, private=False):
        self.check(prefix)
        if os.name != "nt":
            return self._linux({"op": "mkdir", "parent": self.reference(prefix), "name": name})
        from .identity import private_security_descriptor
        with (private_security_descriptor() if private else nullcontext()) as security:
            with file_handles.open_at(self.dirs[prefix], name, file_handles.READ, file_handles.CREATE,
                                      file_handles.DIRECTORY, security_descriptor=security) as fd:
                return rule_files.identity(os.fstat(fd))

    def put(self, prefix, name, data, model=None):
        self.check(prefix)
        if os.name != "nt":
            source = [self.reference(model[0]), model[1], model[2]] if model else None
            return self._linux({"op": "put", "parent": self.reference(prefix), "name": name, "model": source}, data)
        with ExitStack() as stack:
            source = None
            if model:
                origin, leaf, expected = model
                source = stack.enter_context(file_handles.open_at(self.dirs[origin], leaf, file_handles.READ | 0x20000,
                                                                  1, file_handles.FILE, share=1))
                from .scaffold_files import read_regular
                if version((rule_files.identity(os.fstat(source)), read_regular(source))) != expected:
                    raise PermissionError("手记已改变")
            fd, commit = stack.enter_context(exclusive_files.staging(self.dirs[prefix], security=bool(model)))
            file_handles.write_bytes(fd, data)
            if source is not None:
                _copy_windows_dacl(source, fd)
            os.fsync(fd)
            self.check(prefix)
            commit(name)
            return rule_files.identity(os.fstat(fd))

    def move(self, prefix, name, dest, target, expected):
        self.check(prefix)
        self.check(dest)
        if os.name != "nt":
            return self._linux({"op": "move", "parent": self.reference(prefix), "name": name,
                                "dest": self.reference(dest), "target": target, "expected": expected})
        from .scaffold_files import read_regular
        with file_handles.open_at(self.dirs[prefix], name, file_handles.READ | file_handles.DELETE, 1,
                                  file_handles.FILE, share=1) as fd:
            if version((rule_files.identity(os.fstat(fd)), read_regular(fd))) != expected:
                raise PermissionError("待认领文件已改变")
            file_handles.rename_new(fd, self.dirs[dest], target)
            return expected[0]


def _check_windows_streams(fd):
    import msvcrt
    import struct
    s = os.fstat(fd)
    if s.st_file_attributes & ~(0x20 | 0x80):  # archive and normal
        raise PermissionError("已有交接文档包含不能保留的特殊属性")
    buf = ctypes.create_string_buffer(65536)
    if not fs.query_info(msvcrt.get_osfhandle(fd), 7, buf, len(buf)):  # FileStreamInfo
        raise ctypes.WinError(ctypes.get_last_error())
    step, size = struct.unpack_from("<II", buf)
    if step or buf.raw[24:24 + size].decode("utf-16-le") != "::$DATA":
        raise PermissionError("已有交接文档包含额外的数据流")


def _copy_windows_dacl(source, target):
    import msvcrt
    from ctypes import wintypes
    from .identity import function, security
    get = function(security, "GetKernelObjectSecurity",
                   [wintypes.HANDLE, wintypes.DWORD, ctypes.c_void_p, wintypes.DWORD, ctypes.POINTER(wintypes.DWORD)])
    set_security = function(security, "SetKernelObjectSecurity", [wintypes.HANDLE, wintypes.DWORD, ctypes.c_void_p])
    control = function(security, "GetSecurityDescriptorControl",
                       [ctypes.c_void_p, ctypes.POINTER(wintypes.WORD), ctypes.POINTER(wintypes.DWORD)])
    def descriptor(fd, mask):
        handle = msvcrt.get_osfhandle(fd)
        size = wintypes.DWORD()
        get(handle, mask, None, 0, ctypes.byref(size))
        if not size.value:
            raise ctypes.WinError(ctypes.get_last_error())
        buf = ctypes.create_string_buffer(size.value)
        if not get(handle, mask, buf, len(buf), ctypes.byref(size)):
            raise ctypes.WinError(ctypes.get_last_error())
        return buf
    if descriptor(source, 3).raw != descriptor(target, 3).raw:
        raise PermissionError("无法保留手记的所有者或组")
    acl = descriptor(source, 4)
    flags, revision = wintypes.WORD(), wintypes.DWORD()
    if not control(acl, ctypes.byref(flags), ctypes.byref(revision)):
        raise ctypes.WinError(ctypes.get_last_error())
    inheritance = 0x80000000 if flags.value & 0x1000 else 0x20000000
    if not set_security(msvcrt.get_osfhandle(target), 4 | inheritance, acl):
        raise ctypes.WinError(ctypes.get_last_error())
    if descriptor(target, 4).raw != acl.raw:
        raise PermissionError("无法完整保留手记的访问权限")
