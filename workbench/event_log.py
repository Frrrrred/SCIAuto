"""F-1 Unified trust-domain event bus (`run_events`) & Host Control-Plane Ledger.
Strictly separates host-observed facts (`origin='host'`) from model claims (`origin='model'`)
and user inputs (`origin='user'`), authenticating live session events via an ephemeral in-RAM
HMAC (`attestation='inproc_verified'`) and tagging pre-restart persisted rows separately
(`attestation='persisted_same_user'`).
"""
from __future__ import annotations
from collections import deque
from contextlib import contextmanager
import ctypes as ct
import hashlib
import hmac
import json
import os
from pathlib import Path
import sqlite3
import stat
import threading
import time
import uuid

from .identity import is_reparse_or_link

if os.name == "nt":
    from ctypes import wintypes as wt
    import msvcrt as _msvcrt
else:
    import fcntl as _fcntl

ALLOWED_ORIGINS = frozenset({"host", "model", "user"})
ALLOWED_KINDS = frozenset({"text_delta", "thought_delta", "tool_call", "tool_result", "step", "focus", "status", "fact", "approval", "checkpoint", "stall", "budget"})
COALESCABLE_KINDS = frozenset({"text_delta", "thought_delta"})

_CREATE_TABLE_SQL = "CREATE TABLE IF NOT EXISTS run_events (event_id INTEGER PRIMARY KEY AUTOINCREMENT, run_id TEXT NOT NULL, parent_run_id TEXT, actor TEXT NOT NULL, seq INTEGER NOT NULL, ts_ms INTEGER NOT NULL, kind TEXT NOT NULL, origin TEXT NOT NULL CHECK (origin IN ('host', 'model', 'user')), payload_json TEXT NOT NULL, payload_sha256 TEXT NOT NULL, UNIQUE (run_id, seq))"
_CREATE_INDEX_SQL = "CREATE INDEX IF NOT EXISTS idx_run_events_run_seq ON run_events(run_id, seq)"
SCHEMA = _CREATE_TABLE_SQL + ";\n" + _CREATE_INDEX_SQL + ";\n"

# Ephemeral in-RAM-only process secret: no child subprocess can ever read or forge `r_mac`!
_PROC_EVENT_KEY = os.urandom(32)
_PROCESS_BOOT_NS = time.time_ns()
_DPAPI_CACHE_LOCK = threading.Lock()
_DPAPI_KEY_CACHE: dict[str, bytes] = {}
_EVENT_SNAP_LOCK = threading.Lock()
_BOOT_EVENT_SNAPSHOT: dict[str, tuple[int, dict[int, tuple]]] = {}

_XPROC_GUARD = threading.Lock()
_XPROC_TABLE: dict[str, tuple[threading.RLock, list[int]]] = {}


def _ctrl_key(path: str | Path) -> str:
    try:
        return os.path.normcase(os.path.realpath(os.path.abspath(str(path))))
    except OSError:
        return os.path.normcase(os.path.abspath(str(path)))


@contextmanager
def cross_process_file_lock(lock_path: str | Path, timeout_s: float = 15.0):
    """Reentrant in-process (`RLock`) AND mutually exclusive across OS processes (`msvcrt.locking` / `fcntl.flock`)."""
    lp = Path(lock_path)
    lp.parent.mkdir(parents=True, exist_ok=True)
    lk_key = _ctrl_key(lp)
    with _XPROC_GUARD:
        entry = _XPROC_TABLE.get(lk_key)
        if entry is None:
            entry = (threading.RLock(), [0, -1])
            _XPROC_TABLE[lk_key] = entry
        rlock, state_box = entry

    rlock.acquire()
    acquired_os = False
    try:
        if state_box[0] == 0:
            fd = os.open(lp, os.O_RDWR | os.O_CREAT | getattr(os, "O_BINARY", 0), 0o600)
            try:
                if os.lseek(fd, 0, os.SEEK_END) == 0:
                    os.write(fd, b"\x00")
                os.lseek(fd, 0, os.SEEK_SET)
                if os.name == "nt":
                    deadline = time.monotonic() + timeout_s
                    while True:
                        try:
                            os.lseek(fd, 0, os.SEEK_SET)
                            _msvcrt.locking(fd, _msvcrt.LK_NBLCK, 1)
                            break
                        except OSError:
                            if time.monotonic() >= deadline:
                                raise TimeoutError(f"跨进程安全文件锁等待超时: {lp}")
                            time.sleep(0.02)
                else:
                    _fcntl.flock(fd, _fcntl.LOCK_EX)
                state_box[1] = fd
                acquired_os = True
            except BaseException:
                os.close(fd)
                raise
        state_box[0] += 1
        yield
    finally:
        if state_box[0] > 0:
            state_box[0] -= 1
        if acquired_os and state_box[0] == 0 and state_box[1] >= 0:
            fd_close = state_box[1]
            state_box[1] = -1
            try:
                if os.name == "nt":
                    os.lseek(fd_close, 0, os.SEEK_SET)
                    _msvcrt.locking(fd_close, _msvcrt.LK_UNLCK, 1)
                else:
                    _fcntl.flock(fd_close, _fcntl.LOCK_UN)
            except OSError:
                pass
            try:
                os.close(fd_close)
            except OSError:
                pass
        rlock.release()


if os.name == "nt":
    from .identity import local_free as _crypt_local_free

    class _DATA_BLOB(ct.Structure):
        _fields_ = [("cbData", wt.DWORD), ("pbData", ct.POINTER(ct.c_char))]

    _CRYPT32 = ct.WinDLL("crypt32", use_last_error=True, winmode=0x800)
    _CRYPT_PROTECT = _CRYPT32.CryptProtectData
    _CRYPT_PROTECT.argtypes = [
        ct.POINTER(_DATA_BLOB),
        wt.LPCWSTR,
        ct.POINTER(_DATA_BLOB),
        ct.c_void_p,
        ct.c_void_p,
        wt.DWORD,
        ct.POINTER(_DATA_BLOB),
    ]
    _CRYPT_PROTECT.restype = wt.BOOL
    _CRYPT_UNPROTECT = _CRYPT32.CryptUnprotectData
    _CRYPT_UNPROTECT.argtypes = [
        ct.POINTER(_DATA_BLOB),
        ct.c_void_p,
        ct.POINTER(_DATA_BLOB),
        ct.c_void_p,
        ct.c_void_p,
        wt.DWORD,
        ct.POINTER(_DATA_BLOB),
    ]
    _CRYPT_UNPROTECT.restype = wt.BOOL


