"""Bounded read-only checks for project files used by workflows and figures."""
from contextlib import ExitStack, contextmanager
import hashlib
import os

from . import hooks, member_io, rule_files


AUTO_BYTES = 8 * 1024**2
MAX_HELD_READS = 64


class Deferred(Exception):
    pass


class Changed(ValueError):
    """An observed dependency changed during inspection."""


class _ExactReader:
    """Let file_digest reuse its buffer, but never read past the size plus an EOF probe."""
    def __init__(self, stream, size):
        self.stream = stream
        self.remaining = size

    def readable(self):
        return self.stream.readable()

    def readinto(self, buffer):
        chunk = memoryview(buffer)[:min(1 << 20, self.remaining + 1)]
        count = self.stream.readinto(chunk)
        if count is None or not 0 <= count <= self.remaining:
            raise Changed("核验期间文件长度发生变化，请重试。")
        if not count and self.remaining:
            raise Changed("核验时文件未完整读出，请重试。")
        self.remaining -= count
        return count


class FileCheck:
    """Hash a shared dependency once per inspection. Never reuse across requests."""
    def __init__(self, project, full, *, batch=None):
        if batch is not None and (not full or batch.project is not project or batch.remaining is not None):
            raise ValueError("仅允许同工程完整核验共享摘要")
        self._batch = batch
        self._held = None
        self._missing = set()
        self.project = project
        self.remaining = None if full else AUTO_BYTES
        self.files = {}
        self._sizes = {}
        self._check_access()

    def _check_access(self):
        if hooks._list_blind_locks_readonly(self.project.path, strict=True):
            raise PermissionError("盲态工程不可核对文件摘要。")

    @contextmanager
    def hold_reads(self):
        """Retain Windows read-only sharing briefly, never across a compile or a write."""
        if self._batch is not None or self.files or self._held is not None or self.remaining is not None:
            raise ValueError("仅支持独立的完整文件核验。")
        with ExitStack() as held:
            # POSIX descriptor lifetime alone does not prevent concurrent writes.
            self._held = held if os.name == "nt" else None
            try:
                yield
            finally:
                self._held = None

    def _retain(self, stream):
        if self._held is None:
            return
        if len(self.files) < MAX_HELD_READS:
            try:
                # member_io opens with FILE_SHARE_READ. A dup retains that restriction.
                self._held.callback(os.close, os.dup(stream.fileno()))
                return
            except OSError:
                pass
        self._held.close()
        self._held = None

    def recheck(self):
        """Only a complete set of still-held reads can be reused."""
        if self._held is not None:
            return self
        self.finish()
        return FileCheck(self.project, full=True)

    def note_missing(self, path):
        owner = self._batch or self
        if path in owner.files:
            raise Changed("核验期间文件已消失，请重试。")
        owner._missing.add(path)

    def sizes(self):
        """Byte counts bound to the hashed handles, never a later path.stat()."""
        return dict(self._sizes)

    def _measure(self, path):
        relative = path.relative_to(self.project.path).as_posix()
        with member_io.open_file(self.project.path, relative, self.project.key) as stream:
            before = os.fstat(stream.fileno())
            stamp = rule_files.signature(before)
            if self.remaining is not None:
                self.remaining -= before.st_size
                if self.remaining < 0:
                    raise Deferred
            reader = _ExactReader(stream, before.st_size)
            digest = hashlib.file_digest(reader, "sha256").hexdigest()
            if reader.remaining or rule_files.signature(os.fstat(stream.fileno())) != stamp:
                raise Changed("核验期间文件发生变化，请重试。")
            self._retain(stream)
        # open_file reopens the relative path under the project key on exit.
        self._sizes[relative] = before.st_size
        self.files[path] = stamp, digest, relative

    def digest(self, path):
        if path in self._missing:
            raise Changed("核验期间缺失的文件已出现，请重试。")
        if path not in self.files:
            if self._batch is None:
                self._measure(path)
            else:
                # Reuse a single hash per page without inflating this workflow's fileCount.
                self._batch.digest(path)
                self.files[path] = self._batch.files[path]
                relative = self.files[path][2]
                self._sizes[relative] = self._batch._sizes[relative]
        return self.files[path][1]

    def finish(self):
        self._check_access()
        if any(path.is_file() for path in self._missing):
            raise Changed("核验时缺失的文件已出现，请重试。")
        # Compare two handle signatures. Windows path.stat() may give a different ctime.
        for stamp, _, relative in self.files.values():
            with member_io.open_file(self.project.path, relative, self.project.key) as stream:
                if rule_files.signature(os.fstat(stream.fileno())) != stamp:
                    raise Changed("核验时文件又发生了变化，请重试。")
