"""One project database is authoritative for identities, sessions, grants and task ownership."""
from contextlib import contextmanager
from dataclasses import dataclass
import os
from pathlib import Path
import sqlite3
from threading import RLock
import uuid

from .event_log import (
    host_control_write_scope,
    host_db_tx_scope,
    record_host_sql_tx,
)
from .identity import current_sid, directory_key, private_directory, file_owner


def _is_posix_container_mode() -> bool:
    return os.name != "nt" and os.environ.get("SCIAUTO_CONTAINER_MODE", "").strip() == "1"


def _object_key_matches(saved_key: object, live_key: str) -> bool:
    if saved_key == live_key:
        return True
    if _is_posix_container_mode() and isinstance(saved_key, str):
        s_parts = saved_key.split("-", 1)
        l_parts = live_key.split("-", 1)
        if len(s_parts) == 2 and len(l_parts) == 2 and s_parts[1] and s_parts[1] == l_parts[1]:
            return True
    return False


_NON_TX_SQL_PREFIXES = ("BEGIN", "COMMIT", "END", "PRAGMA", "SELECT")


def _is_full_rollback_sql(sql: str) -> bool:
    norm = " ".join(str(sql or "").upper().split())
    if not norm.startswith("ROLLBACK"):
        return False
    return not norm.startswith(("ROLLBACK TO ", "ROLLBACK TRANSACTION TO "))


def _should_record_sql(sql: str) -> bool:
    s = str(sql or "").lstrip()
    if not s:
        return False
    if _is_full_rollback_sql(s):
        return False
    up = " ".join(s[:32].upper().split())
    return not up.startswith(_NON_TX_SQL_PREFIXES)


class _HostTrackedCursor(sqlite3.Cursor):
    def execute(self, sql, parameters=(), /):
        res = super().execute(sql, parameters)
        if _is_full_rollback_sql(sql):
            self.connection._recorded_ops.clear()  # type: ignore[attr-defined]
        elif _should_record_sql(sql):
            norm_params = dict(parameters) if isinstance(parameters, dict) else tuple(parameters)
            self.connection._recorded_ops.append(("exec", str(sql), norm_params))  # type: ignore[attr-defined]
        return res

    def executemany(self, sql, seq_of_parameters, /):
        materialized = [dict(p) if isinstance(p, dict) else tuple(p) for p in seq_of_parameters]
        res = super().executemany(sql, materialized)
        if _should_record_sql(sql) and materialized:
            self.connection._recorded_ops.append(("execmany", str(sql), tuple(materialized)))  # type: ignore[attr-defined]
        return res

    def executescript(self, sql_script, /):
        raise PermissionError("受控工程事务内禁止使用隐式提交的 executescript")


class _HostTrackedConnection(sqlite3.Connection):
    """Records host-issued mutating SQL statements (including `cursor().execute` and `SAVEPOINT`/`ROLLBACK TO`) cleanly."""

    _tracks_sql_tx = True

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self._recorded_ops: list[tuple[str, str, object]] = []

    def cursor(self, factory=None):
        return super().cursor(_HostTrackedCursor if factory is None else factory)

    def execute(self, sql, parameters=(), /):
        return self.cursor().execute(sql, parameters)

    def executemany(self, sql, seq_of_parameters, /):
        return self.cursor().executemany(sql, seq_of_parameters)

    def executescript(self, sql_script, /):
        raise PermissionError("受控工程事务内禁止使用隐式提交的 executescript")

    def rollback(self):
        super().rollback()
        self._recorded_ops.clear()


class AccessDenied(PermissionError):
    pass


class SkillUnavailable(AccessDenied):
    pass


class Busy(RuntimeError):
    pass


@dataclass(frozen=True, eq=False)
class Lease:
    project: str
    sid: str
    role: str
    generation: int


SCHEMA = """
CREATE TABLE project(id TEXT PRIMARY KEY, object_key TEXT NOT NULL, owner TEXT NOT NULL,
                     created_at TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%fZ','now')));
CREATE TABLE handoff_project_defaults(id INTEGER PRIMARY KEY CHECK(id=1));
INSERT INTO handoff_project_defaults VALUES(1);
CREATE TABLE grants(sid TEXT PRIMARY KEY, role TEXT NOT NULL, generation INTEGER NOT NULL);
CREATE TABLE changes(n INTEGER PRIMARY KEY, event TEXT NOT NULL, actor TEXT NOT NULL, subject TEXT NOT NULL);
CREATE TABLE chats(id TEXT PRIMARY KEY, actor TEXT NOT NULL, model TEXT, label TEXT);
CREATE TABLE jobs(id TEXT PRIMARY KEY, chat TEXT NOT NULL REFERENCES chats(id), actor TEXT NOT NULL,
                  generation INTEGER NOT NULL, model TEXT NOT NULL, label TEXT NOT NULL,
                  status TEXT NOT NULL, stopped INTEGER NOT NULL DEFAULT 0, owner_pid INTEGER, owner_birth INTEGER);
CREATE TABLE messages(n INTEGER PRIMARY KEY, job TEXT NOT NULL REFERENCES jobs(id), role TEXT NOT NULL, text TEXT NOT NULL);
"""