def dpapi_protect(raw: bytes, label: str = "SCIAutoVault") -> bytes:
    if os.name != "nt":
        return bytes(raw)
    buf = ct.create_string_buffer(bytes(raw), len(raw))
    in_blob = _DATA_BLOB(len(raw), buf)
    out_blob = _DATA_BLOB()
    if not _CRYPT_PROTECT(ct.byref(in_blob), label, None, None, None, 1, ct.byref(out_blob)):
        raise OSError("Windows DPAPI CryptProtectData 调用失败")
    try:
        return ct.string_at(out_blob.pbData, out_blob.cbData)
    finally:
        _crypt_local_free(out_blob.pbData)


def dpapi_unprotect(enc: bytes) -> bytes:
    if os.name != "nt":
        return bytes(enc)
    buf = ct.create_string_buffer(bytes(enc), len(enc))
    in_blob = _DATA_BLOB(len(enc), buf)
    out_blob = _DATA_BLOB()
    if not _CRYPT_UNPROTECT(ct.byref(in_blob), None, None, None, None, 1, ct.byref(out_blob)):
        raise PermissionError("Windows DPAPI CryptUnprotectData 校验失败（密钥已损坏或非本机当前用户创建）")
    try:
        return ct.string_at(out_blob.pbData, out_blob.cbData)
    finally:
        _crypt_local_free(out_blob.pbData)


def ensure_private_host_dir(dir_path: Path) -> Path:
    p = Path(dir_path).resolve()
    p.parent.mkdir(parents=True, exist_ok=True)
    if not p.exists():
        if os.name == "nt":
            try:
                from .identity import private_directory

                private_directory(p)
            except FileExistsError:
                pass
            except Exception:
                p.mkdir(mode=0o700, parents=True, exist_ok=True)
        else:
            p.mkdir(mode=0o700, parents=True, exist_ok=True)
    return p


def host_vault_path() -> Path:
    override = os.environ.get("SCIAUTO_BLIND_VAULT_DIR", "").strip()
    return Path(override) if override else (Path.home() / ".sciauto_blind_vault")


def get_host_vault_root() -> Path:
    return ensure_private_host_dir(host_vault_path())


def _write_excl_fsync(dest: Path, data: bytes, *, ignore_oserror: bool = False) -> None:
    try:
        fd = os.open(dest, os.O_WRONLY | os.O_CREAT | os.O_EXCL | getattr(os, "O_BINARY", 0), 0o600)
        with os.fdopen(fd, "wb") as f:
            f.write(data)
            f.flush()
            os.fsync(f.fileno())
    except FileExistsError:
        pass
    except OSError:
        if not ignore_oserror:
            raise


def get_or_create_dpapi_secret(filename: str, label: str = "SCIAutoSecret", *, allow_create: bool = True) -> bytes:
    """Load or exclusively create a 32-byte DPAPI secret; NEVER silently rotate an already-cached in-RAM secret!"""
    vault_root = get_host_vault_root()
    key_file = vault_root / filename
    cache_id = _ctrl_key(key_file)
    with cross_process_file_lock(vault_root / f".{filename}.lock"):
        with _DPAPI_CACHE_LOCK:
            cached = _DPAPI_KEY_CACHE.get(cache_id)
            if cached is not None:
                if not key_file.is_file():
                    _write_excl_fsync(key_file, dpapi_protect(cached, label=label), ignore_oserror=True)
                return cached
            if key_file.is_file():
                secret = dpapi_unprotect(key_file.read_bytes())
                if len(secret) != 32:
                    raise PermissionError(f"宿主安全密钥长度异常: {key_file}")
                _DPAPI_KEY_CACHE[cache_id] = secret
                return secret
            if not allow_create:
                raise FileNotFoundError(f"宿主安全密钥文件缺失，拒绝静默轮换密钥: {key_file}")
            _write_excl_fsync(key_file, dpapi_protect(os.urandom(32), label=label))
            disk_secret = dpapi_unprotect(key_file.read_bytes())
            if len(disk_secret) != 32:
                raise PermissionError(f"写入后复验宿主安全密钥失败: {key_file}")
            _DPAPI_KEY_CACHE[cache_id] = disk_secret
            return disk_secret


