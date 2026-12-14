"""Ancestor permission recovery, hardlink severing, atomic backup restore, and SQLite row diffing."""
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
import uuid

from workbench.event_log import (
    _ctrl_key,
    ensure_private_host_dir,
    get_host_vault_root,
    is_deleted_sentinel,
    is_reparse_or_link,
)


def _ensure_ancestor_rwx(target: Path, root: Path | None = None) -> Path | None:
    """Restore `S_IRWXU` (`0o700`) top-down from `root` through `target.parent`, stopping IMMEDIATELY and returning the first symlink/junction (`A1b-P0`)!"""
    if root is not None:
        try:
            rel_parts = target.parent.relative_to(root).parts
        except ValueError:
            return None
        cur = root
        cur_vp = _nt_verbatim_path(cur)
        if _node_is_reparse_or_eacces(cur_vp):
            return cur
        try:
            os.chmod(cur_vp, stat.S_IRWXU)
        except OSError:
            pass
        for seg in rel_parts:
            cur = cur / seg
            cur_vp = _nt_verbatim_path(cur)
            if _node_is_reparse_or_eacces(cur_vp):
                return cur
            if os.path.lexists(cur_vp) and cur_vp.is_dir():
                try:
                    os.chmod(cur_vp, stat.S_IRWXU)
                except OSError:
                    return cur
        return None
    par_vp = _nt_verbatim_path(target.parent)
    if os.path.lexists(par_vp) and not is_reparse_or_link(par_vp):
        try:
            os.chmod(par_vp, stat.S_IRWXU)
        except OSError:
            pass
    return None


def _unlink_readonly_safe(target: Path, *, root: Path | None = None) -> None:
    bad_anc = _ensure_ancestor_rwx(target, root)
    if root is not None:
        bad_anc = bad_anc or _first_reparse_between(root, target)
        if bad_anc is not None and bad_anc != target:
            return
    op_p = _nt_verbatim_path(target)
    try:
        os.chmod(op_p, stat.S_IWRITE | stat.S_IREAD)
    except OSError:
        pass
    os.unlink(op_p)


def _remove_path_no_follow(target: Path, *, root: Path | None = None) -> None:
    """Remove a file, FIFO/socket/special node, symlink, Windows junction, or real directory WITHOUT ever crossing intermediate reparse points!"""
    bad_anc = _ensure_ancestor_rwx(target, root)
    if root is not None:
        bad_anc = bad_anc or _first_reparse_between(root, target)
        if bad_anc is not None and bad_anc != target:
            if bad_anc != root and root in bad_anc.parents:
                _remove_path_no_follow(bad_anc, root=root)
            return
    op_p = _nt_verbatim_path(target)
    if not os.path.lexists(op_p):
        return
    if is_reparse_or_link(op_p):
        try:
            os.unlink(op_p)
        except OSError:
            os.rmdir(op_p)
        return
    if op_p.is_file():
        _unlink_readonly_safe(target, root=root)
        return
    if op_p.is_dir():
        try:
            os.chmod(op_p, stat.S_IRWXU)
        except OSError:
            pass
        with os.scandir(op_p) as it:
            children = [Path(_strip_win32_extended_prefix(e.path)) for e in it]
        for child in children:
            _remove_path_no_follow(child, root=root)
        os.rmdir(op_p)
        return
    _unlink_readonly_safe(target, root=root)


def _ensure_safe_ancestors(root: Path, dest: Path) -> None:
    """Verify every directory from `root` to `dest.parent` is a real writable directory (removing any injected junction/symlink/file)."""
    try:
        if not is_reparse_or_link(root):
            os.chmod(root, stat.S_IRWXU)
    except OSError:
        pass
    rel_parts = dest.parent.relative_to(root).parts
    cur = root
    for seg in rel_parts:
        cur = cur / seg
        if os.path.lexists(cur):
            if is_reparse_or_link(cur) or not cur.is_dir():
                _remove_path_no_follow(cur, root=root)
                cur.mkdir(parents=True, exist_ok=True)
            else:
                try:
                    os.chmod(cur, stat.S_IRWXU)
                except OSError:
                    pass
        else:
            cur.mkdir(parents=True, exist_ok=True)


