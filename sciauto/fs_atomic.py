"""Pure L0 Cross-Thread & Cross-Process Atomic File Primitives (`sciauto/fs_atomic.py`).

Eliminates TOCTOU read-modify-write lost updates and Windows `PermissionError` races on `.sciauto/*.json`
and `.jsonl` control-plane files. Zero imports from `workbench`, `frontend`, `release`, or `tools`.
"""
from __future__ import annotations

from contextlib import contextmanager
import json
import os
from pathlib import Path
import secrets
from threading import RLock
import time
from typing import Any, Callable, TypeVar
from weakref import WeakValueDictionary

from .json_codec import strict_loads

T = TypeVar("T")

_META_LOCK = RLock()
_PATH_RLOCKS = WeakValueDictionary()


def _norm_key(path: str | Path) -> str:
    return os.path.normcase(str(Path(path).resolve(strict=False)))


def get_path_rlock(path: str | Path) -> RLock:
    key = _norm_key(path)
    with _META_LOCK:
        lock = _PATH_RLOCKS.get(key)
        if lock is None:
            # Holders and waiters retain the lock. Only unused entries may disappear.
            lock = RLock()
            _PATH_RLOCKS[key] = lock
        return lock


@contextmanager
def cross_process_lock(target: str | Path, *, timeout_sec: float = 10.0, byte_offset: int = 0):
    """Acquire both an in-process reentrant lock and an OS-level advisory lock file."""
    p = Path(target)
    rlock = get_path_rlock(p)
    timeout = max(0.2, float(timeout_sec))
    deadline = time.monotonic() + timeout
    if not rlock.acquire(timeout=timeout):
        raise TimeoutError(f"Timed out acquiring file lock for {p}")
    try:
        p.parent.mkdir(parents=True, exist_ok=True)
        lock_file = p.with_name(f".{p.name}.sciauto.lock")
        fd = os.open(str(lock_file), os.O_CREAT | os.O_RDWR, 0o600)
        locked_os = False
        try:
            if os.name == "nt":
                import msvcrt

                while True:
                    try:
                        os.lseek(fd, byte_offset, os.SEEK_SET)
                        msvcrt.locking(fd, msvcrt.LK_NBLCK, 1)
                        locked_os = True
                        break
                    except OSError:
                        if time.monotonic() >= deadline:
                            raise TimeoutError(f"Timed out acquiring file lock for {p}")
                        time.sleep(0.01)
            else:
                import fcntl

                while True:
                    try:
                        fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
                        locked_os = True
                        break
                    except OSError:
                        if time.monotonic() >= deadline:
                            raise TimeoutError(f"Timed out acquiring file lock for {p}")
                        time.sleep(0.01)
            yield
        finally:
            if locked_os:
                try:
                    if os.name == "nt":
                        import msvcrt

                        os.lseek(fd, byte_offset, os.SEEK_SET)
                        msvcrt.locking(fd, msvcrt.LK_UNLCK, 1)
                    else:
                        import fcntl

                        fcntl.flock(fd, fcntl.LOCK_UN)
                except OSError:
                    pass
            try:
                os.close(fd)
            except OSError:
                pass
    finally:
        rlock.release()


def atomic_write_bytes(target: str | Path, data: bytes, *, retry_perm: bool = True,
                       fsync: bool = True, mode: int = 0o600) -> None:
    """Write `data` to a sibling temp file, fsync, and atomically `os.replace` onto `target`."""
    dest = Path(target)
    if dest.is_symlink():
        raise PermissionError(f"Refusing atomic write through symlink: {dest}")
    dest.parent.mkdir(parents=True, exist_ok=True)
    tmp = dest.with_name(f".{dest.name}.{os.getpid()}.{secrets.token_hex(6)}.tmp")
    fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_EXCL | getattr(os, "O_BINARY", 0), mode)
    try:
        with os.fdopen(fd, "wb") as fh:
            fh.write(data)
            if fsync:
                fh.flush()
                os.fsync(fh.fileno())
        attempts = (12 if os.name == "nt" else 2) if retry_perm else 1
        for idx in range(attempts):
            try:
                os.replace(tmp, dest)
                return
            except PermissionError:
                if idx == attempts - 1:
                    raise
                time.sleep(0.008 * (idx + 1))
    except BaseException:
        tmp.unlink(missing_ok=True)
        raise


def atomic_write_json(
    target: str | Path,
    payload: Any,
    *,
    indent: int = 2,
    on_written: Callable[[Path, bytes], None] | None = None,
) -> bytes:
    dest = Path(target)
    raw = (json.dumps(payload, ensure_ascii=False, indent=indent, allow_nan=False) + "\n").encode("utf-8")
    atomic_write_bytes(dest, raw, retry_perm=True)
    if on_written is not None:
        on_written(dest, raw)
    return raw


def read_json_state(target: str | Path, default_factory: Callable[[], T]) -> T:
    """Initialize missing state only. An unreadable existing file must survive a failed update."""
    path = Path(target)
    if path.is_symlink():
        raise PermissionError("不能通过符号链接读写工程记录")
    try:
        raw = path.read_bytes()
    except FileNotFoundError:
        return default_factory()
    try:
        data = strict_loads(raw)
        if data is None or (default_factory in (dict, list) and not isinstance(data, default_factory)):
            raise ValueError("记录为空或类型不符")
        return data
    except ValueError as exc:
        raise ValueError(f"工程记录 {path.name} 已损坏，原文件已保留") from exc


def read_json_safe(target: str | Path, default: Any = None) -> Any:
    p = Path(target)
    if not p.is_file() or p.is_symlink():
        return default() if callable(default) else default
    try:
        return json.loads(p.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return default() if callable(default) else default


def locked_json_update(
    target: str | Path,
    mutator_fn: Callable[[Any], Any],
    *,
    default_factory: Callable[[], Any] = dict,
    on_written: Callable[[Path, bytes], None] | None = None,
) -> Any:
    """Execute an atomic `read -> mutator_fn(state) -> atomic_write_json` under cross-process file lock."""
    dest = Path(target)
    with cross_process_lock(dest):
        current = read_json_state(dest, default_factory)
        updated = mutator_fn(current)
        atomic_write_json(dest, updated, on_written=on_written)
        return updated


def locked_jsonl_append(
    target: str | Path,
    record: dict[str, Any],
    *,
    on_written: Callable[[Path, bytes], None] | None = None,
) -> bytes:
    """Thread-safe and process-safe JSONL single-record append."""
    dest = Path(target)
    if dest.is_symlink():
        raise PermissionError(f"Refusing JSONL append through symlink: {dest}")
    line = (json.dumps(record, ensure_ascii=False, allow_nan=False) + "\n").encode("utf-8")
    with cross_process_lock(dest):
        dest.parent.mkdir(parents=True, exist_ok=True)
        with dest.open("ab") as fh:
            fh.write(line)
            fh.flush()
            os.fsync(fh.fileno())
        if on_written is not None:
            on_written(dest, dest.read_bytes())
    return line
