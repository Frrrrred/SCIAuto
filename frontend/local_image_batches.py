"""Additional outputs share one project job, authorization and provider receipt."""
from collections import defaultdict
import hashlib

MAX_COUNT = 4
TABLE = """CREATE TABLE IF NOT EXISTS image_slots(
    actor TEXT NOT NULL, job TEXT NOT NULL, position INTEGER NOT NULL,
    png BLOB, sha256 TEXT, PRIMARY KEY(actor,job,position))"""


class InvalidQuantity(ValueError):
    """A user-visible error containing no supplied input."""


def quantity(value):
    if type(value) is not int or not 1 <= value <= MAX_COUNT:
        raise InvalidQuantity("生成张数须为 1 至 4 的整数")
    return value


def exists(db):
    return db.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='image_slots'").fetchone() is not None


def reserved_count(db, actor, job):
    if not exists(db):
        return 1
    return 1 + db.execute("SELECT count(*) FROM image_slots WHERE actor=? AND job=?", (actor,job)).fetchone()[0]


def reserve(db, actor, job, count, inserted):
    if not inserted:
        if reserved_count(db,actor,job) != count:
            raise ValueError("同一图像任务的张数已改变")
    elif count > 1:
        db.execute(TABLE)
        db.executemany("INSERT INTO image_slots(actor,job,position) VALUES(?,?,?)",
                       [(actor,job,i) for i in range(2,count+1)])


def save(db, actor, job, pictures):
    if len(pictures) != reserved_count(db,actor,job):
        raise ValueError("回执张数与登记的任务不符")
    for position, png in enumerate(pictures[1:],2):
        db.execute("UPDATE image_slots SET png=?,sha256=? WHERE actor=? AND job=? AND position=?",
                   (png,hashlib.sha256(png).hexdigest(),actor,job,position))


def gallery(db, actor, jobs):
    if not exists(db):
        return jobs
    groups = defaultdict(list)
    for row in db.execute("SELECT job,position,sha256 FROM image_slots WHERE actor=? ORDER BY job,position",(actor,)):
        groups[row["job"]].append(row)
    entries = []
    for job in jobs:
        entries.extend(entries_for_job(job,groups[job["id"]]))
    return entries


def entries_for_job(job, slots):
    if not slots:
        return [job]
    head = dict(job, intent=job["id"], count=len(slots)+1, position=1)
    entries = [head]
    if job["state"] == "ready":
        for slot in slots:
            pos = slot["position"]
            entries.append(dict(head,id=f"{job['id']}.{pos}",position=pos,sha256=slot["sha256"]))
    return entries


def read(db, actor, identifier):
    if not exists(db):
        raise KeyError(identifier)
    job, _, position = identifier.partition(".")
    return db.execute("""SELECT s.png,s.sha256 FROM image_slots s JOIN image_jobs j
        ON j.id=s.job AND j.actor=s.actor WHERE s.actor=? AND s.job=? AND s.position=?
        AND j.state='ready' AND s.png IS NOT NULL AND CAST(s.position AS TEXT)=?""",
        (actor,job,position,position)).fetchone()
