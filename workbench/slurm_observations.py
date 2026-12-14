"""A chat's last host observation. This read model never authorizes a scheduler operation."""
import json
import sqlite3
from pathlib import Path
import time
from contextlib import closing

# UI and Agent may reuse a recent node observation for display. Submission always probes again.
DISPLAY_SECONDS = 30
TABLE = """CREATE TABLE IF NOT EXISTS slurm_observations(
    chat TEXT, actor TEXT, generation INTEGER, attempt TEXT, observed REAL, payload TEXT,
    PRIMARY KEY(chat,actor,generation))"""


def begin(db, chat, lease, attempt):
    if not db.execute("SELECT 1 FROM chats WHERE id=? AND actor=?", (chat, lease.sid)).fetchone():
        raise ValueError("所选任务不属于当前工程与用户")
    db.execute(TABLE)
    db.execute("INSERT OR REPLACE INTO slurm_observations VALUES(?,?,?,?,?,?)",
               (chat, lease.sid, lease.generation, attempt, time.time(), "{}"))


def finish(db, chat, lease, attempt, info):
    key = (chat, lease.sid, lease.generation, attempt)
    row = db.execute("SELECT observed FROM slurm_observations WHERE chat=? AND actor=? AND generation=? AND attempt=?",key).fetchone()
    if row is None:
        return None
    db.execute("UPDATE slurm_observations SET payload=? WHERE chat=? AND actor=? AND generation=? AND attempt=?",
               (json.dumps(info), *key))
    if info.get("jobId"):
        db.execute("""CREATE TABLE IF NOT EXISTS monitored_slurm_jobs(chat TEXT,actor TEXT,generation INTEGER,host TEXT,version TEXT,job TEXT,state TEXT,observed REAL,
                   PRIMARY KEY(chat,actor,generation,host,version,job))""")
        db.execute("INSERT OR REPLACE INTO monitored_slurm_jobs VALUES(?,?,?,?,?,?,?,?)",
                   (chat,lease.sid,lease.generation,info.get("host",""),info.get("profileVersion",""),str(info["jobId"]),info.get("state") or "unknown",row[0]))
    return (row[0]+DISPLAY_SECONDS)*1000 if 0 <= time.time()-row[0] <= DISPLAY_SECONDS else None


def current(ctx):
    if not ctx.lease or not ctx.project_path:
        return {}
    path = ctx.project_path / ".sciauto" / "project.sqlite3"
    if not path.is_file():
        return {}
    with closing(sqlite3.connect(path.as_uri()+"?mode=ro", uri=True)) as db:
        if not db.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='slurm_observations'").fetchone():
            return {}
        row = db.execute("SELECT observed,payload FROM slurm_observations WHERE chat=? AND actor=? AND generation=?",
                         (ctx.chat_id, ctx.lease.sid, ctx.lease.generation)).fetchone()
    if not row:
        return {}
    info = json.loads(row[1])
    info["fresh"] = 0 <= time.time()-row[0] <= DISPLAY_SECONDS
    return info

def remember_job(db, chat, lease, profile, job):
    db.execute("""CREATE TABLE IF NOT EXISTS slurm_job_routes(
        chat TEXT,actor TEXT,generation INTEGER,endpoint TEXT,job TEXT,alias TEXT,version TEXT,
        PRIMARY KEY(chat,actor,generation,endpoint,job))""")
    endpoint=json.dumps([profile["user"],profile["hostName"].lower(),profile["port"]])
    db.execute("INSERT OR REPLACE INTO slurm_job_routes VALUES(?,?,?,?,?,?,?)",
               (chat,lease.sid,lease.generation,endpoint,job,profile["alias"],profile["version"]))


def cancel_route(path, chat, lease, name, args):
    if name!="sciauto_slurm_job" or not isinstance(args,dict) or args.get("action")!="cancel" or not path or not lease:
        return None
    job=args.get("job_id")
    if not isinstance(job,str) or not job.isascii() or not job.isdigit():
        return None
    dbpath=Path(path).resolve()/".sciauto"/"project.sqlite3"
    if not dbpath.is_file():
        return None
    with closing(sqlite3.connect(dbpath.as_uri()+"?mode=ro",uri=True)) as db:
        if not db.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='slurm_job_routes'").fetchone():
            return None
        rows=db.execute("SELECT alias,version FROM slurm_job_routes WHERE chat=? AND actor=? AND generation=? AND job=?",
                        (chat,lease.sid,lease.generation,job)).fetchall()
    if len(rows)==1:
        return {"alias":rows[0][0],"version":rows[0][1],"job":job}
    return None
