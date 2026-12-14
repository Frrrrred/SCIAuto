"""Exclusive SQLite reconciliation and `capture_raw_guard_snapshot`."""
from __future__ import annotations

from contextlib import closing
import hashlib
import json
import os
from pathlib import Path
import shutil
import sqlite3
import stat
import tempfile
import time

from workbench.event_log import (
    _ctrl_key,
    active_host_writers_for,
    close_guard_mutation_cursor,
    ensure_private_host_dir,
    get_host_control_lock,
    get_host_vault_root,
    get_mutations_since,
    get_workspace_guard_lock,
    host_control_write_scope,
    is_host_active_temp_file,
    is_reparse_or_link,
    open_guard_mutation_cursor,
)


def _open_exclusive_sqlite(db_path: Path, timeout: float = 2.5) -> sqlite3.Connection:
    """Open `db_path` with `trusted_schema=OFF`, checkpoint & exit WAL ONLY if `busy==0 and log==checkpointed`, and acquire `BEGIN EXCLUSIVE` (`A1 P1`).
    Raises `PermissionError` or `sqlite3.OperationalError` if ANY reader/writer connection in any thread or process holds the DB,
    and raises `sqlite3.DatabaseError` if the file header was corrupted into non-SQLite bytes.
    """
    _assert_safe_sqlite_and_sidecars(db_path)
    existing_sides = _iter_existing_sqlite_sidecars(db_path)
    for f_rw in (db_path, *(p for _, p in existing_sides)):
        if os.path.lexists(f_rw):
            try:
                os.chmod(f_rw, stat.S_IWRITE | stat.S_IREAD)
            except OSError:
                pass
    conn = sqlite3.connect(db_path, timeout=timeout, isolation_level=None)
    try:
        conn.execute("PRAGMA trusted_schema=OFF")
        jm_row = conn.execute("PRAGMA journal_mode").fetchone()
        cur_jm = str(jm_row[0] if jm_row else "").lower()
        has_wal_side = any(sfx == "-wal" for sfx, _ in existing_sides)
        if cur_jm == "wal" or has_wal_side:
            cp_row = conn.execute("PRAGMA wal_checkpoint(TRUNCATE)").fetchone()
            if (
                cp_row is None
                or int(cp_row[0]) != 0
                or (int(cp_row[1]) >= 0 and int(cp_row[1]) != int(cp_row[2]))
            ):
                raise PermissionError(
                    f"控制库 `{db_path.name}` 存在活跃读者或写者占用 WAL ({cp_row})，拒绝清理侧车文件"
                )
            jm_after = conn.execute("PRAGMA journal_mode=DELETE").fetchone()
            if not jm_after or str(jm_after[0]).lower() != "delete":
                raise PermissionError(
                    f"控制库 `{db_path.name}` 无法独占切回 DELETE 日志模式 ({jm_after})，按失败关闭策略拒绝操作"
                )
        conn.execute("BEGIN EXCLUSIVE")
        return conn
    except BaseException:
        conn.close()
        raise


