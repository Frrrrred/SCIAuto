"""Construct limited leases to exercise personal tools against expired or insufficient capabilities."""
from workbench.project import Lease, AccessDenied


def grant_fixture(project, owner, sid, role):
    with project.transaction(write=True) as db:
        project.authorize(db, owner, "manage")
        db.execute("""INSERT INTO grants VALUES(?,?,1) ON CONFLICT(sid)
                      DO UPDATE SET role=excluded.role,generation=generation+1""", (sid, role))


def lease_fixture(project, sid):
    with project.transaction() as db:
        row = db.execute("SELECT role,generation FROM grants WHERE sid=?", (sid,)).fetchone()
        if not row or row["role"] == "revoked":
            raise AccessDenied("fixture grant expired")
        lease = Lease(project.id, sid, row["role"], row["generation"])
        project._leases.add(lease)
        return lease


def expire_fixture(project, owner, sid):
    grant_fixture(project, owner, sid, "revoked")
    with project.transaction(write=True) as db:
        db.execute("UPDATE jobs SET stopped=1 WHERE actor=? AND status IN ('queued','armed','sent','unknown')",(sid,))
