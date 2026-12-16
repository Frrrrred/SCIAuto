"""Publish complete ordinary files without replacing an existing directory entry."""
from contextlib import contextmanager
import errno
import os
import sys
from uuid import uuid4

from . import scoped_handles as members, file_handles as store


def _same_entry(parent, name, fd):
    try:
        entry = os.stat(name, dir_fd=parent, follow_symlinks=False)
    except FileNotFoundError:
        return False
    return os.path.samestat(entry, os.fstat(fd))


@contextmanager
def _private_stage(parent):
    name = ".sciauto-" + uuid4().hex + ".part"
    os.mkdir(name, 0o700, dir_fd=parent)
    directory = os.open(name, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW, dir_fd=parent)
    try:
        info = os.fstat(directory)
        if (info.st_uid != os.geteuid() or info.st_mode & 0o077 or
                not _same_entry(parent, name, directory)):
            raise PermissionError("暂存目录权限不安全")
        yield directory
    finally:
        try:
            if _same_entry(parent, name, directory):
                try:
                    os.rmdir(name, dir_fd=parent)
                except OSError as exc:
                    if exc.errno != errno.ENOTEMPTY:
                        raise
        finally:
            os.close(directory)


def _mac_rename_new(directory, source, destination, leaf):
    # Darwin's <sys/stdio.h>. Never fall back to a potentially replacing rename.
    import ctypes

    rename_excl = 0x00000004
    rename = ctypes.CDLL(None, use_errno=True).renameatx_np
    rename.argtypes = (ctypes.c_int, ctypes.c_char_p, ctypes.c_int, ctypes.c_char_p, ctypes.c_uint)
    rename.restype = ctypes.c_int
    if rename(directory, os.fsencode(source), destination, os.fsencode(leaf), rename_excl) < 0:
        code = ctypes.get_errno()
        raise OSError(code, os.strerror(code), leaf)


@contextmanager
def _mac_staging(parent):
    # A receipt binds the original inode and requires a single link even if
    # the process exits immediately after publishing, before cleanup runs.
    with _private_stage(parent) as directory:
        source = uuid4().hex
        fd = os.open(source, os.O_CREAT | os.O_EXCL | os.O_RDWR | os.O_NOFOLLOW,
                     0o600, dir_fd=directory)
        published = False

        def commit(target, destination=parent):
            nonlocal published
            if published:
                raise RuntimeError("文件已发布")
            leaf = os.fsdecode(target)
            if leaf in ("", ".", "..") or "/" in leaf or "\0" in leaf:
                raise ValueError("目标必须是单个文件名")
            if os.fstat(fd).st_nlink != 1 or not _same_entry(directory, source, fd):
                raise PermissionError("暂存文件已改变")
            _mac_rename_new(directory, source, destination, leaf)
            published = True
            if not _same_entry(destination, leaf, fd):
                raise PermissionError("目标文件已改变，请核对后再继续")

        try:
            yield fd, commit
        finally:
            try:
                if _same_entry(directory, source, fd):
                    os.unlink(source, dir_fd=directory)
            finally:
                os.close(fd)


@contextmanager
def staging(parent, *, security=False):
    if sys.platform == "darwin":
        with _mac_staging(parent) as stage:
            yield stage
        return
    if os.name == "nt":
        name = ".sciauto-" + uuid4().hex + ".part"
        access = store.READ | 2 | store.DELETE
        if security:
            access |= 0x20000 | 0x40000  # READ_CONTROL and WRITE_DAC for a replacement manuscript.
        with store.open_at(parent, name, access, store.CREATE, store.FILE, share=1) as fd:
            published = False
            def commit(target, destination=parent):
                nonlocal published
                try:
                    store.rename_new(fd, destination, target)
                except PermissionError:
                    if any(n.casefold() == target.casefold() for n, _ in members.entries(destination)):
                        raise FileExistsError(target) from None
                    raise
                published = True
            try:
                yield fd, commit
            finally:
                if not published:
                    store.discard_file(fd)
        return

    if not hasattr(os, "O_TMPFILE") or not os.path.isdir("/proc/self/fd"):
        raise OSError(errno.ENOTSUP, "当前文件系统不支持安全的排他暂存")
    # An unnamed inode cannot be replaced through a temporary filename. Closing
    # its last descriptor discards it unless linkat has published it.
    fd = os.open(".", os.O_TMPFILE | os.O_RDWR, 0o600, dir_fd=parent)
    try:
        def commit(target, destination=parent):
            os.link(f"/proc/self/fd/{fd}", target, dst_dir_fd=destination, follow_symlinks=True)
        yield fd, commit
    finally:
        os.close(fd)


def create_directory(parent, name):
    if os.name == "nt":
        with store.open_at(parent, name, store.READ, store.CREATE, store.DIRECTORY):
            return
    os.mkdir(name, 0o700, dir_fd=parent)
