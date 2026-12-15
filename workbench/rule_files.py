"""Bounded project-rule reads relative to held, non-redirected directories."""
from contextlib import ExitStack, contextmanager
import os
from pathlib import PureWindowsPath
import stat

from . import scoped_handles as fs

LIMIT = 65536


def identity(st):
    return f"{st.st_dev:x}-{st.st_ino:x}"


def is_directory(st):
    return stat.S_ISDIR(st.st_mode) and not getattr(st, "st_file_attributes", 0) & fs.REPARSE


def valid_component(name):
    reserved = getattr(os.path, "isreserved", lambda s: PureWindowsPath(s).is_reserved())
    return (name and name not in (".", "..") and name == name.rstrip(" .")
            and not reserved(name)
            and all(c not in '/\\:<>"|?*' and ord(c) >= 32 for c in name)
            and len(name.encode("utf-16-le")) <= 510)


@contextmanager
def directory(root, parts, project=None):
    with ExitStack() as stack:
        fd = stack.enter_context(fs.path_fd(root))
        st = os.fstat(fd)
        if not is_directory(st) or (project and identity(st) != project.key):
            raise PermissionError("工程目录已改变")
        for index, name in enumerate(parts):
            if not valid_component(name):
                raise PermissionError("规则目录无效")
            fd = stack.enter_context(fs.child_fd(fd, name, share=3))
            st = os.fstat(fd)
            if not is_directory(st):
                raise PermissionError("规则目录无效")
            if name.casefold() == ".sciauto":
                if index or (project and identity(st) != project.control_key):
                    raise PermissionError("规则目录无效")
            else:
                try:
                    with fs.child_fd(fd, ".sciauto", share=3):
                        raise PermissionError("子工程需要独立授权")
                except FileNotFoundError:
                    pass
        yield fd


def signature(st):
    return (st.st_dev, st.st_ino, st.st_mode, st.st_nlink, st.st_size, st.st_mtime_ns, st.st_ctime_ns)


def read(root, relative, project=None, *, limit=LIMIT):
    parts = relative.split("/")
    if not all(valid_component(name) for name in parts):
        return "unavailable", None
    try:
        with directory(root, parts[:-1], project) as parent, fs.child_fd(parent, parts[-1]) as fd:
            before = os.fstat(fd)
            if (not stat.S_ISREG(before.st_mode) or before.st_nlink != 1
                    or getattr(before, "st_file_attributes", 0) & fs.REPARSE):
                return "unavailable", None
            if before.st_size > limit:
                return "too_large", None
            data = bytearray()
            while len(data) <= limit:
                piece = os.read(fd, limit + 1 - len(data))
                if not piece:
                    break
                data.extend(piece)
            if len(data) > limit:
                return "too_large", None
            with directory(root, parts[:-1], project) as fresh, fs.child_fd(fresh, parts[-1]) as current:
                if len(data) != before.st_size or signature(before) != signature(os.fstat(current)):
                    return "unavailable", None
            return "ok", bytes(data)
    except FileNotFoundError:
        return "missing", None
    except OSError:
        return "unavailable", None


def markdown_names(root, project=None):
    try:
        with directory(root, [".sciauto", "rules"], project) as parent:
            return sorted(n for n, _ in fs.entries(parent) if n.endswith(".md") and valid_component(n))
    except OSError:
        return []
