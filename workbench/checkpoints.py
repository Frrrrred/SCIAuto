"""C2 Cross-Modal Anchored Review Comments & C3 CAS Five-in-One Time-Travel Checkpoints (`/rewind`)."""
from __future__ import annotations

from contextlib import closing, contextmanager
from datetime import datetime, timezone
import hashlib
import json
import os
from pathlib import Path
import posixpath
import secrets
import sqlite3
import stat
import sys
import time

from . import event_log, hooks, member_io
from .cas import CASStore
from .event_log import is_reparse_or_link
from .provenance import ProvenanceLedger, is_cas_digest_blind_sequestered

REWIND_MODES = ("chat_only", "artifacts_only", "full_atomic")
COMMENT_MODALITIES = ("code_hunk", "manuscript_tex", "svg_bbox", "table_cell", "notebook_cell")
COMMENT_SEVERITIES = ("blocker", "major", "minor", "nit")

_SKIP_DIRS = {".sciauto", ".git", "__pycache__", "node_modules", ".venv", ".pytest_cache"}
_SKIP_DIRS_LOWER = frozenset(s.lower() for s in _SKIP_DIRS)
_CASE_INSENSITIVE_FS = os.name == "nt" or sys.platform == "darwin"


def _now_iso() -> str:
    return datetime.now(timezone.utc).isoformat()


def _is_protected_raw(rel_posix: str) -> bool:
    clean = rel_posix.strip("/").lower()
    return clean == "raw" or clean.startswith("raw/") or clean == "data/raw" or clean.startswith("data/raw/")


def _is_forbidden_skip_rel(rel_posix: str) -> bool:
    parts = [p for p in str(rel_posix or "").replace("\\", "/").strip("/").split("/") if p and p != "."]
    if not parts or parts[0].rstrip(" .").casefold()=="harness" or any(p == ".." or p.lower() in _SKIP_DIRS_LOWER for p in parts):
        return True
    return False


def _is_rel_blind_locked_lexical_or_real(ledger: ProvenanceLedger, rel_posix: str, has_reparse: bool) -> bool:
    """Check blind locks without letting an injected external symlink/junction masquerade as a blind lock via `resolve()`."""
    if not has_reparse:
        return ledger.is_blind_locked(rel_posix)
    cand = rel_posix.casefold().strip("/") if _CASE_INSENSITIVE_FS else rel_posix.strip("/")
    for lp in ledger.list_blind_locks():
        lk = (lp.casefold() if _CASE_INSENSITIVE_FS else lp).strip("/")
        if cand == lk or cand.startswith(lk + "/"):
            return True
    return False


class NestedProject(PermissionError):
    pass


def check_project_path(root, rel):
    """Stop at links/type conflicts. These are handled by the rewind policy itself."""
    current = root
    for part in Path(rel).parts:
        current /= part
        if is_reparse_or_link(current) or not current.is_dir():
            break
        try:
            (current / ".sciauto").lstat()
        except FileNotFoundError:
            continue
        raise NestedProject(f"子工程需要独立授权：{current.relative_to(root)}")


def check_project_tree(path):
    """A rename/delete of a whole directory must preserve nested project roots."""
    pending = [path]
    while pending:
        current = pending.pop()
        if is_reparse_or_link(current) or not current.is_dir():
            continue
        with os.scandir(current) as children:
            for entry in children:
                if entry.name.casefold() == ".sciauto":
                    raise NestedProject("不能移动或清理包含独立子工程的目录")
                if entry.is_dir(follow_symlinks=False) and not is_reparse_or_link(Path(entry.path)):
                    pending.append(Path(entry.path))


class _CheckpointDatabase:
    def __init__(self, workspace_path: str | Path):
        self.workspace_path = Path(workspace_path).resolve()
        self.sciauto_dir = self.workspace_path / ".sciauto"
        self.sciauto_dir.mkdir(parents=True, exist_ok=True)
        self.db_path = self.sciauto_dir / "checkpoints.sqlite3"

    def _connect(self) -> sqlite3.Connection:
        return event_log.open_guarded_sqlite(self.db_path, timeout=10.0)