def _sha256_str(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def _event_mac_input(run_id: str, parent_run_id: str | None, actor: str, seq: int, ts_ms: int, kind: str, origin: str, digest: str) -> bytes:
    return f"{run_id}\x00{parent_run_id or ''}\x00{actor}\x00{seq}\x00{ts_ms}\x00{kind}\x00{origin}\x00{digest}".encode("utf-8")


def _event_key_id(secret: bytes) -> str:
    return hashlib.sha256(b"sciauto-event-key-id|" + secret).hexdigest()[:12]


def get_or_create_event_p_key(*, allow_create: bool) -> tuple[str, bytes]:
    """Load or once-only initialize `event_mac.dpapi` + `event_mac_key_id.txt`; NEVER rotate once initialized!"""
    vault_root = get_host_vault_root()
    key_file, marker_file = vault_root / "event_mac.dpapi", vault_root / "event_mac_key_id.txt"
    cache_id = _ctrl_key(key_file)
    with cross_process_file_lock(vault_root / ".event_mac.dpapi.lock"):
        with _DPAPI_CACHE_LOCK:
            cached = _DPAPI_KEY_CACHE.get(cache_id)
            if cached is not None:
                kid = _event_key_id(cached)
                if not key_file.is_file():
                    _write_excl_fsync(key_file, dpapi_protect(cached, label="SCIAutoEventMAC"), ignore_oserror=True)
                if not marker_file.is_file():
                    _write_excl_fsync(marker_file, (kid + "\n").encode("ascii"), ignore_oserror=True)
                return kid, cached
            if key_file.is_file():
                secret = dpapi_unprotect(key_file.read_bytes())
                if len(secret) != 32:
                    raise PermissionError(f"宿主安全密钥长度异常: {key_file}")
                kid = _event_key_id(secret)
                if marker_file.is_file():
                    recorded_kid = marker_file.read_text(encoding="utf-8", errors="replace").strip()
                    if recorded_kid and recorded_kid != kid:
                        raise PermissionError("检测到宿主事件密钥与历史密钥指纹不匹配（疑似被外部进程替换），拒绝信任")
                else:
                    _write_excl_fsync(marker_file, (kid + "\n").encode("ascii"), ignore_oserror=True)
                _DPAPI_KEY_CACHE[cache_id] = secret
                return kid, secret
            if marker_file.is_file() or not allow_create:
                raise FileNotFoundError(f"宿主安全密钥文件缺失，严禁静默轮换全局事件密钥: {key_file}")
            _write_excl_fsync(key_file, dpapi_protect(os.urandom(32), label="SCIAutoEventMAC"))
            disk_secret = dpapi_unprotect(key_file.read_bytes())
            if len(disk_secret) != 32:
                raise PermissionError(f"写入后复验宿主安全密钥失败: {key_file}")
            kid = _event_key_id(disk_secret)
            _write_excl_fsync(marker_file, (kid + "\n").encode("ascii"))
            _DPAPI_KEY_CACHE[cache_id] = disk_secret
            return kid, disk_secret


def _sign_event_fields(
    run_id: str,
    parent_run_id: str | None,
    actor: str,
    seq: int,
    ts_ms: int,
    kind: str,
    origin: str,
    raw_json: str,
    *,
    db_key: str | None = None,
    allow_create_key: bool = True,
) -> tuple[str, str]:
    digest = _sha256_str(raw_json)
    msg = _event_mac_input(run_id, parent_run_id, actor, seq, ts_ms, kind, origin, digest)
    r_mac = hmac.new(_PROC_EVENT_KEY, msg, hashlib.sha256).hexdigest()
    # `:memory:` DBs NEVER touch or mint the global persisted DPAPI keyfile!
    if db_key is None:
        return digest, f"{digest}:mem:none:{r_mac}"
    kid, p_key = get_or_create_event_p_key(allow_create=allow_create_key)
    p_mac = hmac.new(p_key, msg, hashlib.sha256).hexdigest()
    return digest, f"{digest}:{kid}:{p_mac}:{r_mac}"


def _init_boot_event_snapshot_if_needed(db: sqlite3.Connection, db_key: str | None) -> None:
    if not db_key:
        return
    with _EVENT_SNAP_LOCK:
        if db_key in _BOOT_EVENT_SNAPSHOT:
            return
    boot_rows: dict[int, tuple] = {}
    max_id = 0
    try:
        db_p = Path(db_key)
        if db_p.is_file() and db_p.stat().st_mtime_ns <= _PROCESS_BOOT_NS:
            kid, p_key = get_or_create_event_p_key(allow_create=False)
            cur = db.execute(
                "SELECT event_id, run_id, parent_run_id, actor, seq, ts_ms, kind, origin, payload_json, payload_sha256 "
                "FROM run_events ORDER BY event_id ASC"
            )
            for row in cur:
                ev_id = int(row[0])
                if ev_id > max_id:
                    max_id = ev_id
                parts = str(row[9] or "").split(":")
                if len(parts) not in (3, 4):
                    continue
                digest = _sha256_str(str(row[8] or ""))
                if parts[0] != digest:
                    continue
                if len(parts) == 4 and parts[1] != kid:
                    continue
                p_sig = parts[2] if len(parts) == 4 else parts[1]
                msg = _event_mac_input(row[1], row[2], row[3], int(row[4]), int(row[5]), row[6], row[7], digest)
                exp_p = hmac.new(p_key, msg, hashlib.sha256).hexdigest()
                if hmac.compare_digest(p_sig, exp_p):
                    boot_rows[ev_id] = (row[1], row[2], row[3], int(row[4]), int(row[5]), row[6], row[7], digest)
    except Exception:
        boot_rows = {}
        max_id = 0
    with _EVENT_SNAP_LOCK:
        _BOOT_EVENT_SNAPSHOT.setdefault(db_key, (max_id, boot_rows))


def _verify_event_row(
    db_key: str | None,
    ev_id: int,
    run_id: str,
    parent_run_id: str | None,
    actor: str,
    seq: int,
    ts_ms: int,
    kind: str,
    origin: str,
    raw_json: str,
    stored_sig: str,
) -> tuple[str, str] | None:
    parts = str(stored_sig or "").split(":")
    if len(parts) not in (3, 4):
        return None
    digest = _sha256_str(raw_json)
    if parts[0] != digest:
        return None
    msg = _event_mac_input(run_id, parent_run_id, actor, seq, ts_ms, kind, origin, digest)
    # 1) Check in-RAM `_PROC_EVENT_KEY` (`r_mac`, always `parts[-1]`) FIRST:
    exp_r = hmac.new(_PROC_EVENT_KEY, msg, hashlib.sha256).hexdigest()
    if hmac.compare_digest(parts[-1], exp_r):
        return digest, "inproc_verified"
    # 2) Pre-restart historical row: verify against pre-boot snapshot AND key_id-bound DPAPI key (`persisted_same_user`)
    if not db_key:
        return None
    with _EVENT_SNAP_LOCK:
        snap = _BOOT_EVENT_SNAPSHOT.get(db_key)
    if not snap:
        return None
    max_boot_id, boot_rows = snap
    if ev_id > max_boot_id or boot_rows.get(ev_id) != (
        run_id,
        parent_run_id,
        actor,
        seq,
        ts_ms,
        kind,
        origin,
        digest,
    ):
        return None
    try:
        kid, p_key = get_or_create_event_p_key(allow_create=False)
    except (FileNotFoundError, PermissionError):
        return None
    if len(parts) == 4 and parts[1] != kid:
        return None
    p_sig = parts[2] if len(parts) == 4 else parts[1]
    exp_p = hmac.new(p_key, msg, hashlib.sha256).hexdigest()
    if hmac.compare_digest(p_sig, exp_p):
        return digest, "persisted_same_user"
    return None


def ensure_schema(db: sqlite3.Connection) -> None:
    db.execute("PRAGMA trusted_schema=OFF")
    trig = db.execute("SELECT name FROM sqlite_master WHERE type IN ('trigger', 'view') LIMIT 1").fetchone()
    if trig is not None:
        raise PermissionError(f"检测到非法 SQLite 触发器或视图，拒绝操作: {trig[0]!r}")
    db_key = db_main_path_key(db)
    _init_boot_event_snapshot_if_needed(db, db_key)
    has_tbl = db.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='run_events'").fetchone()
    if has_tbl is None:
        db.execute(_CREATE_TABLE_SQL)
        db.execute(_CREATE_INDEX_SQL)
        record_host_db_schema_init(db)


def _validate_envelope(run_id: str, actor: str, kind: str, origin: str) -> None:
    if not str(run_id or "").strip():
        raise ValueError("run_id 不能为空")
    if not str(actor or "").strip():
        raise ValueError("actor 不能为空")
    if kind not in ALLOWED_KINDS:
        raise ValueError(f"非法事件类型 kind={kind!r}")
    if origin not in ALLOWED_ORIGINS:
        raise ValueError(f"非法信任域 origin={origin!r}（仅允许 host/model/user）")


def _encode_payload(payload) -> str:
    norm = payload if isinstance(payload, dict) else {"value": payload}
    return json.dumps(norm, ensure_ascii=False, sort_keys=True, separators=(",", ":"))


_LAST_DELTA_LOCK = threading.Lock()
_LAST_DELTA_BY_RUN: dict[str, dict] = {}


def _db_has_prior_process_signed_rows(db: sqlite3.Connection, db_key: str | None) -> bool:
    """Return True if `db` is file-backed and already contains signed rows from a previous host process boot."""
    if db_key is None:
        return False
    row = db.execute(
        "SELECT run_id, parent_run_id, actor, seq, ts_ms, kind, origin, payload_json, payload_sha256 "
        "FROM run_events WHERE instr(payload_sha256, ':') > 0 ORDER BY event_id ASC LIMIT 1"
    ).fetchone()
    if row is None:
        return False
    parts = str(row[8] or "").split(":")
    if len(parts) not in (3, 4):
        return True
    digest = _sha256_str(str(row[7] or ""))
    msg = _event_mac_input(str(row[0]), row[1], str(row[2]), int(row[3]), int(row[4]), str(row[5]), str(row[6]), digest)
    exp_r = hmac.new(_PROC_EVENT_KEY, msg, hashlib.sha256).hexdigest()
    return not hmac.compare_digest(parts[-1], exp_r)


def _try_coalesce_delta(
    db: sqlite3.Connection,
    *,
    db_key: str | None,
    run_id: str,
    actor: str,
    kind: str,
    origin: str,
    payload: dict,
    ts_ms: int,
    window_ms: int,
    record_mut: bool,
) -> dict | None:
    """Coalesce consecutive deltas ONLY from authoritative host-RAM state (bound to `event_id AND run_id AND seq`)."""
    if window_ms <= 0 or kind not in COALESCABLE_KINDS or not isinstance(payload, dict):
        return None
    cache_db = db_key or f":memory:{id(db)}"
    cache_key = f"{cache_db}\x00{run_id}"
    with _LAST_DELTA_LOCK:
        prev = _LAST_DELTA_BY_RUN.get(cache_key)
    if not prev:
        return None
    if (prev["actor"], prev["kind"], prev["origin"]) != (actor, kind, origin):
        return None
    if ts_ms - int(prev["ts_ms"]) > window_ms:
        return None
    merged = dict(prev["payload"])
    merged["text"] = str(prev["payload"].get("text") or "") + str(payload.get("text") or "")
    raw = _encode_payload(merged)
    ev_id = int(prev["event_id"])
    seq = int(prev["seq"])
    parent_run_id = prev["parent_run_id"]
    allow_new_key = not _db_has_prior_process_signed_rows(db, db_key)
    digest, stored_sig = _sign_event_fields(
        run_id,
        parent_run_id,
        actor,
        seq,
        ts_ms,
        kind,
        origin,
        raw,
        db_key=db_key,
        allow_create_key=allow_new_key,
    )
    upd = db.execute(
        "UPDATE run_events SET ts_ms=?, payload_json=?, payload_sha256=? WHERE event_id=? AND run_id=? AND seq=?",
        (ts_ms, raw, stored_sig, ev_id, run_id, seq),
    )
    if upd.rowcount != 1:
        return None
    if record_mut:
        record_host_db_patch(db, "run_events", str(ev_id), {5: ts_ms, 8: raw, 9: stored_sig})
    rec = {
        "event_id": ev_id,
        "run_id": run_id,
        "parent_run_id": parent_run_id,
        "actor": actor,
        "seq": seq,
        "ts_ms": ts_ms,
        "kind": kind,
        "origin": origin,
        "payload": merged,
        "payload_sha256": digest,
        "attestation": "inproc_verified",
    }
    with _LAST_DELTA_LOCK:
        _LAST_DELTA_BY_RUN[cache_key] = rec
    return rec


def _append_event_inner(
    db: sqlite3.Connection,
    *,
    db_key: str | None,
    run_id: str,
    actor: str,
    kind: str,
    origin: str,
    norm_payload: dict,
    parent_run_id: str | None,
    coalesce_window_ms: int,
    ts_ms: int,
    record_mut: bool,
) -> dict:
    ensure_schema(db)
    coalesced = _try_coalesce_delta(
        db,
        db_key=db_key,
        run_id=run_id,
        actor=actor,
        kind=kind,
        origin=origin,
        payload=norm_payload,
        ts_ms=ts_ms,
        window_ms=int(coalesce_window_ms or 0),
        record_mut=record_mut,
    )
    if coalesced is not None:
        return coalesced

    next_seq_row = db.execute("SELECT COALESCE(MAX(seq), 0) + 1 FROM run_events WHERE run_id=?", (run_id,)).fetchone()
    seq = int(next_seq_row[0])
    has_prior_boot_signed = _db_has_prior_process_signed_rows(db, db_key)
    raw = _encode_payload(norm_payload)
    digest, stored_sig = _sign_event_fields(
        run_id,
        parent_run_id,
        actor,
        seq,
        ts_ms,
        kind,
        origin,
        raw,
        db_key=db_key,
        allow_create_key=(not has_prior_boot_signed),
    )
    cur = db.execute(
        "INSERT INTO run_events(run_id, parent_run_id, actor, seq, ts_ms, kind, origin, payload_json, payload_sha256) "
        "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)",
        (run_id, parent_run_id, actor, seq, ts_ms, kind, origin, raw, stored_sig),
    )
    ev_id = int(cur.lastrowid)
    if record_mut:
        record_host_db_row(
            db,
            "run_events",
            str(ev_id),
            (ev_id, run_id, parent_run_id, actor, seq, ts_ms, kind, origin, raw, stored_sig),
        )
    rec = {
        "event_id": ev_id,
        "run_id": run_id,
        "parent_run_id": parent_run_id,
        "actor": actor,
        "seq": seq,
        "ts_ms": ts_ms,
        "kind": kind,
        "origin": origin,
        "payload": norm_payload,
        "payload_sha256": digest,
        "attestation": "inproc_verified",
    }
    cache_db = db_key or f":memory:{id(db)}"
    with _LAST_DELTA_LOCK:
        _LAST_DELTA_BY_RUN[f"{cache_db}\x00{run_id}"] = rec
    return rec


def append_event(
    db: sqlite3.Connection,
    *,
    run_id: str,
    actor: str,
    kind: str,
    origin: str,
    payload=None,
    parent_run_id: str | None = None,
    coalesce_window_ms: int = 250,
    now_ms: int | None = None,
) -> dict:
    _validate_envelope(run_id, actor, kind, origin)
    ts_ms = int(time.time() * 1000) if now_ms is None else int(now_ms)
    norm_payload = payload if isinstance(payload, dict) else {"value": payload}
    db_key = db_main_path_key(db)

    if db_key is None:
        return _append_event_inner(
            db,
            db_key=None,
            run_id=run_id,
            actor=actor,
            kind=kind,
            origin=origin,
            norm_payload=norm_payload,
            parent_run_id=parent_run_id,
            coalesce_window_ms=coalesce_window_ms,
            ts_ms=ts_ms,
            record_mut=False,
        )

    if has_active_tx_scope(db_key):
        with host_control_write_scope(db_key):
            return _append_event_inner(
                db,
                db_key=db_key,
                run_id=run_id,
                actor=actor,
                kind=kind,
                origin=origin,
                norm_payload=norm_payload,
                parent_run_id=parent_run_id,
                coalesce_window_ms=coalesce_window_ms,
                ts_ms=ts_ms,
                record_mut=True,
            )

    if not db.in_transaction:
        with host_control_write_scope(db_key), host_db_tx_scope(db_key):
            rec = _append_event_inner(
                db,
                db_key=db_key,
                run_id=run_id,
                actor=actor,
                kind=kind,
                origin=origin,
                norm_payload=norm_payload,
                parent_run_id=parent_run_id,
                coalesce_window_ms=coalesce_window_ms,
                ts_ms=ts_ms,
                record_mut=True,
            )
            db.commit()
            return rec

    raise PermissionError("对文件型受保护事件库开启显式写事务时，必须包裹在 host_control_write_scope 与 host_db_tx_scope 内")


def read_events(
    db: sqlite3.Connection,
    *,
    run_id: str | None = None,
    parent_run_id: str | None = None,
    actor_prefix: str | None = None,
    origin: str | None = None,
    after_seq: int = 0,
    after_event_id: int = 0,
    limit: int = 128,
    verify_strict: bool = False,
    require_inproc_attestation: bool = False,
) -> list[dict]:
    ensure_schema(db)
    db_key = db_main_path_key(db)
    base_clauses = ["seq > ?"]
    base_params: list = [max(0, int(after_seq))]
    if run_id is not None:
        base_clauses.append("run_id = ?")
        base_params.append(run_id)
    if parent_run_id is not None:
        base_clauses.append("parent_run_id = ?")
        base_params.append(parent_run_id)
    if actor_prefix:
        esc_pref = actor_prefix.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")
        base_clauses.append("actor LIKE ? ESCAPE '\\'")
        base_params.append(f"{esc_pref}%")
    if origin is not None:
        if origin not in ALLOWED_ORIGINS:
            raise ValueError(f"非法信任域过滤条件: {origin!r}")
        base_clauses.append("origin = ?")
        base_params.append(origin)

    cap = max(1, min(int(limit or 128), 1000))
    cur_after_id = max(0, int(after_event_id))
    out: list[dict] = []
    while len(out) < cap:
        batch_sz = max(cap - len(out), 256)
        clauses = ["event_id > ?", *base_clauses]
        params = [cur_after_id, *base_params, batch_sz]
        sql = (
            "SELECT event_id, run_id, parent_run_id, actor, seq, ts_ms, kind, origin, payload_json, payload_sha256 "
            f"FROM run_events WHERE {' AND '.join(clauses)} ORDER BY event_id ASC LIMIT ?"
        )
        fetched = db.execute(sql, params).fetchall()
        if not fetched:
            break
        for row in fetched:
            ev_id = int(row[0])
            cur_after_id = ev_id
            ver = _verify_event_row(
                db_key,
                ev_id,
                str(row[1]),
                row[2],
                str(row[3]),
                int(row[4]),
                int(row[5]),
                str(row[6]),
                str(row[7]),
                str(row[8]),
                str(row[9]),
            )
            if ver is None:
                if verify_strict:
                    raise PermissionError(f"检测到未授权或被篡改的事件记录: event_id={ev_id}, origin={row[7]!r}")
                continue
            verified_digest, attestation_tier = ver
            if require_inproc_attestation and attestation_tier != "inproc_verified":
                if verify_strict:
                    raise PermissionError(f"事件记录缺少当前宿主进程内证明 (`{attestation_tier}`): event_id={ev_id}")
                continue
            out.append(
                {
                    "event_id": ev_id,
                    "run_id": row[1],
                    "parent_run_id": row[2],
                    "actor": row[3],
                    "seq": int(row[4]),
                    "ts_ms": int(row[5]),
                    "kind": row[6],
                    "origin": row[7],
                    "payload": json.loads(row[8]),
                    "payload_sha256": verified_digest,
                    "attestation": attestation_tier,
                }
            )
            if len(out) >= cap:
                break
        if len(fetched) < batch_sz:
            break
    return out


_CTRL_LOCK = threading.Lock()
_FILE_RLOCKS: dict[str, threading.RLock] = {}
_WORKSPACE_GUARD_RLOCKS: dict[str, threading.RLock] = {}
_CTRL_EPOCHS: dict[str, int] = {}
_CTRL_ACTIVE: dict[str, int] = {}
_MUT_SEQ = 0
_MUT_LOG: deque[tuple[int, str, str, str, object]] = deque()
_MUT_FILE_BYTES = 0
_SNAPSHOT_CURSORS: dict[str, int] = {}
_ACTIVE_TEMP_FILES: set[str] = set()
_VERIFIED_SCHEMA_STAMPS: dict[tuple[str, str], tuple[int, int]] = {}


def open_guarded_sqlite(
    db_path: str | Path,
    *,
    timeout: float = 8.0,
    row_factory=sqlite3.Row,
) -> sqlite3.Connection:
    conn = sqlite3.connect(str(db_path), timeout=timeout)
    conn.execute("PRAGMA trusted_schema=OFF")
    if row_factory is not None:
        conn.row_factory = row_factory
    return conn


def table_exists(conn: sqlite3.Connection, name: str) -> bool:
    return conn.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name=?", (name,)).fetchone() is not None


def schema_already_verified(db_path: Path, tag: str) -> bool:
    try:
        st = db_path.stat()
    except OSError:
        return False
    if st.st_size <= 0 or st.st_ino == 0:
        return False
    with _CTRL_LOCK:
        return _VERIFIED_SCHEMA_STAMPS.get((_ctrl_key(db_path), tag)) == (st.st_dev, st.st_ino)


def mark_schema_verified(db_path: Path, tag: str) -> None:
    try:
        st = db_path.stat()
    except OSError:
        return
    if st.st_size > 0 and st.st_ino != 0:
        with _CTRL_LOCK:
            if len(_VERIFIED_SCHEMA_STAMPS) >= 512:
                _VERIFIED_SCHEMA_STAMPS.clear()
            _VERIFIED_SCHEMA_STAMPS[(_ctrl_key(db_path), tag)] = (st.st_dev, st.st_ino)
_ROW_DELETED = object()
_MAX_CACHED_HOST_FILE_BYTES = 8 * 1024 * 1024
_MAX_TOTAL_MUT_LOG_FILE_BYTES = 32 * 1024 * 1024
_TX_LOCAL = threading.local()


class _WorkspaceGuardLock:
    """Reentrant in-process (`RLock`) AND cross-process (`msvcrt.locking` / `fcntl.flock`) workspace mutex."""

    def __init__(self, ws_key: str):
        self._ws_id = hashlib.sha256(ws_key.encode("utf-8")).hexdigest()[:32]
        self._rlock = threading.RLock()
        self._depth = 0
        self._ctx_stack: list = []

    def _lock_file_path(self) -> Path:
        return ensure_private_host_dir(get_host_vault_root() / "_ws_locks") / f"{self._ws_id}.lock"

    def acquire(self) -> bool:
        self._rlock.acquire()
        try:
            if self._depth == 0:
                cm = cross_process_file_lock(self._lock_file_path(), timeout_s=30.0)
                cm.__enter__()
                self._ctx_stack.append(cm)
            self._depth += 1
            return True
        except BaseException:
            self._rlock.release()
            raise

    def release(self) -> None:
        try:
            if self._depth > 0:
                self._depth -= 1
            if self._depth == 0 and self._ctx_stack:
                cm = self._ctx_stack.pop()
                cm.__exit__(None, None, None)
        finally:
            self._rlock.release()

    def __enter__(self):
        self.acquire()
        return self

    def __exit__(self, exc_type, exc, tb):
        self.release()
        return False


_read_wave_local = threading.local()


@contextmanager
def read_wave_member(workspace_root, nested_lock):
    """The coordinator keeps this workspace exclusively locked until every reader returns."""
    prior = getattr(_read_wave_local,"scope",None)
    _read_wave_local.scope = (_ctrl_key(workspace_root), nested_lock)
    try:
        yield
    finally:
        _read_wave_local.scope = prior


def get_workspace_guard_lock(workspace_root: str | Path) -> _WorkspaceGuardLock:  # type: ignore[return-value]
    """Per-workspace reentrant + cross-process mutex serializing `[cascade -> snapshot -> tool -> post_check]` and blind vault."""
    k = _ctrl_key(workspace_root)
    loan = getattr(_read_wave_local, "scope", None)
    if loan and loan[0] == k:
        return loan[1]
    with _CTRL_LOCK:
        lk = _WORKSPACE_GUARD_RLOCKS.get(k)
        if lk is None:
            lk = _WorkspaceGuardLock(k)  # type: ignore[assignment]
            _WORKSPACE_GUARD_RLOCKS[k] = lk
        return lk  # type: ignore[return-value]


def has_active_tx_scope(db_path: str | Path) -> bool:
    stacks: dict[str, list] | None = getattr(_TX_LOCAL, "stacks_by_db", None)
    if not stacks:
        return False
    return bool(stacks.get(_ctrl_key(db_path)))


def _append_or_stage_mutation(m_kind: str, key: str, sub_key: str, val: object) -> None:
    stacks: dict[str, list[list[tuple[str, str, str, object]]]] | None = getattr(_TX_LOCAL, "stacks_by_db", None)
    if stacks:
        db_stack = stacks.get(key)
        if db_stack:
            db_stack[-1].append((m_kind, key, sub_key, val))
            return
    global _MUT_SEQ
    with _CTRL_LOCK:
        _MUT_SEQ += 1
        _MUT_LOG.append((_MUT_SEQ, m_kind, key, sub_key, val))
        _prune_mut_log_locked()


@contextmanager
def host_db_tx_scope(db_path: str | Path):
    """Per-DB transaction mutation buffer: isolates concurrent/nested DBs and discards 100% on rollback/exception!"""
    db_key = _ctrl_key(db_path)
    stacks: dict[str, list[list[tuple[str, str, str, object]]]] | None = getattr(_TX_LOCAL, "stacks_by_db", None)
    if stacks is None:
        stacks = {}
        _TX_LOCAL.stacks_by_db = stacks
    db_stack = stacks.setdefault(db_key, [])
    frame: list[tuple[str, str, str, object]] = []
    db_stack.append(frame)
    try:
        yield
    except BaseException:
        db_stack.pop()
        if not db_stack:
            stacks.pop(db_key, None)
            prefix = f"{db_key}\x00"
            with _LAST_DELTA_LOCK:
                for ck in [k for k in _LAST_DELTA_BY_RUN if k.startswith(prefix)]:
                    _LAST_DELTA_BY_RUN.pop(ck, None)
        raise
    else:
        db_stack.pop()
        if frame:
            if db_stack:
                db_stack[-1].extend(frame)
            else:
                stacks.pop(db_key, None)
                global _MUT_SEQ
                with _CTRL_LOCK:
                    for m_kind, key, sub_key, val in frame:
                        _MUT_SEQ += 1
                        _MUT_LOG.append((_MUT_SEQ, m_kind, key, sub_key, val))
                    _prune_mut_log_locked()
        elif not db_stack:
            stacks.pop(db_key, None)


def get_host_control_lock(path: str | Path) -> threading.RLock:
    """Return a per-file reentrant lock serializing host control writes and post-check reconciliation."""
    k = _ctrl_key(path)
    with _CTRL_LOCK:
        lk = _FILE_RLOCKS.get(k)
        if lk is None:
            lk = threading.RLock()
            _FILE_RLOCKS[k] = lk
        return lk


def db_main_path_key(db: sqlite3.Connection) -> str | None:
    try:
        for _, name, filename in db.execute("PRAGMA database_list"):
            if name == "main":
                if filename and filename not in (":memory:", ""):
                    return _ctrl_key(filename)
                return None
    except Exception:
        return None
    return None


def _item_file_bytes(item: tuple[int, str, str, str, object]) -> int:
    val = item[4]
    if item[1] == "file" and isinstance(val, tuple) and len(val) == 2 and isinstance(val[1], bytes):
        return len(val[1])
    return 0


def _prune_mut_log_locked() -> None:
    global _MUT_FILE_BYTES
    if _MUT_FILE_BYTES > _MAX_TOTAL_MUT_LOG_FILE_BYTES:
        total_b = 0
        for idx in range(len(_MUT_LOG) - 1, -1, -1):
            seq, mk, key, sk, val = _MUT_LOG[idx]
            if mk == "file" and isinstance(val, tuple) and len(val) == 2 and isinstance(val[1], bytes):
                if total_b + len(val[1]) > _MAX_TOTAL_MUT_LOG_FILE_BYTES:
                    _MUT_LOG[idx] = (seq, mk, key, sk, (val[0], None))
                else:
                    total_b += len(val[1])
        _MUT_FILE_BYTES = total_b
    if len(_MUT_LOG) < 4096:
        return
    if _SNAPSHOT_CURSORS:
        min_seq = min(_SNAPSHOT_CURSORS.values())
        while _MUT_LOG and _MUT_LOG[0][0] <= min_seq:
            _MUT_FILE_BYTES = max(0, _MUT_FILE_BYTES - _item_file_bytes(_MUT_LOG.popleft()))
    else:
        while len(_MUT_LOG) > 1024:
            _MUT_FILE_BYTES = max(0, _MUT_FILE_BYTES - _item_file_bytes(_MUT_LOG.popleft()))


def record_host_db_schema_init(db_or_path: sqlite3.Connection | str | Path) -> None:
    key = db_main_path_key(db_or_path) if isinstance(db_or_path, sqlite3.Connection) else _ctrl_key(db_or_path)
    if not key:
        return
    _append_or_stage_mutation("db_init", key, "", True)


def record_host_db_row(db_or_path: sqlite3.Connection | str | Path, table: str, pk: str, row_tuple: tuple | None) -> None:
    """Record an exact host-authorized SQLite row upsert/delete (skipped on `_HostTrackedConnection` to avoid double-replay!)."""
    if isinstance(db_or_path, sqlite3.Connection) and getattr(db_or_path, "_tracks_sql_tx", False):
        return
    key = db_main_path_key(db_or_path) if isinstance(db_or_path, sqlite3.Connection) else _ctrl_key(db_or_path)
    if not key:
        return
    _append_or_stage_mutation("row", key, f"{table}\x00{pk}", _ROW_DELETED if row_tuple is None else tuple(row_tuple))


def record_host_db_patch(
    db_or_path: sqlite3.Connection | str | Path,
    table: str,
    pk: str,
    col_updates: dict[int, object],
) -> None:
    """Record column-exact host updates (skipped on `_HostTrackedConnection` which already records exact SQL statements!)."""
    if isinstance(db_or_path, sqlite3.Connection) and getattr(db_or_path, "_tracks_sql_tx", False):
        return
    key = db_main_path_key(db_or_path) if isinstance(db_or_path, sqlite3.Connection) else _ctrl_key(db_or_path)
    if not key:
        return
    patch_copy = {int(idx): val for idx, val in dict(col_updates).items()}
    _append_or_stage_mutation("row_patch", key, f"{table}\x00{pk}", patch_copy)


def record_host_sql_tx(
    db_or_path: sqlite3.Connection | str | Path,
    sql_ops: list[tuple[str, str, object]],
) -> None:
    key = db_main_path_key(db_or_path) if isinstance(db_or_path, sqlite3.Connection) else _ctrl_key(db_or_path)
    if not key or not sql_ops:
        return
    _append_or_stage_mutation("sql_tx", key, "", tuple(sql_ops))


def record_host_file_digest(
    file_path: str | Path,
    sha256_or_none: str | None,
    content_bytes: bytes | None = None,
) -> None:
    p = Path(file_path)
    key = _ctrl_key(p)
    cached_bytes: bytes | None = None
    if sha256_or_none is not None:
        if content_bytes is not None:
            raw_b = bytes(content_bytes)
            if len(raw_b) <= _MAX_CACHED_HOST_FILE_BYTES:
                cached_bytes = raw_b
        else:
            try:
                if p.is_file() and p.stat().st_size <= _MAX_CACHED_HOST_FILE_BYTES:
                    cached_bytes = p.read_bytes()
            except OSError:
                cached_bytes = None
    global _MUT_SEQ, _MUT_FILE_BYTES
    mode = ""
    if os.name == "posix" and sha256_or_none is not None:
        try:
            meta = p.lstat()
            if stat.S_ISREG(meta.st_mode):
                mode = str(stat.S_IMODE(meta.st_mode) & 0o777)
        except FileNotFoundError:
            pass
    with _CTRL_LOCK:
        _MUT_SEQ += 1
        if cached_bytes is not None:
            _MUT_FILE_BYTES += len(cached_bytes)
        _MUT_LOG.append((_MUT_SEQ, "file", key, mode, (sha256_or_none, cached_bytes)))
        _prune_mut_log_locked()


@contextmanager
def host_active_temp_file(tmp_path: str | Path):
    k = _ctrl_key(tmp_path)
    with _CTRL_LOCK:
        _ACTIVE_TEMP_FILES.add(k)
    try:
        yield
    finally:
        with _CTRL_LOCK:
            _ACTIVE_TEMP_FILES.discard(k)


def is_host_active_temp_file(tmp_path: str | Path) -> bool:
    k = _ctrl_key(tmp_path)
    with _CTRL_LOCK:
        return k in _ACTIVE_TEMP_FILES


def open_guard_mutation_cursor() -> tuple[str, int]:
    cid = uuid.uuid4().hex
    with _CTRL_LOCK:
        seq = _MUT_SEQ
        _SNAPSHOT_CURSORS[cid] = seq
        return cid, seq


def close_guard_mutation_cursor(cursor_id: str) -> None:
    with _CTRL_LOCK:
        _SNAPSHOT_CURSORS.pop(cursor_id, None)
        _prune_mut_log_locked()


def get_mutations_since(seq_start: int) -> list[tuple[int, str, str, str, object]]:
    with _CTRL_LOCK:
        if not _MUT_LOG or _MUT_LOG[-1][0] <= seq_start:
            return []
        return [item for item in _MUT_LOG if item[0] > seq_start]


def is_deleted_sentinel(val: object) -> bool:
    return val is _ROW_DELETED


def _workspace_root_for_ctrl_key(k: str) -> str | None:
    p = Path(k)
    for anc in (p, *p.parents):
        if anc.name.casefold() == ".sciauto" and anc.parent != anc:
            return _ctrl_key(anc.parent)
    return None


@contextmanager
def host_control_write_scope(*paths: str | Path):
    """Acquire cross-process workspace lock(s) FIRST (`A1 P1-A` / `A2 P1-E`), then per-file RLocks, preventing cross-process rollback."""
    unique_keys = sorted({_ctrl_key(p) for p in paths if p is not None})
    ws_keys = sorted({wk for k in unique_keys if (wk := _workspace_root_for_ctrl_key(k)) is not None})
    ws_locks = [get_workspace_guard_lock(wk) for wk in ws_keys]
    locks = [get_host_control_lock(k) for k in unique_keys]
    acquired_ws = []
    acquired_f = []
    try:
        for wlk in ws_locks:
            wlk.acquire()
            acquired_ws.append(wlk)
        for lk in locks:
            lk.acquire()
            acquired_f.append(lk)
        with _CTRL_LOCK:
            for k in unique_keys:
                _CTRL_ACTIVE[k] = _CTRL_ACTIVE.get(k, 0) + 1
                _CTRL_EPOCHS[k] = _CTRL_EPOCHS.get(k, 0) + 1
        try:
            yield
        finally:
            with _CTRL_LOCK:
                for k in unique_keys:
                    _CTRL_EPOCHS[k] = _CTRL_EPOCHS.get(k, 0) + 1
                    _CTRL_ACTIVE[k] = max(0, _CTRL_ACTIVE.get(k, 1) - 1)
    finally:
        for lk in reversed(acquired_f):
            lk.release()
        for wlk in reversed(acquired_ws):
            wlk.release()


def active_host_writers_for(path: str | Path) -> int:
    k = _ctrl_key(path)
    with _CTRL_LOCK:
        return _CTRL_ACTIVE.get(k, 0)