def _sever_external_hardlinks_to_inode(
    root: Path, dev_ino: tuple[int, int], *, keep_path: Path | None = None
) -> int:
    """Unlink any rogue hardlink created outside `.sciauto/` / `raw/` / `keep_path` sharing `dev_ino` so original inode keeps `st_nlink == 1`."""
    severed = 0
    stack = [root]
    ctrl_dir = root / ".sciauto"
    raw_dirs = {root / "raw", root / "data" / "raw"}
    while stack:
        cur = stack.pop()
        try:
            if is_reparse_or_link(cur):
                continue
            st_cur = cur.lstat()
            if (st_cur.st_mode & stat.S_IRWXU) != stat.S_IRWXU:
                os.chmod(cur, (st_cur.st_mode & 0o777) | stat.S_IRWXU)
            with os.scandir(cur) as it:
                entries = list(it)
        except OSError:
            try:
                os.chmod(cur, stat.S_IRWXU)
                with os.scandir(cur) as it:
                    entries = list(it)
            except OSError:
                continue
        for entry in entries:
            p = Path(entry.path)
            if p == ctrl_dir or p in raw_dirs or (keep_path is not None and p == keep_path):
                continue
            try:
                if is_reparse_or_link(p):
                    continue
                if entry.is_dir(follow_symlinks=False):
                    stack.append(p)
                else:
                    lst = p.lstat()
                    if (lst.st_dev, lst.st_ino) == dev_ino:
                        _remove_path_no_follow(p, root=root)
                        severed += 1
            except PermissionError:
                try:
                    os.chmod(cur, stat.S_IRWXU)
                    if is_reparse_or_link(p):
                        continue
                    if entry.is_dir(follow_symlinks=False):
                        stack.append(p)
                    else:
                        lst = p.lstat()
                        if (lst.st_dev, lst.st_ino) == dev_ino:
                            _remove_path_no_follow(p, root=root)
                            severed += 1
                except OSError:
                    continue
            except OSError:
                continue
    return severed


def _replace_restored_file(root: Path, tmp: Path, dest: Path) -> None:
    # Windows can report ACCESS_DENIED as well as a sharing violation for an open destination.
    for delay in (0, 0.025, 0.075, 0.15):
        if delay:
            time.sleep(delay)
        _ensure_safe_ancestors(root, dest)
        try:
            os.replace(tmp, dest)
            return
        except OSError as exc:
            if delay == 0.15 or getattr(exc, "winerror", None) not in (5, 32, 33):
                raise


def _prepare_restore_target(root: Path, dest: Path, preserve_inode: bool):
    """Prepare one destination for replacement, or return the inode we must preserve."""
    if not os.path.lexists(dest):
        return None
    if is_reparse_or_link(dest) or dest.is_dir():
        _remove_path_no_follow(dest, root=root)
        return None
    before = dest.lstat()
    if preserve_inode and stat.S_ISREG(before.st_mode) and before.st_nlink > 1:
        _sever_external_hardlinks_to_inode(root, (before.st_dev, before.st_ino), keep_path=dest)
    keep = preserve_inode and stat.S_ISREG(before.st_mode) and dest.lstat().st_nlink == 1
    if not keep and os.name == "nt" and _exact_on_disk_rel(root, dest) != dest.relative_to(root).as_posix():
        _unlink_readonly_safe(dest, root=root)
    elif keep or (os.name == "nt" and before.st_nlink == 1):
        os.chmod(dest, stat.S_IWRITE | stat.S_IREAD)
    return before if keep else None