def _build_reconciled_mem_sqlite(
    rel: str,
    pre_rec: dict | None,
    specs: list[tuple[str, tuple[str, ...], tuple[str, ...]]],
    db_ops: list[tuple[str, object]],
    expected_tables: dict[str, dict[str, tuple]],
    *,
    has_any_expected_rows: bool,
) -> sqlite3.Connection:
    """Construct & integrity-verify the authoritative post-replay SQLite database in private host `:memory:` RAM."""
    pre_bytes: bytes | None = None
    if pre_rec is not None:
        if pre_rec.get("inline_bytes") is not None:
            pre_bytes = bytes(pre_rec["inline_bytes"])
            if hashlib.sha256(pre_bytes).hexdigest() != pre_rec["sha256"]:
                raise PermissionError(f"宿主内存 SQLite 快照摘要校验异常 ({rel})")
        else:
            bfile = Path(pre_rec["backup_file"])
            if not bfile.is_file() or is_reparse_or_link(bfile):
                raise PermissionError(f"外部 SQLite 快照备份缺失 ({rel})")
            cand_b = bfile.read_bytes()
            if hashlib.sha256(cand_b).hexdigest() != pre_rec["sha256"]:
                raise PermissionError(f"外部 SQLite 快照备份摘要失配 ({rel})")
            pre_bytes = cand_b
        if (
            len(pre_bytes) >= 20
            and pre_bytes[:16] == b"SQLite format 3\x00"
            and (pre_bytes[18] == 2 or pre_bytes[19] == 2)
        ):
            ba = bytearray(pre_bytes)
            ba[18] = 1
            ba[19] = 1
            pre_bytes = bytes(ba)

    mem_db = sqlite3.connect(":memory:")
    try:
        if pre_bytes is not None:
            mem_db.deserialize(pre_bytes)
        mem_db.execute("PRAGMA trusted_schema=OFF")
        if pre_rec is None or has_any_expected_rows or db_ops:
            if pre_rec is None or any(kind!="sql_tx" for kind,_ in db_ops):
                _apply_schema_on_connection(rel, mem_db)
            specs_by_tbl = {tbl: (pk_cols, cols) for tbl, pk_cols, cols in specs}
            with mem_db:
                for op_kind, op_payload in db_ops:
                    _apply_single_db_op(mem_db, specs_by_tbl, op_kind, op_payload)
                existing_tbls = {r[0] for r in mem_db.execute("SELECT name FROM sqlite_master WHERE type='table'").fetchall()}
                for tbl, pk_cols, cols in specs:
                    exp_map = expected_tables.get(tbl, {})
                    if tbl not in existing_tbls:
                        if exp_map:
                            raise sqlite3.OperationalError(f"受保护控制表缺失且无法写入期望行: {tbl}")
                        continue
                    col_sql = ", ".join(cols)
                    cur_rows = {
                        _pk_str(pk_cols, tuple(r)): tuple(r)
                        for r in mem_db.execute(f"SELECT {col_sql} FROM {tbl}").fetchall()
                    }
                    for pk, r_tup in cur_rows.items():
                        if pk not in exp_map:
                            where_sql = " AND ".join(f"{c}=?" for c in pk_cols)
                            mem_db.execute(f"DELETE FROM {tbl} WHERE {where_sql}", r_tup[: len(pk_cols)])
                    placeholders = ", ".join("?" for _ in cols)
                    for pk, exp_tup in exp_map.items():
                        if cur_rows.get(pk) != exp_tup:
                            mem_db.execute(f"INSERT OR REPLACE INTO {tbl}({col_sql}) VALUES ({placeholders})", exp_tup)
                mem_db.execute("REINDEX")
        ic = mem_db.execute("PRAGMA integrity_check").fetchone()
        if not ic or str(ic[0]).lower() != "ok":
            raise sqlite3.DatabaseError(f"内存推导 SQLite 完整性校验未通过: {ic}")
        return mem_db
    except BaseException:
        mem_db.close()
        raise


def _verify_exclusive_conn_matches_expected(
    conn: sqlite3.Connection,
    db_file: Path,
    specs: list[tuple[str, tuple[str, ...], tuple[str, ...]]],
    expected_tables: dict[str, dict[str, tuple]],
    expected_master: list[tuple[str, str, str, str]],
) -> None:
    """Verify WHILE HOLDING `BEGIN EXCLUSIVE` that `conn` is in `DELETE` mode without `-wal`, passes full `integrity_check`,
    matches canonical `sqlite_master` (including indexes), and matches `expected_tables` via `NOT INDEXED` (`A1a P1-A` & `A1b P1`).
    """
    conn.execute("PRAGMA trusted_schema=OFF")
    jm_r = conn.execute("PRAGMA journal_mode").fetchone()
    jmode = str(jm_r[0] if jm_r else "").lower()
    if jmode != "delete" or any(sfx == "-wal" for sfx, _ in _iter_existing_sqlite_sidecars(db_file)):
        raise PermissionError(f"恢复后控制库 `{db_file.name}` 非 DELETE 模式或残留 `-wal` ({jmode})，拒绝清理热侧车")
    _sweep_sqlite_sidecars(db_file)
    ic_rows = conn.execute("PRAGMA integrity_check").fetchall()
    if len(ic_rows) != 1 or str(ic_rows[0][0]).lower() != "ok":
        raise PermissionError(f"恢复后控制库 `{db_file.name}` 完整性复验失败: {ic_rows[:2]}")
    trig_v = conn.execute("SELECT type, name FROM sqlite_master WHERE type IN ('trigger', 'view')").fetchall()
    if trig_v:
        raise PermissionError(f"恢复后控制库 `{db_file.name}` 残留非法 trigger/view: {trig_v}")
    actual_master = _sqlite_master_catalog(conn)
    if actual_master != expected_master:
        raise PermissionError(f"恢复后控制库 `{db_file.name}` schema/索引目录与权威内存库不一致")
    cur_tbl_names = {t_name for t_type, t_name, _, _ in actual_master if t_type == "table"}
    for tbl, pk_cols, cols in specs:
        exp_map = expected_tables.get(tbl, {})
        if tbl not in cur_tbl_names:
            if exp_map:
                raise PermissionError(f"恢复后控制库 `{db_file.name}` 缺少期望表 `{tbl}`")
            continue
        col_sql = ", ".join(cols)
        act_rows = {
            _pk_str(pk_cols, tuple(r)): tuple(r)
            for r in conn.execute(f"SELECT {col_sql} FROM {tbl} NOT INDEXED").fetchall()
        }
        if act_rows != exp_map:
            raise PermissionError(f"恢复后控制库 `{db_file.name}` 表 `{tbl}` 行级复验不一致")


