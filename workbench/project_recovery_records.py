"""Version identities and scope changes shared by the experiment store and offline recovery."""
import json

from sciauto.json_codec import strict_loads
from .dag_receipts import digest


def scope_key(lease, chat):
    return digest(["experiment.v1", lease.project, lease.sid, lease.generation, chat])


def identity(scope, snapshot):
    # Deduplicate observations, not just workflow revisions. Files can change independently.
    return digest([scope, snapshot])


def decode(row, scope):
    data = strict_loads(row["body"])
    snap = data["snapshot"]
    identifier = identity(scope, snap)
    if (row["id"] != identifier or row["fingerprint"] != snap["fingerprint"] or
            digest([identifier, data]) != row["checksum"]):
        raise ValueError("invalid experiment version")
    return dict(data, id=identifier)


def _relink(record, old_scope, previous, mapped):
    prior = record["duplicateOf"]
    if prior is None:
        return
    scope, fingerprint = previous[prior]
    if scope != old_scope or not fingerprint or fingerprint != record["snapshot"]["fingerprint"]:
        raise ValueError("实验版本来源不匹配。")
    record["duplicateOf"] = mapped[prior]


def remap(db, lease, replacement=None):
    """Validate the complete ordered history and remap only on an unpublished copy."""
    if not db.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='experiment_versions'").fetchone():
        return {}
    scopes = {scope_key(lease, row["id"]):row["id"] for row in db.execute("SELECT id FROM chats")}
    mapped, previous = {}, {}
    order = [r[0] for r in db.execute("SELECT rowid FROM experiment_versions ORDER BY rowid")]
    for last in order:
        row = db.execute("""SELECT id,scope,fingerprint,checksum,
                         CASE WHEN length(CAST(body AS BLOB)) <= 1048576 THEN body END AS body
                         FROM experiment_versions WHERE rowid=?""", (last,)).fetchone()
        chat = scopes[row["scope"]]
        record = decode(row, row["scope"])
        old = record.pop("id")
        _relink(record, row["scope"], previous, mapped)
        previous[old] = (row["scope"], row["fingerprint"])
        if replacement is not None:
            scope = scope_key(replacement, chat)
            mapped[old] = identity(scope, record["snapshot"])
            body = json.dumps(record, ensure_ascii=False, allow_nan=False, separators=(",", ":"))
            db.execute("UPDATE experiment_versions SET id=?,scope=?,body=?,checksum=? WHERE rowid=?",
                       (mapped[old], scope, body, digest([mapped[old], record]), last))
        else:
            mapped[old] = old
    return mapped