def _publish_restore(root: Path, dest: Path, source: bytes | Path, digest=None, preserve_inode=False):
    """Stage, verify and flush before touching the current file."""
    _ensure_safe_ancestors(root, dest)
    stage = tempfile.NamedTemporaryFile(dir=dest.parent, prefix=".sciauto-guard-restore-", delete=False)
    tmp = Path(stage.name)
    published = False
    try:
        with stage:
            if isinstance(source, bytes):
                stage.write(source)
                actual = hashlib.sha256(source).hexdigest() if digest is not None else None
            else:
                checksum = hashlib.sha256()
                with source.open("rb") as stream:
                    while chunk := stream.read(1024 * 1024):
                        checksum.update(chunk)
                        stage.write(chunk)
                actual = checksum.hexdigest()
            if actual != digest:
                raise PermissionError(f"备份摘要校验失败，拒绝覆盖目标: {dest}")
            stage.flush()
            os.fsync(stage.fileno())
            _ensure_safe_ancestors(root, dest)
            keep = _prepare_restore_target(root, dest, preserve_inode)
            if keep is not None:
                stage.seek(0)
                with dest.open("r+b") as out:
                    opened = os.fstat(out.fileno())
                    if not os.path.samestat(keep, opened) or opened.st_nlink != 1:
                        raise PermissionError("恢复期间文件身份已改变")
                    shutil.copyfileobj(stage, out, length=1024 * 1024)
                    out.truncate()
                    out.flush()
                    os.fsync(out.fileno())
                return
        _replace_restored_file(root, tmp, dest)
        published = True
    finally:
        if not published:
            tmp.unlink(missing_ok=True)


def _atomic_restore_from_bytes(root: Path, data: bytes, dest: Path) -> None:
    _publish_restore(root, dest, data)


def _atomic_restore_from_backup(
    root: Path,
    backup_file: Path,
    dest: Path,
    *,
    expected_sha256: str,
    inline_bytes: bytes | None = None,
    preserve_inode: bool = False,
    mode: int | None = None,
) -> None:
    if not isinstance(expected_sha256, str) or len(expected_sha256) != 64:
        raise PermissionError("缺少有效的备份摘要")
    if inline_bytes is None and (not backup_file.is_file() or is_reparse_or_link(backup_file)):
        raise PermissionError(f"保护区外部备份缺失或异常，拒绝覆盖目标: {dest}")
    if os.name == "posix":
        if mode is None:
            mode = 0o400
            if os.path.lexists(dest) and not is_reparse_or_link(dest) and dest.is_file():
                mode &= dest.lstat().st_mode
        if type(mode) is not int or not 0 <= mode <= 0o777:
            raise PermissionError("备份的文件权限无效")
    source = inline_bytes if inline_bytes is not None else backup_file
    _publish_restore(root, dest, source, expected_sha256, preserve_inode)
    if _sha256_file(dest) != expected_sha256 or dest.lstat().st_nlink != 1:
        raise PermissionError(f"恢复后目标文件摘要或硬链接计数复验失配: {dest}")
    if os.name == "posix":
        os.chmod(dest, mode, follow_symlinks=False)
        if stat.S_IMODE(dest.lstat().st_mode) != mode:
            raise PermissionError("恢复后文件权限复验失败")


def _pk_str(pk_cols: tuple[str, ...], row: tuple) -> str:
    if len(pk_cols) == 1:
        return str(row[0])
    return json.dumps(list(row[: len(pk_cols)]), ensure_ascii=False, separators=(",", ":"))


def _norm_sql_ddl(sql_txt: str | None) -> str:
    return " ".join(str(sql_txt or "").split())


def _sqlite_master_catalog(db: sqlite3.Connection) -> list[tuple[str, str, str, str]]:
    """Return full ordered `sqlite_master` catalog + `user_version`/`application_id` WITHOUT `LIKE` wildcards (`A1a P1/P2`)."""
    uv = (db.execute("PRAGMA user_version").fetchone() or (0,))[0]
    aid = (db.execute("PRAGMA application_id").fetchone() or (0,))[0]
    rows = [
        (str(r[0]), str(r[1]), str(r[2]), _norm_sql_ddl(r[3]))
        for r in db.execute(
            "SELECT type, name, tbl_name, sql FROM sqlite_master ORDER BY type, name"
        ).fetchall()
    ]
    rows.append(("__pragma__", "header", "", f"{uv}:{aid}"))
    return rows


_SQLITE_JOURNAL_MAGIC = b"\xd9\xd5\x05\xf9\x20\xa1\x63\xd7"


