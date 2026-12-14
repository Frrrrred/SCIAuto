"""F-3 Transcript-proven Path Ownership & Durable Out-of-Workspace DPAPI Blinded-Analysis Vault.
Prevents inferring session ownership from filenames and physically sequesters blind-locked files
(including `raw/` holdouts and historical CAS snapshots) into a crash-safe, cross-process-locked
DPAPI-encrypted host vault with pre-overwrite decrypt verification.
"""
from __future__ import annotations
from contextlib import closing
import hashlib
import hmac
import json
import logging
import os
from pathlib import Path
import posixpath
import re
import sqlite3
import sys
import threading
import time
import uuid

from . import event_log, execution_policy
from .event_log import (
    _DPAPI_CACHE_LOCK,
    _DPAPI_KEY_CACHE,
    _ctrl_key,
    cross_process_file_lock,
    ensure_private_host_dir,
    get_host_vault_root,
    get_or_create_dpapi_secret,
    get_workspace_guard_lock,
    host_control_write_scope,
    host_db_tx_scope,
    is_reparse_or_link,
    record_host_db_patch,
    record_host_db_row,
    record_host_db_schema_init,
    record_host_file_digest,
)

_BLIND_MEM_LOCK = threading.Lock()
_INPROC_BLIND_LOCKS: dict[str, dict[str, tuple[str, str, int]]] = {}
_CACHED_VAULT_MASTER_KEY: tuple[str, bytes] | None = object()  # type: ignore[assignment]

MAX_SINGLE_BLIND_FILE_BYTES = 128 * 1024 * 1024
MAX_TOTAL_BLIND_VAULT_BYTES = 512 * 1024 * 1024
BLIND_PLACEHOLDER_BYTES = (
    b"# SCIAUTO_BLIND_HOLDOUT_LOCKED: content sequestered in encrypted host vault until formal unblinding\n"
)


def _get_vault_master_key(*, allow_create: bool = True) -> bytes:
    global _CACHED_VAULT_MASTER_KEY
    vault_root = get_host_vault_root()
    key_file = vault_root / "vault_master.dpapi"
    cache_id = _ctrl_key(key_file)
    # Honor test-driven reset (`provenance._CACHED_VAULT_MASTER_KEY = None`) to force fresh disk DPAPI read!
    if _CACHED_VAULT_MASTER_KEY is None:
        with _DPAPI_CACHE_LOCK:
            _DPAPI_KEY_CACHE.pop(cache_id, None)
    key = get_or_create_dpapi_secret("vault_master.dpapi", label="SCIAutoBlindVault", allow_create=allow_create)
    _CACHED_VAULT_MASTER_KEY = (cache_id, key)
    return key


def _vault_xor_crypt(key: bytes, nonce: bytes, data: bytes) -> bytes:
    total = len(data)
    if total == 0:
        return b""
    out = bytearray(total)
    mv = memoryview(data)
    base_hmac = hmac.new(key, nonce, hashlib.sha256)
    counter = 0
    pos = 0
    while pos < total:
        step = min(65536, total - pos)
        blocks = (step + 31) // 32
        ks_buf = bytearray(blocks * 32)
        for b in range(blocks):
            h = base_hmac.copy()
            h.update((counter + b).to_bytes(8, "big"))
            ks_buf[b * 32 : (b + 1) * 32] = h.digest()
        counter += blocks
        ks_slice = bytes(ks_buf[:step])
        xored = int.from_bytes(mv[pos : pos + step], "little") ^ int.from_bytes(ks_slice, "little")
        out[pos : pos + step] = xored.to_bytes(step, "little")
        pos += step
    return bytes(out)


def _plain_mac(key: bytes, raw: bytes) -> str:
    return hmac.new(key, b"plain-mac-v2|" + raw, hashlib.sha256).hexdigest()


def _vault_encrypt_blob(raw: bytes) -> tuple[str, bytes]:
    key = _get_vault_master_key(allow_create=True)
    pmac = _plain_mac(key, raw)
    nonce = os.urandom(16)
    ct = _vault_xor_crypt(key, nonce, raw)
    tag = hmac.new(key, b"vault-v2|" + nonce + ct, hashlib.sha256).digest()
    return pmac, nonce + tag + ct


def _vault_decrypt_blob(expected_pmac: str, blob: bytes) -> bytes:
    if len(blob) < 48:
        raise PermissionError("盲法保管库密文头部截断或损坏")
    key = _get_vault_master_key(allow_create=False)
    nonce, tag, ct = blob[:16], blob[16:48], blob[48:]
    exp_tag = hmac.new(key, b"vault-v2|" + nonce + ct, hashlib.sha256).digest()
    if not hmac.compare_digest(tag, exp_tag):
        raise PermissionError("盲法保管库密文认证标签校验失败")
    raw = _vault_xor_crypt(key, nonce, ct)
    if not hmac.compare_digest(_plain_mac(key, raw), expected_pmac):
        raise PermissionError("盲法保管库明文 HMAC 完整性校验失败")
    return raw


def _atomic_fsync_write(dest: Path, data: bytes) -> None:
    from .identity import atomic_write_bytes
    atomic_write_bytes(dest, data, fsync=True)


def _vault_id(workspace_root: Path) -> str:
    return hashlib.sha256(_ctrl_key(workspace_root).encode("utf-8")).hexdigest()[:32]


def workspace_vault_path(workspace_root: Path) -> Path:
    from .event_log import host_vault_path
    return host_vault_path() / _vault_id(workspace_root)


def workspace_vault_dir(workspace_root: Path) -> Path:
    return ensure_private_host_dir(get_host_vault_root() / _vault_id(workspace_root))


EMPTY_SHA256 = hashlib.sha256(b"").hexdigest()
PLACEHOLDER_SHA256 = hashlib.sha256(BLIND_PLACEHOLDER_BYTES).hexdigest()


def _is_rel_covered_by_rules(rel_posix: str, rules: list[str] | set[str]) -> bool:
    cand_k = _match_key(rel_posix).rstrip("/")
    for r in rules:
        rk = _match_key(str(r)).rstrip("/")
        if rk and (cand_k == rk or cand_k.startswith(rk + "/")):
            return True
    return False


def _unlocked_workspace_digests(
    workspace_root: Path,
    locked_rules: list[str] | set[str],
    *,
    include_historical_checkpoints: bool = False,
) -> set[str]:
    """Return SHA-256 digests present in currently unlocked regular files (`A3 P1-B`: never sequester `b''` or public shared bytes).
    Historical unlocked checkpoints are ONLY consulted for non-primary digests so moved-then-locked holdouts are NEVER whitelisted!
    """
    public_shas = {EMPTY_SHA256, PLACEHOLDER_SHA256}
    root_p = Path(workspace_root).resolve()
    if not os.path.lexists(root_p) or is_reparse_or_link(root_p) or not root_p.is_dir():
        return public_shas
    stack: list[tuple[str, Path]] = [("", root_p)]
    skip_lower = {".sciauto", ".git", "__pycache__", "node_modules", ".venv", ".pytest_cache"}
    while stack:
        prefix, cur_d = stack.pop()
        try:
            with os.scandir(cur_d) as it:
                entries = list(it)
        except OSError:
            continue
        for entry in entries:
            if entry.name.lower() in skip_lower:
                continue
            ep = Path(entry.path)
            if is_reparse_or_link(ep):
                continue
            rel_p = f"{prefix}/{entry.name}" if prefix else entry.name
            if _is_rel_covered_by_rules(rel_p, locked_rules):
                continue
            try:
                if entry.is_dir(follow_symlinks=False):
                    stack.append((rel_p, ep))
                elif entry.is_file(follow_symlinks=False) and entry.stat(follow_symlinks=False).st_size <= MAX_SINGLE_BLIND_FILE_BYTES:
                    d = _file_sha256(ep)
                    if d:
                        public_shas.add(d)
            except OSError:
                continue
    if include_historical_checkpoints:
        cp_db = root_p / ".sciauto" / "checkpoints.sqlite3"
        if cp_db.is_file() and not is_reparse_or_link(cp_db):
            try:
                with closing(sqlite3.connect(cp_db, timeout=5.0)) as kdb:
                    kdb.execute("PRAGMA trusted_schema=OFF")
                    for tbl_name, col_name in (
                        ("checkpoints", "file_manifest_json"),
                        ("fork_history", "abandoned_manifest_json"),
                    ):
                        has_t = kdb.execute(
                            "SELECT 1 FROM sqlite_master WHERE type='table' AND name=?", (tbl_name,)
                        ).fetchone()
                        if not has_t:
                            continue
                        for (m_json,) in kdb.execute(f"SELECT {col_name} FROM {tbl_name}"):
                            if not m_json:
                                continue
                            fmap = json.loads(m_json)
                            if isinstance(fmap, dict):
                                for k_path, v_info in fmap.items():
                                    if _is_rel_covered_by_rules(str(k_path), locked_rules):
                                        continue
                                    d_val = v_info.get("sha256") if isinstance(v_info, dict) else str(v_info or "")
                                    if isinstance(d_val, str) and len(d_val) == 64:
                                        public_shas.add(d_val.lower())
            except (OSError, ValueError, TypeError):
                pass
    return public_shas


