"""Closed-project checks and fresh bindings for the local recovery command."""
from contextlib import closing, contextmanager
import re
import sqlite3
from uuid import uuid4

from . import experiment_variant_store as variants, project_recovery_records as records
from .identity import current_sid, directory_key, file_owner
from .project import Lease

DATABASE = ".sciauto/project.sqlite3"
PROVENANCE = ".sciauto/provenance.sqlite3"
MEMORY = ".sciauto/memory_fabric.sqlite3"
CORE = frozenset({"project", "handoff_project_defaults", "grants", "changes", "chats", "jobs", "messages"})
# Only the two owner-local sidebar formats written by frontend.local_navigation.
# A future format may carry bindings or private state that require separate handling.
_SIDEBAR = {
    "chat_seen": "chat TEXT PRIMARY KEY REFERENCES chats(id),n INTEGER NOT NULL",
    "chat_metadata": ("chat TEXT PRIMARY KEY REFERENCES chats(id),title TEXT NOT NULL,"
                      "pinned INTEGER NOT NULL CHECK(pinned IN (0,1))"),
}
OPTIONAL = frozenset({"dag_operations", "dag_attempts", "experiment_versions", "experiment_variants", *_SIDEBAR})
_LEDGER = frozenset({"path_ownership", "blind_locks", "unblind_audit", "sqlite_sequence"})


def require(condition, message):
    if not condition:
        raise ValueError(message)


def _ddl(sql):
    return re.sub(r"\s*([(),])\s*", r"\1", " ".join(sql.lower().split()))


def _tables(db, allowed):
    tables = set()
    for kind, name, sql in db.execute("SELECT type,name,sql FROM sqlite_master"):
        if kind == "index":
            continue
        require(kind == "table" and name in allowed and sql.upper().startswith("CREATE TABLE "),
                "不支持的表、视图或触发器，请使用原版本专用迁移工具。")
        if name in _SIDEBAR:
            require(_ddl(sql) == _ddl(f"CREATE TABLE {name}({_SIDEBAR[name]})"), "不支持的会话表结构。")
        tables.add(name)
    require(db.execute("PRAGMA integrity_check").fetchone()[0] == "ok", "数据库完整性检查失败。")
    require(db.execute("PRAGMA foreign_key_check").fetchone() is None, "数据库外键检查失败。")
    return tables


def _lease(db, key, project_id):
    projects = db.execute("SELECT * FROM project").fetchall()
    require(len(projects)==1, "工程身份不唯一。")
    info = projects[0]
    if project_id is None:
        project_id = info["id"]
    require(info["id"] == project_id and re.fullmatch("[0-9a-f]{32}", project_id), "工程编号不匹配。")
    require(info["owner"] == current_sid() and info["object_key"] == key, "源工程的账户或目录身份已变化。")
    grants = db.execute("SELECT * FROM grants").fetchall()
    require(len(grants)==1 and grants[0]["sid"] == info["owner"] and grants[0]["role"]=="owner",
            "仅支持单一所有者工程。")
    generation = grants[0]["generation"]
    require(type(generation) is int and generation > 0, "授权代次无效。")
    return Lease(project_id, info["owner"], "owner", generation)


def _sidebar(db, tables):
    # The owner check covers all chats and jobs. Seen also needs a message in this chat.
    if "chat_seen" in tables:
        bad = db.execute("""SELECT 1 FROM chat_seen s
                            LEFT JOIN messages m ON m.n=s.n AND m.role='assistant'
                            LEFT JOIN jobs j ON j.id=m.job AND j.chat=s.chat
                            WHERE typeof(s.n)!='integer' OR j.id IS NULL LIMIT 1""")
        require(not bad.fetchone(), "会话已读位置与回复不匹配。")
    if "chat_metadata" in tables:
        for chat, title in db.execute("SELECT chat,title FROM chat_metadata"):
            require(isinstance(chat, str) and isinstance(title, str) and title == title.strip()
                    and 1 <= len(title) <= 160, "会话元数据与标题格式不符。")