class Project:
    def __init__(self, path):
        self.path = Path(path).absolute()
        self.control = self.path / ".sciauto"
        self.db = self.control / "project.sqlite3"
        self.key = directory_key(self.path)
        self.control_key = directory_key(self.control)
        self.db_key = self.file_key()
        self._leases = set()
        self._active_jobs = set()
        self._mutex = RLock()
        self._closed = False
        with self.transaction() as db:
            row = db.execute("SELECT * FROM project").fetchone()
        if row is None or not _object_key_matches(row["object_key"], self.key):
            raise AccessDenied("工程来源与登记的目录对象不一致")
        self.id, self.owner = row["id"], row["owner"]
        self.created_at = row["created_at"] if "created_at" in row.keys() else None
        if file_owner(self.path)!=self.owner or file_owner(self.control)!=self.owner:
            raise AccessDenied("工程登记与 Windows 目录所有者不一致")
        from .rewind_journal import recover_open
        recover_open(self)
        if row["object_key"] != self.key:
            with self.transaction(write=True) as db:
                db.execute("UPDATE project SET object_key=? WHERE id=?", (self.key, self.id))

    @classmethod
    def create(cls, path):
        path = Path(path).absolute()
        directory_key(path.parent)
        private_directory(path)
        control = path / ".sciauto"
        private_directory(control)
        database = control / "project.sqlite3"
        if os.name == "nt":
            from .file_handles import private_new
            with private_new(database):
                pass
            db = sqlite3.connect(database.as_uri() + "?mode=rw", uri=True)
        else:
            db = sqlite3.connect(database)
        try:
            db.executescript("BEGIN IMMEDIATE;\n" + SCHEMA)
            owner = current_sid()
            db.execute("INSERT INTO project(id,object_key,owner) VALUES(?,?,?)", (uuid.uuid4().hex, directory_key(path), owner))
            db.execute("INSERT INTO grants VALUES(?, 'owner', 1)", (owner,))
            db.execute("INSERT INTO changes(event,actor,subject) VALUES('created',?,?)", (owner, owner))
            db.commit()
        finally:
            db.close()
        return cls.open(path)

    @classmethod
    def open(cls, path):
        return cls(path)

    def file_key(self):
        import stat as stat_mod
        stat = self.db.stat(follow_symlinks=False)
        if (getattr(stat, "st_file_attributes", 0) & 0x400) or stat_mod.S_ISLNK(stat.st_mode) or stat.st_nlink != 1:
            raise AccessDenied("工程数据库对象无效")
        return stat.st_dev, stat.st_ino

    def _bound(self):
        if self._closed or directory_key(self.path) != self.key or directory_key(self.control) != self.control_key:
            raise AccessDenied("工程已关闭或其路径已改变")
        if self.db_key != self.file_key():
            raise AccessDenied("工程数据库已替换")

    @contextmanager
    def transaction(self, *, write=False):
        self._bound()
        if not write:
            db = sqlite3.connect(self.db.as_uri() + "?mode=rw", uri=True, timeout=10, isolation_level=None)
            db.row_factory = sqlite3.Row
            try:
                db.execute("PRAGMA foreign_keys=ON")
                db.execute("PRAGMA trusted_schema=OFF")
                db.execute("PRAGMA query_only=ON")
                db.execute("BEGIN")
                self._bound()
                yield db
                db.commit()
            finally:
                db.close()
            return

        with host_control_write_scope(self.db), host_db_tx_scope(self.db):
            db = sqlite3.connect(
                self.db.as_uri() + "?mode=rw",
                uri=True,
                timeout=10,
                isolation_level=None,
                factory=_HostTrackedConnection,
            )
            db.row_factory = sqlite3.Row
            try:
                db.execute("PRAGMA foreign_keys=ON")
                db.execute("PRAGMA trusted_schema=OFF")
                db.execute("BEGIN IMMEDIATE")
                self._bound()
                yield db
                if db._recorded_ops:
                    record_host_sql_tx(self.db, db._recorded_ops)
                db.commit()
            finally:
                db.close()

    def enter(self):
        with self.transaction() as db:
            return self._enter_from(db)

    @contextmanager
    def owner_snapshot(self):
        """Validate ownership in the same read-only snapshot as the caller's queries."""
        with self.transaction() as db:
            lease = self._enter_from(db)
            try:
                yield lease, db
            finally:
                self.leave(lease)

    def _enter_from(self, db):
        sid = current_sid()
        with self._mutex:
            row = db.execute("SELECT role,generation FROM grants WHERE sid=?", (sid,)).fetchone()
            if sid != self.owner or not row or row["role"] != "owner":
                raise AccessDenied("当前系统用户未获工程授权")
            lease = Lease(self.id, sid, row["role"], row["generation"])
            self._leases.add(lease)
            return lease

    def authorize(self, db, lease, operation="read"):
        with self._mutex:
            if lease not in self._leases:
                raise AccessDenied("工程会话不存在或已关闭")
        row = db.execute("SELECT role,generation FROM grants WHERE sid=?", (lease.sid,)).fetchone()
        if row is None or (row["role"], row["generation"]) != (lease.role, lease.generation):
            raise AccessDenied("工程授权已变更，请重新打开")
        roles = {"read": ("reader", "editor", "owner"), "write": ("editor", "owner"), "manage": ("owner",)}
        if lease.role not in roles[operation]:
            raise AccessDenied("当前角色没有此操作权限")

    def check(self, lease, operation="read"):
        with self.transaction() as db:
            self.authorize(db, lease, operation)

    def leave(self,lease):
        with self._mutex:
            self._leases.discard(lease)

    def close(self):
        with self._mutex:
            if self._active_jobs:
                raise Busy("工程仍持有任务，请先停止并等待原任务结束")
            self._closed = True
            self._leases.clear()

    def retain(self,job):
        with self._mutex:
            if self._closed:
                raise AccessDenied("工程已关闭")
            self._active_jobs.add(job)

    @contextmanager
    def registering(self,job):
        self.retain(job)
        try:
            yield
        except BaseException:
            self.release(job)
            raise

    def release(self,job):
        with self._mutex:
            self._active_jobs.discard(job)

    def __enter__(self):
        return self

    def __exit__(self, *args):
        self.close()