def is_cas_digest_blind_sequestered(
    workspace_root: Path, digest: str, *, _already_locked: bool = False
) -> bool:
    norm = str(digest or "").strip().lower()
    if len(norm) != 64 or norm in (EMPTY_SHA256, PLACEHOLDER_SHA256):
        return False
    ws_root = Path(workspace_root).resolve()
    vdir = workspace_vault_dir(ws_root)
    manifest_p = vdir / "manifest.json"
    if not manifest_p.is_file():
        return False

    def _check_locked() -> bool:
        if not manifest_p.is_file():
            return False
        try:
            data = json.loads(manifest_p.read_text(encoding="utf-8"))
        except Exception as exc:
            raise PermissionError(f"盲法保管库清单损坏，拒绝读取 CAS 对象: {exc}") from exc
        cas_objs = data.get("cas_objects") or {}
        entry = cas_objs.get(norm)
        if not (isinstance(entry, dict) and entry.get("refs")):
            return False
        active_rules = list((data.get("rules") or {}).keys())
        # Default-deny across the entire holdout lineage (`A3-P1'`): ONLY trust live unlocked files currently on disk!
        if norm in _unlocked_workspace_digests(
            ws_root, active_rules, include_historical_checkpoints=False
        ):
            return False
        return True

    if _already_locked:
        return _check_locked()
    # Canonical lock order: ALWAYS `get_workspace_guard_lock` BEFORE `vault.lock`!
    with get_workspace_guard_lock(ws_root), cross_process_file_lock(vdir / "vault.lock"):
        return _check_locked()


ALLOWED_CLASSES = frozenset({"protected_raw", "blinded_holdout", "pre_existing", "session_created", "generated_artifact", "manuscript"})

_SCHEMA_STMTS = (
    "CREATE TABLE IF NOT EXISTS path_ownership (path TEXT PRIMARY KEY, class TEXT NOT NULL CHECK (class IN ('protected_raw','blinded_holdout','pre_existing','session_created','generated_artifact','manuscript')), created_by_run TEXT, base_sha256 TEXT, last_writer_run TEXT, updated_ms INTEGER NOT NULL)",
    "CREATE TABLE IF NOT EXISTS blind_locks (path TEXT PRIMARY KEY, locked INTEGER NOT NULL CHECK (locked IN (0, 1)), reason TEXT NOT NULL, actor TEXT NOT NULL, updated_ms INTEGER NOT NULL)",
    "CREATE TABLE IF NOT EXISTS unblind_audit (audit_id INTEGER PRIMARY KEY AUTOINCREMENT, path TEXT NOT NULL, approved_by TEXT NOT NULL, rationale TEXT NOT NULL, ts_ms INTEGER NOT NULL)",
)
SCHEMA = ";\n".join(_SCHEMA_STMTS) + ";\n"


def _match_key(rel_posix: str) -> str:
    segs = [s.rstrip(". ") for s in str(rel_posix or "").replace("\\", "/").split("/") if s and s != "."]
    norm = "/".join(segs)
    return norm.casefold() if (os.name == "nt" or sys.platform == "darwin") else norm.casefold()


def normalize_rel_path(raw_path: str | Path, workspace_root: Path | None = None) -> str:
    raw_s = str(raw_path or "").strip()
    if not raw_s:
        raise ValueError("路径不能为空")
    if workspace_root is not None:
        root_resolved = Path(workspace_root).resolve()
        p = Path(raw_s)
        cand_resolved = p.resolve() if p.is_absolute() else (root_resolved / p).resolve()
        try:
            rel = cand_resolved.relative_to(root_resolved).as_posix()
        except ValueError as exc:
            raise ValueError(f"禁止越出工作区的路径或符号链接: {raw_path!r}") from exc
    else:
        cleaned = raw_s.replace("\\", "/").lstrip("/")
        rel = posixpath.normpath(cleaned)
    if rel in ("", "."):
        raise ValueError("路径不能为空")
    parts = [seg for seg in rel.split("/") if seg and seg != "."]
    if any(seg == ".." for seg in parts):
        raise ValueError(f"禁止越出工作区的相对路径: {raw_path!r}")
    return "/".join(parts)


OWNERSHIP_CLASSES = {"protected_raw", "blinded_holdout", "pre_existing", "session_created",
                     "generated_artifact", "manuscript"}


def _stored_rule_covers(rule, path):
    if os.name == "nt":
        rule, path = rule.casefold(), path.casefold()
    return path == rule or path.startswith(rule.rstrip("/") + "/")


def infer_initial_class(rel_posix: str) -> str:
    low = rel_posix.lower()
    parts = low.split("/")
    if parts[0] == "raw" or (len(parts) >= 2 and parts[0] == "data" and parts[1] == "raw"):
        return "protected_raw"
    if low.endswith((".tex", ".typ", ".bib")) or (parts[0] in ("manuscript", "paper") and low.endswith((".md", ".docx"))):
        return "manuscript"
    return "pre_existing"


def _file_sha256(path: Path) -> str:
    if not path.is_file():
        return ""
    from .identity import sha256_file
    try:
        return sha256_file(path)
    except OSError:
        return ""


_PROVENANCE_SYNC_MTIME: dict[str, int] = {}


