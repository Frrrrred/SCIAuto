"""A short, read-only check of the already selected project. Never run project recovery."""
from contextlib import closing
from dataclasses import dataclass
import sqlite3
import stat
import time
from types import SimpleNamespace

from workbench import task_state
from workbench.identity import current_sid, directory_key, file_owner, is_reparse_or_link
from local_storage_check import _belongs_to_user


@dataclass(frozen=True)
class Result:
    state: str
    detail: str
    next_step: str = ""
    scope: tuple = ()


def _identity(root, path, sid):
    key = directory_key(root)
    control = directory_key(path.parent)
    if file_owner(root) != sid or file_owner(path.parent) != sid:
        raise PermissionError
    st = path.lstat()
    if is_reparse_or_link(path) or not stat.S_ISREG(st.st_mode) or st.st_nlink != 1:
        raise PermissionError
    return key, control, st.st_dev, st.st_ino


def _snapshot(db, project, key, sid):
    db.row_factory = sqlite3.Row
    db.execute("PRAGMA trusted_schema=OFF")
    db.execute("PRAGMA query_only=ON")
    db.execute("BEGIN")
    deadline = time.monotonic() + .35
    db.set_progress_handler(lambda: time.monotonic() > deadline, 1000)
    if not _belongs_to_user(db, sid, key):
        raise PermissionError
    record = db.execute("SELECT id FROM project").fetchone()
    if record is None or record[0] != project:
        raise PermissionError
    grant = db.execute("SELECT generation FROM grants WHERE sid=?", (sid,)).fetchone()
    if grant is None:
        raise PermissionError
    # Never load message bodies, labels, output paths or model configuration.
    db.execute("SELECT id FROM chats WHERE actor=? LIMIT 1", (sid,)).fetchone()
    return grant[0]


def _consistency(db, sid, scope):
    orphan = db.execute("""SELECT 1 FROM jobs j LEFT JOIN chats c ON j.chat=c.id
        WHERE j.actor=? AND (c.id IS NULL OR c.actor<>j.actor) LIMIT 1""", (sid,)).fetchone()
    if orphan:
        return Result("inconsistent", "任务缺少对应的已授权会话。", "保留当前工程及备份，核对任务来源后再操作。", scope)
    # Only project run state. Reading approval/question payloads is unnecessary here.
    lease = SimpleNamespace(sid=sid, generation=scope[-1])
    states = task_state.by_chat(db, lease, requests={}, decisions={})
    if any(state["status"] == "unknown" for state in states.values()):
        return Result("uncertain", "有任务尚未确认执行结果。", "在总控中核对回执，避免重复提交。", scope)
    return Result("ok", "已核对当前用户的任务与会话关联，未发现未确认的执行记录。", scope=scope)


def _read(lib, project, sid):
    with lib._paths_lock:
        root = lib._project_paths.get((sid, project))
    if root is None:
        return Result("unknown", "本次服务尚未核实该工程。", "请从项目列表打开工程后重试。")
    if not lib._valid_project_dir(root):
        raise PermissionError
    path = root / ".sciauto" / "project.sqlite3"
    identity = _identity(root, path, sid)
    # SQLite may create WAL sidecars even for mode=ro. Never open such a file here.
    with path.open("rb") as f:
        if f.read(20)[18:20] == b"\x02\x02":
            return Result("unknown", "当前日志模式不支持无写入自检。", "请在工程中单独核对运行记录。")
    scope = (sid, project, identity)
    result = _query(path, scope)
    if _identity(root, path, sid) != identity:
        raise PermissionError
    return result


def _query(path, scope):
    sid, project, identity = scope
    try:
        with closing(sqlite3.connect(path.as_uri()+"?mode=ro", uri=True, timeout=.1)) as db:
            generation = _snapshot(db, project, identity[0], sid)
            return _consistency(db, sid, (*scope, generation))
    except sqlite3.OperationalError as exc:
        code = (getattr(exc, "sqlite_errorcode", 0) or 0) & 255
        if code in (sqlite3.SQLITE_BUSY, sqlite3.SQLITE_LOCKED):
            return Result("busy", "工程数据库正被占用。", "等待保存或其他事务结束后重试，不要删除数据库。", scope)
        return Result("error", "工程读取未完成或超过时间限制。", "请核对存储状态，稍后重试。")


def inspect_project(lib, project):
    if not project:
        return Result("unknown", "未选择工程。", "打开需要检查的工程后重试。")
    try:
        return _read(lib, project, current_sid())
    except (OSError, sqlite3.DatabaseError, ValueError):
        return Result("error", "无法确认工程身份、权限或数据完整性。", "请重新打开工程并核对权限及备份。")
