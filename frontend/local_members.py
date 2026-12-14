"""Browse registered project members relative to held directory handles (Win32 / POSIX O_NOFOLLOW)."""
from contextlib import contextmanager, ExitStack
import ctypes as ct
import hashlib
import hmac
import json
import os
from pathlib import Path, PureWindowsPath
import stat as stat_mod

from workbench.file_diff import TextSizeLimit
from workbench.identity import checked, close_handle, kernel
from workbench.scoped_handles import (
    DIRECTORY, REPARSE, ProtectedMember, child_fd, descriptor, entries, msvcrt, nt, path_fd, wt,
)
if os.name == "nt":
    from workbench.scoped_handles import IOStatus, ObjectAttributes, UnicodeString, final_path, nt_error, root_open

LIMIT = 65536


class ChangedReference(PermissionError):
    pass


class ChangedPath(ChangedReference):
    def __init__(self):
        super().__init__("工程成员路径已改变，请刷新并重新选择")


class MissingPath(ChangedPath):
    """The requested member path could not be opened because it no longer exists."""


def invalid_name(name):
    reserved = getattr(os.path, "isreserved", lambda s: PureWindowsPath(s).is_reserved())
    return (not name or name.rstrip(" .") != name or reserved(name)
            or any(c in '<>:"|?*\\' or ord(c) < 32 for c in name) or len(name) > 255)


def parts(path):
    if not isinstance(path, str) or len(path) > 900:
        raise ValueError("工程相对路径无效")
    names = path.split("/") if path else []
    for name in names:
        if invalid_name(name) or name.casefold() == ".sciauto":
            raise ValueError("无效的工程成员名称")
    if len(names) > 32:
        raise ValueError("工程成员层级过深")
    return names


def root_fd(project):
    return path_fd(project.path)


def member_info(fd, project):
    stat = os.fstat(fd)
    key = f"{stat.st_dev:x}-{stat.st_ino:x}"
    is_reparse = bool((getattr(stat, "st_file_attributes", 0) & REPARSE) or stat_mod.S_ISLNK(getattr(stat, "st_mode", 0)))
    if is_reparse or key == project.control_key:
        raise ProtectedMember("受保护的工程成员")
    if os.name == "nt":
        directory = bool(stat.st_file_attributes & DIRECTORY)
    else:
        directory = stat_mod.S_ISDIR(stat.st_mode)
    if not directory and stat.st_nlink != 1:
        raise ProtectedMember("附件必须属于单一文件")
    return key, directory, stat


def check_child_project(fd):
    try:
        with child_fd(fd, ".sciauto"):
            raise ProtectedMember("子工程需要独立授权")
    except FileNotFoundError:
        pass


@contextmanager
def scoped(project, path, *, writable_directory=False):
    names = parts(path)
    with ExitStack() as stack:
        fd = stack.enter_context(root_fd(project))
        key, directory, stat = member_info(fd, project)
        if key != project.key:
            raise PermissionError("工程目录已替换")
        for i, name in enumerate(names):
            share = 3 if writable_directory and i == len(names) - 1 else 1
            fd = stack.enter_context(child_fd(fd, name, share))
            key, directory, stat = member_info(fd, project)
            if directory:
                check_child_project(fd)
        yield fd, key, directory, stat


