"""Read ordinary project members relative to verified directory handles."""
from contextlib import ExitStack, contextmanager
import os
import stat

from . import rule_files, scoped_handles as fs


@contextmanager
def directory(root, parts=(), root_key=None):
    if any(name.casefold() == ".sciauto" for name in parts):
        raise fs.ProtectedMember("工程控制目录需要独立授权")
    with rule_files.directory(root, []) as top:
        if root_key and rule_files.identity(os.fstat(top)) != root_key:
            raise fs.ProtectedMember("工程目录已替换")
        with ExitStack() as stack:
            current = top
            for name in parts:
                if not rule_files.valid_component(name):
                    raise fs.ProtectedMember("工程目录名无效")
                current = stack.enter_context(fs.child_fd(current, name, share=3))
                if not rule_files.is_directory(os.fstat(current)):
                    raise fs.ProtectedMember("需要普通工程目录")
                try:
                    with fs.child_fd(current, ".sciauto", share=3):
                        raise fs.ProtectedMember("子工程需要独立授权")
                except FileNotFoundError:
                    pass
            yield current


@contextmanager
def open_file(root, relative, root_key=None, *, expected_parent=None):
    parts = relative.split("/")
    if not all(rule_files.valid_component(n) and n.casefold() != ".sciauto" for n in parts):
        raise fs.ProtectedMember("工程文件名无效")
    with directory(root, parts[:-1], root_key) as parent, fs.child_fd(parent, parts[-1]) as fd:
        if expected_parent is not None and not os.path.samestat(os.fstat(parent),os.fstat(expected_parent)):
            raise fs.ProtectedMember("读取期间工程目录已更改")
        st = os.fstat(fd)
        if not stat.S_ISREG(st.st_mode) or st.st_nlink != 1 or getattr(st, "st_file_attributes", 0) & fs.REPARSE:
            raise fs.ProtectedMember("需要单一普通工程文件")
        with os.fdopen(os.dup(fd), "rb") as stream:
            yield stream
        with directory(root, parts[:-1], root_key) as fresh, fs.child_fd(fresh, parts[-1]) as current:
            if rule_files.signature(st) != rule_files.signature(os.fstat(current)):
                raise fs.ProtectedMember("读取期间工程文件已更改")


def walk(root, relative="", *, root_key=None, recursive=True, excluded=(), skipped=None):
    """Yield permitted member names and metadata. Never descend into another project."""
    parts = relative.split("/") if relative else []
    with directory(root, parts, root_key) as parent:
        children = sorted(fs.entries(parent), key=lambda row: row[0].casefold())
        for name, flags in children:
            if name in (".", "..") or name.casefold() in excluded:
                continue
            path = "/".join([*parts, name])
            try:
                if flags & fs.REPARSE:
                    raise fs.ProtectedMember("链接成员")
                if flags & fs.DIRECTORY:
                    with directory(root, [*parts, name], root_key):
                        yield path, True, 0
                    if recursive:
                        yield from walk(root, path, root_key=root_key, excluded=excluded, skipped=skipped)
                else:
                    with open_file(root, path, root_key) as src:
                        size = os.fstat(src.fileno()).st_size
                    yield path, False, size
            except (FileNotFoundError, NotADirectoryError, PermissionError):
                if skipped is not None:
                    skipped.append(path)
