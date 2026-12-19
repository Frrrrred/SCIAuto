"""Stream private local cold copies through the existing no-follow member handles."""
from contextlib import contextmanager
import hashlib
import os
from pathlib import Path
import re
import stat
import sys
import tempfile

from . import rule_files, scoped_handles as fs
from .identity import directory_key, private_directory
from .project_recovery_checks import DATABASE, MEMORY, PROVENANCE, require
from .provenance import PLACEHOLDER_SHA256
from .research_contracts import _private_snapshot_member

_FLOW = re.compile(r"\.sciauto/workflows/(?:[a-zA-Z][a-zA-Z0-9_-]{0,63}\.json|\.[a-zA-Z][a-zA-Z0-9_-]{0,63}\.(?:dispatch|json)\.sciauto\.lock)")
_FOLDERS = {".sciauto", ".sciauto/workflows", ".sciauto-progress", ".sciauto/memory", ".sciauto/memory/topics"}
_DATABASES = {DATABASE, PROVENANCE, MEMORY}


def path(value):
    result = Path(value).absolute()
    require(not result.drive.startswith("\\\\") and ".." not in result.parts, "只支持本地无重定向路径。")
    require(rule_files.valid_component(result.name), "目录名称无效。")
    directory_key(result.parent)
    return result


def _allowed(name, rel, flags):
    require(rule_files.valid_component(name) and not flags & fs.REPARSE, "工程成员含不安全名称或重定向。")
    lower = name.casefold()
    if rel.casefold().startswith(".sciauto") or lower==".sciauto":
        known = rel in _FOLDERS if flags & fs.DIRECTORY else rel in _DATABASES or _FLOW.fullmatch(rel)
        require(known, "存在不支持的控制文件、活动日志、子工程或断点。")
    else:
        require(lower != "credentials" and not _private_snapshot_member(rel), "不支持私钥、凭据或独立外部仓库。")


def _file(fd, info, target):
    require(stat.S_ISREG(info.st_mode) and info.st_nlink == 1, "不支持链接或特殊文件。")
    digest = hashlib.sha256()
    size = 0
    output = None if target is None else target.open("xb")
    try:
        while data := os.read(fd, 1<<20):
            digest.update(data)
            size += len(data)
            if output:
                output.write(data)
        if output:
            output.flush()
            os.fsync(output.fileno())
    finally:
        if output:
            output.close()
    require(size==info.st_size and rule_files.signature(info)==rule_files.signature(os.fstat(fd)),
            "读取期间文件发生变化。")
    value = digest.hexdigest()
    require(value != PLACEHOLDER_SHA256, "项目含盲法占位文件，不能离线复制。")
    return value


def _header(fd):
    # SQLite immutable mode masks WAL. Detect it before opening any writable connection.
    header = os.read(fd, 20)
    require(header.startswith(b"SQLite format 3\0") and header[18:20]==b"\x01\x01",
            "请先用原软件安全关闭 WAL 数据库或检查文件头。")
    os.lseek(fd, 0, os.SEEK_SET)


def _visit(parent, prefix, result, target):
    for name, flags in sorted(fs.entries(parent)):
        if name in (".",".."):
            continue
        rel = prefix + name
        _allowed(name,rel,flags)
        destination = target/name if target else None
        with fs.child_fd(parent,name,share=3 if flags & fs.DIRECTORY or rel==DATABASE else 1) as fd:
            info = os.fstat(fd)
            require(not getattr(info,"st_file_attributes",0) & fs.REPARSE,"成员已变化。")
            if rule_files.is_directory(info):
                result[rel+"/"] = None
                if destination:
                    destination.mkdir(mode=0o700)
                _visit(fd,rel+"/",result,destination)
            else:
                if rel in _DATABASES:
                    _header(fd)
                result[rel] = _file(fd,info,destination)


def inventory(root, target=None):
    result = {}
    with rule_files.directory(root, []) as parent:
        _visit(parent,"",result,target)
    require(DATABASE in result and ".sciauto/" in result, "工程不完整。")
    return result


def _publish(stage, dest, parent_fd):
    if os.name=="nt":
        stage.rename(dest)  # MoveFileEx without replacement, including empty directories.
    elif sys.platform=="linux":
        from .scaffold_linux import rename_new
        with fs.path_fd(stage.parent) as fd:
            rename_new(fd,stage.name,parent_fd,dest.name)
    else:
        raise OSError("当前系统不支持安全发布。")


def _validate_target(source, dest):
    require(not os.path.lexists(dest), "目标已存在，保留原件，请选择新目录。")
    require(not dest.is_relative_to(source), "目标不可放在原目录内。")
    require(not any(os.path.lexists(p / "manifest.json") and os.path.lexists(p / "payload") for p in dest.parents),
            "目标不能放在已有冷备快照内。")
    require(not any(os.path.lexists(p/".sciauto") for p in dest.parents),"目标不能放在已有工程内。")


@contextmanager
def stage_copy(source, dest):
    _validate_target(source,dest)
    stamp = directory_key(dest.parent)
    with fs.path_fd(dest.parent) as parent, tempfile.TemporaryDirectory(dir=dest.parent,prefix=".recovery-") as tmp:
        stage = Path(tmp)/"fresh"
        private_directory(stage)
        key = directory_key(stage)
        yield stage
        _validate_target(source,dest)
        require(stamp==directory_key(dest.parent) and key==directory_key(stage), "目标目录对象已变化。")
        _publish(stage,dest,parent)
