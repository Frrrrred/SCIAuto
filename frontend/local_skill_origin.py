"""Tie the installation receipt to the staged directory that will be atomically published."""
from contextlib import contextmanager,ExitStack
import json
import os
from workbench import turns

def identity(stage):
    st=os.fstat(stage)
    return f"{st.st_dev:x}-{st.st_ino:x}"

@contextmanager
def prepared(project,lease,stage,package):
    if package.origin is None:
        yield lambda:None
        return
    key=identity(stage)
    with project.transaction(write=True) as db:
        project.authorize(db,lease,"write")
        db.execute("CREATE TABLE IF NOT EXISTS skill_origins (directory_id TEXT PRIMARY KEY,slug TEXT NOT NULL,source TEXT NOT NULL)")
        db.execute("INSERT OR REPLACE INTO skill_origins VALUES(?,?,?)",(key,package.slug,json.dumps(package.origin)))
    with ExitStack() as pending:
        pending.callback(forget,project,key)
        yield pending.pop_all

def forget(project,key):
    with project.transaction(write=True) as db:
        db.execute("DELETE FROM skill_origins WHERE directory_id=?",(key,))

def read(project,lease,slug,key):
    with project.transaction() as db:
        project.authorize(db,lease)
        if turns.exists(db,"skill_origins"):
            row=db.execute("SELECT source FROM skill_origins WHERE directory_id=? AND slug=?",(key,slug)).fetchone()
            if row:return json.loads(row[0])