def _restore_sqlite_exclusively_via_backup(
    root: Path,
    db_file: Path,
    mem_db: sqlite3.Connection,
    *,
    keep_inode: bool,
    specs: list[tuple[str, tuple[str, ...], tuple[str, ...]]],
    expected_tables: dict[str, dict[str, tuple]],
) -> None:
    """Restore `db_file` from verified `mem_db` using bounded `sqlite3.Connection.backup()` AND re-verify under `BEGIN EXCLUSIVE` (`A1a P1-A/B`)."""
    _ensure_safe_ancestors(root, db_file)
    had_multi_nlink = False
    if os.path.lexists(db_file) and (is_reparse_or_link(db_file) or not db_file.is_file()):
        _remove_path_no_follow(db_file, root=root)
    elif os.path.lexists(db_file) and db_file.is_file():
        if db_file.lstat().st_nlink > 1:
            # NEVER overwrite a shared inode in place (`A1a-1`: prevents `os.link(provenance.sqlite3, project.sqlite3)` from wiping blind locks)!
            had_multi_nlink = True
            _unlink_readonly_safe(db_file, root=root)
        else:
            try:
                os.chmod(db_file, stat.S_IWRITE | stat.S_IREAD)
            except OSError:
                pass
    for sfx, side_p in _iter_existing_sqlite_sidecars(db_file):
        side_vp = _nt_verbatim_path(side_p)
        if is_reparse_or_link(side_vp) or not side_vp.is_file():
            _remove_path_no_follow(side_p, root=root)
        elif side_vp.lstat().st_nlink > 1:
            _unlink_readonly_safe(side_p, root=root)
        elif sfx == "-journal" and _journal_has_zmaster_magic(side_p):
            _remove_path_no_follow(side_p, root=root)
        else:
            try:
                os.chmod(side_vp, stat.S_IWRITE | stat.S_IREAD)
            except OSError:
                pass
    expected_master = _sqlite_master_catalog(mem_db)
    if not keep_inode or had_multi_nlink or not os.path.lexists(db_file):
        if os.path.lexists(db_file):
            try:
                with closing(_open_exclusive_sqlite(db_file, timeout=2.5)) as chk_ex:
                    chk_ex.execute("ROLLBACK")
            except (PermissionError, sqlite3.OperationalError) as lock_exc:
                raise PermissionError(f"控制库 `{db_file.name}` 存在并发连接，拒绝非独占替换: {lock_exc}") from lock_exc
            except sqlite3.DatabaseError:
                pass
        _quarantine_sqlite_sidecars(db_file, root=root)
        _atomic_restore_from_bytes(root, mem_db.serialize(), db_file)
        with closing(_open_exclusive_sqlite(db_file, timeout=2.5)) as post_ex:
            try:
                _verify_exclusive_conn_matches_expected(post_ex, db_file, specs, expected_tables, expected_master)
            finally:
                post_ex.execute("ROLLBACK")
        return
    try:
        dst_conn = _open_exclusive_sqlite(db_file, timeout=2.5)
    except (PermissionError, sqlite3.OperationalError) as lock_exc:
        # Active reader/writer holds `db_file` or `-wal`: NEVER unlink sidecars or `os.replace` under live connections!
        raise PermissionError(f"控制库 `{db_file.name}` 存在并发连接，拒绝非独占覆盖: {lock_exc}") from lock_exc
    except sqlite3.DatabaseError:
        # Non-SQLite header or corrupt pages: quarantine sidecars to vault (NEVER unlink hot `-wal`), atomic-replace serialized DB, then verify exclusively!
        _quarantine_sqlite_sidecars(db_file, root=root)
        serialized = mem_db.serialize()
        if keep_inode and os.path.lexists(db_file) and not is_reparse_or_link(db_file) and db_file.is_file():
            try:
                os.chmod(db_file, stat.S_IWRITE | stat.S_IREAD)
            except OSError:
                pass
            with db_file.open("r+b") as f_out:
                f_out.seek(0)
                f_out.write(serialized)
                f_out.truncate()
        else:
            _atomic_restore_from_bytes(root, serialized, db_file)
        with closing(_open_exclusive_sqlite(db_file, timeout=2.5)) as post_ex:
            try:
                _verify_exclusive_conn_matches_expected(
                    post_ex, db_file, specs, expected_tables, expected_master
                )
            finally:
                post_ex.execute("ROLLBACK")
        return

    deadline = time.monotonic() + 3.0

    def _backup_deadline_guard(_status: int, _remaining: int, _total: int) -> None:
        if time.monotonic() > deadline:
            raise PermissionError(f"控制库 `{db_file.name}` 在线备份超时（疑似并发读者持有锁）")

    with closing(dst_conn):
        dst_conn.execute("ROLLBACK")
        mem_db.backup(dst_conn, pages=256, progress=_backup_deadline_guard)
        dst_conn.execute("BEGIN EXCLUSIVE")
        try:
            _verify_exclusive_conn_matches_expected(
                dst_conn, db_file, specs, expected_tables, expected_master
            )
        finally:
            dst_conn.execute("ROLLBACK")