def _journal_has_zmaster_magic(j_path: Path) -> bool:
    """Detect forged SQLite rollback `-journal` `zMaster` footer (`pager.c` `readMasterJournal` checks `szJ >= 16`) before `sqlite3.connect`!"""
    try:
        sz = j_path.lstat().st_size
        if sz < 16:
            return False
        if sz > 64 * 1024 * 1024:
            return True
        with j_path.open("rb") as jf:
            if sz > 131072:
                jf.seek(sz - 131072)
                stripped = jf.read(131072).rstrip(b"\x00")
                return len(stripped) >= 16 and stripped.endswith(_SQLITE_JOURNAL_MAGIC)
            stripped = jf.read().rstrip(b"\x00")
        return len(stripped) >= 16 and stripped.endswith(_SQLITE_JOURNAL_MAGIC)
    except OSError:
        return True




def _iter_existing_sqlite_sidecars(db_path: Path) -> list[tuple[str, Path]]:
    """Return `[(canonical_sfx, actual_sidecar_path), ...]` including NTFS case-variant sidecars (e.g. `-JOURNAL`, `-WAL`)."""
    found: dict[str, tuple[str, Path]] = {}
    for sfx in SQLITE_JOURNAL_SUFFIXES:
        cand = db_path.with_name(db_path.name + sfx)
        cand_vp = _nt_verbatim_path(cand)
        if os.path.lexists(cand_vp):
            key = _ctrl_key(cand) if not is_reparse_or_link(cand_vp) else str(cand)
            found[key] = (sfx, cand)
    if os.name == "nt":
        par_vp = _nt_verbatim_path(db_path.parent)
        if os.path.lexists(par_vp) and not is_reparse_or_link(par_vp) and par_vp.is_dir():
            base_cf = db_path.name.casefold()
            try:
                with os.scandir(par_vp) as it:
                    for ent in it:
                        nm_cf = ent.name.casefold()
                        for sfx in SQLITE_JOURNAL_SUFFIXES:
                            if nm_cf == base_cf + sfx:
                                p = db_path.parent / ent.name
                                p_vp = _nt_verbatim_path(p)
                                key = _ctrl_key(p) if not is_reparse_or_link(p_vp) else str(p)
                                found[key] = (sfx, p)
            except OSError:
                pass
    return list(found.values())


def _assert_safe_sqlite_and_sidecars(db_path: Path) -> None:
    db_vp = _nt_verbatim_path(db_path)
    if os.path.lexists(db_vp):
        if is_reparse_or_link(db_vp) or not db_vp.is_file() or db_vp.lstat().st_nlink > 1:
            raise PermissionError(f"控制库 `{db_path.name}` 为重解析点、目录、特殊文件或硬链接别名，拒绝打开")
    for sfx, side_chk in _iter_existing_sqlite_sidecars(db_path):
        side_vp = _nt_verbatim_path(side_chk)
        if is_reparse_or_link(side_vp) or not side_vp.is_file() or side_vp.lstat().st_nlink > 1:
            raise PermissionError(f"控制库侧车 `{side_chk.name}` 为重解析点、目录、特殊文件或硬链接别名，按失败关闭策略拒绝打开")
        if sfx == "-journal" and _journal_has_zmaster_magic(side_chk):
            raise PermissionError(f"控制库回滚日志 `{side_chk.name}` 检测到伪造 zMaster 指针魔数，拒绝打开")


def _read_sqlite_schema_and_rows(
    db_path: Path,
    specs: list[tuple[str, tuple[str, ...], tuple[str, ...]]],
) -> tuple[list[tuple[str, str]], dict[str, str], dict[str, dict[str, tuple]], str, str]:
    """Read `(triggers_or_views, table_ddls, tables_rows, journal_mode, integrity_status)` with `PRAGMA trusted_schema=OFF` and `NOT INDEXED`."""
    tables_out: dict[str, dict[str, tuple]] = {}
    if not os.path.lexists(db_path) or is_reparse_or_link(db_path) or not db_path.is_file():
        return [], {}, tables_out, "", "missing"
    _assert_safe_sqlite_and_sidecars(db_path)
    with closing(sqlite3.connect(db_path, timeout=8.0)) as db:
        db.execute("PRAGMA trusted_schema=OFF")
        jmode_row = db.execute("PRAGMA journal_mode").fetchone()
        jmode = str(jmode_row[0] if jmode_row else "").lower()
        integ_rows = db.execute("PRAGMA integrity_check").fetchall()
        integ = "ok" if (len(integ_rows) == 1 and str(integ_rows[0][0]).lower() == "ok") else "corrupt"
        triggers_or_views = [
            (str(r[0]), str(r[1]))
            for r in db.execute("SELECT type, name FROM sqlite_master WHERE type IN ('trigger', 'view')").fetchall()
        ]
        table_ddls = {
            str(r[0]): _norm_sql_ddl(r[1])
            for r in db.execute("SELECT name, sql FROM sqlite_master WHERE type='table' AND substr(name, 1, 7) <> 'sqlite_'").fetchall()
        }
        for tbl, pk_cols, cols in specs:
            if tbl not in table_ddls:
                tables_out[tbl] = {}
                continue
            col_sql = ", ".join(cols)
            rows = db.execute(f"SELECT {col_sql} FROM {tbl} NOT INDEXED").fetchall()
            tables_out[tbl] = {_pk_str(pk_cols, tuple(r)): tuple(r) for r in rows}
    return triggers_or_views, table_ddls, tables_out, jmode, integ


