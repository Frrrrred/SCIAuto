"""F-2 Non-invasive Content-Addressed Object Store (`.sciauto/objects/<sha256[:2]>/<sha256>`).
Works identically on plain scientific folders without Git and alongside Git Worktrees.
"""
from __future__ import annotations
from contextlib import closing
import hashlib
import os
from pathlib import Path
import re
import sqlite3
import time
import uuid
import zlib

from . import event_log
from .event_log import (
    cross_process_file_lock,
    get_workspace_guard_lock,
    host_active_temp_file,
    host_control_write_scope,
    host_db_tx_scope,
    is_reparse_or_link,
    record_host_db_row,
    record_host_db_schema_init,
    record_host_file_digest,
)
from .provenance import ProvenanceLedger, is_cas_digest_blind_sequestered, workspace_vault_dir

_HEX64_RE = re.compile(r"^[0-9a-f]{64}$")
MAX_CAS_OBJECT_RAW_BYTES = 64 * 1024 * 1024
ALLOWED_REF_KINDS = frozenset({"file", "notebook", "figure", "harness_state", "memory_rev", "values", "tree"})

_REF_CREATE_SQL = """
CREATE TABLE IF NOT EXISTS cas_refs (
    ref_name    TEXT PRIMARY KEY,
    sha256      TEXT NOT NULL,
    kind        TEXT NOT NULL,
    created_run TEXT,
    updated_ms  INTEGER NOT NULL
)
"""
REF_SCHEMA = _REF_CREATE_SQL + ";\n"


class CASIntegrityError(ValueError):
    """Raised when stored CAS bytes fail decompression or SHA-256 verification."""


def sha256_bytes(data: bytes) -> str:
    if not isinstance(data, (bytes, bytearray, memoryview)):
        raise TypeError("CAS 输入必须为字节序列")
    return hashlib.sha256(bytes(data)).hexdigest()