def _iter_raw_paths(
    root: Path, *, include_dirs: bool = False, repair_dir_perms_into: list[str] | None = None
) -> list[Path]:
    items: list[Path] = []
    for rdir in (root / "raw", root / "data" / "raw"):
        items.extend(
            _walk_no_reparse(
                rdir, workspace_root=root, include_dirs=include_dirs, repair_dir_perms_into=repair_dir_perms_into
            )
        )
    return items


def _iter_control_plane_entries(
    root: Path, *, include_dirs: bool = False, repair_dir_perms_into: list[str] | None = None
) -> tuple[list[Path], list[Path]]:
    """Return `(control_entries, cas_object_entries)` under `.sciauto/` WITHOUT following junctions or skipping journals."""
    ctrl_dir = root / ".sciauto"
    if not os.path.lexists(ctrl_dir):
        return [], []
    if is_reparse_or_link(ctrl_dir) or ctrl_dir.is_file():
        return [ctrl_dir], []
    all_entries = _walk_no_reparse(
        ctrl_dir, workspace_root=root, include_dirs=include_dirs, repair_dir_perms_into=repair_dir_perms_into
    )
    obj_root = ctrl_dir / "objects"
    ctrl_files: list[Path] = []
    cas_files: list[Path] = []
    for fp in all_entries:
        if fp == obj_root:
            if is_reparse_or_link(_nt_verbatim_path(fp)) or not fp.is_dir():
                ctrl_files.append(fp)
        elif obj_root in fp.parents:
            cas_files.append(fp)
        else:
            ctrl_files.append(fp)
    return ctrl_files, cas_files


def _base_db_for_journal_rel(rel_posix: str) -> str | None:
    check_s = rel_posix.casefold() if os.name == "nt" else rel_posix
    for sfx in SQLITE_JOURNAL_SUFFIXES:
        if check_s.endswith(sfx):
            raw_base = rel_posix[: -len(sfx)]
            if os.name == "nt":
                return _GUARDED_DB_BY_CF.get(raw_base.casefold(), raw_base)
            return raw_base
    return None


def _capture_backup_entry(
    fp: Path, backup_dir: Path, prefix: str, idx: int, inline_budget_used: int
) -> tuple[str, bytes | None, Path, int]:
    lst = fp.lstat()
    bfile = backup_dir / f"{prefix}_{idx:06d}.bin"
    if lst.st_size <= _INLINE_BACKUP_MAX_BYTES and (inline_budget_used + lst.st_size) <= _MAX_TOTAL_INLINE_BACKUP_BYTES:
        raw_b = fp.read_bytes()
        digest = hashlib.sha256(raw_b).hexdigest()
        shutil.copyfile(fp, bfile)
        if _sha256_file(bfile) != digest:
            from workbench.provenance import _atomic_fsync_write
            _atomic_fsync_write(bfile, raw_b)
            if _sha256_file(bfile) != digest:
                raise OSError("小文件备份落盘摘要校验失败")
        return digest, raw_b, bfile, inline_budget_used + len(raw_b)
    shutil.copyfile(fp, bfile)
    digest = _sha256_file(bfile)
    if _sha256_file(fp) != digest:
        raise PermissionError(f"快照捕获期间受保护大文件发生并发变更: {fp}")
    return digest, None, bfile, inline_budget_used


