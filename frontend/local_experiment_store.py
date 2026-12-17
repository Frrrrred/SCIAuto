"""Append-only observations in the existing project database. Reads never create tables."""
import json
from datetime import datetime, timezone

from sciauto.contracts import DomainError
from sciauto.json_codec import strict_loads
from workbench.dag_receipts import digest


PAGE = 20
MAX_BYTES = 1 << 20
_SELECT = f"""SELECT id, fingerprint, checksum,
             CASE WHEN length(CAST(body AS BLOB)) <= {MAX_BYTES} THEN body END AS body
             FROM experiment_versions WHERE scope=?"""


def scope_key(lease, chat):
    return digest(["experiment.v1", lease.project, lease.sid, lease.generation, chat])


def _identity(scope, snapshot):
    # A checkpoint can outlive its files. Deduplicate identical observations,
    # preserving both evidence loss and recovery instead of rewriting history.
    return digest([scope, snapshot])


def _present(db):
    return db.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='experiment_versions'").fetchone()


def _decode(row, scope):
    data = strict_loads(row["body"])
    snap = data["snapshot"]
    identity = _identity(scope, snap)
    if (row["id"] != identity or row["fingerprint"] != snap["fingerprint"] or
            digest([identity, data]) != row["checksum"]):
        raise ValueError("invalid experiment version")
    return dict(data, id=identity)


def summary(record):
    snap = record["snapshot"]
    item = {key: record[key] for key in ("id", "createdAt", "label", "duplicateOf")}
    item.update({key: snap[key] for key in ("workflowId", "workflowRevision", "status", "reason", "reusable")})
    return dict(item, nodeCount=len(snap["nodes"]), outputCount=sum(len(n["outputs"]) for n in snap["nodes"]))


def page(db, scope, offset):
    reply = dict(items=[], total=0, offset=offset, limit=PAGE)
    if _present(db):
        reply["total"] = db.execute("SELECT COUNT(*) FROM experiment_versions WHERE scope=?", (scope,)).fetchone()[0]
        rows = db.execute(_SELECT+" ORDER BY rowid DESC LIMIT ? OFFSET ?", (scope, PAGE, offset))
        reply["items"] = [summary(_decode(row, scope)) for row in rows]
    return reply


def get(db, scope, identity):
    if _present(db):
        row = db.execute(_SELECT+" AND id=?", (scope, identity)).fetchone()
        if row:
            return _decode(row, scope)
    raise DomainError("experiment_missing", "当前会话中找不到此版本，请刷新列表。", http_status=404)


def _duplicate(db, scope, fingerprint):
    if fingerprint:
        row = db.execute(_SELECT+" AND fingerprint=? ORDER BY rowid LIMIT 1", (scope, fingerprint)).fetchone()
        if row:
            return _decode(row, scope)["id"]


def append(db, scope, label, snapshot):
    db.execute("""CREATE TABLE IF NOT EXISTS experiment_versions(
               id TEXT PRIMARY KEY, scope TEXT NOT NULL, fingerprint TEXT,
               body TEXT NOT NULL, checksum TEXT NOT NULL)""")
    db.execute("CREATE INDEX IF NOT EXISTS experiment_history ON experiment_versions(scope)")
    db.execute("CREATE INDEX IF NOT EXISTS experiment_recipe ON experiment_versions(scope,fingerprint)")
    identity = _identity(scope, snapshot)
    previous = db.execute(_SELECT+" AND id=?", (scope, identity)).fetchone()
    if previous:
        return dict(item=summary(_decode(previous, scope)), existing=True)
    fingerprint = snapshot["fingerprint"]
    record = dict(label=label, createdAt=datetime.now(timezone.utc).isoformat(), snapshot=snapshot,
                  duplicateOf=_duplicate(db, scope, fingerprint))
    body = json.dumps(record, ensure_ascii=False, allow_nan=False, separators=(",", ":"))
    if len(body.encode()) > MAX_BYTES:
        raise DomainError("experiment_size", "版本证据超出 1 MiB，未保存。请拆分流程。", http_status=422)
    db.execute("INSERT INTO experiment_versions(id,scope,fingerprint,body,checksum) VALUES(?,?,?,?,?)",
               (identity, scope, fingerprint, body, digest([identity, record])))
    return dict(item=summary(dict(record, id=identity)), existing=False)
