"""Recover a desktop rewind against the commit decision in the project's own database."""
from contextlib import closing, contextmanager
import json
import os
from pathlib import Path
import re
import shutil
import sqlite3

from threading import Lock
from .event_log import is_reparse_or_link

_CLEAN_CKPT_LOCK = Lock()
_CLEAN_CKPT_STAMPS: dict[str, tuple[int, int, int]] = {}


def _invalidate_clean_ckpt(db_path: Path) -> None:
    with _CLEAN_CKPT_LOCK:
        _CLEAN_CKPT_STAMPS.pop(os.path.normcase(str(db_path)), None)


def checked_member(manager, value):
    from .checkpoints import _is_forbidden_skip_rel, _is_protected_raw
    if (not isinstance(value, str) or not value or Path(value).is_absolute()
            or ":" in value or "\\" in value or any(s in ("", ".", "..") for s in value.split("/"))
            or _is_forbidden_skip_rel(value) or _is_protected_raw(value)):
        raise ValueError("检查点恢复记录含无效路径")
    from .checkpoints import check_project_path
    check_project_path(manager.workspace_path, value)
    return manager.workspace_path / value


def staging(manager, fork):
    if not re.fullmatch("fork-[0-9a-f]{16}", fork):
        raise ValueError("检查点恢复记录损坏")
    folder = manager.sciauto_dir / ("rewind-" + fork)
    if is_reparse_or_link(manager.sciauto_dir) or (folder.exists() and is_reparse_or_link(folder)):
        raise PermissionError("检查点暂存目录已改变")
    return folder


def roots(manager, paths):
    selected = {}
    for rel in paths:
        checked_member(manager, rel)
        current = manager.workspace_path
        for part in rel.split("/"):
            current /= part
            if not os.path.lexists(current) or is_reparse_or_link(current) or not current.is_dir():
                break
        anchor = current.relative_to(manager.workspace_path).as_posix()
        selected.setdefault(os.path.normcase(anchor), anchor)
    kept = []
    for rel in sorted(selected.values(), key=lambda r: len(Path(r).parts)):
        p = checked_member(manager, rel)
        if any(p == parent or parent in p.parents for parent in kept):
            continue
        kept.append(p)
    return [(p.relative_to(manager.workspace_path).as_posix(),os.path.lexists(p)) for p in kept]


def prepare(manager, fork, preview, run):
    paths = preview["filesToRemove"] + preview["filesToRestore"]
    from .checkpoints import check_project_tree
    entries = roots(manager, paths)
    for rel, exists in entries:
        if exists:
            check_project_tree(checked_member(manager, rel))
    folder = staging(manager, fork)
    _invalidate_clean_ckpt(manager.db_path)
    with closing(manager._connect()) as db, db:
        db.execute("""CREATE TABLE IF NOT EXISTS rewind_pending(
                   fork TEXT PRIMARY KEY, roots TEXT NOT NULL, run TEXT NOT NULL, event TEXT)""")
        if "settled" not in {r[1] for r in db.execute("PRAGMA table_info(rewind_pending)")}:
            db.execute("ALTER TABLE rewind_pending ADD COLUMN settled INTEGER DEFAULT 0")
        db.execute("INSERT INTO rewind_pending(fork,roots,run,event) VALUES(?,?,?,NULL)", (fork,json.dumps(entries),run))
    _invalidate_clean_ckpt(manager.db_path)
    folder.mkdir()
    for i,(rel, exists) in enumerate(entries):
        if exists:
            target = checked_member(manager, rel)
            check_project_tree(target)
            os.replace(target, folder / str(i))
            check_project_tree(folder / str(i))


def finish(manager, project, deferred=None):
    with closing(manager._connect()) as db:
        if not db.execute("SELECT 1 FROM sqlite_master WHERE name='rewind_pending'").fetchone():
            return
        rows = db.execute("SELECT * FROM rewind_pending").fetchall()
    if not rows:
        return
    # Acquire the project writer lock before deciding whether an interrupted rewind committed.
    with project.transaction(write=True) as authority:
        marked = authority.execute("SELECT 1 FROM sqlite_master WHERE name='committed_rewinds'").fetchone()
        for row in rows:
            fork = row["fork"]
            committed = marked and authority.execute("SELECT 1 FROM committed_rewinds WHERE fork=?", (fork,)).fetchone()
            folder = staging(manager, fork)
            from .checkpoints import check_project_tree
            entries = json.loads(row["roots"])
            check_project_tree(folder)
            settled = "settled" in row.keys() and row["settled"]
            if not committed and not settled:
                for rel, _ in entries:
                    target = checked_member(manager, rel)
                    if any(is_reparse_or_link(p) for p in target.parents if manager.workspace_path in p.parents):
                        raise PermissionError("检查点恢复路径已改变")
                    check_project_tree(target)
                contracts=json.loads(row["controls"] or "[]") if "controls" in row.keys() else []
                for task in contracts:
                    control_path(manager, task)
                for i,task in enumerate(contracts):
                    backup=folder/("contract-"+str(i))
                    if backup.is_file():os.replace(backup,control_path(manager,task))
                for i,(rel, existed) in reversed(list(enumerate(entries))):
                    target = checked_member(manager, rel)
                    if any(is_reparse_or_link(p) for p in target.parents if p != manager.workspace_path and manager.workspace_path in p.parents):
                        raise PermissionError("检查点恢复路径已改变")
                    former = folder / str(i)
                    if existed and not os.path.lexists(former):
                        continue
                    if os.path.lexists(target):
                        # Preserve the preimage until the replacement has moved out of its way.
                        folder.mkdir(exist_ok=True)
                        check_project_tree(checked_member(manager, rel))
                        os.replace(target, folder / ("returned-" + str(i)))
                    if existed:
                        check_project_tree(former)
                        os.replace(former, checked_member(manager, rel))
                with closing(manager._connect()) as db, db:
                    db.execute("DELETE FROM fork_history WHERE id=?", (fork,))
            elif committed and row["event"] and not settled:
                manager._emit_host_checkpoint_event(row["run"],json.loads(row["event"]))
            with closing(manager._connect()) as db, db:
                if "settled" not in {r[1] for r in db.execute("PRAGMA table_info(rewind_pending)")}:
                    db.execute("ALTER TABLE rewind_pending ADD COLUMN settled INTEGER DEFAULT 0")
                db.execute("UPDATE rewind_pending SET settled=1 WHERE fork=?", (fork,))
            if folder.exists():
                try:
                    check_project_tree(folder)
                    shutil.rmtree(folder)
                except OSError as exc:
                    if getattr(exc,"winerror",None) not in (5,32,33) and not isinstance(exc,PermissionError):
                        raise
                    if deferred is not None:
                        deferred.append(fork)
                    continue
            with closing(manager._connect()) as db, db:
                db.execute("DELETE FROM rewind_pending WHERE fork=?", (fork,))