def _history(db, root, paths, lease, tables):
    from .project_recovery_workflows import workflow
    bad = db.execute("""SELECT 1 FROM jobs WHERE status NOT IN ('done','stopped','failed') OR actor IS NOT ?
                        OR generation < 1 OR generation > ? LIMIT 1""", (lease.sid,lease.generation))
    require(not bad.fetchone(), "含活动、未知状态或所有者不同的会话作业。")
    require(not db.execute("SELECT 1 FROM chats WHERE actor IS NOT ?",(lease.sid,)).fetchone(), "会话所有者不同。")
    _sidebar(db, tables)
    receipts = set()
    for path in paths:
        if path.startswith(".sciauto/workflows/") and path.endswith(".json"):
            receipts.update(workflow(db,root,path,lease.sid))
    if {"dag_operations","dag_attempts"} & tables:
        require({"dag_operations","dag_attempts"} <= tables, "不完整的作业日志。")
        _operations(db, receipts)


def _operations(db, receipts):
    from sciauto.json_codec import strict_loads
    rows = db.execute("SELECT op FROM dag_operations")
    require({row[0] for row in rows}==receipts, "存在未结清或无检查点的操作。")
    require(db.execute("SELECT count(*) FROM dag_attempts").fetchone()[0]==2*len(receipts),
            "存在额外或缺失的尝试记录。")
    stream = db.execute("""SELECT o.op,o.result,a.kind,a.body FROM dag_operations o
                           JOIN dag_attempts a ON o.op=a.op AND o.fence=a.fence
                           WHERE o.state='done' AND o.owner='' AND o.fence=1 ORDER BY o.op,a.seq""")
    for op in sorted(receipts):
        dispatch, result = next(stream, None), next(stream, None)
        require(dispatch and result and dispatch["op"]==result["op"]==op and dispatch["kind"]=="dispatch"
                and result["kind"]=="receipt" and strict_loads(result["body"])==strict_loads(result["result"]),
                "不支持重试、未结清或不匹配的调度记录。")


@contextmanager
def database(path, *, lock=False):
    uri = path.as_uri()+("?mode=rw" if lock else "?mode=ro&immutable=1")
    with closing(sqlite3.connect(uri, uri=True, timeout=0, isolation_level=None)) as db:
        db.row_factory = sqlite3.Row
        db.execute("PRAGMA trusted_schema=OFF")
        db.execute("PRAGMA foreign_keys=ON")
        require(db.execute("PRAGMA journal_mode").fetchone()[0] != "wal", "请先安全关闭 WAL 数据库。")
        if lock:
            db.execute("BEGIN EXCLUSIVE")
        yield db


def inspect(root, files, key, project_id, *, plain_handoff=False):
    require(file_owner(root)==file_owner(root/".sciauto")==file_owner(root/DATABASE)==current_sid(),
            "工程文件所有者不一致。")
    if MEMORY in files:
        with database(root/MEMORY) as db:
            require(_tables(db, {"memory_entries"}) and not db.execute("SELECT 1 FROM memory_entries LIMIT 1").fetchone(),
                    "不支持非空记忆数据库。")
    if PROVENANCE in files:
        with database(root/PROVENANCE) as db:
            tables = _tables(db, _LEDGER)
            require("blind_locks" in tables and not db.execute("SELECT 1 FROM blind_locks LIMIT 1").fetchone(),
                    "不支持有盲锁记录的工程。")
            require(not db.execute("SELECT 1 FROM path_ownership WHERE class='blinded_holdout' LIMIT 1").fetchone(),
                    "存在盲法数据，不能离线复制。")
    with database(root/DATABASE) as db:
        if plain_handoff:
            # This branch projects validated text only. A cold copy must not retain these tables.
            from .project_transfer_history import source_schema
            tables = source_schema(db)
        else:
            tables = _tables(db, CORE | OPTIONAL)
        require(CORE <= tables, "工程核心表不完整。")
        lease = _lease(db,key,project_id)
        _history(db,root,files,lease,tables)
        records.remap(db,lease)
        variants.remap(db,lease)
        return lease


def rebind(root, lease):
    """Called only on verified bytes in a new, private staging directory."""
    replacement = Lease(uuid4().hex,lease.sid,"owner",lease.generation+1)
    with database(root/DATABASE, lock=True) as db:
        variants.remap(db,lease,replacement)
        versions = records.remap(db,lease,replacement)
        db.execute("UPDATE project SET id=?,object_key=?", (replacement.project,directory_key(root)))
        db.execute("UPDATE grants SET generation=?", (replacement.generation,))
        db.execute("INSERT INTO changes(event,actor,subject) VALUES('offline-restore',?,?)", (lease.sid,lease.project))
        db.commit()
    return replacement,versions