def _backup_rec(fp: Path, lst, digest: str, inline_b: bytes | None, bfile: Path, *, with_ino: bool = True, **extra) -> dict:
    rec = {"file_key": _ctrl_key(fp), "sha256": digest, "inline_bytes": inline_b, "nlink": lst.st_nlink, "backup_file": str(bfile), **extra}
    if with_ino:
        rec["ino"] = (lst.st_dev, lst.st_ino)
    if os.name == "posix":
        rec["mode"] = stat.S_IMODE(lst.st_mode) & 0o777
    return rec


def _is_real_dir(p: Path) -> bool:
    return os.path.lexists(p) and not is_reparse_or_link(p) and p.is_dir()


def capture_raw_guard_snapshot(workspace_path: str | Path | None) -> dict | None:
    """Fail-closed snapshot of `raw/`, `data/raw/`, `.sciauto/` files, and SQLite bytes + schema + rows under workspace RLock."""
    if workspace_path is None:
        return None
    root = Path(_strip_win32_extended_prefix(str(Path(workspace_path).resolve())))
    ws_guard_lock = get_workspace_guard_lock(root)
    ws_guard_lock.acquire()
    cursor_id = ""
    backup_dir: Path | None = None
    try:
        lock_msg = _is_workspace_emergency_locked(root)
        if lock_msg:
            raise PermissionError(f"工程处于紧急完整性锁定状态，拒绝执行子进程: {lock_msg}")

        priv_backup_parent = ensure_private_host_dir(get_host_vault_root() / "_guard_backups")
        backup_dir = Path(tempfile.mkdtemp(prefix="sciauto-guard-", dir=str(priv_backup_parent)))
        raw_entries: dict[str, dict] = {}
        raw_dirs_pre: set[str] = set()
        persist_entries: dict[str, dict] = {}
        ctrl_file_entries: dict[str, dict] = {}
        ctrl_dirs_pre: set[str] = set()
        sqlite_snapshots: dict[str, dict] = {}
        cas_entries: dict[str, dict] = {}
        cas_dirs_pre: set[str] = set()
        idx, inline_used = 0, 0
        for anchor in (root, root / "raw", root / "data", root / "data" / "raw", root / ".sciauto", root / ".sciauto" / "objects"):
            anc_vp = _nt_verbatim_path(anchor)
            try:
                st_anc = os.lstat(anc_vp)
            except (FileNotFoundError, NotADirectoryError):
                continue
            if is_reparse_or_link(anc_vp):
                raise PermissionError(f"保护区或其中间祖先目录包含未授权符号链接或目录联接，已拒绝执行: {anchor}")
            if stat.S_ISDIR(st_anc.st_mode) and (st_anc.st_mode & stat.S_IRWXU) != stat.S_IRWXU:
                raise PermissionError(f"保护区或其中间祖先目录缺失宿主读写执行权限，拒绝在不完整视野下建立快照: {anchor}")

        had_dot_github = os.path.lexists(root / ".github")
        had_dot_github_dir = _is_real_dir(root / ".github")
        had_dot_git = os.path.lexists(root / ".git")
        had_dot_git_dir = _is_real_dir(root / ".git")
        had_data_dir, had_raw_dir = _is_real_dir(root / "data"), _is_real_dir(root / "raw")
        had_data_raw_dir, had_obj_dir = _is_real_dir(root / "data" / "raw"), _is_real_dir(root / ".sciauto" / "objects")

        # Acquire all guarded SQLite DB RLocks BEFORE opening `seq_start` cursor so zero concurrent host tx straddles `seq_start`!
        db_locks = [get_host_control_lock(root / rel) for rel in sorted(GUARDED_SQLITE_SPECS)]
        for dlk in db_locks:
            dlk.acquire()
        try:
            cursor_id, seq_start = open_guard_mutation_cursor()
            ctrl_files, cas_files = _iter_control_plane_entries(root, include_dirs=True)
            for pre_fp in (*ctrl_files, *cas_files):
                pre_rel = pre_fp.relative_to(root).as_posix()
                if os.name == "nt" and any(_has_nt_verbatim_hazard_seg(seg) for seg in pre_rel.split("/") if seg):
                    raise PermissionError(f"控制面目录 `{pre_rel}` 包含 Win32 保留设备名或段尾点/空格异常文件，已拒绝执行")
                if is_reparse_or_link(_nt_verbatim_path(pre_fp)) or (not pre_fp.is_file() and not pre_fp.is_dir()):
                    raise PermissionError(f"控制面目录 `{pre_rel}` 包含未授权符号链接、目录联接或特殊文件，已拒绝执行")
            for db_rel_chk in GUARDED_SQLITE_SPECS:
                _assert_safe_sqlite_and_sidecars(root / db_rel_chk)
            for fp in ctrl_files:
                rel = fp.relative_to(root).as_posix()
                if is_reparse_or_link(_nt_verbatim_path(fp)):
                    raise PermissionError(f"控制面目录 `{rel}` 包含未授权符号链接或目录联接，已拒绝执行")
                if fp.is_dir():
                    ctrl_dirs_pre.add(rel)
                    continue
                base_db_rel = _base_db_for_journal_rel(rel)
                if base_db_rel is not None:
                    base_db_p = root / base_db_rel
                    if base_db_rel in GUARDED_SQLITE_SPECS and os.path.lexists(base_db_p):
                        continue
                    with host_control_write_scope(fp):
                        if active_host_writers_for(base_db_p) == 0 and not os.path.lexists(base_db_p):
                            _remove_path_no_follow(fp, root=root)
                    continue
                if os.name == "nt" and rel.casefold() in _GUARDED_DB_BY_CF and rel not in GUARDED_SQLITE_SPECS:
                    raise PermissionError(f"控制库 `{rel}` 磁盘大小写与规范名不一致，拒绝在不一致状态下建立快照")
                if rel in GUARDED_SQLITE_SPECS:
                    with host_control_write_scope(fp), closing(_open_exclusive_sqlite(fp, timeout=2.5)) as ex_db:
                        try:
                            jmode_row = ex_db.execute("PRAGMA journal_mode").fetchone()
                            jmode = str(jmode_row[0] if jmode_row else "").lower()
                            integ_rows = ex_db.execute("PRAGMA integrity_check").fetchall()
                            integ = "ok" if (len(integ_rows) == 1 and str(integ_rows[0][0]).lower() == "ok") else "corrupt"
                            trig_views = [(str(r[0]), str(r[1])) for r in ex_db.execute("SELECT type, name FROM sqlite_master WHERE type IN ('trigger', 'view')").fetchall()]
                            if trig_views or integ != "ok" or jmode == "wal":
                                raise PermissionError(f"控制库 `{rel}` 检测到异常结构或非独占 WAL ({trig_views} / {integ} / {jmode})，拒绝执行")
                            master_cat = _sqlite_master_catalog(ex_db)
                            tbl_ddls = {str(r[0]): _norm_sql_ddl(r[1]) for r in ex_db.execute("SELECT name, sql FROM sqlite_master WHERE type='table' AND substr(name, 1, 7) <> 'sqlite_'").fetchall()}
                            bfile = backup_dir / f"ctrl_{idx:06d}.bin"
                            idx += 1
                            _sweep_sqlite_sidecars(fp, root=root)
                            pre_b_sha = _sha256_file(fp)
                            ex_db.execute("ROLLBACK")
                            with closing(sqlite3.connect(bfile)) as b_conn:
                                if rel == ".sciauto/project.sqlite3":
                                    from workbench.connector_privacy import backup_ready
                                    ex_db.execute("BEGIN")
                                    backup_ready(ex_db)
                                ex_db.backup(b_conn)
                                if ex_db.in_transaction:
                                    ex_db.rollback()
                                b_conn.execute("PRAGMA trusted_schema=OFF")
                                if _sqlite_master_catalog(b_conn) != master_cat:
                                    raise PermissionError(f"控制库 `{rel}` 备份目录与独占快照不一致，拒绝执行")
                            ex_db.execute("BEGIN EXCLUSIVE")
                            if _sha256_file(fp) != pre_b_sha:
                                raise PermissionError(f"控制库 `{rel}` 备份期间检测到外部并发写入，拒绝执行")
                            raw_db_b = bfile.read_bytes()
                            digest = hashlib.sha256(raw_db_b).hexdigest()
                            inline_b = raw_db_b if len(raw_db_b) <= _INLINE_BACKUP_MAX_BYTES and (inline_used + len(raw_db_b)) <= _MAX_TOTAL_INLINE_BACKUP_BYTES else None
                            if inline_b is not None:
                                inline_used += len(raw_db_b)
                        finally:
                            try:
                                ex_db.execute("ROLLBACK")
                            except sqlite3.Error:
                                pass
                    lst = fp.lstat()
                    sqlite_snapshots[rel] = {
                        "db_key": _ctrl_key(fp), "sha256": digest, "disk_sha256": _sha256_file(fp), "inline_bytes": inline_b,
                        "ino": (lst.st_dev, lst.st_ino), "nlink": lst.st_nlink, "backup_file": str(bfile),
                        "journal_mode": jmode, "master_catalog": master_cat, "table_ddls": tbl_ddls, "tables": None,
                    }
                else:
                    with get_host_control_lock(fp):
                        lst = fp.lstat()
                        digest, inline_b, bfile, inline_used = _capture_backup_entry(fp, backup_dir, "ctrl", idx, inline_used)
                        idx += 1
                        ctrl_file_entries[rel] = _backup_rec(fp, lst, digest, inline_b, bfile)
        finally:
            for dlk in reversed(db_locks):
                dlk.release()

        for fp in _iter_raw_paths(root, include_dirs=True):
            rel = fp.relative_to(root).as_posix()
            if os.name == "nt" and any(_has_nt_verbatim_hazard_seg(seg) for seg in rel.split("/") if seg):
                raise PermissionError(f"原始数据保护区 `{rel}` 包含 Win32 保留设备名或段尾点/空格异常文件，已拒绝执行")
            if is_reparse_or_link(_nt_verbatim_path(fp)) or (not fp.is_file() and not fp.is_dir()):
                raise PermissionError(f"原始数据保护区 `{rel}` 包含未授权符号链接、目录联接或特殊文件，已拒绝执行")
            if fp.is_dir():
                raw_dirs_pre.add(rel)
                continue
            lst = fp.lstat()
            digest, inline_b, bfile, inline_used = _capture_backup_entry(fp, backup_dir, "raw", idx, inline_used)
            idx += 1
            raw_entries[rel] = _backup_rec(fp, lst, digest, inline_b, bfile)

        persist_files, persist_dirs_pre = _iter_persistence_paths(root)
        for fp in persist_files:
            rel = fp.relative_to(root).as_posix()
            if os.name == "nt" and any(_has_nt_verbatim_hazard_seg(seg) for seg in rel.split("/") if seg):
                raise PermissionError(f"宿主持久化自动执行路径 `{rel}` 包含 Win32 保留设备名或段尾点/空格异常文件，已拒绝执行")
            if is_reparse_or_link(_nt_verbatim_path(fp)) or not fp.is_file():
                raise PermissionError(f"宿主持久化自动执行路径 `{rel}` 包含未授权符号链接、目录联接或特殊文件，已拒绝执行")
            lst = fp.lstat()
            digest, inline_b, bfile, inline_used = _capture_backup_entry(fp, backup_dir, "persist", idx, inline_used)
            idx += 1
            idea_fp = _idea_workspace_exec_fingerprint(inline_b if inline_b is not None else bfile.read_bytes()) if (rel.lower() == ".idea/workspace.xml" or rel.lower().endswith("/.idea/workspace.xml")) else None
            persist_entries[rel] = _backup_rec(fp, lst, digest, inline_b, bfile, idea_exec_fp=idea_fp)

        for fp in cas_files:
            rel = fp.relative_to(root).as_posix()
            if is_host_active_temp_file(fp):
                continue
            if is_reparse_or_link(_nt_verbatim_path(fp)) or (not fp.is_file() and not fp.is_dir()):
                raise PermissionError(f"CAS 存储区 `{rel}` 含异常重解析点或特殊文件，已拒绝执行")
            if fp.is_dir():
                cas_dirs_pre.add(rel)
                continue
            lst = fp.lstat()
            digest, inline_b, bfile, inline_used = _capture_backup_entry(fp, backup_dir, "cas", idx, inline_used)
            idx += 1
            cas_entries[rel] = _backup_rec(fp, lst, digest, inline_b, bfile, with_ino=False)

        from workbench.provenance import _atomic_fsync_write, workspace_vault_dir

        _mf = lambda m: {k: {"sha256": v["sha256"], "backup": v["backup_file"],
                             **({"mode": v["mode"]} if "mode" in v else {})} for k, v in m.items()}
        manifest_meta = {
            "workspace": str(root), "tsMs": int(time.time() * 1000),
            "raw": _mf(raw_entries), "persist": _mf(persist_entries), "persist_dirs": sorted(persist_dirs_pre),
            "ctrl": _mf(ctrl_file_entries), "sqlite": _mf(sqlite_snapshots), "cas": _mf(cas_entries),
        }
        manifest_bytes = (json.dumps(manifest_meta, ensure_ascii=False, indent=2) + "\n").encode("utf-8")
        _atomic_fsync_write(backup_dir / "guard_manifest.json", manifest_bytes)
        manifest_sha = hashlib.sha256(manifest_bytes).hexdigest()

        inflight_file = workspace_vault_dir(root) / f"guard_inflight_{os.getpid()}_{cursor_id}.json"
        inflight_payload = (json.dumps({"pid": os.getpid(), "pidCreateTime": _process_create_token(os.getpid()), "cursorId": cursor_id, "backupDir": str(backup_dir), "manifestSha256": manifest_sha, "tsMs": int(time.time() * 1000)}, ensure_ascii=False) + "\n").encode("utf-8")
        _register_active_inflight_cursor(cursor_id)
        _atomic_fsync_write(inflight_file, inflight_payload)
    except BaseException as exc:
        if cursor_id:
            _unregister_active_inflight_cursor(cursor_id)
            close_guard_mutation_cursor(cursor_id)
        try:
            if "inflight_file" in locals() and inflight_file is not None:
                inflight_file.unlink(missing_ok=True)
        except OSError:
            pass
        if backup_dir is not None:
            shutil.rmtree(backup_dir, ignore_errors=True)
        ws_guard_lock.release()
        if isinstance(exc, PermissionError):
            raise
        raise PermissionError(f"无法建立完整的原始数据与控制面保护快照，已按安全底线拒绝执行子进程: {exc}") from exc

    return {
        "root": str(root), "_guard_lock": ws_guard_lock, "cursor_id": cursor_id, "seq_start": seq_start,
        "backup_dir": str(backup_dir), "inflight_file": str(inflight_file),
        "raw_entries": raw_entries, "raw_dirs": sorted(raw_dirs_pre),
        "persist_entries": persist_entries, "persist_dirs": sorted(persist_dirs_pre),
        "had_dot_github": had_dot_github, "had_dot_github_dir": had_dot_github_dir,
        "had_dot_git": had_dot_git, "had_dot_git_dir": had_dot_git_dir,
        "had_data_dir": had_data_dir, "had_raw_dir": had_raw_dir,
        "had_data_raw_dir": had_data_raw_dir, "had_obj_dir": had_obj_dir,
        "ctrl_file_entries": ctrl_file_entries, "ctrl_dirs": sorted(ctrl_dirs_pre),
        "sqlite_snapshots": sqlite_snapshots, "cas_entries": cas_entries, "cas_dirs": sorted(cas_dirs_pre),
    }


