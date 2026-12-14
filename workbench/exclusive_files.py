"""Publish complete ordinary files without replacing an existing directory entry."""
from contextlib import contextmanager
import errno
import os
from uuid import uuid4

from . import scoped_handles as members, file_handles as store


@contextmanager
def staging(parent, *, security=False):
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