def _apply_schema_on_connection(rel: str, db: sqlite3.Connection) -> None:
    from workbench import cas, event_log as ev_mod, memory_fabric, provenance, tool_permissions

    db.execute("PRAGMA trusted_schema=OFF")
    if rel == ".sciauto/provenance.sqlite3":
        db.executescript(provenance.SCHEMA)
    elif rel == ".sciauto/memory_fabric.sqlite3":
        db.executescript(memory_fabric.SCHEMA)
    elif rel == ".sciauto/cas_refs.sqlite3":
        db.executescript(cas.REF_SCHEMA)
    elif rel == ".sciauto/events.sqlite3":
        db.executescript(ev_mod.SCHEMA)
    elif rel == ".sciauto/project.sqlite3":
        tool_permissions.schema(db)


def _pk_values(pk_cols: tuple[str, ...], pk_str: str) -> tuple:
    if len(pk_cols) == 1:
        return (pk_str,)
    parsed = json.loads(pk_str)
    if not isinstance(parsed, list) or len(parsed) != len(pk_cols):
        raise ValueError(f"复合主键格式异常: {pk_str!r}")
    return tuple(parsed)


def _apply_single_db_op(
    conn: sqlite3.Connection,
    specs_by_tbl: dict[str, tuple[tuple[str, ...], tuple[str, ...]]],
    op_kind: str,
    op_payload: object,
) -> None:
    if op_kind == "sql_tx" and isinstance(op_payload, tuple):
        for sql_kind, sql_stmt, params in op_payload:
            if sql_kind == "exec":
                conn.execute(sql_stmt, params)  # type: ignore[arg-type]
            elif sql_kind == "execmany":
                conn.executemany(sql_stmt, params)  # type: ignore[arg-type]
        return
    if op_kind == "row" and isinstance(op_payload, tuple) and len(op_payload) == 3:
        tbl, pk_s, val = op_payload
        spec = specs_by_tbl.get(str(tbl))
        if spec is None:
            return
        pk_cols, cols = spec
        if is_deleted_sentinel(val):
            where_sql = " AND ".join(f"{c}=?" for c in pk_cols)
            conn.execute(f"DELETE FROM {tbl} WHERE {where_sql}", _pk_values(pk_cols, str(pk_s)))
        elif isinstance(val, tuple) and len(val) == len(cols):
            col_sql = ", ".join(cols)
            placeholders = ", ".join("?" for _ in cols)
            conn.execute(f"INSERT OR REPLACE INTO {tbl}({col_sql}) VALUES ({placeholders})", val)
        return
    if op_kind == "row_patch" and isinstance(op_payload, tuple) and len(op_payload) == 3:
        tbl, pk_s, val_dict = op_payload
        spec = specs_by_tbl.get(str(tbl))
        if spec is None or not isinstance(val_dict, dict) or not val_dict:
            return
        pk_cols, cols = spec
        ordered_items = sorted((int(k), v) for k, v in val_dict.items() if 0 <= int(k) < len(cols))
        if not ordered_items:
            return
        set_sql = ", ".join(f"{cols[idx]}=?" for idx, _ in ordered_items)
        where_sql = " AND ".join(f"{c}=?" for c in pk_cols)
        params = tuple(v for _, v in ordered_items) + _pk_values(pk_cols, str(pk_s))
        conn.execute(f"UPDATE {tbl} SET {set_sql} WHERE {where_sql}", params)


