"""Per-user notification receipts and activation routing for one desktop edition."""
from contextlib import closing, contextmanager
from pathlib import Path
import re
import sqlite3
from uuid import uuid4

from workbench.identity import current_sid

SCHEMA = """
CREATE TABLE IF NOT EXISTS notices (
    token TEXT PRIMARY KEY, sid TEXT NOT NULL, project TEXT NOT NULL, chat TEXT NOT NULL,
    job TEXT NOT NULL, status TEXT NOT NULL, delivered INTEGER NOT NULL DEFAULT 0,
    UNIQUE(sid, project, chat, job)
);
CREATE TABLE IF NOT EXISTS clicks (
    id INTEGER PRIMARY KEY, token TEXT NOT NULL, outcome TEXT NOT NULL DEFAULT 'pending'
);
CREATE TABLE IF NOT EXISTS owner (id INTEGER PRIMARY KEY CHECK(id=1), pid INTEGER, birth INTEGER);
CREATE TABLE IF NOT EXISTS failures (job TEXT, reason TEXT, time TEXT DEFAULT CURRENT_TIMESTAMP);
CREATE TABLE IF NOT EXISTS sending (token TEXT PRIMARY KEY, started INTEGER NOT NULL);
"""


def verified_status(library, project_key, chat, job):
    with library.selected(project_key) as (project, lease, jobs), project.transaction() as db:
        project.authorize(db, lease)
        jobs._chat(db, lease, chat)
        row = db.execute("SELECT status FROM jobs WHERE id=? AND chat=? AND actor=?", (job, chat, lease.sid)).fetchone()
        if row is None or row[0] not in ("done", "failed"):
            raise PermissionError("当前工程中无可打开的已结束任务")
        return row[0]


def valid_token(value):
    if not isinstance(value, str) or not re.fullmatch("[a-f0-9]{32}", value):
        raise ValueError("通知标识无效")
    return value


class NotificationStore:
    def __init__(self, path):
        self.path = Path(path)
        with closing(sqlite3.connect(self.path)) as db:
            db.executescript(SCHEMA)

    @contextmanager
    def transaction(self):
        with closing(sqlite3.connect(self.path, timeout=10)) as db, db:
            db.row_factory = sqlite3.Row
            db.execute("BEGIN IMMEDIATE")
            yield db

    def publish(self, event, check, send):
        project, chat, job = (valid_token(event[key]) for key in ("project", "chat", "job"))
        status = check(project, chat, job)
        if status != event["status"]:
            raise PermissionError("任务状态已改变")
        key = current_sid(), project, chat, job
        with self.transaction() as db:
            db.execute("INSERT OR IGNORE INTO notices (token,sid,project,chat,job,status) VALUES (?,?,?,?,?,?)",
                       (uuid4().hex, *key, status))
            token, = db.execute("SELECT token FROM notices WHERE sid=? AND project=? AND chat=? AND job=?", key).fetchone()
        if self.claim_delivery(token):
            self.send_claim(token, status, send)
        return token

    def claim_delivery(self, token):
        with self.transaction() as db:
            db.execute("DELETE FROM sending WHERE token=? AND started < unixepoch()-60", (token,))
            return db.execute("""INSERT OR IGNORE INTO sending SELECT token,unixepoch() FROM notices
                                 WHERE token=? AND delivered=0""", (token,)).rowcount == 1

    def send_claim(self, token, status, send):
        try:
            send(token, status)
            with self.transaction() as db:
                db.execute("UPDATE notices SET delivered=1 WHERE token=?", (token,))
        finally:
            with self.transaction() as db:
                db.execute("DELETE FROM sending WHERE token=?", (token,))

    def target(self, token, check):
        with self.transaction() as db:
            row = db.execute("SELECT project,chat,job,status FROM notices WHERE token=? AND sid=? AND delivered=1",
                             (valid_token(token), current_sid())).fetchone()
        if row is None or check(row["project"], row["chat"], row["job"]) != row["status"]:
            raise PermissionError("通知已失效或当前工程不可用")
        return dict(row)

    def enqueue(self, token):
        with self.transaction() as db:
            return db.execute("INSERT INTO clicks(token) VALUES (?)", (valid_token(token),)).lastrowid

    def next_click(self):
        with self.transaction() as db:
            return db.execute("SELECT id,token FROM clicks WHERE outcome='pending' ORDER BY id LIMIT 1").fetchone()

    def finish(self, click, outcome):
        with self.transaction() as db:
            db.execute("UPDATE clicks SET outcome=? WHERE id=?", (outcome, click))

    def owner(self):
        with self.transaction() as db:
            return db.execute("SELECT pid,birth FROM owner WHERE id=1").fetchone()

    def set_owner(self, identity):
        with self.transaction() as db:
            db.execute("INSERT OR REPLACE INTO owner VALUES (1,?,?)", identity)

    def failure(self, job, reason):
        with self.transaction() as db:
            db.execute("INSERT INTO failures(job,reason) VALUES (?,?)", (job, reason))

