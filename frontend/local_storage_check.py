"""Check desktop profile compatibility without opening a project or running its migrations."""
from contextlib import closing
import os
from pathlib import Path
import sqlite3
import stat
from tempfile import TemporaryDirectory

from workbench.identity import current_sid, directory_key, file_owner, is_reparse_or_link
from workbench.project import _object_key_matches


# Optional tables are created on first use. Extra nullable or defaulted columns
# (notably ssh_hosts.hostKey) can be left intact by the explicit-column writers.
_TABLES = {
    "ssh_hosts": ("SSH 主机", "alias", "user hostName port note version"),
    "ssh_execution_versions": ("SSH 执行身份", "version", "generation"),
    "ssh_host_trust": ("SSH 主机信任记录", "host port", "key_type public_key"),
    "mcp_connectors": ("MCP 连接", "name", "config version"),
    "subagent_profiles": ("子智能体", "filename", "name_key version fields"),
    "desktop_preferences": ("桌面偏好", "id", "locale sound notifications version"),
    "download_destination": ("下载目录", "id", "path identity version"),
    "appearance": ("主题", "id", "theme version"),
}
# local_host_desktop._ensure_schema supplies these on the next explicit save.
_MIGRATABLE = {"auto_handoff", "soft_watermark", "hard_watermark", "auto_handoff_explicit"}

_MESSAGES = {
    "fresh": ("首次使用，目录可写", "首次保存时会自动创建个人设置。"),
    "compatible": ("设置格式兼容，目录可写", "已检查现有表结构，并在临时数据库中验证读写。原有设置保持不变。"),
    "identity": ("个人设置与当前用户或目录不匹配", "请使用原系统账户并核对工作台所用的项目目录或数据卷。"),
    "incomplete": ("个人设置文件不完整", "请检查原项目目录或数据卷是否已挂载。保留现有文件，必要时从完整备份恢复。"),
    "unwritable": ("个人设置无法写入", "请检查剩余空间、当前账户的写入权限和数据卷的只读状态，再重新检测。"),
    "incompatible": ("设置格式不兼容", "请先备份项目目录，使用保存这些设置时的版本或更新的兼容版本。不要删除原有数据。"),
    "busy": ("个人设置正被占用", "请等其他窗口完成保存，再重新检测。"),
    "invalid": ("个人设置无法读取", "请保留原有文件，检查存储设备和备份是否完整。"),
}


def _result(code, section=""):
    detail, guidance = _MESSAGES[code]
    return {"id": "personal_storage", "label": "个人设置与兼容性", "code": code,
            "status": "ok" if code in ("fresh", "compatible") else "error",
            "detail": f"{section} · {detail}" if section else detail, "guidance": guidance}


def _verify_writes(directory):
    # Never execute DML, trigger a recovery, or migrate in the user's database.
    with TemporaryDirectory(dir=directory) as scratch:
        with closing(sqlite3.connect(Path(scratch) / "probe.sqlite3")) as db:
            db.execute("CREATE TABLE probe(value INTEGER)")
            db.execute("INSERT INTO probe VALUES(1)")
            db.commit()
            if db.execute("SELECT value FROM probe").fetchone() != (1,):
                raise OSError("probe")


def _can_write_column(column, written):
    name = column["name"].lower()
    if column["hidden"]:
        return name not in written
    if name in written or not column["notnull"]:
        return True
    return (column["dflt_value"] or "").strip().upper() not in ("", "NULL")


def _compatible(db, table, primary, fields):
    columns = db.execute(f"PRAGMA table_xinfo({table})").fetchall()
    keys = {row["name"].lower() for row in columns if row["pk"]}
    required = set((primary + " " + fields).lower().split())
    written = required | _MIGRATABLE if table == "desktop_preferences" else required
    names = {column["name"].lower() for column in columns}
    if keys != set(primary.split()) or not required.issubset(names):
        return False
    return all(_can_write_column(column, written) for column in columns)


def _belongs_to_user(db, sid, key):
    row = db.execute("SELECT object_key,owner FROM project").fetchone()
    if not row or row["owner"] != sid or not _object_key_matches(row["object_key"], key):
        return False
    return db.execute("SELECT 1 FROM grants WHERE sid=? AND role='owner'", (sid,)).fetchone() is not None


def _inspect(db, sid, key):
    db.row_factory = sqlite3.Row
    db.execute("PRAGMA trusted_schema=OFF")
    db.execute("BEGIN")
    tables = {row[0].lower(): row[1] for row in db.execute(
        "SELECT name,type FROM sqlite_master WHERE type IN ('table','view')")}
    if tables.get("project") != "table" or tables.get("grants") != "table":
        return _result("incomplete")
    if not _belongs_to_user(db, sid, key):
        return _result("identity")
    for table, (section, primary, fields) in _TABLES.items():
        if table in tables and (tables[table] != "table" or not _compatible(db, table, primary, fields)):
            return _result("incompatible", section)
    return _result("compatible")


def _existing(personal):
    control = personal / ".sciauto"
    path = control / "project.sqlite3"
    sid = current_sid()
    key = directory_key(personal)
    directory_key(control)
    info = path.lstat()
    if is_reparse_or_link(path) or not stat.S_ISREG(info.st_mode) or info.st_nlink != 1:
        return _result("identity")
    if file_owner(personal) != sid or file_owner(control) != sid:
        return _result("identity")
    if not info.st_mode & 0o222:
        return _result("unwritable")
    # Check the file ACL without modifying bytes or taking a database write lock.
    os.close(os.open(path, os.O_RDWR | getattr(os, "O_NOFOLLOW", 0)))
    with closing(sqlite3.connect(path.as_uri() + "?mode=ro", uri=True, timeout=.1)) as db:
        result = _inspect(db, sid, key)
    if result["status"] == "ok":
        _verify_writes(control)
    return result


def preflight(library):
    """Return a public diagnostic. A broken profile must not block workbench startup."""
    try:
        path = library.personal_path
        if path.exists() or is_reparse_or_link(path):
            return _existing(path)
        _verify_writes(library.root)
        return _result("fresh")
    except FileNotFoundError:
        return _result("incomplete")
    except sqlite3.Error as exc:
        code = (getattr(exc, "sqlite_errorcode", 0) or 0) & 255
        if code in (sqlite3.SQLITE_BUSY, sqlite3.SQLITE_LOCKED):
            return _result("busy")
        if code in (sqlite3.SQLITE_READONLY, sqlite3.SQLITE_FULL, sqlite3.SQLITE_CANTOPEN):
            return _result("unwritable")
        return _result("invalid")
    except OSError:
        return _result("unwritable")
