"""Durable automation claims and cooperative cancellation, using the existing runs table."""
from __future__ import annotations

from contextlib import contextmanager
import json
import threading
import time
from uuid import uuid4

from .identity import current_process, definitely_exited


_ACTIVE = {}
_LOCK = threading.Lock()


class Cancelled(Exception):
    pass


class Control:
    def __init__(self, library, rule, stop_event, conn):
        self.library = library
        self.rule = rule
        self.run_id = "run_" + uuid4().hex[:12]
        self.cancel = threading.Event()
        self.stop_event = stop_event
        self.conn = conn
        self.guard = None
        self.workspace = None

    def check(self):
        closing = getattr(getattr(self.library, "live", None), "closing", None)
        if any(event is not None and event.is_set() for event in (self.cancel, self.stop_event, closing)):
            raise Cancelled()
        if self.guard:
            self.guard()

    def check_online(self):
        self.check()
        row = self.conn.execute("SELECT params_json, updated_at FROM automations WHERE id=? AND project_id=?",
                                (self.rule["id"], self.rule["projectId"])).fetchone()
        if not row or row["updated_at"] != self.rule["updatedAt"]:
            raise Cancelled()
        current = json.loads(row["params_json"])
        if current != self.rule["params"]:
            raise Cancelled()
        if self.rule["template"] != "literature_watch" and current.get("onlineVerify") is not True:
            raise Cancelled()


@contextmanager
def registered(control):
    with _LOCK:
        _ACTIVE[control.run_id] = control
    try:
        yield control
    finally:
        with _LOCK:
            _ACTIVE.pop(control.run_id, None)


def active(run_id):
    with _LOCK:
        return _ACTIVE.get(run_id)


def pool_items(library, projects):
    with _LOCK:
        controls = list(_ACTIVE.values())
    for control in controls:
        project = control.rule["projectId"]
        if control.library is not library or project not in projects:
            continue
        stopping = control.cancel.is_set()
        yield dict(id=control.run_id, project=project, label=control.rule["title"], kind="automation",
                   status="stopping" if stopping else "running", canStop=not stopping and projects[project][3] != "reader")


def _metrics(row):
    try:
        data = json.loads(row["metrics_json"])
        return data if isinstance(data, dict) else {}
    except (ValueError, TypeError):
        return {}


def begin(conn, control, scheduled):
    rule = control.rule
    previous = conn.execute("SELECT metrics_json FROM automation_runs WHERE automation_id=? "
                            "ORDER BY started_at DESC, rowid DESC LIMIT 1", (rule["id"],)).fetchone()
    failures = _metrics(previous).get("failureCount") if previous else 0
    meta = dict(owner=current_process(), scheduled=scheduled,
                failureCount=failures if type(failures) is int else 0,
                schedule=[rule["enabled"], rule["scheduleKind"], rule["intervalMinutes"], rule["nextRunAt"]])
    started = time.time()
    # finished_at is NOT NULL in existing libraries. Expose this sentinel as null only for live runs.
    conn.execute("""INSERT INTO automation_runs
        (id,automation_id,project_id,title,template,started_at,finished_at,duration_ms,status,summary,metrics_json,artifact_path)
        VALUES (?,?,?,?,?,?,0,0,'running','正在执行',?,'')""",
        (control.run_id, rule["id"], rule["projectId"], rule["title"], rule["template"], started, json.dumps(meta)))
    conn.commit()


def _next_run(meta, status, metrics, now):
    enabled, kind, interval, _ = meta["schedule"]
    failed = status in ("error", "interrupted")
    count = meta["failureCount"] + 1 if failed else 0
    metrics.update(scheduled=meta["scheduled"], failureCount=count)
    if not enabled or kind == "manual":
        return None
    if failed:
        # Each rule backs off independently from one minute to its normal interval (at most one hour).
        return now + min(interval * 60, 3600, 60 * 2 ** min(count - 1, 6))
    return now + interval * 60


def _alert(conn, row, status, summary, artifact, now):
    if status not in ("attention", "error", "interrupted"):
        return None
    severity = "action_required" if status == "attention" else "error"
    ident = "al_" + uuid4().hex[:12]
    conn.execute("""INSERT INTO automation_alerts
        (id,automation_id,run_id,project_id,severity,title,summary,artifact_path,created_at,resolved_at)
        VALUES (?,?,?,?,?,?,?,?,?,NULL)""",
        (ident, row["automation_id"], row["id"], row["project_id"], severity, row["title"], summary, artifact, now))
    return dict(id=ident, automationId=row["automation_id"], runId=row["id"], projectId=row["project_id"],
                severity=severity, title=row["title"], summary=summary, artifactPath=artifact, createdAt=now)


def finish(conn, row, outcome):
    """Caller holds BEGIN IMMEDIATE, including when recovering a previous process's abandoned claim."""
    status, summary, metrics, artifact = outcome
    if row["status"] == "stopping" and status != "interrupted":
        status, summary, metrics, artifact = "cancelled", "已停止本次巡检，未确认完整结果。", {}, ""
    meta = _metrics(row)
    now = time.time()
    next_run = _next_run(meta, status, metrics, now)
    enabled, kind, interval, previous = meta["schedule"]
    conn.execute("""UPDATE automations SET last_run_at=?, last_status=?, last_summary=?,
        run_count=run_count+1, updated_at=max(updated_at + 0.000001, ?), next_run_at=CASE WHEN enabled=? AND schedule_kind=?
        AND interval_minutes=? AND next_run_at IS ? THEN ? ELSE next_run_at END WHERE id=?""",
        (now, status, summary, now, int(enabled), kind, interval, previous, next_run, row["automation_id"]))
    if metrics["failureCount"]:
        current = conn.execute("SELECT next_run_at FROM automations WHERE id=?", (row["automation_id"],)).fetchone()
        metrics["retryAt"] = current[0] if current else None
    elapsed = max(0, round((now - row["started_at"]) * 1000))
    conn.execute("""UPDATE automation_runs SET finished_at=?, duration_ms=?, status=?, summary=?,
        metrics_json=?, artifact_path=? WHERE id=?""",
        (now, elapsed, status, summary, json.dumps(metrics, ensure_ascii=False), artifact, row["id"]))
    return _alert(conn, row, status, summary, artifact, now)


def recover(conn):
    """Do not interrupt another process's live or indeterminate claim."""
    rows = conn.execute("SELECT * FROM automation_runs WHERE status IN ('running','stopping')").fetchall()
    for row in rows:
        meta = _metrics(row)
        owner = meta.get("owner")
        if not isinstance(owner, list) or len(owner) != 2 or "schedule" not in meta:
            continue
        if tuple(owner) == current_process():
            abandoned = active(row["id"]) is None
        else:
            abandoned = definitely_exited(*owner)
        if abandoned:
            finish(conn, row, ("interrupted", "执行进程已退出，巡检结果未确认。", {}, ""))