def reference(secret, lease, path, key, directory, stat):
    version = [] if directory else [stat.st_size, stat.st_mtime_ns]
    identity = [lease.project, lease.sid, lease.generation, path, key, version]
    digest = hmac.digest(secret, json.dumps(identity).encode(), hashlib.sha256).hex()
    return {"path": path, "name": path.rsplit("/", 1)[-1], "directory": directory, "ticket": digest,
            "size": stat.st_size, "mtimeMs": stat.st_mtime_ns // 1000000}


def children(project, lease, secret, path, fd, strict=False, tick=None):
    for name, flags in entries(fd):
        if tick is not None:
            tick()
        if name in (".", "..") or flags & REPARSE or name.casefold() == ".sciauto":
            continue
        child = "/".join(filter(None, (path, name)))
        try:
            with scoped(project, child) as (_, key, is_dir, stat):
                row = reference(secret, lease, child, key, is_dir, stat)
        except ProtectedMember:
            continue
        except (OSError, ValueError):
            if strict:
                raise
            continue
        yield row


def exact_path(fd, path):
    if not path:
        return
    if os.name != "nt":
        proc_link = Path(f"/proc/self/fd/{fd}")
        if proc_link.exists():
            actual = os.readlink(proc_link)
            if not actual.endswith("/" + path):
                raise ChangedPath()
        return
    buf = ct.create_unicode_buffer(32768)
    size = final_path(msvcrt.get_osfhandle(fd), buf, len(buf), 2)
    if not size:
        raise ct.WinError(ct.get_last_error())
    if size >= len(buf) or not buf.value.endswith("\\" + path.replace("/", "\\")):
        raise ChangedPath()


def verify_reference(fd, lease, secret, item, key, directory, stat):
    exact_path(fd, item["path"])
    current = reference(secret, lease, item["path"], key, directory, stat)
    if not hmac.compare_digest(current["ticket"], item["ticket"]):
        raise ChangedReference("引用已改变，请重新选择")


@contextmanager
def current_scope(project, path, *, writable_directory=False):
    with ExitStack() as stack:
        kwargs = {"writable_directory": True} if writable_directory else {}
        try:
            opened = stack.enter_context(scoped(project, path, **kwargs))
        except FileNotFoundError as error:
            raise MissingPath() from error
        yield opened


def listing(project, lease, secret, path, *, max_items=4096, offset=0):
    with current_scope(project, path) as (fd, key, directory, stat):
        if not directory:
            raise ValueError("请选择目录")
        exact_path(fd, path)
        folder = reference(secret, lease, path, key, True, stat)
        items = []
        for row in children(project, lease, secret, path, fd):
            items.append(row)
            if offset == 0 and max_items == 4096 and len(items) > 4096:
                raise ValueError("目录成员过多")
            if len(items) > max(max_items + offset, 100000):
                break
    project.check(lease)
    ordered = sorted(items, key=lambda row: (not row["directory"], row["name"].casefold()))
    if offset > 0 or max_items != 4096:
        sliced = ordered[offset:offset + max_items]
        return {"folder": folder, "items": sliced, "total": len(ordered), "hasMore": offset + max_items < len(ordered)}
    return {"folder": folder, "items": ordered}


def read_text(fd, stat, *, limit=LIMIT):
    if stat.st_size > limit:
        raise TextSizeLimit(limit)
    content = os.read(fd, stat.st_size + 1)
    if len(content) != stat.st_size or b"\x00" in content:
        raise ValueError("需要 UTF-8 文本附件")
    return content


@contextmanager
def checked_member(project, lease, secret, item, *, writable_directory=False):
    if not isinstance(item, dict) or not isinstance(item.get("ticket"), str):
        raise ValueError("无效的工程引用")
    path = item["path"]
    with current_scope(project, path, writable_directory=writable_directory) as (fd, key, directory, stat):
        verify_reference(fd, lease, secret, item, key, directory, stat)
        yield fd, directory, stat


def read_selection(project, lease, secret, item, want_folder):
    with checked_member(project, lease, secret, item) as (fd, directory, stat):
        if directory != want_folder:
            raise PermissionError("引用类型已改变")
        if directory:
            return item["path"] or "."
        content = read_text(fd, stat)
        return content.decode("utf-8-sig"), hmac.digest(secret, item["ticket"].encode() + content, "sha256").hex()


def select_file(project, lease, secret, item):
    _, stamp = read_selection(project, lease, secret, item, False)
    project.check(lease)
    return {**item, "stamp": stamp}


def consume(project, lease, secret, item, want_folder):
    result = read_selection(project, lease, secret, item, want_folder)
    if want_folder:
        return result
    text, stamp = result
    if not isinstance(item.get("stamp"), str) or not hmac.compare_digest(item["stamp"], stamp):
        raise PermissionError("附件内容已改变，请重新选择")
    return text