class CheckpointManager(_CheckpointDatabase):
    """CAS-backed five-in-one checkpoints (`turn + files + notebooks + figures + harness/memory`)
    with 3-mode `/rewind`, dry-run impact preview, and anti-p-hacking `fork_history` preservation.
    """

    def __init__(self, workspace_path: str | Path):
        super().__init__(workspace_path)
        self.events_db_path = self.sciauto_dir / "events.sqlite3"
        self.cas = CASStore(self.workspace_path)
        self._ensure_schema()

    def _emit_host_checkpoint_event(self, run_id: str, payload: dict) -> None:
        with closing(sqlite3.connect(str(self.events_db_path), timeout=8.0)) as edb, edb:
            if payload.get("action")=="rewound" and payload.get("forkId"):
                event_log.ensure_schema(edb)
                prior=edb.execute("""SELECT 1 FROM run_events WHERE run_id=? AND actor='checkpoint_manager'
                    AND origin='host' AND kind='checkpoint' AND json_extract(payload_json,'$.forkId')=? LIMIT 1""",
                    (run_id,payload["forkId"])).fetchone()
                if prior:return
            event_log.append_event(
                edb,
                run_id=str(run_id or "checkpoint"),
                actor="checkpoint_manager",
                kind="checkpoint",
                origin="host",
                payload=payload,
                coalesce_window_ms=0,
            )

    def _ensure_schema(self) -> None:
        if event_log.schema_already_verified(self.db_path, "checkpoints_v2"):
            return
        with closing(self._connect()) as db, db:
            db.execute("CREATE TABLE IF NOT EXISTS checkpoints(id TEXT PRIMARY KEY, chat_id TEXT NOT NULL, turn_id TEXT NOT NULL, label TEXT NOT NULL, file_manifest_json TEXT NOT NULL, notebooks_json TEXT NOT NULL, figures_json TEXT NOT NULL, harness_state_json TEXT NOT NULL, memory_rev TEXT NOT NULL, external_effects_json TEXT NOT NULL, created_at TEXT NOT NULL, is_scoped INTEGER NOT NULL DEFAULT 0, blind_omitted_json TEXT NOT NULL DEFAULT '[]')")
            existing_cols = {str(r[1]) for r in db.execute("PRAGMA table_info(checkpoints)").fetchall()}
            if "full_inventory_verified" not in existing_cols:
                db.execute("ALTER TABLE checkpoints ADD COLUMN full_inventory_verified INTEGER NOT NULL DEFAULT 0")
            if "is_scoped" not in existing_cols:
                db.execute("ALTER TABLE checkpoints ADD COLUMN is_scoped INTEGER NOT NULL DEFAULT 0")
            if "blind_omitted_json" not in existing_cols:
                db.execute("ALTER TABLE checkpoints ADD COLUMN blind_omitted_json TEXT NOT NULL DEFAULT '[]'")
            db.execute("CREATE INDEX IF NOT EXISTS idx_checkpoints_chat ON checkpoints(chat_id, created_at)")
            db.execute("CREATE TABLE IF NOT EXISTS fork_history(id TEXT PRIMARY KEY, chat_id TEXT NOT NULL, from_turn_id TEXT NOT NULL, target_checkpoint_id TEXT NOT NULL, mode TEXT NOT NULL, reason TEXT NOT NULL, abandoned_manifest_json TEXT NOT NULL, created_at TEXT NOT NULL)")
        event_log.mark_schema_verified(self.db_path, "checkpoints_v2")

    def _has_reparse_component(self, rel_posix: str) -> bool:
        if os.path.lexists(self.workspace_path) and is_reparse_or_link(self.workspace_path):
            return True
        cur = self.workspace_path
        for seg in [p for p in rel_posix.split("/") if p]:
            cur = cur / seg
            if os.path.lexists(cur) and is_reparse_or_link(cur):
                return True
        return False

    def _actual_disk_rel(self, rel_posix: str) -> str | None:
        """Resolve exact on-disk directory entry casing from `self.workspace_path` without following symlinks/junctions."""
        parts = [p for p in rel_posix.split("/") if p]
        if not parts:
            return None
        cur = self.workspace_path
        matched_parts: list[str] = []
        for idx, want in enumerate(parts):
            is_last = idx == len(parts) - 1
            if not os.path.lexists(cur) or is_reparse_or_link(cur) or not cur.is_dir():
                return None
            found_entry = None
            try:
                with os.scandir(cur) as it:
                    for entry in it:
                        if entry.name == want or (_CASE_INSENSITIVE_FS and entry.name.casefold() == want.casefold()):
                            found_entry = entry
                            if entry.name == want:
                                break
            except OSError:
                return None
            if found_entry is None:
                return None
            ep = Path(found_entry.path)
            if is_reparse_or_link(ep):
                return None
            if is_last:
                if not found_entry.is_file(follow_symlinks=False):
                    return None
            else:
                if not found_entry.is_dir(follow_symlinks=False):
                    return None
            matched_parts.append(found_entry.name)
            cur = ep
        return "/".join(matched_parts)

    def _scan_workspace_files(self, explicit_files: list[str] | None = None) -> list[tuple[str, Path]]:
        """Return `(exact_disk_rel_posix, Path)` pairs, enforcing `_SKIP_DIRS` and never traversing symlinks/junctions."""
        if explicit_files is not None:
            out_map: dict[str, Path] = {}
            for raw_rel in explicit_files:
                norm_rel = posixpath.normpath(str(raw_rel or "").replace("\\", "/").lstrip("/"))
                if _is_forbidden_skip_rel(norm_rel) or self._has_reparse_component(norm_rel):
                    continue
                try:
                    check_project_path(self.workspace_path, norm_rel)
                except NestedProject:
                    continue
                disk_rel = self._actual_disk_rel(norm_rel)
                if disk_rel is None or _is_forbidden_skip_rel(disk_rel):
                    continue
                fp = self.workspace_path / disk_rel
                if fp.resolve().is_file() and self.workspace_path in fp.resolve().parents:
                    out_map[disk_rel] = fp
            return sorted(out_map.items(), key=lambda x: x[0])

        discovered: list[tuple[str, Path]] = []
        stack: list[tuple[str, Path]] = [("", self.workspace_path)]
        while stack:
            prefix, cur_dir = stack.pop()
            info = cur_dir.lstat()
            if stat.S_ISLNK(info.st_mode) or getattr(info, "st_file_attributes", 0) & stat.FILE_ATTRIBUTE_REPARSE_POINT:
                raise OSError("检查点枚举期间目录发生重定向")
            if prefix:
                try:
                    check_project_path(self.workspace_path, prefix)
                except NestedProject:
                    continue
            with os.scandir(cur_dir) as it:
                entries = sorted(it, key=lambda e: e.name)
            dirs_next: list[tuple[str, Path]] = []
            for entry in entries:
                rel_p = f"{prefix}/{entry.name}" if prefix else entry.name
                if _is_forbidden_skip_rel(rel_p):
                    continue
                ep = Path(entry.path)
                info = entry.stat(follow_symlinks=False)
                if stat.S_ISLNK(info.st_mode) or getattr(info, "st_file_attributes", 0) & stat.FILE_ATTRIBUTE_REPARSE_POINT:
                    continue
                if stat.S_ISDIR(info.st_mode):
                    dirs_next.append((rel_p, ep))
                elif stat.S_ISREG(info.st_mode):
                    discovered.append((rel_p, ep))
            stack.extend(reversed(dirs_next))
        return sorted(discovered, key=lambda x: x[0])

    def _capture_manifest(
        self, explicit_files: list[str] | None = None
    ) -> tuple[dict[str, str], list[str]]:
        ledger = ProvenanceLedger(self.workspace_path)
        manifest: dict[str, str] = {}
        blind_omitted: list[str] = []
        for rel, fp in self._scan_workspace_files(explicit_files):
            if self._has_reparse_component(rel):
                raise OSError("检查点枚举后路径发生重定向")
            if ledger.is_blind_locked(rel):
                blind_omitted.append(rel)
                continue
            with member_io.open_file(self.workspace_path, rel) as source:
                manifest[rel] = self.cas.put_stream(source)
        return manifest, sorted(set(blind_omitted))

    @contextmanager
    def _publish_manifest(self, kind, identity, manifest):
        """Publish the snapshot row and its CAS references in one SQLite transaction."""
        cas_path = self.cas.db_path
        stamp = time.time_ns() // 1_000_000
        rows = [(f"{kind}:{identity}:{rel}", digest, "file", identity, stamp)
                for rel, digest in manifest.items()]
        with event_log.host_control_write_scope(self.db_path, cas_path), event_log.host_db_tx_scope(cas_path):
            for digest in set(manifest.values()):
                self.cas._stream_verified(digest)
            with closing(self._connect()) as db, db:
                db.execute("ATTACH DATABASE ? AS objects_db", (str(cas_path),))
                db.executemany("INSERT INTO objects_db.cas_refs(ref_name,sha256,kind,created_run,updated_ms) VALUES(?,?,?,?,?)", rows)
                yield db
            for row in rows:
                event_log.record_host_db_row(cas_path, "cas_refs", row[0], row)

    def create_checkpoint(
        self,
        *,
        chat_id: str,
        turn_id: str,
        label: str = "",
        files: list[str] | None = None,
        notebooks: dict | None = None,
        figures: dict | None = None,
        harness_state: dict | None = None,
        memory_rev: str = "",
        external_effects: list[dict] | None = None,
    ) -> dict:
        cp_id = "cp-" + secrets.token_hex(8)
        is_scoped = 1 if files is not None else 0
        manifest, blind_omitted = self._capture_manifest(files)
        nb_obj = notebooks or {}
        fig_obj = figures or {}
        har_obj = harness_state or {}
        ext_list = list(external_effects or [])
        now = _now_iso()

        with self._publish_manifest("checkpoint", cp_id, manifest) as db:
            db.execute(
                """INSERT INTO checkpoints(
                    id, chat_id, turn_id, label, file_manifest_json, notebooks_json,
                    figures_json, harness_state_json, memory_rev, external_effects_json,
                    created_at, is_scoped, blind_omitted_json, full_inventory_verified
                ) VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?)""",
                (
                    cp_id,
                    str(chat_id),
                    str(turn_id),
                    str(label or f"Checkpoint @{turn_id}"),
                    json.dumps(manifest, ensure_ascii=False, sort_keys=True),
                    json.dumps(nb_obj, ensure_ascii=False, sort_keys=True),
                    json.dumps(fig_obj, ensure_ascii=False, sort_keys=True),
                    json.dumps(har_obj, ensure_ascii=False, sort_keys=True),
                    str(memory_rev or ""),
                    json.dumps(ext_list, ensure_ascii=False),
                    now,
                    is_scoped,
                    json.dumps(blind_omitted, ensure_ascii=False),
                    int(files is None),
                ),
            )
        self._emit_host_checkpoint_event(
            str(turn_id or chat_id),
            {"action": "created", "checkpointId": cp_id, "chatId": str(chat_id), "fileCount": len(manifest), "label": label},
        )
        return self.get_checkpoint(cp_id)

    def get_checkpoint(self, checkpoint_id: str) -> dict:
        with closing(self._connect()) as db:
            row = db.execute("SELECT * FROM checkpoints WHERE id=?", (checkpoint_id,)).fetchone()
        if row is None:
            raise KeyError(f"Unknown checkpoint: {checkpoint_id}")
        return self._decode_row(row)

    @staticmethod
    def _decode_row(row: sqlite3.Row) -> dict:
        keys = set(row.keys())
        manifest = json.loads(row["file_manifest_json"])
        is_scoped = bool(int(row["is_scoped"])) if "is_scoped" in keys else False
        blind_omitted = json.loads(row["blind_omitted_json"] or "[]") if "blind_omitted_json" in keys else []
        return {
            "id": row["id"],
            "chatId": row["chat_id"],
            "turnId": row["turn_id"],
            "label": row["label"],
            "fileManifest": manifest,
            "fileCount": len(manifest),
            "isScoped": is_scoped,
            "fullInventoryVerified": bool(row["full_inventory_verified"]),
            "blindOmitted": blind_omitted if isinstance(blind_omitted, list) else [],
            "notebooks": json.loads(row["notebooks_json"]),
            "figures": json.loads(row["figures_json"]),
            "harnessState": json.loads(row["harness_state_json"]),
            "memoryRev": row["memory_rev"],
            "externalEffects": json.loads(row["external_effects_json"]),
            "createdAt": row["created_at"],
        }

    def history_summary(self, chat_id: str) -> tuple[list[dict], list[dict]]:
        """Read both histories from one snapshot without materializing file maps."""
        with closing(self._connect()) as db:
            db.execute("BEGIN")
            checkpoints = [dict(r) for r in db.execute("""
                SELECT id, chat_id AS chatId, turn_id AS turnId, label, created_at AS createdAt,
                       (SELECT count(*) FROM json_each(file_manifest_json)) AS fileCount
                FROM checkpoints WHERE chat_id=? ORDER BY created_at DESC""", (chat_id,))]
            forks = [dict(r) for r in db.execute("""
                SELECT id, created_at AS createdAt, mode, target_checkpoint_id AS targetCheckpointId, reason,
                       (SELECT count(*) FROM json_each(abandoned_manifest_json)) AS fileCount
                FROM fork_history WHERE chat_id=? ORDER BY created_at DESC""", (chat_id,))]
        return checkpoints, forks

    def list_checkpoints(self, chat_id: str | None = None) -> list[dict]:
        with closing(self._connect()) as db:
            if chat_id:
                rows = db.execute(
                    "SELECT * FROM checkpoints WHERE chat_id=? ORDER BY created_at DESC", (chat_id,)
                ).fetchall()
            else:
                rows = db.execute("SELECT * FROM checkpoints ORDER BY created_at DESC").fetchall()
        return [self._decode_row(r) for r in rows]

    def _collect_irreversible_effects(self, cp: dict) -> list[dict]:
        effects = [e for e in cp["externalEffects"] if not e.get("reversible", False)]
        with closing(self._connect()) as db:
            later_rows = db.execute(
                "SELECT external_effects_json FROM checkpoints WHERE chat_id=? AND created_at > ?",
                (cp["chatId"], cp["createdAt"]),
            ).fetchall()
        for r in later_rows:
            for item in json.loads(r["external_effects_json"]):
                if not item.get("reversible", False):
                    effects.append(item)
        return effects

    def _check_restore_type_conflict(
        self,
        rel_posix: str,
        *,
        is_scoped: bool,
        ledger: ProvenanceLedger,
        blind_omitted_keys: set[str],
        preserve_ancestors: bool = False,
    ) -> None:
        """Reject file↔directory swaps that would touch protected (`raw/`, `.sciauto`, `_SKIP_DIRS`, blind-locked) or out-of-scope (`is_scoped`) paths (`Pass B P1-1`)."""
        parts = [p for p in rel_posix.split("/") if p]
        cur = self.workspace_path
        for idx, seg in enumerate(parts):
            cur = cur / seg
            is_last = idx == len(parts) - 1
            if not os.path.lexists(cur):
                return
            if is_reparse_or_link(cur):
                if preserve_ancestors and not is_last:
                    raise PermissionError("旧检查点无法确认重定向父目录的历史范围")
                return
            if not is_last and not cur.is_dir():
                anc_rel = cur.relative_to(self.workspace_path).as_posix()
                anc_fold = anc_rel.casefold() if _CASE_INSENSITIVE_FS else anc_rel
                if (
                    is_scoped
                    or _is_forbidden_skip_rel(anc_rel)
                    or _is_protected_raw(anc_rel)
                    or ledger.is_blind_locked(anc_rel)
                    or anc_fold in blind_omitted_keys
                ):
                    raise PermissionError(
                        f"回滚路径类型冲突：受保护或局部范围外文件 `{anc_rel}` 阻碍恢复目录路径 `{rel_posix}`"
                    )
                return
            if is_last and cur.is_dir():
                check_project_tree(cur)
                if is_scoped:
                    raise PermissionError(f"局部检查点回滚拒绝覆盖同名目录 `{rel_posix}`")
                stack = [cur]
                while stack:
                    d = stack.pop()
                    try:
                        with os.scandir(d) as it:
                            entries = list(it)
                    except OSError as exc:
                        raise PermissionError(f"无法核验待覆盖目录 `{rel_posix}` 的安全性: {exc}") from exc
                    for entry in entries:
                        ep = Path(entry.path)
                        if is_reparse_or_link(ep):
                            continue
                        sub_rel = ep.relative_to(self.workspace_path).as_posix()
                        sub_fold = sub_rel.casefold() if _CASE_INSENSITIVE_FS else sub_rel
                        if (
                            entry.name.lower() in _SKIP_DIRS_LOWER
                            or _is_forbidden_skip_rel(sub_rel)
                            or _is_protected_raw(sub_rel)
                            or ledger.is_blind_locked(sub_rel)
                            or sub_fold in blind_omitted_keys
                        ):
                            raise PermissionError(
                                f"回滚路径类型冲突：目录 `{rel_posix}` 内含受保护项 `{sub_rel}`（盲法锁/原始数据/控制目录），拒绝覆盖删除"
                            )
                        if entry.is_dir(follow_symlinks=False):
                            stack.append(ep)

    @staticmethod
    def _prune_empty_dir_tree_no_follow(dir_path: Path) -> None:
        """Remove ONLY reparse links and genuinely empty directories bottom-up; NEVER unlink any regular file (`Pass B P1-1`)."""
        if not os.path.lexists(dir_path):
            return
        if is_reparse_or_link(dir_path):
            hooks._remove_path_no_follow(dir_path)
            return
        if not dir_path.is_dir():
            raise PermissionError(f"预期为空目录但实际为文件: {dir_path}")
        with os.scandir(dir_path) as it:
            entries = list(it)
        for entry in entries:
            ep = Path(entry.path)
            if is_reparse_or_link(ep):
                hooks._remove_path_no_follow(ep)
            elif entry.is_dir(follow_symlinks=False):
                CheckpointManager._prune_empty_dir_tree_no_follow(ep)
            else:
                raise PermissionError(f"回滚安全拦截：目录 `{dir_path}` 内仍残留未授权清理的文件 `{ep.name}`，拒绝删除")
        os.rmdir(dir_path)

    def preview_rewind(
        self,
        checkpoint_id: str,
        *,
        mode: str = "full_atomic",
        expected_chat_id: str | None = None,
    ) -> dict:
        if mode not in REWIND_MODES:
            raise ValueError(f"Unsupported rewind mode: {mode}")
        if os.path.lexists(self.workspace_path) and is_reparse_or_link(self.workspace_path):
            raise PermissionError("工作区根目录为符号链接或重解析点，拒绝执行回滚")
        cp = self.get_checkpoint(checkpoint_id)
        if expected_chat_id and cp["chatId"] != str(expected_chat_id):
            raise PermissionError("目标检查点不属于当前会话，拒绝跨会话预演或回退")
        manifest: dict[str, str] = cp["fileManifest"]
        is_scoped = bool(cp.get("isScoped", False))
        blind_omitted_keys = {
            (r.casefold() if _CASE_INSENSITIVE_FS else r) for r in (cp.get("blindOmitted") or []) if isinstance(r, str)
        }
        manifest_by_fold = {(k.casefold() if _CASE_INSENSITIVE_FS else k): k for k in manifest if not _is_forbidden_skip_rel(k)}

        ledger = ProvenanceLedger(self.workspace_path)
        files_to_restore: list[str] = []
        files_to_remove: list[str] = []
        skipped_blind: list[str] = []
        if mode in ("artifacts_only", "full_atomic"):
            for rel, expected_sha in sorted(manifest.items()):
                if _is_forbidden_skip_rel(rel) or _is_protected_raw(rel):
                    continue
                check_project_path(self.workspace_path, rel)
                has_rep = self._has_reparse_component(rel)
                if _is_rel_blind_locked_lexical_or_real(ledger, rel, has_rep):
                    skipped_blind.append(rel)
                    continue
                self._check_restore_type_conflict(
                    rel,
                    is_scoped=is_scoped or not cp["fullInventoryVerified"],
                    preserve_ancestors=not is_scoped and not cp["fullInventoryVerified"],
                    ledger=ledger,
                    blind_omitted_keys=blind_omitted_keys,
                )
                # Never follow symlinks/junctions during preview (`Pass B P1-3`): reparse targets must be replaced!
                if has_rep:
                    files_to_restore.append(rel)
                    continue
                disk_rel = self._actual_disk_rel(rel)
                if disk_rel is None:
                    files_to_restore.append(rel)
                elif disk_rel != rel:
                    # Case-only rename on NTFS/APFS (`Pass B P1-1`): remove old casing FIRST, then restore canonical casing!
                    if disk_rel not in files_to_remove:
                        files_to_remove.append(disk_rel)
                    files_to_restore.append(rel)
                else:
                    with member_io.open_file(self.workspace_path, disk_rel) as source:
                        cur_sha = hashlib.file_digest(source, "sha256").hexdigest()
                    if cur_sha != expected_sha:
                        files_to_restore.append(rel)

            # Scoped checkpoints (`files=...`) ONLY restore their explicit file subset without deleting unrelated files (`Pass B P1-2`)!
            if not is_scoped and cp["fullInventoryVerified"]:
                for disk_rel, _ in self._scan_workspace_files():
                    if _is_forbidden_skip_rel(disk_rel) or _is_protected_raw(disk_rel):
                        continue
                    fold_k = disk_rel.casefold() if _CASE_INSENSITIVE_FS else disk_rel
                    if fold_k in blind_omitted_keys:
                        continue
                    if disk_rel in manifest:
                        continue
                    if ledger.is_blind_locked(disk_rel):
                        if disk_rel not in skipped_blind:
                            skipped_blind.append(disk_rel)
                        continue
                    if fold_k in manifest_by_fold:
                        canon_rel = manifest_by_fold[fold_k]
                        if disk_rel not in files_to_remove:
                            files_to_remove.append(disk_rel)
                        if canon_rel not in files_to_restore:
                            files_to_restore.append(canon_rel)
                        continue
                    if disk_rel not in files_to_remove:
                        files_to_remove.append(disk_rel)

        return {
            "checkpointId": cp["id"],
            "chatId": cp["chatId"],
            "targetTurnId": cp["turnId"],
            "mode": mode,
            "isScoped": is_scoped,
            "chatAffected": mode in ("chat_only", "full_atomic"),
            "artifactsAffected": mode in ("artifacts_only", "full_atomic"),
            "filesToRestore": files_to_restore,
            "filesToRemove": files_to_remove,
            "skippedBlindLockedFiles": skipped_blind,
            "notebooksAffected": len(cp["notebooks"]) if mode in ("artifacts_only", "full_atomic") else 0,
            "figuresAffected": len(cp["figures"]) if mode in ("artifacts_only", "full_atomic") else 0,
            "harnessStateAffected": bool(cp["harnessState"]) and mode == "full_atomic",
            "irreversibleExternalEffects": self._collect_irreversible_effects(cp),
        }

    def impact_digest(self, preview):
        """Bind the actual bytes/types of the paths affected by this preview."""
        paths = sorted(set(preview["filesToRestore"] + preview["filesToRemove"]))
        versions = {}
        for rel in paths:
            check_project_path(self.workspace_path, rel)
            path = self.workspace_path
            for part in Path(rel).parts:
                path /= part
                if not os.path.lexists(path):
                    versions[rel] = ["missing", path.relative_to(self.workspace_path).as_posix()]
                    break
                if is_reparse_or_link(path):
                    st = path.lstat()
                    versions[rel] = ["link", path.relative_to(self.workspace_path).as_posix(), st.st_ino, st.st_mtime_ns]
                    break
                if path.is_file():
                    with member_io.open_file(self.workspace_path, path.relative_to(self.workspace_path).as_posix()) as source:
                        versions[rel] = ["file", path.relative_to(self.workspace_path).as_posix(), hashlib.file_digest(source, "sha256").hexdigest()]
                    break
            else:
                versions[rel] = ["directory"]
        return hashlib.sha256(json.dumps([preview, versions], sort_keys=True).encode()).hexdigest()

    def _clear_reparse_along_rel(self, rel_posix: str) -> None:
        if os.path.lexists(self.workspace_path) and is_reparse_or_link(self.workspace_path):
            raise PermissionError("工作区根目录为符号链接或重解析点，拒绝执行回滚")
        cur = self.workspace_path
        parts = [p for p in rel_posix.split("/") if p]
        for idx, seg in enumerate(parts):
            cur = cur / seg
            is_last = idx == len(parts) - 1
            if not os.path.lexists(cur):
                return
            if is_reparse_or_link(cur):
                hooks._remove_path_no_follow(cur)
                return
            if not is_last and not cur.is_dir():
                raise PermissionError(f"回滚安全拦截：祖先路径 `{cur.relative_to(self.workspace_path).as_posix()}` 仍为普通文件")
            if is_last and cur.is_dir():
                check_project_tree(cur)
                self._prune_empty_dir_tree_no_follow(cur)

    def apply_rewind(
        self,
        checkpoint_id: str,
        *,
        mode: str = "full_atomic",
        current_turn_id: str = "",
        reason: str = "",
        expected_chat_id: str | None = None,
        desktop_db=None,
        expected_impact=None,
        approved_preview=None,
    ) -> dict:
        with event_log.get_workspace_guard_lock(self.workspace_path):
            # Reuse the desktop preview for preflight. Only a fresh matching preview can authorize writes.
            if approved_preview is None or expected_impact is None:
                preview = self.preview_rewind(checkpoint_id, mode=mode, expected_chat_id=expected_chat_id)
            else:
                preview = approved_preview
            cp = self.get_checkpoint(checkpoint_id)
            ledger = ProvenanceLedger(self.workspace_path)
            is_scoped = bool(cp.get("isScoped", False))
            blind_omitted_keys = {
                (r.casefold() if _CASE_INSENSITIVE_FS else r) for r in (cp.get("blindOmitted") or []) if isinstance(r, str)
            }

            # Preflight check (`A3 P2-2` & `Pass B P1-1`): verify type conflicts AND full CAS byte integrity BEFORE mutating workspace!
            if mode in ("artifacts_only", "full_atomic"):
                for rel in preview["filesToRestore"]:
                    has_rep = self._has_reparse_component(rel)
                    if _is_forbidden_skip_rel(rel) or _is_protected_raw(rel) or _is_rel_blind_locked_lexical_or_real(ledger, rel, has_rep):
                        continue
                    self._check_restore_type_conflict(
                        rel,
                        is_scoped=is_scoped or not cp["fullInventoryVerified"],
                        preserve_ancestors=not is_scoped and not cp["fullInventoryVerified"],
                        ledger=ledger,
                        blind_omitted_keys=blind_omitted_keys,
                    )
                    sha_need = cp["fileManifest"].get(rel, "")
                    if is_cas_digest_blind_sequestered(self.workspace_path, sha_need) or not self.cas.has_object(sha_need):
                        raise PermissionError(f"回滚预检失败：目标 CAS 对象不可用或处于盲法封存状态 ({rel})")
                    try:
                        self.cas._stream_verified(sha_need)
                    except Exception as exc:
                        raise PermissionError(f"回滚预检失败：目标 CAS 对象完整性校验未通过 ({rel}): {exc}") from exc

            # Anti-p-hacking invariant: archive current state into fork_history BEFORE rewinding
            fork_id = "fork-" + secrets.token_hex(8)
            abandoned_manifest, _ = self._capture_manifest()
            if expected_impact is not None:
                # External editors need not honor our workspace lock. Recheck after slow CAS capture.
                fresh = self.preview_rewind(checkpoint_id, mode=mode, expected_chat_id=expected_chat_id)
                if fresh != preview or self.impact_digest(fresh) != expected_impact:
                    from .project import Busy
                    raise Busy("回退影响已经改变，请重新预演")
            now = _now_iso()
            if desktop_db is not None:
                from . import rewind_journal
                rewind_journal.prepare(self,fork_id,preview,str(current_turn_id or cp["turnId"] or cp["chatId"]))
                desktop_db.execute("CREATE TABLE IF NOT EXISTS committed_rewinds(fork TEXT PRIMARY KEY)")
                desktop_db.execute("INSERT INTO committed_rewinds VALUES(?)",(fork_id,))
            with self._publish_manifest("abandoned_fork", fork_id, abandoned_manifest) as db:
                db.execute(
                    """INSERT INTO fork_history(
                        id, chat_id, from_turn_id, target_checkpoint_id, mode, reason, abandoned_manifest_json, created_at
                    ) VALUES (?,?,?,?,?,?,?,?)""",
                    (
                        fork_id,
                        cp["chatId"],
                        str(current_turn_id or ""),
                        cp["id"],
                        mode,
                        str(reason or f"Rewind ({mode}) to {cp['id']}"),
                        json.dumps(abandoned_manifest, ensure_ascii=False, sort_keys=True),
                        now,
                    ),
                )

            restored: list[str] = []
            removed: list[str] = []
            if mode in ("artifacts_only", "full_atomic"):
                # Execute `filesToRemove` FIRST (`Pass B P1-1`), then `filesToRestore` SECOND so case-only renames & type swaps never delete restored files!
                for rel in preview["filesToRemove"]:
                    if _is_forbidden_skip_rel(rel) or _is_protected_raw(rel) or ledger.is_blind_locked(rel):
                        continue
                    if desktop_db is not None:
                        removed.append(rel)
                        continue
                    check_project_path(self.workspace_path, rel)
                    target_fp = self.workspace_path / rel
                    if not self._has_reparse_component(rel) and target_fp.is_file() and not is_reparse_or_link(target_fp):
                        target_fp.unlink()
                        removed.append(rel)
                for rel in preview["filesToRestore"]:
                    has_rep = self._has_reparse_component(rel)
                    if _is_forbidden_skip_rel(rel) or _is_protected_raw(rel) or _is_rel_blind_locked_lexical_or_real(ledger, rel, has_rep):
                        continue
                    check_project_path(self.workspace_path, rel)
                    self._clear_reparse_along_rel(rel)
                    self.cas.restore_file(cp["fileManifest"][rel], rel)
                    restored.append(rel)

            rewound_turn = cp["turnId"] if mode in ("chat_only", "full_atomic") else None
            event = {
                    "action": "rewound",
                    "checkpointId": cp["id"],
                    "chatId": cp["chatId"],
                    "mode": mode,
                    "forkId": fork_id,
                    "restoredCount": len(restored),
                    "removedCount": len(removed),
                }
            if desktop_db is None:
                self._emit_host_checkpoint_event(str(current_turn_id or cp["turnId"] or cp["chatId"]),event)
            else:
                with closing(self._connect()) as control, control:
                    control.execute("UPDATE rewind_pending SET event=? WHERE fork=?",(json.dumps(event),fork_id))
            return {
                "checkpointId": cp["id"],
                "mode": mode,
                "forkId": fork_id,
                "rewoundTurnId": rewound_turn,
                "restoredFiles": restored,
                "removedFiles": removed,
                "notebooks": cp["notebooks"] if mode in ("artifacts_only", "full_atomic") else None,
                "figures": cp["figures"] if mode in ("artifacts_only", "full_atomic") else None,
                "harnessState": cp["harnessState"] if mode == "full_atomic" else None,
                "memoryRev": cp["memoryRev"] if mode == "full_atomic" else None,
                "irreversibleExternalEffects": preview["irreversibleExternalEffects"],
            }

    def list_forks(self, chat_id: str | None = None) -> list[dict]:
        with closing(self._connect()) as db:
            if chat_id:
                rows = db.execute(
                    "SELECT * FROM fork_history WHERE chat_id=? ORDER BY created_at DESC", (chat_id,)
                ).fetchall()
            else:
                rows = db.execute("SELECT * FROM fork_history ORDER BY created_at DESC").fetchall()
        return [
            {
                "id": r["id"],
                "chatId": r["chat_id"],
                "fromTurnId": r["from_turn_id"],
                "targetCheckpointId": r["target_checkpoint_id"],
                "mode": r["mode"],
                "reason": r["reason"],
                "abandonedManifest": json.loads(r["abandoned_manifest_json"]),
                "createdAt": r["created_at"],
            }
            for r in rows
        ]


