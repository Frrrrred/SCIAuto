"""Atomically hand a finished research reply to local publication after process loss."""
import json
import logging
import sqlite3
from dataclasses import asdict
from hashlib import sha256
from types import SimpleNamespace

from . import research_turn, turns, turn_permission

TABLE="""CREATE TABLE IF NOT EXISTS finished_research(
    job TEXT PRIMARY KEY REFERENCES jobs(id), prompt TEXT NOT NULL, reply TEXT NOT NULL)"""


def save(db,job,prompt,reply):
    db.execute(TABLE)
    db.execute("INSERT INTO finished_research VALUES(?,?,?)",(job,prompt,json.dumps(asdict(reply),ensure_ascii=False)))


def forget(db,job):
    if turns.exists(db,"finished_research"):
        db.execute("DELETE FROM finished_research WHERE job=?",(job,))


def deliver(db,job,prompt,reply,title):
    task=SimpleNamespace(id=job,turn={"options":{"mode":"research"}})
    text=turns.complete(db,task,"end_turn",reply.final,title)
    reply.apply(db,job)
    if reply.handoff_utilization is not None:
        db.execute("CREATE TABLE IF NOT EXISTS handoff_publications(job TEXT PRIMARY KEY REFERENCES jobs(id), utilization REAL, summary TEXT, status TEXT)")
        cols = {r[1] for r in db.execute("PRAGMA table_info(handoff_publications)")}
        if "auto_spawn" not in cols:
            db.execute("ALTER TABLE handoff_publications ADD COLUMN auto_spawn INTEGER NOT NULL DEFAULT 0")
        if "policy" not in cols:
            db.execute("ALTER TABLE handoff_publications ADD COLUMN policy TEXT")
        db.execute("INSERT OR IGNORE INTO handoff_publications(job, utilization, summary, status, auto_spawn,policy) VALUES(?,?,?,?,?,?)",
                   (job, reply.handoff_utilization, text[:1500], "pending", int(bool(getattr(reply, "auto_spawn_clean_window", False))), json.dumps(getattr(reply,"handoff_policy",None))))
    db.executemany("INSERT INTO messages(job,role,text) VALUES(?,?,?)",[(job,"user",prompt),(job,"assistant",text)])
    db.execute("UPDATE jobs SET status='done' WHERE id=?",(job,))
    forget(db,job)
    turn_permission.settle(db,job,"done")


def _snapshot_sha(text: str) -> str:
    return sha256(text.encode("utf-8")).hexdigest()


def verify_snapshot(text: str, sha: str) -> None:
    """Older snapshots stored a BOM-inclusive file digest alongside decoded text."""
    if isinstance(text, str) and (_snapshot_sha(text) == sha or sha256(text.encode("utf-8-sig")).hexdigest() == sha):
        return
    raise ValueError("交接快照摘要不符")


def publish_ready_handoffs(project, lease, job=None):
    try:
        publish_handoffs(project, lease, job)
    except (OSError, RuntimeError, sqlite3.OperationalError) as exc:
        logging.getLogger(__name__).warning("已交付回复的交接仍待重试 (%s)", type(exc).__name__)