class ProvenanceLedger:
    def __init__(self, workspace_path: str | Path):
        from . import event_log
        self.root = Path(workspace_path).resolve()
        self.meta_dir = self.root / ".sciauto"
        self.meta_dir.mkdir(parents=True, exist_ok=True)
        self.db_path = self.meta_dir / "provenance.sqlite3"
        self._mem_key = _ctrl_key(self.db_path)
        self._vault_dir = workspace_vault_dir(self.root)
        self._vault_lock_path = self._vault_dir / "vault.lock"
        self._manifest_path = self._vault_dir / "manifest.json"
        self._blobs_dir = self._vault_dir / "blobs"
        self._cas_blobs_dir = self._vault_dir / "cas_blobs"
        self._blobs_dir.mkdir(parents=True, exist_ok=True)
        self._cas_blobs_dir.mkdir(parents=True, exist_ok=True)

        if not event_log.schema_already_verified(self.db_path, "provenance_v1"):
            need_init = not self.db_path.is_file()
            if not need_init:
                with closing(self._connect()) as db:
                    need_init = not event_log.table_exists(db, "blind_locks")
            if need_init:
                with host_control_write_scope(self.db_path), host_db_tx_scope(self.db_path):
                    with closing(self._connect()) as db, db:
                        for stmt in _SCHEMA_STMTS:
                            db.execute(stmt)
                    record_host_db_schema_init(self.db_path)
            event_log.mark_schema_verified(self.db_path, "provenance_v1")

        if self._manifest_path.is_file() and self._vault_may_need_recovery():
            self._recover_incomplete_vault_journal()

        try:
            db_mtime = self.db_path.stat().st_mtime_ns
        except OSError:
            db_mtime = -1
        with _BLIND_MEM_LOCK:
            already_synced = self._mem_key in _INPROC_BLIND_LOCKS and _PROVENANCE_SYNC_MTIME.get(self._mem_key) == db_mtime
        if not already_synced:
            with closing(self._connect()) as db:
                rows = db.execute("SELECT path, reason, actor, updated_ms FROM blind_locks WHERE locked=1").fetchall()
            with _BLIND_MEM_LOCK:
                mem = _INPROC_BLIND_LOCKS.setdefault(self._mem_key, {})
                for r in rows:
                    mem.setdefault(str(r["path"]), (str(r["reason"]), str(r["actor"]), int(r["updated_ms"])))
                _PROVENANCE_SYNC_MTIME[self._mem_key] = db_mtime

    def _connect(self) -> sqlite3.Connection:
        from . import event_log
        return event_log.open_guarded_sqlite(self.db_path, timeout=8.0)

    def _load_manifest(self) -> dict:
        if not self._manifest_path.is_file():
            return {"version": 4, "rules": {}, "rule_states": {}, "files": {}, "cas_objects": {}}
        data = json.loads(self._manifest_path.read_text(encoding="utf-8"))
        data.setdefault("version", 4)
        data.setdefault("rules", {})
        data.setdefault("rule_states", {})
        data.setdefault("files", {})
        data.setdefault("cas_objects", {})
        return data

    def _save_manifest(self, manifest: dict) -> None:
        raw = json.dumps(manifest, ensure_ascii=False, indent=2, sort_keys=True).encode("utf-8")
        _atomic_fsync_write(self._manifest_path, raw)

    def _disk_has_verified_cleartext(self, f_rel: str, f_meta: dict) -> bool:
        """Return True ONLY when `self.root / f_rel` is a non-placeholder file whose HMAC matches `f_meta['plain_mac']`."""
        fp = self.root / f_rel
        if not os.path.lexists(fp) or is_reparse_or_link(fp) or not fp.is_file():
            return False
        try:
            disk_b = fp.read_bytes()
            if disk_b == BLIND_PLACEHOLDER_BYTES:
                return False
            key = _get_vault_master_key(allow_create=False)
            return hmac.compare_digest(_plain_mac(key, disk_b), str(f_meta.get("plain_mac") or ""))
        except Exception:
            return False

    def _vault_may_need_recovery(self):
        """Recognize a settled journal without waiting behind a running workspace operation."""
        m = self._load_manifest()
        rules, files = m["rules"], m["files"]
        with closing(self._connect()) as db:
            locked = {r[0] for r in db.execute("SELECT path FROM blind_locks WHERE locked=1")}
            if locked:
                needed = locked | {p for r in locked for p in rules.get(r, [])}
                redacted = {r[0] for r in db.execute("""SELECT path FROM path_ownership WHERE class='blinded_holdout'
                    AND created_by_run IS NULL AND base_sha256='' AND last_writer_run IS NULL""")}
                if needed - redacted:
                    return True
        if locked != set(rules) or any(m["rule_states"].get(r) != "committed" for r in rules):
            return True
        if any(f.get("status") != "locked" for f in files.values()):
            return True
        valid_refs = set(files) | {"rule:" + r for r in rules}
        for digest, entry in m["cas_objects"].items():
            refs = entry.get("refs") or []
            if not refs or not valid_refs.issuperset(refs):
                return True
            if entry.get("blob") and os.path.lexists(self.meta_dir / "objects" / digest[:2] / digest):
                return True
        return False

    def _validate_recovery_rules(self, manifest):
        for rule, paths in manifest["rules"].items():
            if normalize_rel_path(rule) != rule or rule.split("/")[0].casefold() == ".sciauto":
                raise ValueError("盲法规则路径异常")
            for path in paths:
                if not _stored_rule_covers(rule, path) or path not in manifest["files"]:
                    raise ValueError("盲法规则与文件清单不符")

    def _validate_recovery_files(self, manifest):
        for path, meta in manifest["files"].items():
            if normalize_rel_path(path, self.root) != path or path.split("/")[0].casefold() == ".sciauto":
                raise ValueError("盲法文件路径异常")
            self._check_no_reparse_chain(self.root / path)
            name = self._file_blob_name(path, meta["plain_mac"])
            if meta["blob"] != name or not re.fullmatch(r"[0-9a-f]{24}-[0-9a-f]{16}\.enc", name):
                raise ValueError("盲法文件与密文名称不符")
            self._check_no_reparse_chain(self._blobs_dir / name)

    def _validate_recovery_paths(self, manifest):
        self._validate_recovery_rules(manifest)
        self._validate_recovery_files(manifest)
        for digest, entry in manifest["cas_objects"].items():
            if not re.fullmatch("[0-9a-f]{64}", digest) or entry.get("blob", "") not in ("", digest + ".enc"):
                raise ValueError("盲法 CAS 记录名称异常")
            self._check_no_reparse_chain(self._cas_blobs_dir / (digest + ".enc"))
            self._check_no_reparse_chain(self.meta_dir / "objects" / digest[:2] / digest)

    def _needs_lock(self, rule, manifest, shared, released):
        state = manifest["rule_states"].get(rule)
        if state == "committed" or (state == "unblinding_pre_db" and rule not in released):
            return True
        for path in set(manifest["rules"][rule]) - shared:
            meta = manifest["files"][path]
            if state != "sequestering" and meta.get("status") == "locked":
                return True
            if not self._disk_has_verified_cleartext(path, meta):
                return True
        return False

    def _restore_lock_rows(self, healed, covered):
        if healed:
            execution_policy.retire(execution_policy.control_directory(self.root))
        now = int(time.time() * 1000)
        with host_db_tx_scope(self.db_path):
            with closing(self._connect()) as db, db:
                redacted = {r[0] for r in db.execute("""SELECT path FROM path_ownership WHERE class='blinded_holdout'
                    AND created_by_run IS NULL AND base_sha256='' AND last_writer_run IS NULL""")}
                locks = [(p, 1, "宿主保险库恢复补齐丢失锁记录", "host_vault_recovery", now) for p in healed]
                owners = [(p, "blinded_holdout", None, "", None, now) for p in covered - redacted]
                db.executemany("INSERT OR REPLACE INTO blind_locks(path,locked,reason,actor,updated_ms) VALUES(?,?,?,?,?)", locks)
                db.executemany("INSERT OR REPLACE INTO path_ownership VALUES(?,?,?,?,?,?)", owners)
            for table, rows in (("blind_locks", locks), ("path_ownership", owners)):
                for row in rows:
                    record_host_db_row(self.db_path, table, row[0], row)

    def _reconcile_rules(self, manifest):
        rules = manifest["rules"]
        with closing(self._connect()) as db:
            states = dict(db.execute("SELECT path, locked FROM blind_locks"))
        locked = {path for path, state in states.items() if state == 1}
        released = {path for path, state in states.items() if state == 0}
        shared = {p for rule in locked for p in rules.get(rule, ())}
        healed = {rule for rule in rules.keys() - locked if self._needs_lock(rule, manifest, shared, released)}
        locked.update(healed)
        held = shared | {p for rule in healed for p in rules[rule]}
        self._restore_lock_rows(healed, locked | held)
        return locked, held

    @staticmethod
    def _file_blob_name(path, mac):
        return f"{hashlib.sha256(path.encode()).hexdigest()[:24]}-{mac[:16]}.enc"

    def _store_verified(self, identity, raw, *, cas=False, staged=None):
        mac, cipher = _vault_encrypt_blob(raw)
        name = identity + ".enc" if cas else self._file_blob_name(identity, mac)
        dest = (self._cas_blobs_dir if cas else self._blobs_dir) / name
        self._check_no_reparse_chain(dest)
        if staged is not None and not os.path.lexists(dest):
            staged.add(dest)
        _atomic_fsync_write(dest, cipher)
        if _vault_decrypt_blob(mac, dest.read_bytes()) != raw:
            raise PermissionError(f"盲法保管库密文复验失败: {identity}")
        return {"blob": name, "plain_mac": mac, "size": len(raw)}

    def _persist_blind_edit(self, manifest, path, raw, public):
        digest = hashlib.sha256(raw).hexdigest()
        meta = manifest["files"][path]
        meta.update(self._store_verified(path, raw))
        if digest not in public:
            source = self.meta_dir / "objects" / digest[:2] / digest
            self._check_no_reparse_chain(source)
            entry = manifest["cas_objects"].setdefault(digest, {"blob": "", "plain_mac": "", "size": 0})
            if source.is_file() and not entry.get("blob"):
                entry.update(self._store_verified(digest, source.read_bytes(), cas=True))
            entry.update(refs=sorted(set(entry.get("refs", ())) | {path}), primary=True, lineage=True)
        # Keep the in-flight status until the placeholder has also been durably written.
        self._save_manifest(manifest)
        if digest not in public:
            self._recover_cas_copy(digest, entry, public)

    def _remask_file(self, manifest, path, public, verified_sha=None):
        meta = manifest["files"][path]
        dest = self.root / path
        self._check_no_reparse_chain(dest)
        if verified_sha is None:
            original = _vault_decrypt_blob(meta["plain_mac"], (self._blobs_dir / meta["blob"]).read_bytes())
            verified_sha = hashlib.sha256(original).hexdigest()
            if not dest.is_file():
                meta["status"] = "locked"
                return
        raw = dest.read_bytes()
        if raw != BLIND_PLACEHOLDER_BYTES:
            observed = hashlib.sha256(raw).hexdigest()
            if observed != verified_sha:
                meta["status"] = "sequestering"
                self._persist_blind_edit(manifest, path, raw, public)
            if _file_sha256(dest) != observed:
                raise PermissionError(f"盲法恢复期间文件已变更: {path}")
            _atomic_fsync_write(dest, BLIND_PLACEHOLDER_BYTES)
            record_host_file_digest(dest, PLACEHOLDER_SHA256, BLIND_PLACEHOLDER_BYTES)
        meta["status"] = "locked"

    def _prune_released_rules(self, manifest, locked, held, obsolete):
        rules, states = manifest["rules"], manifest["rule_states"]
        changed = False
        for rule in rules.keys() & locked:
            if states.get(rule) != "committed":
                states[rule] = "committed"
                changed = True
        for rule in rules.keys() - locked:
            for path in set(rules.pop(rule)) - held:
                meta = manifest["files"].pop(path, None)
                if not meta:
                    continue
                if not self._disk_has_verified_cleartext(path, meta):
                    raise PermissionError(f"盲法恢复期间明文已变更: {path}")
                obsolete.append(self._blobs_dir / meta["blob"])
            states.pop(rule, None)
            changed = True
        return changed

    def _verify_cas_copy(self, obj, entry):
        self._check_no_reparse_chain(obj)
        cipher = (self._cas_blobs_dir / entry["blob"]).read_bytes()
        if not obj.is_file() or _vault_decrypt_blob(entry["plain_mac"], cipher) != obj.read_bytes():
            raise PermissionError("盲法 CAS 对象与备份不符")

    def _recover_cas_copy(self, digest, entry, public):
        if not entry.get("blob") or digest in public:
            return
        obj = self.meta_dir / "objects" / digest[:2] / digest
        if obj.is_file():
            self._verify_cas_copy(obj, entry)
            with host_control_write_scope(self.meta_dir / "objects", obj):
                obj.unlink(missing_ok=True)
                record_host_file_digest(obj, None)

    def _prune_cas_refs(self, manifest, locked, public, obsolete):
        valid = set(manifest["files"]) | {"rule:" + rule for rule in locked}
        changed = False
        for digest, entry in list(manifest["cas_objects"].items()):
            refs = [ref for ref in entry.get("refs", ()) if ref in valid]
            if not refs:
                del manifest["cas_objects"][digest]
                if entry.get("blob"):
                    obj = self.meta_dir / "objects" / digest[:2] / digest
                    self._verify_cas_copy(obj, entry)
                    obsolete.append(self._cas_blobs_dir / entry["blob"])
                changed = True
                continue
            if refs != entry["refs"]:
                entry["refs"] = refs
                changed = True
            self._recover_cas_copy(digest, entry, public)
        return changed

    @staticmethod
    def _prune_ownership(ownership, locked, held):
        stale = [path for path in ownership.keys() - (locked | held)
                 if not any(_stored_rule_covers(rule, path) for rule in locked)]
        for path in stale:
            del ownership[path]
        return bool(stale)

    @staticmethod
    def _pending_masks(manifest, locked, held):
        # Older writers could mark an edited file locked before replacing its plaintext.
        pending = {p for p in held if manifest["files"][p].get("status") != "locked"}
        for rule in locked:
            if manifest["rule_states"].get(rule) == "sequestering":
                pending.update(manifest["rules"].get(rule, ()))
        return sorted(pending)

    def _recover_incomplete_vault_journal(self) -> None:
        """Reconcile locks before masking, and publish metadata before removing any backup."""
        with (
            get_workspace_guard_lock(self.root),
            cross_process_file_lock(self._vault_lock_path),
            host_control_write_scope(self.db_path, self._manifest_path),
        ):
            if not self._manifest_path.is_file():
                return
            manifest = self._load_manifest()
            self._validate_recovery_paths(manifest)
            locked, held = self._reconcile_rules(manifest)
            pending = self._pending_masks(manifest, locked, held)
            public = _unlocked_workspace_digests(self.root, locked) if pending or manifest["cas_objects"] else set()
            for path in pending:
                self._remask_file(manifest, path, public)
            obsolete = []
            changed = self._prune_released_rules(manifest, locked, held, obsolete)
            changed |= self._prune_cas_refs(manifest, locked, public, obsolete)
            changed |= self._prune_ownership(manifest.get("ownership", {}), locked, held)
            if changed or pending:
                self._save_manifest(manifest)
            for blob in obsolete:
                blob.unlink(missing_ok=True)

    def _check_no_reparse_chain(self, target: Path) -> None:
        cur = target
        while True:
            if os.path.lexists(cur) and is_reparse_or_link(cur):
                raise PermissionError(f"盲法锁定目标或父目录包含重解析点/符号链接，拒绝操作: {cur}")
            if cur == self.root or cur.parent == cur:
                break
            cur = cur.parent

    def _collect_rule_associated_cas_digests(
        self, rule_rel: str, orig_shas_by_rel: dict[str, str]
    ) -> dict[str, set[str]]:
        """Fail-closed rule-prefix scan of `cas_refs.sqlite3` and `checkpoints.sqlite3` (`A3 P1`):
        collects ALL historical CAS digests ever bound to `rule_rel` or any descendant (even files deleted before lock!).
        """
        rule_tag = f"rule:{rule_rel}"
        digest_refs: dict[str, set[str]] = {}
        for f_rel, o_sha in orig_shas_by_rel.items():
            if len(o_sha) == 64 and o_sha not in (EMPTY_SHA256, PLACEHOLDER_SHA256):
                digest_refs.setdefault(o_sha.lower(), set()).update({f_rel, rule_tag})

        cas_db = self.meta_dir / "cas_refs.sqlite3"
        if cas_db.is_file():
            try:
                with closing(sqlite3.connect(cas_db, timeout=8.0)) as cdb:
                    has_ref_tbl = cdb.execute(
                        "SELECT 1 FROM sqlite_master WHERE type='table' AND name='cas_refs'"
                    ).fetchone()
                    if has_ref_tbl:
                        for r_name, r_sha in cdb.execute("SELECT ref_name, sha256 FROM cas_refs"):
                            if not (isinstance(r_sha, str) and len(r_sha) == 64):
                                continue
                            d_low = r_sha.lower()
                            if d_low in (EMPTY_SHA256, PLACEHOLDER_SHA256):
                                continue
                            base_ref = str(r_name or "").split("@", 1)[0]
                            parts_colon = base_ref.split(":")
                            for c_idx in range(1, len(parts_colon)):
                                cand_p = ":".join(parts_colon[c_idx:])
                                if _is_rel_covered_by_rules(cand_p, {rule_rel}):
                                    s_refs = digest_refs.setdefault(d_low, set())
                                    s_refs.add(rule_tag)
                                    for live_f in orig_shas_by_rel:
                                        if _match_key(live_f) == _match_key(cand_p):
                                            s_refs.add(live_f)
                                    break
            except Exception as exc:
                raise PermissionError(f"盲法锁定扫描 CAS 引用库失败，已按安全策略拒绝加锁: {exc}") from exc

        cp_db = self.meta_dir / "checkpoints.sqlite3"
        if cp_db.is_file():
            try:
                with closing(sqlite3.connect(cp_db, timeout=8.0)) as kdb:
                    for tbl_name, col_name in (
                        ("checkpoints", "file_manifest_json"),
                        ("fork_history", "abandoned_manifest_json"),
                    ):
                        has_tbl = kdb.execute(
                            "SELECT 1 FROM sqlite_master WHERE type='table' AND name=?", (tbl_name,)
                        ).fetchone()
                        if not has_tbl:
                            continue
                        for (manifest_json,) in kdb.execute(f"SELECT {col_name} FROM {tbl_name}"):
                            if not manifest_json:
                                continue
                            fmap = json.loads(manifest_json)
                            if not isinstance(fmap, dict):
                                raise ValueError(f"{tbl_name}.{col_name} 非合法对象字典")
                            for k_path, v_info in fmap.items():
                                if _is_rel_covered_by_rules(str(k_path), {rule_rel}):
                                    d_val = v_info.get("sha256") if isinstance(v_info, dict) else str(v_info or "")
                                    if isinstance(d_val, str) and len(d_val) == 64:
                                        d_low = d_val.lower()
                                        if d_low in (EMPTY_SHA256, PLACEHOLDER_SHA256):
                                            continue
                                        s_refs = digest_refs.setdefault(d_low, set())
                                        s_refs.add(rule_tag)
                                        for live_f in orig_shas_by_rel:
                                            if _match_key(live_f) == _match_key(str(k_path)):
                                                s_refs.add(live_f)
            except Exception as exc:
                raise PermissionError(f"盲法锁定扫描历史检查点库失败，已按安全策略拒绝加锁: {exc}") from exc
        return digest_refs

    def scan_initial_workspace(self) -> int:
        count = 0
        ts_ms = int(time.time() * 1000)
        committed_rows: list[tuple[str, tuple]] = []
        with host_control_write_scope(self.db_path), host_db_tx_scope(self.db_path):
            with closing(self._connect()) as db, db:
                for p in self.root.rglob("*"):
                    if is_reparse_or_link(p) or not p.is_file():
                        continue
                    rel_parts = p.relative_to(self.root).parts
                    if any(seg.startswith(".") or seg == "__pycache__" for seg in rel_parts):
                        continue
                    rel = "/".join(rel_parts)
                    existing = db.execute("SELECT 1 FROM path_ownership WHERE path=?", (rel,)).fetchone()
                    if existing:
                        continue
                    cls = infer_initial_class(rel)
                    sha = _file_sha256(p) if p.stat().st_size <= 32 * 1024 * 1024 else ""
                    db.execute(
                        "INSERT INTO path_ownership(path, class, created_by_run, base_sha256, last_writer_run, updated_ms) "
                        "VALUES (?, ?, NULL, ?, NULL, ?)",
                        (rel, cls, sha, ts_ms),
                    )
                    committed_rows.append((rel, (rel, cls, None, sha, None, ts_ms)))
                    count += 1
            for rel, rtuple in committed_rows:
                record_host_db_row(self.db_path, "path_ownership", rel, rtuple)
        return count

    def classify_path(self, rel_path: str | Path) -> dict:
        rel = normalize_rel_path(rel_path, self.root)
        if self.is_blind_locked(rel):
            return {
                "path": rel,
                "class": "blinded_holdout",
                "created_by_run": None,
                "base_sha256": "",
                "last_writer_run": None,
            }
        with closing(self._connect()) as db:
            row = db.execute("SELECT * FROM path_ownership WHERE path=?", (rel,)).fetchone()
            gap = (row and db.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='ownership_history_gaps'").fetchone()
                   and db.execute("SELECT 1 FROM ownership_history_gaps WHERE path=?", (rel,)).fetchone())
        if row:
            result = dict(row)
            if result["updated_ms"] == 0 or gap:
                result["historyStatus"] = "historical-unknown"
            return result
        return {
            "path": rel,
            "class": infer_initial_class(rel),
            "created_by_run": None,
            "base_sha256": "",
            "last_writer_run": None,
        }

    def record_session_creation(
        self,
        rel_path: str | Path,
        *,
        run_id: str,
        sha256: str = "",
        existed_before_write: bool = False,
    ) -> dict:
        rel = normalize_rel_path(rel_path, self.root)
        rid = str(run_id or "").strip()
        if not rid:
            raise ValueError("登记会话新建文件必须提供真实的转录 run_id")
        cur = self.classify_path(rel)
        if cur["class"] in ("protected_raw", "blinded_holdout"):
            raise PermissionError(f"受保护科研路径禁止转为会话可写文件: {rel} ({cur['class']})")
        ts_ms = int(time.time() * 1000)
        full_row: tuple | None = None
        patch_cols: dict[int, object] | None = None
        with host_control_write_scope(self.db_path), host_db_tx_scope(self.db_path):
            with closing(self._connect()) as db, db:
                existing = db.execute(
                    "SELECT class, created_by_run, base_sha256 FROM path_ownership WHERE path=?", (rel,)
                ).fetchone()
                if existing and existing["class"] != "session_created":
                    db.execute(
                        "UPDATE path_ownership SET last_writer_run=?, updated_ms=? WHERE path=?",
                        (rid, ts_ms, rel),
                    )
                    patch_cols = {4: rid, 5: ts_ms}
                elif existed_before_write and not existing:
                    cls0 = infer_initial_class(rel)
                    db.execute(
                        "INSERT INTO path_ownership(path, class, created_by_run, base_sha256, last_writer_run, updated_ms) "
                        "VALUES (?, ?, NULL, ?, ?, ?)",
                        (rel, cls0, sha256, rid, ts_ms),
                    )
                    full_row = (rel, cls0, None, sha256, rid, ts_ms)
                else:
                    created_by = existing["created_by_run"] if existing else rid
                    db.execute(
                        "INSERT OR REPLACE INTO path_ownership(path, class, created_by_run, base_sha256, last_writer_run, updated_ms) "
                        "VALUES (?, 'session_created', ?, ?, ?, ?)",
                        (rel, created_by, sha256, rid, ts_ms),
                    )
                    full_row = (rel, "session_created", created_by, sha256, rid, ts_ms)
            if patch_cols is not None:
                record_host_db_patch(self.db_path, "path_ownership", rel, patch_cols)
            elif full_row is not None:
                record_host_db_row(self.db_path, "path_ownership", rel, full_row)
        return self.classify_path(rel)

    def is_session_owned(self, rel_path: str | Path, active_run_ids: set[str] | tuple[str, ...]) -> bool:
        rec = self.classify_path(rel_path)
        return (
            rec["class"] == "session_created"
            and bool(rec.get("created_by_run"))
            and rec["created_by_run"] in set(active_run_ids or ())
        )

    def _blind_targets(self, target):
        self._check_no_reparse_chain(target)
        if target.is_file():
            return [target]
        files = []
        if target.is_dir():
            for path in sorted(target.rglob("*")):
                if is_reparse_or_link(path):
                    raise PermissionError(f"盲法锁定目录内包含重解析点或符号链接: {path}")
                if path.is_file():
                    files.append(path)
        return files

    @staticmethod
    def _reserve_blind_bytes(used, size):
        if used + size > MAX_TOTAL_BLIND_VAULT_BYTES:
            raise ValueError(f"盲法保管库总容量超出安全上限 ({MAX_TOTAL_BLIND_VAULT_BYTES} bytes)")
        return used + size

    @staticmethod
    def _read_blind_file(path, limit):
        with path.open("rb") as stream:
            size = os.fstat(stream.fileno()).st_size
            if size > limit:
                raise ValueError(f"盲法锁定文件超出保管库安全容量上限 ({size} > {limit} bytes): {path}")
            raw = stream.read(size + 1)
        if len(raw) != size:
            raise PermissionError(f"盲法锁定期间文件大小已变更: {path}")
        return raw

    def _stage_blind_files(self, manifest, target, staged):
        used = sum(int(entry.get("size") or 0) for group in ("files", "cas_objects") for entry in manifest[group].values())
        originals = {}
        files = manifest["files"]
        targets = self._blind_targets(target)
        # Reject excess batches before writing any ciphertext. Recheck exact sizes below.
        sizes = [path.stat().st_size for path in targets]
        self._reserve_blind_bytes(used, sum(size for size in sizes if size != len(BLIND_PLACEHOLDER_BYTES)))
        for path in targets:
            rel = path.relative_to(self.root).as_posix()
            raw = self._read_blind_file(path, MAX_SINGLE_BLIND_FILE_BYTES)
            if raw == BLIND_PLACEHOLDER_BYTES:
                meta = files.get(rel)
                if not meta or not (self._blobs_dir / meta["blob"]).is_file():
                    raise PermissionError(f"待锁定文件 `{rel}` 已为盲法占位文本但缺少保险库密文，拒绝覆盖或加密占位符")
                raw = _vault_decrypt_blob(meta["plain_mac"], (self._blobs_dir / meta["blob"]).read_bytes())
            else:
                used = self._reserve_blind_bytes(used, len(raw))
                files[rel] = dict(self._store_verified(rel, raw, staged=staged), status="sequestering")
            originals[rel] = hashlib.sha256(raw).hexdigest()
        return originals, used

    def _stage_blind_cas(self, manifest, rule, originals, public, used, staged):
        primary = set(originals.values())
        associated = self._collect_rule_associated_cas_digests(rule, originals)
        pending = []
        for digest, refs in associated.items():
            if digest in public:
                continue
            if not re.fullmatch("[0-9a-f]{64}", digest):
                raise ValueError("盲法 CAS 记录名称异常")
            obj = self.meta_dir / "objects" / digest[:2] / digest
            self._check_no_reparse_chain(obj)
            entry = manifest["cas_objects"].setdefault(digest, {"blob": "", "plain_mac": "", "size": 0})
            if obj.is_file():
                if entry["blob"]:
                    self._verify_cas_copy(obj, entry)
                else:
                    raw = self._read_blind_file(obj, MAX_TOTAL_BLIND_VAULT_BYTES - used)
                    used += len(raw)
                    entry.update(self._store_verified(digest, raw, cas=True, staged=staged))
                pending.append(digest)
            entry.update(refs=sorted(set(entry.get("refs", ())) | refs),
                         primary=digest in primary or bool(entry.get("primary")), lineage=True)
        return pending

    def _save_blind_ownership(self, manifest, paths):
        ownership = manifest.setdefault("ownership", {})
        with closing(self._connect()) as db:
            for path in paths:
                if path in ownership:
                    continue
                row = db.execute("SELECT * FROM path_ownership WHERE path=?", (path,)).fetchone()
                if row and row["class"] == "blinded_holdout":
                    continue  # Historical lock without a recoverable source record.
                raw = json.dumps([path, list(row) if row else None]).encode()
                mac, cipher = _vault_encrypt_blob(raw)
                ownership[path] = [mac, cipher.hex()]

    def _commit_blind_lock(self, rule, paths, reason, actor, now):
        lock = (rule, 1, reason, actor, now)
        owners = [(path, "blinded_holdout", None, "", None, now) for path in paths]
        with host_db_tx_scope(self.db_path):
            with closing(self._connect()) as db, db:
                db.execute("INSERT OR REPLACE INTO blind_locks(path,locked,reason,actor,updated_ms) VALUES(?,?,?,?,?)", lock)
                db.executemany(
                    "INSERT OR REPLACE INTO path_ownership(path,class,created_by_run,base_sha256,last_writer_run,updated_ms) "
                    "VALUES(?,?,?,?,?,?)", owners)
            record_host_db_row(self.db_path, "blind_locks", rule, lock)
            for row in owners:
                record_host_db_row(self.db_path, "path_ownership", row[0], row)
        with _BLIND_MEM_LOCK:
            _INPROC_BLIND_LOCKS.setdefault(self._mem_key, {})[rule] = (reason, actor, now)

    def _discard_unpublished_blobs(self, staged):
        # A failed fsync can still leave an already published manifest on disk.
        current = self._load_manifest()
        for group, folder in (("files", self._blobs_dir), ("cas_objects", self._cas_blobs_dir)):
            for entry in current[group].values():
                staged.discard(folder / entry["blob"])
        for path in staged:
            path.unlink(missing_ok=True)

    def _prepare_blind_lock(self, manifest, rel, staged):
        originals, used = self._stage_blind_files(manifest, self.root / rel, staged)
        rules = set(self.list_blind_locks()) | {rel}
        public = _unlocked_workspace_digests(self.root, rules, include_historical_checkpoints=False)
        pending = self._stage_blind_cas(manifest, rel, originals, public, used, staged)

        # A removed placeholder still has a recoverable encrypted original.
        members = sorted(set(manifest["rules"].get(rel, ())).union(originals))
        paths = dict.fromkeys([rel, *members])
        self._save_blind_ownership(manifest, paths)
        manifest["rules"][rel] = members
        manifest["rule_states"][rel] = "sequestering"
        self._save_manifest(manifest)
        return paths, pending, originals, public

    def set_blind_lock(self, rel_path: str | Path, *, reason: str, actor: str = "user") -> dict:
        rel = normalize_rel_path(rel_path, self.root)
        if rel.lower().split("/")[0] == ".sciauto":
            raise PermissionError(f"禁止对控制面目录执行盲法锁定: {rel}")
        why = str(reason or "").strip() or "统计分析方案冻结前盲法锁定"
        who = str(actor or "user")
        ts_ms = int(time.time() * 1000)
        with (
            execution_policy.transition(self.root),
            cross_process_file_lock(self._vault_lock_path),
            host_control_write_scope(self.db_path, self._manifest_path),
        ):
            manifest = self._load_manifest()
            self._validate_recovery_paths(manifest)
            staged = set()
            try:
                paths, pending, originals, public = self._prepare_blind_lock(manifest, rel, staged)
            except BaseException:
                if staged:
                    self._discard_unpublished_blobs(staged)
                raise
            self._commit_blind_lock(rel, paths, why, who, ts_ms)

            # Verify again after journal publication, before discarding any cleartext.
            for digest in pending:
                self._recover_cas_copy(digest, manifest["cas_objects"][digest], public)
            for path, verified_sha in originals.items():
                self._remask_file(manifest, path, public, verified_sha)
            manifest["rule_states"][rel] = "committed"
            self._save_manifest(manifest)
        return {"path": rel, "locked": True, "reason": why, "actor": who, "updated_ms": ts_ms}

    def reconcile_inproc_locks(self) -> list[str]:
        with _BLIND_MEM_LOCK:
            expected = dict(_INPROC_BLIND_LOCKS.get(self._mem_key) or {})
        if not expected:
            return []
        restored: list[tuple[str, str, str, int]] = []
        with (
            get_workspace_guard_lock(self.root),
            cross_process_file_lock(self._vault_lock_path),
            host_control_write_scope(self.db_path),
            host_db_tx_scope(self.db_path),
        ):
            vault_rules = set((self._load_manifest().get("rules") or {}).keys())
            with closing(self._connect()) as db, db:
                db_locked = {str(r["path"]) for r in db.execute("SELECT path FROM blind_locks WHERE locked=1").fetchall()}
                for rel, (why, who, ts_ms) in expected.items():
                    if rel not in db_locked:
                        if rel not in vault_rules:
                            # Formally unblinded by another host process -> prune stale in-RAM cache!
                            with _BLIND_MEM_LOCK:
                                (_INPROC_BLIND_LOCKS.get(self._mem_key) or {}).pop(rel, None)
                            continue
                        if not restored:
                            execution_policy.retire(execution_policy.directory(self.root))
                        db.execute(
                            "INSERT OR REPLACE INTO blind_locks(path, locked, reason, actor, updated_ms) VALUES (?, 1, ?, ?, ?)",
                            (rel, why, who, ts_ms),
                        )
                        restored.append((rel, why, who, ts_ms))
            for rel, why, who, ts_ms in restored:
                record_host_db_row(self.db_path, "blind_locks", rel, (rel, 1, why, who, ts_ms))
        return [r[0] for r in restored]

    def list_blind_locks(self) -> list[str]:
        with closing(self._connect()) as db:
            rows = db.execute("SELECT path FROM blind_locks WHERE locked=1 ORDER BY path").fetchall()
        db_set = {str(r["path"]) for r in rows}
        with _BLIND_MEM_LOCK:
            mem_set = set((_INPROC_BLIND_LOCKS.get(self._mem_key) or {}).keys())
        extra = mem_set - db_set
        if extra and self._manifest_path.is_file():
            # Missing rows or a missing vault cannot release a remembered lock.
            with get_workspace_guard_lock(self.root):
                with closing(self._connect()) as db:
                    db_set = {r[0] for r in db.execute("SELECT path FROM blind_locks WHERE locked=1")}
                    released = {r[0] for r in db.execute(
                        "SELECT b.path FROM blind_locks b WHERE b.locked=0 AND EXISTS "
                        "(SELECT 1 FROM unblind_audit a WHERE a.path=b.path AND a.ts_ms=b.updated_ms)"
                    )}
                released -= set(self._load_manifest()["rules"])
                with _BLIND_MEM_LOCK:
                    mem = _INPROC_BLIND_LOCKS.get(self._mem_key) or {}
                    for rel in released:
                        mem.pop(rel, None)
                    mem_set = set(mem)
        return sorted(db_set | mem_set)

    def is_blind_locked(self, rel_path: str | Path) -> bool:
        try:
            rel = normalize_rel_path(rel_path, self.root)
        except ValueError:
            return True
        cand_key = _match_key(rel)
        for locked_path in self.list_blind_locks():
            lock_key = _match_key(locked_path).rstrip("/")
            if cand_key == lock_key or cand_key.startswith(lock_key + "/"):
                return True
        return False

    def _unblind_targets(self, rel):
        cand_key = _match_key(rel).rstrip("/")
        active = self.list_blind_locks()
        if rel in active:
            return active, [rel]
        exact_matches = [lp for lp in active if _match_key(lp).rstrip("/") == cand_key]
        if len(exact_matches) > 1:
            logging.getLogger(__name__).warning("拒绝揭盲：输入路径 %r 匹配多条独立规则", rel)
            raise PermissionError("该路径匹配多条盲法规则，请指定已登记的精确名称")
        if not exact_matches:
            parent_locks = [lp for lp in active if cand_key.startswith(_match_key(lp).rstrip("/") + "/")]
            if parent_locks:
                raise PermissionError(
                    f"路径 `{rel}` 受上层目录盲法锁 `{parent_locks[0]}` 保护，请直接对该目录执行揭盲。"
                )
            raise PermissionError(f"路径 `{rel}` 当前未处于盲法锁定状态")
        return active, exact_matches

    def unblind(self, rel_path: str | Path, *, approved_by: str, rationale: str) -> dict:
        rel = normalize_rel_path(rel_path, self.root)
        who = str(approved_by or "").strip()
        why = str(rationale or "").strip()
        if not who or not why:
            raise PermissionError("正式揭盲必须记录批准人 (approved_by) 与理由 (rationale)")
        ts_ms = int(time.time() * 1000)

        with (
            execution_policy.transition(self.root, lambda: self._unblind_targets(rel)) as targets,
            cross_process_file_lock(self._vault_lock_path),
            host_control_write_scope(self.db_path, self._manifest_path),
        ):
            active, exact_matches = targets
            manifest = self._load_manifest()
            remaining_rules = {lp for lp in active if lp not in set(exact_matches)}
            still_locked_files: set[str] = set()
            for rem_r in remaining_rules:
                for rf in manifest["rules"].get(rem_r) or []:
                    still_locked_files.add(rf)

            # Phase 1: Decrypt & verify ALL target files and released CAS objects in RAM BEFORE mutating disk or DB!
            staged_files: list[tuple[str, Path, str, bytes, str]] = []
            for m_rel in exact_matches:
                if m_rel not in manifest["rules"]:
                    raise PermissionError(
                        f"盲法保管库缺少 `{m_rel}` 的清单记录，拒绝在保管库缺失时静默揭盲以防占位符污染数据。"
                    )
                for f_rel in manifest["rules"][m_rel]:
                    if f_rel in still_locked_files:
                        continue
                    f_meta = manifest["files"].get(f_rel)
                    if not isinstance(f_meta, dict):
                        raise PermissionError(f"盲法保管库缺少文件 `{f_rel}` 的加密记录，拒绝揭盲")
                    blob_file = self._blobs_dir / str(f_meta.get("blob") or "")
                    if not blob_file.is_file():
                        raise PermissionError(f"盲法保管库密文文件缺失 (`{f_rel}`)，拒绝静默揭盲")
                    raw_b = _vault_decrypt_blob(str(f_meta["plain_mac"]), blob_file.read_bytes())
                    orig_sha = hashlib.sha256(raw_b).hexdigest()
                    dest = self.root / f_rel
                    self._check_no_reparse_chain(dest)
                    staged_files.append((f_rel, dest, orig_sha, raw_b, str(f_meta["blob"])))

            unlocking_file_set = {item[0] for item in staged_files} | {f"rule:{m_rel}" for m_rel in exact_matches}
            staged_cas: list[tuple[str, Path, str, bytes, str]] = []
            for cas_d, cas_meta in list((manifest.get("cas_objects") or {}).items()):
                if not isinstance(cas_meta, dict):
                    continue
                rem_refs = [r for r in (cas_meta.get("refs") or []) if r not in unlocking_file_set]
                if not rem_refs and cas_meta.get("blob"):
                    cas_blob = self._cas_blobs_dir / str(cas_meta.get("blob") or "")
                    if not cas_blob.is_file():
                        raise PermissionError(f"盲法保管库关联 CAS 密文缺失 (`{cas_d[:12]}`)，拒绝揭盲")
                    comp_b = _vault_decrypt_blob(str(cas_meta["plain_mac"]), cas_blob.read_bytes())
                    comp_sha = hashlib.sha256(comp_b).hexdigest()
                    cas_dest = self.meta_dir / "objects" / cas_d[:2] / cas_d
                    staged_cas.append((cas_d, cas_dest, comp_sha, comp_b, str(cas_meta["blob"])))

            ownership = manifest.get("ownership", {})
            candidates = set(exact_matches) | {item[0] for item in staged_files}
            candidates.update(p for p in ownership if any(_stored_rule_covers(rule, p) for rule in exact_matches))
            restored_rows = {}
            for path in candidates - still_locked_files:
                if any(_stored_rule_covers(rule, path) for rule in remaining_rules):
                    continue
                if path in ownership:
                    mac, cipher = ownership[path]
                    bound, row = json.loads(_vault_decrypt_blob(mac, bytes.fromhex(cipher)))
                    if bound != path or row is not None and (not isinstance(row, list) or len(row) != 6 or row[0] != path
                            or row[1] not in OWNERSHIP_CLASSES or type(row[5]) is not int
                            or any(value is not None and not isinstance(value, str) for value in row[2:5])):
                        raise ValueError("保管库文件来源记录身份不符")
                    restored_rows[path] = row
                else:
                    restored_rows[path] = [path, infer_initial_class(path), None, "", None, 0]
            # Mark `unblinding` before writing cleartext so if a crash occurs before DB commit, recovery re-masks cleanly!
            for m_rel in exact_matches:
                manifest.setdefault("rule_states", {})[m_rel] = "unblinding_pre_db"
            for f_rel, _, _, _, _ in staged_files:
                if f_rel in manifest["files"]:
                    manifest["files"][f_rel]["status"] = "unblinding"
            self._save_manifest(manifest)

            # Phase 2: Restore workspace files & CAS objects atomically with fsync
            for f_rel, dest, orig_sha, raw_b, _ in staged_files:
                _atomic_fsync_write(dest, raw_b)
                record_host_file_digest(dest, orig_sha, raw_b)

            for cas_d, cas_dest, comp_sha, comp_b, _ in staged_cas:
                with host_control_write_scope(self.meta_dir / "objects", cas_dest):
                    _atomic_fsync_write(cas_dest, comp_b)
                    record_host_file_digest(cas_dest, comp_sha, comp_b)

            # Phase 3: Commit `locked=0` + `unblind_audit` + child `path_ownership` restoration (`P2-2`) BEFORE deleting `.enc` blobs!
            with host_db_tx_scope(self.db_path):
                with closing(self._connect()) as db, db:
                    for m_rel in exact_matches:
                        db.execute("UPDATE blind_locks SET locked=0, updated_ms=? WHERE path=?", (ts_ms, m_rel))
                    for path, row in restored_rows.items():
                        if path not in ownership:
                            db.execute("CREATE TABLE IF NOT EXISTS ownership_history_gaps(path TEXT PRIMARY KEY)")
                            db.execute("INSERT OR IGNORE INTO ownership_history_gaps VALUES(?)", (path,))
                            record_host_db_row(self.db_path,"ownership_history_gaps",path,(path,))
                        if row is None:
                            db.execute("DELETE FROM path_ownership WHERE path=?", (path,))
                        else:
                            db.execute("INSERT OR REPLACE INTO path_ownership VALUES(?,?,?,?,?,?)", row)
                    cur = db.execute(
                        "INSERT INTO unblind_audit(path, approved_by, rationale, ts_ms) VALUES (?, ?, ?, ?)",
                        (exact_matches[0], who, why, ts_ms),
                    )
                    audit_id = int(cur.lastrowid)
                for m_rel in exact_matches:
                    record_host_db_patch(self.db_path, "blind_locks", m_rel, {1: 0, 4: ts_ms})
                for path, row in restored_rows.items():
                    record_host_db_row(self.db_path, "path_ownership", path, tuple(row) if row else None)
                record_host_db_row(
                    self.db_path, "unblind_audit", str(audit_id), (audit_id, exact_matches[0], who, why, ts_ms)
                )

            with _BLIND_MEM_LOCK:
                mem = _INPROC_BLIND_LOCKS.get(self._mem_key) or {}
                for m_rel in exact_matches:
                    mem.pop(m_rel, None)

            # Phase 4: Clean up manifest & `.enc` blobs only AFTER files and DB are durably committed!
            for path in restored_rows:
                ownership.pop(path, None)
            for m_rel in exact_matches:
                manifest["rules"].pop(m_rel, None)
                manifest.setdefault("rule_states", {}).pop(m_rel, None)
            for f_rel, _, _, _, _ in staged_files:
                manifest["files"].pop(f_rel, None)
            for cas_d, cas_meta in list((manifest.get("cas_objects") or {}).items()):
                if not isinstance(cas_meta, dict):
                    continue
                rem_refs = [r for r in (cas_meta.get("refs") or []) if r not in unlocking_file_set]
                if rem_refs:
                    cas_meta["refs"] = rem_refs
                else:
                    manifest["cas_objects"].pop(cas_d, None)
            self._save_manifest(manifest)
            for _, _, _, _, blob_name in staged_files:
                (self._blobs_dir / blob_name).unlink(missing_ok=True)
            for _, _, _, _, cas_blob_name in staged_cas:
                (self._cas_blobs_dir / cas_blob_name).unlink(missing_ok=True)

        return {
            "audit_id": audit_id,
            "path": exact_matches[0],
            "locked": False,
            "approved_by": who,
            "rationale": why,
            "ts_ms": ts_ms,
        }

    def blind_vault_snapshot(self) -> dict:
        """Public encapsulated snapshot of active blind locks, unblind audit trail, and candidate holdout files."""
        from contextlib import closing

        locked_paths = self.list_blind_locks()
        locks_detail = []
        audit_trail = []
        try:
            with closing(self._connect()) as p_db:
                for r in p_db.execute("SELECT path, reason, actor, updated_ms FROM blind_locks WHERE locked=1 ORDER BY path"):
                    locks_detail.append({"path": r[0], "reason": r[1], "actor": r[2], "updatedMs": r[3]})
                for r in p_db.execute("SELECT audit_id, path, approved_by, rationale, ts_ms FROM unblind_audit ORDER BY audit_id DESC LIMIT 10"):
                    audit_trail.append({"auditId": r[0], "path": r[1], "approvedBy": r[2], "rationale": r[3], "tsMs": r[4]})
        except OSError:
            pass
        candidates: list[str] = []
        for ext in ("*.csv", "*.tsv", "*.parquet", "*.npz", "*.xlsx", "*.json"):
            for fp in sorted(self.root.rglob(ext)):
                try:
                    rel_c = fp.relative_to(self.root).as_posix()
                except ValueError:
                    continue
                if rel_c.startswith(".") or "/." in rel_c or rel_c in locked_paths:
                    continue
                if rel_c not in candidates:
                    candidates.append(rel_c)
                if len(candidates) >= 24:
                    break
            if len(candidates) >= 24:
                break
        return {
            "ok": True,
            "lockedPaths": locked_paths,
            "locks": locks_detail,
            "auditTrail": audit_trail,
            "candidateFiles": candidates,
        }