class ReviewCommentStore(_CheckpointDatabase):
    """C2 Cross-Modal Inline Review Comments & Rework Prompt Bundler."""

    def __init__(self, workspace_path: str | Path):
        super().__init__(workspace_path)
        self._ensure_schema()

    def _ensure_schema(self) -> None:
        if event_log.schema_already_verified(self.db_path, "review_comments_v1"):
            return
        with closing(self._connect()) as db, db:
            db.execute(
                """CREATE TABLE IF NOT EXISTS review_comments(
                    id TEXT PRIMARY KEY,
                    chat_id TEXT NOT NULL,
                    target_path TEXT NOT NULL,
                    modality TEXT NOT NULL,
                    anchor_json TEXT NOT NULL,
                    quote TEXT NOT NULL,
                    body TEXT NOT NULL,
                    severity TEXT NOT NULL,
                    status TEXT NOT NULL,
                    resolution_note TEXT NOT NULL,
                    created_at TEXT NOT NULL,
                    updated_at TEXT NOT NULL
                )"""
            )
            db.execute("CREATE INDEX IF NOT EXISTS idx_review_comments_chat ON review_comments(chat_id, status)")
        event_log.mark_schema_verified(self.db_path, "review_comments_v1")

    @staticmethod
    def _decode(row: sqlite3.Row) -> dict:
        return {
            "id": row["id"],
            "chatId": row["chat_id"],
            "targetPath": row["target_path"],
            "modality": row["modality"],
            "anchor": json.loads(row["anchor_json"]),
            "quote": row["quote"],
            "body": row["body"],
            "severity": row["severity"],
            "status": row["status"],
            "resolutionNote": row["resolution_note"],
            "createdAt": row["created_at"],
            "updatedAt": row["updated_at"],
        }

    def add_comment(
        self,
        *,
        chat_id: str,
        target_path: str,
        modality: str = "code_hunk",
        anchor: dict | None = None,
        quote: str = "",
        body: str = "",
        severity: str = "major",
    ) -> dict:
        if modality not in COMMENT_MODALITIES:
            raise ValueError(f"Unsupported review modality: {modality}")
        sev = severity if severity in COMMENT_SEVERITIES else "major"
        clean_body = str(body or "").strip()
        if not clean_body:
            raise ValueError("审阅批注内容不能为空")
        cid = "cmt-" + secrets.token_hex(6)
        now = _now_iso()
        with closing(self._connect()) as db, db:
            db.execute(
                """INSERT INTO review_comments(
                    id, chat_id, target_path, modality, anchor_json, quote, body,
                    severity, status, resolution_note, created_at, updated_at
                ) VALUES (?,?,?,?,?,?,?,?,?,?,?,?)""",
                (
                    cid,
                    str(chat_id),
                    str(target_path),
                    modality,
                    json.dumps(anchor or {}, ensure_ascii=False, sort_keys=True),
                    str(quote or ""),
                    clean_body,
                    sev,
                    "open",
                    "",
                    now,
                    now,
                ),
            )
            row = db.execute("SELECT * FROM review_comments WHERE id=?", (cid,)).fetchone()
        return self._decode(row)

    def list_comments(self, chat_id: str, *, status: str | None = None) -> list[dict]:
        with closing(self._connect()) as db:
            if status:
                rows = db.execute(
                    "SELECT * FROM review_comments WHERE chat_id=? AND status=? ORDER BY created_at ASC",
                    (chat_id, status),
                ).fetchall()
            else:
                rows = db.execute(
                    "SELECT * FROM review_comments WHERE chat_id=? ORDER BY created_at ASC",
                    (chat_id,),
                ).fetchall()
        return [self._decode(r) for r in rows]

    def bundle_rework_prompt(
        self,
        chat_id: str,
        *,
        comment_ids: list[str] | None = None,
        include_bundled: bool = False,
    ) -> dict:
        with closing(self._connect()) as db, db:
            db.execute("BEGIN IMMEDIATE")
            statuses = ("open", "bundled") if include_bundled else ("open", "open")
            rows = db.execute(
                "SELECT * FROM review_comments WHERE chat_id=? AND status IN (?,?) ORDER BY created_at, id",
                (chat_id, *statuses),
            )
            wanted = None if comment_ids is None else set(comment_ids)
            comments = [self._decode(row) for row in rows if wanted is None or row["id"] in wanted]
            if wanted is not None and len(comments) != len(wanted):
                raise KeyError("当前会话没有这些可打包批注")
            if not comments:
                return {"count": 0, "commentIds": [], "prompt": "", "instructions": []}
            return self._bundle(db, chat_id, comments)

    @staticmethod
    def _bundle(db, chat_id, comments):
        lines_out = [
            "请严格按以下跨模态审阅批注逐项修订工程文件与图表，完成后逐条说明修改位置与验证结果：",
            "",
        ]
        now = _now_iso()
        ids: list[str] = []
        for idx, c in enumerate(comments, start=1):
            ids.append(c["id"])
            anchor_desc = json.dumps(c["anchor"], ensure_ascii=False)
            lines_out.append(
                f"{idx}. **[{c['severity'].upper()}]** `{c['targetPath']}` ({c['modality']} · 锚点 `{anchor_desc}`)"
            )
            if c["quote"]:
                lines_out.append(f"   - 原文/区域摘录：{c['quote']}")
            lines_out.append(f"   - 修订要求：{c['body']}")
            db.execute(
                "UPDATE review_comments SET status='bundled', updated_at=? WHERE chat_id=? AND id=?",
                (now, chat_id, c["id"]),
            )
        return {"count": len(ids), "commentIds": ids, "prompt": "\n".join(lines_out), "instructions": [{k:c[k] for k in ("id","targetPath","modality","anchor","body","severity")} for c in comments]}

    def set_status(self, chat_id: str, comment_id: str, *, status: str, resolution_note: str = "") -> dict:
        if status not in ("resolved", "open"):
            raise ValueError("无效批注状态")
        with closing(self._connect()) as db, db:
            db.execute("BEGIN IMMEDIATE")
            row = db.execute("SELECT * FROM review_comments WHERE chat_id=? AND id=?", (chat_id, comment_id)).fetchone()
            if row is None:
                raise KeyError("当前会话没有此批注")
            if row["status"] != status:
                db.execute(
                    "UPDATE review_comments SET status=?, resolution_note=?, updated_at=? WHERE chat_id=? AND id=?",
                    (status, resolution_note if status == "resolved" else "", _now_iso(), chat_id, comment_id),
                )
                row = db.execute("SELECT * FROM review_comments WHERE chat_id=? AND id=?", (chat_id, comment_id)).fetchone()
            return self._decode(row)

    def resolve_comment(self, comment_id: str, *, resolution_note: str = "") -> dict:
        """Compatibility for trusted local store callers. Network calls always supply their authorized chat."""
        with closing(self._connect()) as db:
            row = db.execute("SELECT chat_id FROM review_comments WHERE id=?", (comment_id,)).fetchone()
        if row is None:
            raise KeyError("没有此批注")
        return self.set_status(row["chat_id"], comment_id, status="resolved", resolution_note=resolution_note)