class CASStore:
    def __init__(self, workspace_path: str | Path):
        self.root = Path(workspace_path).resolve()
        self.meta_dir = self.root / ".sciauto"
        self.objects_dir = self.meta_dir / "objects"
        self.db_path = self.meta_dir / "cas_refs.sqlite3"
        self.objects_dir.mkdir(parents=True, exist_ok=True)
        if not event_log.schema_already_verified(self.db_path, "cas_refs_v1"):
            need_init = not self.db_path.is_file()
            if not need_init:
                with closing(self._connect()) as db:
                    need_init = not event_log.table_exists(db, "cas_refs")
            if need_init:
                with host_control_write_scope(self.db_path), host_db_tx_scope(self.db_path):
                    with closing(self._connect()) as db, db:
                        db.execute(_REF_CREATE_SQL)
                    record_host_db_schema_init(self.db_path)
            event_log.mark_schema_verified(self.db_path, "cas_refs_v1")

    def _connect(self) -> sqlite3.Connection:
        return event_log.open_guarded_sqlite(self.db_path, timeout=8.0)

    def _object_path(self, digest: str) -> Path:
        norm = str(digest or "").strip().lower()
        if not _HEX64_RE.fullmatch(norm):
            raise ValueError(f"非法 SHA-256 摘要: {digest!r}")
        return self.objects_dir / norm[:2] / norm

    def has_object(self, digest: str) -> bool:
        vault_lock = workspace_vault_dir(self.root) / "vault.lock"
        with get_workspace_guard_lock(self.root), cross_process_file_lock(vault_lock):
            if is_cas_digest_blind_sequestered(self.root, digest, _already_locked=True):
                return False
            return self._object_path(digest).is_file()

    def put_bytes(self, data: bytes) -> str:
        raw = bytes(data)
        if len(raw) > MAX_CAS_OBJECT_RAW_BYTES:
            raise ValueError(f"CAS 单对象超出上限 ({len(raw)} > {MAX_CAS_OBJECT_RAW_BYTES} bytes)")
        digest = sha256_bytes(raw)
        dest = self._object_path(digest)
        vault_lock = workspace_vault_dir(self.root) / "vault.lock"
        # A3 P1-A: Hold `get_workspace_guard_lock -> vault.lock` across blind-sequester check AND `os.replace` so zero TOCTOU race can write blinded plaintext!
        with get_workspace_guard_lock(self.root), cross_process_file_lock(vault_lock):
            if is_cas_digest_blind_sequestered(self.root, digest, _already_locked=True):
                raise PermissionError(f"禁止在盲法锁定期间向 CAS 重新写入受盲法保护的明文对象: {digest[:12]}")
            if dest.is_file() and not is_reparse_or_link(dest):
                try:
                    self._read_and_verify_unlocked_bytes(dest, digest)
                    return digest
                except CASIntegrityError:
                    pass
            dest.parent.mkdir(parents=True, exist_ok=True)
            compressed = zlib.compress(raw, level=6)
            comp_sha = hashlib.sha256(compressed).hexdigest()
            tmp = dest.with_name(f".tmp-{digest[:12]}-{uuid.uuid4().hex[:8]}")
            with host_control_write_scope(self.objects_dir, dest), host_active_temp_file(tmp):
                fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_EXCL | getattr(os, "O_BINARY", 0), 0o600)
                try:
                    with os.fdopen(fd, "wb") as f:
                        f.write(compressed)
                    if is_reparse_or_link(dest):
                        os.unlink(dest)
                    os.replace(tmp, dest)
                    record_host_file_digest(dest, comp_sha, compressed)
                except BaseException:
                    tmp.unlink(missing_ok=True)
                    raise
        return digest

    @staticmethod
    def _read_and_verify_unlocked_bytes(src: Path, digest: str) -> bytes:
        try:
            comp_bytes = src.read_bytes()
            decomp = zlib.decompressobj()
            raw = decomp.decompress(comp_bytes, MAX_CAS_OBJECT_RAW_BYTES + 1)
            if decomp.unconsumed_tail or len(raw) > MAX_CAS_OBJECT_RAW_BYTES:
                raise CASIntegrityError(f"CAS 对象解压超出安全容量上限 ({MAX_CAS_OBJECT_RAW_BYTES} bytes): {digest}")
            raw += decomp.flush()
        except zlib.error as exc:
            raise CASIntegrityError(f"CAS 对象解压损坏 ({digest}): {exc}") from exc
        actual = sha256_bytes(raw)
        if actual != digest.lower():
            raise CASIntegrityError(f"CAS 对象哈希校验失配: 期望 {digest}, 实测 {actual}")
        return raw

    def get_bytes(self, digest: str) -> bytes:
        src = self._object_path(digest)
        vault_lock = workspace_vault_dir(self.root) / "vault.lock"
        with get_workspace_guard_lock(self.root), cross_process_file_lock(vault_lock):
            if is_cas_digest_blind_sequestered(self.root, digest, _already_locked=True):
                raise PermissionError(f"CAS 对象 `{digest[:12]}` 关联盲法锁定数据，正式揭盲前禁止读取")
            if not src.is_file() or is_reparse_or_link(src):
                raise FileNotFoundError(f"CAS 对象不存在: {digest}")
            return self._read_and_verify_unlocked_bytes(src, digest)

    def _stream_verified(self, digest, sink=None):
        """Verify a disk object in bounded buffers. Never expose sequestered content."""
        src = self._object_path(digest)
        vault_lock = workspace_vault_dir(self.root) / "vault.lock"
        with get_workspace_guard_lock(self.root), cross_process_file_lock(vault_lock):
            if is_cas_digest_blind_sequestered(self.root,digest,_already_locked=True):
                raise PermissionError("CAS 对象处于盲法封存状态")
            if is_reparse_or_link(src) or not src.is_file():
                raise FileNotFoundError(digest)
            h = hashlib.sha256()
            decoder = zlib.decompressobj()
            with src.open("rb") as stream:
                while block := stream.read(1024 * 1024):
                    while block:
                        piece = decoder.decompress(block, 1024 * 1024)
                        h.update(piece)
                        if sink is not None:
                            sink.write(piece)
                        block = decoder.unconsumed_tail
            if not decoder.eof or decoder.unused_data or h.hexdigest() != digest:
                raise CASIntegrityError("CAS 文件内容校验失败")

    def put_file(self, file_path: str | Path) -> str:
        p = Path(file_path)
        with p.open("rb") as source:
            return self.put_stream(source)

    def put_stream(self, source) -> str:
        if os.fstat(source.fileno()).st_size <= MAX_CAS_OBJECT_RAW_BYTES:
            return self.put_bytes(source.read())
        # Keep the ordinary object encoding and whole-file SHA for blind-vault tracking.
        with get_workspace_guard_lock(self.root):
            digest = hashlib.file_digest(source, "sha256").hexdigest()
            dest = self._object_path(digest)
            vault_lock = workspace_vault_dir(self.root) / "vault.lock"
            with cross_process_file_lock(vault_lock):
                if is_cas_digest_blind_sequestered(self.root,digest,_already_locked=True):
                    raise PermissionError("CAS 对象处于盲法封存状态")
                dest.parent.mkdir(parents=True,exist_ok=True)
                tmp = dest.with_name(".tmp-" + uuid.uuid4().hex)
                with host_control_write_scope(self.objects_dir,dest), host_active_temp_file(tmp):
                    try:
                        source.seek(0)
                        h = hashlib.sha256()
                        compressor = zlib.compressobj()
                        with tmp.open("xb") as output:
                            while block := source.read(1024*1024):
                                h.update(block)
                                output.write(compressor.compress(block))
                            output.write(compressor.flush())
                        if h.hexdigest() != digest:
                            raise CASIntegrityError("保存期间文件已改变")
                        with tmp.open("rb") as packed:
                            packed_sha = hashlib.file_digest(packed,"sha256").hexdigest()
                        os.replace(tmp,dest)
                        record_host_file_digest(dest,packed_sha)
                    finally:
                        tmp.unlink(missing_ok=True)
            return digest

    def restore_file(self, digest: str, dest_path: str | Path) -> Path:
        with get_workspace_guard_lock(self.root):
            dest_in = Path(dest_path)
            dest = dest_in.resolve() if dest_in.is_absolute() else (self.root / dest_in).resolve()
            if self.root not in dest.parents:
                raise PermissionError(f"CAS 恢复目标禁止越出工作区根目录: {dest_path}")
            rel_posix = dest.relative_to(self.root).as_posix()
            rel_parts = [p.lower() for p in dest.relative_to(self.root).parts]
            if rel_parts and (
                rel_parts[0] in ("raw", ".sciauto")
                or (len(rel_parts) >= 2 and rel_parts[0] == "data" and rel_parts[1] == "raw")
            ):
                raise PermissionError(f"CAS 恢复目标禁止直接覆写原始数据或控制面目录: {dest_path}")
            if ProvenanceLedger(self.root).is_blind_locked(rel_posix):
                raise PermissionError(f"CAS 恢复目标处于盲法锁定状态，正式揭盲前禁止覆写: {rel_posix}")
            for anc in reversed(dest.parents):
                if is_reparse_or_link(anc):
                    raise PermissionError(f"目标路径祖先包含重解析点或符号链接，拒绝写入: {anc}")
            dest.parent.mkdir(parents=True, exist_ok=True)
            if is_reparse_or_link(dest):
                try:
                    os.unlink(dest)
                except OSError:
                    os.rmdir(dest)
            tmp = dest.with_name(f".cas-restore-{uuid.uuid4().hex[:8]}")
            fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_EXCL | getattr(os, "O_BINARY", 0), 0o600)
            try:
                with os.fdopen(fd, "wb") as f:
                    self._stream_verified(digest, f)
                os.replace(tmp, dest)
            except BaseException:
                tmp.unlink(missing_ok=True)
                raise
            return dest

    def set_ref(self, ref_name: str, digest: str, *, kind: str = "file", created_run: str | None = None) -> dict:
        name = str(ref_name or "").strip()
        if not name:
            raise ValueError("ref_name 不能为空")
        if kind not in ALLOWED_REF_KINDS:
            raise ValueError(f"非法 CAS 引用类型: {kind!r}")
        # Verify both object existence AND cryptographic integrity (`get_bytes`) before binding ref!
        self._stream_verified(digest)
        ts_ms = int(time.time() * 1000)
        norm_d = digest.lower()
        with host_control_write_scope(self.db_path), host_db_tx_scope(self.db_path):
            with closing(self._connect()) as db, db:
                db.execute(
                    "INSERT OR REPLACE INTO cas_refs(ref_name, sha256, kind, created_run, updated_ms) VALUES (?, ?, ?, ?, ?)",
                    (name, norm_d, kind, created_run, ts_ms),
                )
            record_host_db_row(self.db_path, "cas_refs", name, (name, norm_d, kind, created_run, ts_ms))
        return {
            "ref_name": name,
            "sha256": norm_d,
            "kind": kind,
            "created_run": created_run,
            "updated_ms": ts_ms,
        }

    def get_ref(self, ref_name: str) -> dict | None:
        with closing(self._connect()) as db:
            row = db.execute("SELECT * FROM cas_refs WHERE ref_name=?", (str(ref_name or "").strip(),)).fetchone()
        return dict(row) if row else None

    def list_refs(self, prefix: str = "") -> list[dict]:
        with closing(self._connect()) as db:
            if prefix:
                esc = prefix.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")
                rows = db.execute(
                    "SELECT * FROM cas_refs WHERE ref_name LIKE ? ESCAPE '\\' ORDER BY updated_ms DESC",
                    (f"{esc}%",),
                ).fetchall()
            else:
                rows = db.execute("SELECT * FROM cas_refs ORDER BY updated_ms DESC").fetchall()
        return [dict(r) for r in rows]