@contextmanager
def desktop_guard(project, manager):
    from .event_log import get_workspace_guard_lock
    from .project import Busy
    with get_workspace_guard_lock(project.path):
        lock = manager.sciauto_dir / "rewind.lock"
        if os.path.lexists(lock) and is_reparse_or_link(lock):
            raise PermissionError("无效检查点事务锁")
        with lock.open("a+b") as stream:
            stream.seek(0)
            if os.name == "nt":
                import msvcrt
                try:
                    msvcrt.locking(stream.fileno(), msvcrt.LK_NBLCK, 1)
                except OSError as exc:
                    raise Busy("另一个窗口正在恢复检查点") from exc
                try:
                    deferred = []
                    finish(manager, project)
                    yield deferred
                finally:
                    try:
                        finish(manager, project, deferred)
                    finally:
                        stream.seek(0)
                        msvcrt.locking(stream.fileno(), msvcrt.LK_UNLCK, 1)
            else:
                import fcntl
                try:
                    fcntl.flock(stream.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
                except OSError as exc:
                    raise Busy("另一个窗口正在恢复检查点") from exc
                try:
                    deferred = []
                    finish(manager, project)
                    yield deferred
                finally:
                    try:
                        finish(manager, project, deferred)
                    finally:
                        fcntl.flock(stream.fileno(), fcntl.LOCK_UN)


def recover_open(project):
    path = project.control / "checkpoints.sqlite3"
    try:
        st = path.lstat()
    except OSError:
        return
    if not (st.st_mode & 0o100000) or is_reparse_or_link(path):
        return
    key = os.path.normcase(str(path))
    stamp = (st.st_ino, st.st_size, st.st_mtime_ns)
    has_sidecar = os.path.lexists(str(path) + "-wal") or os.path.lexists(str(path) + "-journal")
    if not has_sidecar and st.st_ino != 0:
        with _CLEAN_CKPT_LOCK:
            if _CLEAN_CKPT_STAMPS.get(key) == stamp:
                return
    with closing(sqlite3.connect(path.as_uri() + "?mode=ro", uri=True)) as db:
        pending = db.execute("SELECT 1 FROM sqlite_master WHERE name='rewind_pending'").fetchone()
        if not pending or not db.execute("SELECT 1 FROM rewind_pending LIMIT 1").fetchone():
            if not has_sidecar and st.st_ino != 0:
                with _CLEAN_CKPT_LOCK:
                    if len(_CLEAN_CKPT_STAMPS) >= 512:
                        _CLEAN_CKPT_STAMPS.clear()
                    _CLEAN_CKPT_STAMPS[key] = stamp
            return
    from .checkpoints import CheckpointManager
    with desktop_guard(project, CheckpointManager(project.path)):
        pass

def control_path(manager,task):
    if not isinstance(task,str) or not re.fullmatch(r"[a-zA-Z0-9][a-zA-Z0-9_-]{0,119}",task):
        raise ValueError("无效的契约快照编号")
    from .checkpoints import check_project_path
    check_project_path(manager.workspace_path, "harness/" + task + "/state.json")
    folder = manager.workspace_path/"harness"/task
    path = folder/"state.json"
    if not path.is_file() or any(is_reparse_or_link(p) for p in (path,folder,folder.parent)):
        raise PermissionError("契约状态路径已改变")
    return path


def backup_controls(manager,fork,tasks):
    folder=staging(manager,fork)
    for i,task in enumerate(tasks):
        shutil.copyfile(control_path(manager,task),folder/("contract-"+str(i)))
    with closing(manager._connect()) as db, db:
        if "controls" not in {r[1] for r in db.execute("PRAGMA table_info(rewind_pending)")}:
            db.execute("ALTER TABLE rewind_pending ADD COLUMN controls TEXT")
        db.execute("UPDATE rewind_pending SET controls=? WHERE fork=?",(json.dumps(tasks),fork))
