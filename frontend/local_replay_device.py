"""Task-scoped continuation grants and durable idempotency from the event ledger."""
from uuid import UUID


def issue_scope(db, task, digest, scope):
    if scope == "resume":
        db.execute("""CREATE TABLE IF NOT EXISTS replay_resume_grants(
            task TEXT PRIMARY KEY, digest TEXT NOT NULL)""")
        db.execute("INSERT OR REPLACE INTO replay_resume_grants VALUES(?,?)", (task, digest))


def valid_scope(db, task, grant):
    table = db.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='replay_resume_grants'").fetchone()
    if table is None:
        return False
    return db.execute("SELECT 1 FROM replay_resume_grants WHERE task=? AND digest=?",
                      (task, grant["digest"])).fetchone() is not None


def prior_sequence(db, task, device, operation):
    row = db.execute("""SELECT seq FROM replay_events WHERE task=?
        AND json_extract(event,'$.kind')='恢复'
        AND json_extract(event,'$.detail.device')=? AND json_extract(event,'$.detail.operation')=?""",
        (task, device, operation)).fetchone()
    return row[0] if row else None


def continue_checkpoint(db, task, grant, operation, append):
    if not valid_scope(db, task, grant):
        raise PermissionError("此设备未获任务接续权限")
    if not isinstance(operation, str):
        raise ValueError("缺少操作标识")
    operation = str(UUID(operation))
    device = grant["device"]
    sequence = prior_sequence(db, task, device, operation)
    if sequence is None:
        cursor = db.execute("UPDATE replay_tasks SET state='finishing' WHERE id=? AND state='paused'", (task,))
        if cursor.rowcount != 1:
            return {"accepted": False}
        sequence = append(db, task, "恢复", {"checkpoint":"核对产物", "actor":"device",
                                          "device":device, "operation":operation})
    return {"accepted": True, "operation": operation, "sequence": sequence}
