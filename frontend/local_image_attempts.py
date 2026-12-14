"""Durable attempt numbers and receipts for one project-scoped image job."""
import re

REJECTED = {400,401,403,404,413,415,422,429}
SCHEMA = """CREATE TABLE IF NOT EXISTS image_attempts(
 actor TEXT NOT NULL, job TEXT NOT NULL, attempt INTEGER NOT NULL, state TEXT NOT NULL,
 sent INTEGER, detail TEXT NOT NULL DEFAULT '', opened TEXT, closed TEXT, PRIMARY KEY(actor,job,attempt))"""
NOW = "strftime('%Y-%m-%dT%H:%M:%fZ','now')"
PREFLIGHT = "未提交到图像服务，请核对本地管理端及图像解码依赖。"


class AttemptError(ValueError):
    pass


def rejected(error):
    return error.terminal and error.status in REJECTED


def legacy_retry(detail):
    if detail == PREFLIGHT:
        return True
    match=re.fullmatch(r"图像服务返回 HTTP (\d{3})",detail)
    return bool(match and int(match[1]) in REJECTED)


def number(value):
    if type(value) is not int or value < 1:
        raise AttemptError("图像尝试编号无效")
    return value


def exists(db):
    return db.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='image_attempts'").fetchone() is not None


def start(db,actor,job,attempt):
    db.execute(SCHEMA)
    db.execute(f"INSERT INTO image_attempts(actor,job,attempt,state,sent,opened) VALUES(?,?,?,'pending',0,{NOW})",
               (actor,job,attempt))


def latest(db,actor):
    if not exists(db):return {}
    return dict(db.execute("SELECT job,MAX(attempt) FROM image_attempts WHERE actor=? GROUP BY job",(actor,)))


def latest_one(db,actor,job):
    if not exists(db):return None
    return db.execute("SELECT MAX(attempt) FROM image_attempts WHERE actor=? AND job=?",(actor,job)).fetchone()[0]


def summary(row,current):
    return dict(row,attempt=current or 1,canRetry=row["state"]=="failed" and (current is not None or legacy_retry(row["detail"])))


def inspect(db,actor,row):
    if exists(db):
        records=db.execute("SELECT attempt,state,sent,detail,opened,closed FROM image_attempts WHERE actor=? AND job=? ORDER BY attempt",(actor,row["id"])).fetchall()
        if records:return [dict(r) for r in records]
    return [dict(attempt=1,state=row["state"],sent=None,detail=row["detail"],opened=None,closed=None)]


def advance(db,actor,row,expected):
    current=row["attempt"]
    if number(expected)>current:raise AttemptError("尝试编号超前，请刷新记录")
    if expected<current:return False
    if not row["canRetry"]:raise AttemptError("当前尝试不能重试，请先核对执行记录")
    db.execute(SCHEMA)
    db.execute("INSERT OR IGNORE INTO image_attempts(actor,job,attempt,state,detail) VALUES(?,?,?,?,?)",
               (actor,row["id"],current,row["state"],row["detail"]))
    start(db,actor,row["id"],current+1)
    db.execute("UPDATE image_jobs SET state='pending',detail='' WHERE actor=? AND id=?",(actor,row["id"]))
    return True


def mark_dispatch(db,actor,job):
    db.execute("UPDATE image_attempts SET sent=1 WHERE actor=? AND job=? AND state='pending'",(actor,job))


def close(db,actor,job,state,detail):
    if exists(db):
        db.execute(f"UPDATE image_attempts SET state=?,detail=?,closed={NOW} WHERE actor=? AND job=? AND state='pending'",
                   (state,detail,actor,job))


def cancel_detail(receipt):
    if receipt["sent"]==0:return "已取消，未发出生成请求。"
    return "已停止本机接收结果。请求可能已发出，请核对供应商记录。"