def publish_handoffs(project,lease,job=None):
    if lease is None or lease.role=="reader":
        return
    from . import process_handoff
    from .event_log import get_workspace_guard_lock
    repair = """UPDATE jobs SET status='done' WHERE status='failed' AND actor=? AND generation=?
                AND id IN (SELECT job FROM handoff_publications)
                AND id IN (SELECT job FROM conversation_turns WHERE finished IS NOT NULL)
                AND id IN (SELECT job FROM messages GROUP BY job HAVING count(*)=2
                    AND sum(role='user')=1 AND sum(role='assistant')=1)"""
    with project.transaction() as db:
        project.authorize(db, lease, "read")
        if not turns.exists(db,"handoff_publications"):
            return
        legacy = turns.exists(db, "conversation_turns") and db.execute(
            "SELECT 1 FROM jobs JOIN handoff_publications p ON p.job=jobs.id WHERE jobs.status='failed' LIMIT 1").fetchone()
    if legacy:
        with get_workspace_guard_lock(project.path), project.transaction(write=True) as db:
            project.authorize(db,lease,"write")
            db.execute(repair, (lease.sid,lease.generation))
    with project.transaction() as db:
        project.authorize(db, lease, "read")
        rows = list(db.execute("""SELECT p.job,p.utilization,p.summary,j.chat FROM handoff_publications p JOIN jobs j ON p.job=j.id
            JOIN chats c ON c.id=j.chat AND c.actor=j.actor WHERE j.status='done' AND j.actor=? AND j.generation=?
            AND (p.status='pending' OR (? IS NOT NULL AND p.status LIKE 'error:%'))
            AND (? IS NULL OR p.job=?) ORDER BY j.rowid""",(lease.sid,lease.generation,job,job,job)))
    for key,ratio,summary,chat in rows:
        with get_workspace_guard_lock(project.path), project.transaction(write=True) as db:
            project.authorize(db,lease,"write")
            row=db.execute("SELECT status FROM handoff_publications WHERE job=?",(key,)).fetchone()
            if not row or row[0] != "pending" and not (job == key and row[0].startswith("error:")):
                continue
            try:
                cols={r[1] for r in db.execute("PRAGMA table_info(handoff_publications)")}
                saved=db.execute("SELECT policy FROM handoff_publications WHERE job=?",(key,)).fetchone() if "policy" in cols else None
                policy=json.loads(saved[0]) if saved and saved[0] else None
                published = process_handoff.auto_maintain_process_md(project.path,chat_id=chat,utilization=ratio,latest_summary=summary,policy=policy)
                db.execute("CREATE TABLE IF NOT EXISTS handoff_snapshots(job TEXT PRIMARY KEY, content TEXT, sha TEXT)")
                content = published["content"]
                db.execute("INSERT OR REPLACE INTO handoff_snapshots VALUES(?,?,?)",
                           (key, content, _snapshot_sha(content)))
            except (OSError,ValueError,RuntimeError,sqlite3.DatabaseError) as exc:
                status="error: "+str(exc)[:240]
            else:
                status="published"
            db.execute("UPDATE handoff_publications SET status=? WHERE job=?",(status,key))


def retry_handoff(project, lease, chat, job):
    from .event_log import get_workspace_guard_lock
    if not job:
        raise ValueError("请指定需要重试的原发布任务")
    with get_workspace_guard_lock(project.path):
        with project.transaction() as db:
            project.authorize(db, lease, "write")
            if not turns.exists(db, "handoff_publications"):
                raise ValueError("找不到交接发布记录")
            row = db.execute("""SELECT p.status,j.rowid FROM handoff_publications p JOIN jobs j ON j.id=p.job
                WHERE j.id=? AND j.chat=? AND j.actor=? AND j.generation=? AND j.status='done'""",
                (job, chat, lease.sid, lease.generation)).fetchone()
            if not row:
                raise ValueError("该任务不属于当前交接来源")
            if row[0] == "published":
                return
            if db.execute("""SELECT 1 FROM handoff_publications p JOIN jobs j ON j.id=p.job
                WHERE j.rowid>? AND p.status='published' LIMIT 1""", (row[1],)).fetchone():
                raise ValueError("已有较新的交接发布，请选择对应版本")
        publish_handoffs(project, lease, job)


def restore(db,project,lease,row):
    if not turns.exists(db,"finished_research"):return False
    data=db.execute("SELECT prompt,reply FROM finished_research WHERE job=?",(row["id"],)).fetchone()
    if not data:return False
    try:
        turn_permission.validate(db,row["id"])
        stopped=row["stopped"]
    except PermissionError:
        stopped=True
    if stopped:
        turn_permission.settle(db,row["id"],"stopped")
        forget(db,row["id"])
        db.execute("UPDATE jobs SET status='stopped' WHERE id=?",(row["id"],))
    elif lease and lease.role!="reader" and (lease.sid,lease.generation)==(row["actor"],row["generation"]):
        project.authorize(db,lease,"write")
        deliver(db,row["id"],data["prompt"],research_turn.Reply(**json.loads(data["reply"])),project.path.name)
    return True
