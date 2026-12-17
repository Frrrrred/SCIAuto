"""Size budgets for individually approved, streamed inputs and bounded output archives."""
from dataclasses import dataclass
import hashlib
import os
from pathlib import Path
import shutil
from typing import Callable

from sciauto.contracts import DomainError
from . import member_io
from .delimited_records import MAX_BYTES as MAX_OUTPUT_BYTES


MAX_INPUT_BYTES = 8 << 30
CHUNK_BYTES = 1 << 20


def _changed():
    return DomainError("recompute_changed", "文件长度或摘要与审批不符，未发布结果。请重新核对。", http_status=409)


def describe(lengths, inputs, originals):
    """The archive only contains paired outputs. Source inputs remain references."""
    source = sum(lengths[p] for p in inputs)
    before = sum(lengths[p] for p in originals)
    if source > MAX_INPUT_BYTES:
        raise DomainError("recompute_changed", "本机副本输入合计超过 8 GiB，请缩小范围。", http_status=409)
    if before > MAX_OUTPUT_BYTES:
        raise DomainError("recompute_changed", "对比包原件合计超过 32 MiB，已保留原件并停止重跑。", http_status=409)
    return dict(schemaVersion=1, inputBytes=source, originalBytes=before, chunkBytes=CHUNK_BYTES,
                digest="sha256", policy="declared-local-v1")


def require_space(root, size):
    # Allow for the tool's pre-execution raw-data backup, bounded outputs and checkpoint.
    if shutil.disk_usage(root).free < 2 * size + 2 * MAX_OUTPUT_BYTES:
        raise DomainError("copy_space", "临时盘空间不足，无法安全暂存输入和备份。请释放空间或缩小范围。",
                          http_status=409)


def transfer(source, destination, size, expected, guard):
    """Read exactly the reviewed size and prove EOF; never trust an earlier digest or a path stamp."""
    digest = hashlib.sha256()
    remaining = size
    guard()
    until_check = 32 << 20
    while remaining:
        block = source.read(min(CHUNK_BYTES, remaining))
        if not block:
            raise _changed()
        if destination is not None and destination.write(block) != len(block):
            raise _changed()
        digest.update(block)
        remaining -= len(block)
        until_check -= len(block)
        if until_check <= 0:
            guard()
            until_check = 32 << 20
    if source.read(1) or digest.hexdigest() != expected:
        raise _changed()
    guard()


@dataclass(frozen=True)
class Source:
    root: Path
    key: tuple | None
    name: str
    size: int
    digest: str
    guard: Callable[[], None]

    def copy(self, target):
        # Exclusive creation in an empty private step directory. Never link the original.
        with target.open("xb") as destination:
            self.verify(destination)

    def verify(self, destination=None):
        self.guard()
        with member_io.open_file(self.root, self.name, self.key) as source:
            if os.fstat(source.fileno()).st_size != self.size:
                raise _changed()
            transfer(source, destination, self.size, self.digest, self.guard)


def verify_staged(root, hashes, guard):
    for name, expected in hashes.items():
        with member_io.open_file(root, name) as stream:
            size = os.fstat(stream.fileno()).st_size
            if size > MAX_INPUT_BYTES:
                raise _changed()
            transfer(stream, None, size, expected, guard)


def sources(project, prepared, guard):
    return {name: Source(project.path, project.key, name, prepared["lengths"][name], digest, guard)
            for name, digest in prepared["inputs"].items()}


def recheck(project, prepared, guard):
    """Validate the full evidence set, including original files not in the selected branch."""
    check = prepared["check"]
    check.finish()
    for name, expected in prepared["live"].items():
        Source(project.path, project.key, name, prepared["lengths"][name], expected, guard).verify()
    check.finish()