class _HostFileStates(dict):
    def __init__(self):
        super().__init__()
        self.modes = {}


def _parse_mutations_snapshot(seq_start: int):
    """Parse host mutations since `seq_start`, preserving exact `_MUT_SEQ` interleaving across `sql_tx`, `row`, and `row_patch`."""
    mutations = get_mutations_since(seq_start)
    host_file_states = _HostFileStates()
    host_db_inits: set[str] = set()
    host_db_ops: dict[str, list[tuple[str, object]]] = {}
    for _, m_kind, target_key, sub_key, val in mutations:
        if m_kind == "file":
            host_file_states.modes[target_key] = int(sub_key) if sub_key else None
            if isinstance(val, tuple) and len(val) == 2:
                host_file_states[target_key] = (val[0], val[1])
            else:
                host_file_states[target_key] = (val, None)  # type: ignore[arg-type]
        elif m_kind == "db_init":
            host_db_inits.add(target_key)
        elif m_kind == "sql_tx" and isinstance(val, tuple):
            host_db_ops.setdefault(target_key, []).append(("sql_tx", val))
        elif m_kind in ("row", "row_patch"):
            tbl, pk = sub_key.split("\x00", 1)
            host_db_ops.setdefault(target_key, []).append((m_kind, (tbl, pk, val)))
    return host_file_states, host_db_inits, host_db_ops