def _ensure_snapshot_tables(
    pre_rec: dict | None,
    specs: list[tuple[str, tuple[str, ...], tuple[str, ...]]],
) -> dict[str, dict[str, tuple]]:
    if pre_rec is None:
        return {tbl: {} for tbl, _, _ in specs}
    cached = pre_rec.get("tables")
    if isinstance(cached, dict):
        return cached
    pre_bytes: bytes | None = None
    if pre_rec.get("inline_bytes") is not None:
        pre_bytes = bytes(pre_rec["inline_bytes"])
    elif pre_rec.get("backup_file"):
        bfile = Path(pre_rec["backup_file"])
        cand_b = bfile.read_bytes()
        if hashlib.sha256(cand_b).hexdigest() != pre_rec["sha256"]:
            raise PermissionError("无法展开控制库快照行：外部备份摘要校验失败")
        pre_bytes = cand_b
    if pre_bytes is None:
        out = {tbl: {} for tbl, _, _ in specs}
        pre_rec["tables"] = out
        return out
    if (
        len(pre_bytes) >= 20
        and pre_bytes[:16] == b"SQLite format 3\x00"
        and (pre_bytes[18] == 2 or pre_bytes[19] == 2)
    ):
        ba = bytearray(pre_bytes)
        ba[18] = 1
        ba[19] = 1
        pre_bytes = bytes(ba)
    tbl_ddls = pre_rec.get("table_ddls") or {}
    out = {}
    with closing(sqlite3.connect(":memory:")) as mem_db:
        mem_db.deserialize(pre_bytes)
        mem_db.execute("PRAGMA trusted_schema=OFF")
        for tbl, pk_cols, cols in specs:
            if tbl not in tbl_ddls:
                out[tbl] = {}
                continue
            col_sql = ", ".join(cols)
            rows = mem_db.execute(f"SELECT {col_sql} FROM {tbl} NOT INDEXED").fetchall()
            out[tbl] = {_pk_str(pk_cols, tuple(r)): tuple(r) for r in rows}
    pre_rec["tables"] = out
    return out


def _derive_expected_sqlite_tables(
    rel: str,
    pre_rec: dict | None,
    specs: list[tuple[str, tuple[str, ...], tuple[str, ...]]],
    db_ops: list[tuple[str, object]],
) -> dict[str, dict[str, tuple]]:
    """Derive exact expected rows purely from verified snapshot + `_MUT_SEQ`-interleaved host `db_ops` in `:memory:` SQLite."""
    if not db_ops:
        base_tables = _ensure_snapshot_tables(pre_rec, specs)
        return {tbl: dict(base_tables.get(tbl) or {}) for tbl, _, _ in specs}
    pre_bytes: bytes | None = None
    if pre_rec is not None:
        if pre_rec.get("inline_bytes") is not None:
            pre_bytes = bytes(pre_rec["inline_bytes"])
        else:
            bfile = Path(pre_rec["backup_file"])
            cand_b = bfile.read_bytes()
            if hashlib.sha256(cand_b).hexdigest() != pre_rec["sha256"]:
                raise PermissionError(f"无法推导控制库期望状态：外部备份摘要校验失败 ({rel})")
            pre_bytes = cand_b
    specs_by_tbl = {tbl: (pk_cols, cols) for tbl, pk_cols, cols in specs}
    if (
        pre_bytes is not None
        and len(pre_bytes) >= 20
        and pre_bytes[:16] == b"SQLite format 3\x00"
        and (pre_bytes[18] == 2 or pre_bytes[19] == 2)
    ):
        # Normalize SQLite WAL header read/write version bytes (18 & 19 -> 1) before `:memory:` deserialize (`A1 P1-C`)!
        ba = bytearray(pre_bytes)
        ba[18] = 1
        ba[19] = 1
        pre_bytes = bytes(ba)
    with closing(sqlite3.connect(":memory:")) as mem_db:
        if pre_bytes is not None:
            mem_db.deserialize(pre_bytes)
        mem_db.execute("PRAGMA trusted_schema=OFF")
        if pre_bytes is None or any(kind!="sql_tx" for kind,_ in db_ops):
            _apply_schema_on_connection(rel, mem_db)
        with mem_db:
            for op_kind, op_payload in db_ops:
                _apply_single_db_op(mem_db, specs_by_tbl, op_kind, op_payload)
        existing_tbls = {
            r[0] for r in mem_db.execute("SELECT name FROM sqlite_master WHERE type='table'").fetchall()
        }
        exp_tables: dict[str, dict[str, tuple]] = {}
        for tbl, pk_cols, cols in specs:
            if tbl not in existing_tbls:
                exp_tables[tbl] = {}
                continue
            col_sql = ", ".join(cols)
            rows = mem_db.execute(f"SELECT {col_sql} FROM {tbl}").fetchall()
            exp_tables[tbl] = {_pk_str(pk_cols, tuple(r)): tuple(r) for r in rows}
    return exp_tables


