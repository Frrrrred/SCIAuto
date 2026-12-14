"""User notes reserved for a subsequent exchange of the same research job."""
from .project import Busy
from .turns import exists


def reserve(db, task):
    if task.turn.get("options", {}).get("mode") != "research":
        return
    db.execute("CREATE TABLE IF NOT EXISTS research_runs(job TEXT PRIMARY KEY REFERENCES jobs(id))")
    db.execute("""CREATE TABLE IF NOT EXISTS research_notes(
        job TEXT REFERENCES research_runs(job), intent TEXT, text TEXT NOT NULL, state TEXT NOT NULL,
        PRIMARY KEY(job,intent))""")
    db.execute("INSERT INTO research_runs VALUES(?)", (task.id,))


def editable(db, lease, chat, job):
    if exists(db, "research_runs"):
        row = db.execute("""SELECT 1 FROM research_runs r JOIN jobs j ON j.id=r.job
            WHERE r.job=? AND j.chat=? AND j.actor=? AND j.generation=? AND j.stopped=0
            AND j.status IN ('queued','armed','sent')""", (job,chat,lease.sid,lease.generation)).fetchone()
        if row:
            return
    raise Busy("当前科研任务已结束或授权已改变")


def add(db,job,intent,text):
    if not isinstance(text,str) or not text.strip() or len(text.encode())>4000:
        raise ValueError("补充内容须为 1 至 4000 字节")
    row=db.execute("SELECT text FROM research_notes WHERE job=? AND intent=?",(job,intent)).fetchone()
    if row:
        if row[0]!=text:raise Busy("补充标识已用于其他内容")
        return
    if db.execute("SELECT COUNT(*) FROM research_notes WHERE job=?",(job,)).fetchone()[0]>=16:
        raise Busy("本轮补充已达 16 条")
    db.execute("INSERT INTO research_notes VALUES(?,?,?,'waiting')",(job,intent,text))


def withdraw(db,job,intent):
    row=db.execute("SELECT state FROM research_notes WHERE job=? AND intent=?",(job,intent)).fetchone()
    if not row or row[0]=="bound":raise Busy("该补充已绑定模型请求或不存在")
    db.execute("UPDATE research_notes SET state='withdrawn' WHERE job=? AND intent=?",(job,intent))


def bind(db,job):
    rows=db.execute("SELECT text FROM research_notes WHERE job=? AND state='waiting' ORDER BY rowid",(job,)).fetchall()
    db.execute("UPDATE research_notes SET state='bound' WHERE job=? AND state='waiting'",(job,))
    return [row[0] for row in rows]


def listing(db,lease,chat):
    if not exists(db,"research_notes"):return []
    rows=db.execute("""SELECT job,intent,text,CASE WHEN state='waiting' AND
        (stopped OR status NOT IN ('queued','armed','sent')) THEN 'unused' ELSE state END AS state
        FROM research_notes JOIN jobs ON jobs.id=research_notes.job
        WHERE job=(SELECT id FROM jobs WHERE chat=? AND actor=? AND generation=? ORDER BY rowid DESC LIMIT 1)
        ORDER BY research_notes.rowid""",(chat,lease.sid,lease.generation))
    return [dict(row) for row in rows]