def _read_sqlite_master_catalog(db_path: Path) -> list[tuple[str, str, str, str]]:
    if not os.path.lexists(db_path) or is_reparse_or_link(db_path) or not db_path.is_file():
        return []
    _assert_safe_sqlite_and_sidecars(db_path)
    with closing(sqlite3.connect(db_path, timeout=8.0)) as db:
        db.execute("PRAGMA trusted_schema=OFF")
        return _sqlite_master_catalog(db)


def _derive_expected_sqlite_state(
    rel: str,
    pre_rec: dict | None,
    specs: list[tuple[str, tuple[str, ...], tuple[str, ...]]],
    db_ops: list[tuple[str, object]],
    *,
    force_init: bool = False,
) -> tuple[dict[str, dict[str, tuple]], list[tuple[str, str, str, str]]]:
    """Derive exact `(expected_tables, expected_master_catalog)` including all indexes, tables, and normalized DDLs (`A1a P1`)."""
    exp_tables = _derive_expected_sqlite_tables(rel, pre_rec, specs, db_ops)
    if not db_ops and not force_init and pre_rec is not None and "master_catalog" in pre_rec:
        return exp_tables, [tuple(item) for item in pre_rec["master_catalog"]]
    with closing(
        _build_reconciled_mem_sqlite(
            rel, pre_rec, specs, db_ops, exp_tables, has_any_expected_rows=force_init
        )
    ) as mem_db:
        return exp_tables, _sqlite_master_catalog(mem_db)


def _sweep_sqlite_sidecars(db_file: Path, *, root: Path | None = None) -> list[str]:
    """Delete any `-journal`, `-wal`, `-shm` sidecar files adjacent to `db_file` (ONLY call while holding exclusive DB lock or when main DB is absent!)."""
    removed: list[str] = []
    for _sfx, side in _iter_existing_sqlite_sidecars(db_file):
        side_vp = _nt_verbatim_path(side)
        if not is_reparse_or_link(side_vp) and side_vp.is_file() and side_vp.lstat().st_nlink > 1:
            raise PermissionError(f"控制库侧车 `{side.name}` 检测到硬链接别名 (nlink>1)，拒绝截断或删除")
        _remove_path_no_follow(side, root=root)
        removed.append(side.name)
    return removed


def _quarantine_sqlite_sidecars(db_file: Path, *, root: Path | None = None) -> None:
    """Move potentially hot sidecar files into host vault quarantine rather than unlinking in place (`A1a P1-B`)."""
    q_dir = ensure_private_host_dir(get_host_vault_root() / "_quarantined_sidecars")
    for sfx, side in _iter_existing_sqlite_sidecars(db_file):
        side_vp = _nt_verbatim_path(side)
        if is_reparse_or_link(side_vp) or not side_vp.is_file():
            _remove_path_no_follow(side, root=root)
            continue
        if side_vp.lstat().st_nlink > 1:
            _unlink_readonly_safe(side, root=root)
            continue
        try:
            os.chmod(side_vp, stat.S_IWRITE | stat.S_IREAD)
        except OSError:
            pass
        q_dst = q_dir / f"{db_file.name}{sfx}.{uuid.uuid4().hex[:10]}"
        try:
            shutil.move(str(side), str(q_dst))
        except OSError as exc:
            raise PermissionError(f"无法安全隔离并发侧车文件 `{side.name}`: {exc}") from exc


