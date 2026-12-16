"""Approval for ordinary and research-mode model tool calls."""
from contextlib import nullcontext
from pathlib import Path
from time import sleep
from .event_log import host_db_tx_scope
from . import tool_permissions as permits
from . import tool_events, slurm_observations


class DiagnosticRequest(dict):
    """Host-owned one-shot action. Ordinary model JSON cannot opt out of job cancellation."""
    action = "sciauto-host-diagnostic"
    tool = "sciauto_delegate_subagent"

    def __init__(self, spec):
        super().__init__(id=self.action, name=self.tool, input=spec)
        # Per-request identity, never serialized into tool arguments or model JSON.
        self.receipt = object()


def _optional_diagnostic(call):
    host = isinstance(call, DiagnosticRequest)
    if host != (call["id"] == DiagnosticRequest.action) or (host and call["name"] != DiagnosticRequest.tool):
        raise permits.ToolDenied("诊断审批标识仅供宿主使用")
    return host


def _trusted_host_consent(task) -> tuple[str, tuple[str, ...], tuple[str, ...]]:
    """Read human consent and registered Slurm job IDs ONLY from host-controlled task attributes."""
    src = getattr(task, "host_consent_source", None)
    targets = getattr(task, "host_named_targets", None)
    slurm_ids = getattr(task, "allowed_slurm_job_ids", None)
    clean_src = str(src or "none") if isinstance(src, str) else "none"
    clean_targets = tuple(str(x) for x in targets) if isinstance(targets, (list, tuple, set, frozenset)) else ()
    clean_slurm = tuple(str(x) for x in slurm_ids) if isinstance(slurm_ids, (list, tuple, set, frozenset)) else ()
    return clean_src, clean_targets, clean_slurm


def once(jobs, task, call):
    diagnostic = _optional_diagnostic(call)
    who = permits.scope(task.chat, task.lease)
    jobs.live.check()
    raw_path = getattr(jobs.project, "path", None)
    proj_root = raw_path if isinstance(raw_path, (str, Path)) else None
    consent_src, named_targets, slurm_ids = _trusted_host_consent(task)

    with jobs.project.transaction(write=False) as db:
        jobs._check(db, task)
        run_ids = permits.session_run_ids(db,task.chat,task.lease,task.id)
        pref = permits.policy(db, who, call["name"])

    route=slurm_observations.cancel_route(proj_root,task.chat,task.lease,call["name"],call.get("input"))
    if route:
        slurm_ids=(route["job"],)
    cascade = permits.evaluate_permission_cascade(
        workspace_path=proj_root, tool_name=call["name"], args=call.get("input"),
        active_run_ids=run_ids, static_mode=pref["mode"], consent_source=consent_src,
        named_targets=named_targets, allowed_slurm_job_ids=slurm_ids,
    )

    deny_reason = None
    needs_hard_recheck = False
    db_target = getattr(jobs.project, "db", None)
    # Only wrap with `:memory:` `host_db_tx_scope` when `db_target is None`; when `db_target` is a real `Project.db`,
    # `Project.transaction(write=True)` enters `host_db_tx_scope(self.db)` INSIDE `host_control_write_scope(self.db)` (`A2 P2-1`)!
    mem_scope_1 = host_db_tx_scope(":memory:") if db_target is None else nullcontext()
    with mem_scope_1, jobs.project.transaction(write=True) as db:
        jobs._check(db, task)
        row = permits.request(db, who, task.id, call["id"], call["name"], call["input"])
        if cascade["decision"] == "deny":
            if row["status"] != "denied":
                new_rev = int(row["revision"]) + 1
                db.execute("UPDATE tool_requests SET status='denied',revision=? WHERE id=?", (new_rev, row["id"]))
                permits._patch_request_row(db_target or db, str(row["id"]), status="denied", revision=new_rev)
            deny_reason = cascade["reason"]
            status = "denied"
        elif diagnostic or cascade["decision"] == "ask":
            if row["status"] == "allowed" and int(row["revision"]) == 0:
                # Only downgrade the initial auto-generated request; preserve human answer(..., 'allow') where revision >= 1!
                db.execute("UPDATE tool_requests SET status='pending',revision=1 WHERE id=?", (row["id"],))
                permits._patch_request_row(db_target or db, str(row["id"]), status="pending", revision=1)
                status = "pending"
            elif row["status"] == "allowed" and int(row["revision"]) > 0:
                needs_hard_recheck = True
                status = "allowed"
            else:
                status = row["status"]
        else:
            if cascade["tier"] == "OWNERSHIP_ALLOW" and row["status"] == "pending":
                row = permits.answer(db, who, row["id"], "allow", row["revision"])
            if row["status"] == "allowed":
                permits.start(db, who, row["id"])
            status = row["status"]

    if needs_hard_recheck:
        recheck = permits.evaluate_permission_cascade(
            workspace_path=proj_root,
            tool_name=call["name"],
            args=call.get("input"),
            active_run_ids=run_ids,
            static_mode=pref["mode"],
            consent_source=consent_src,
            named_targets=named_targets,
            allowed_slurm_job_ids=slurm_ids,
        )
        mem_scope_2 = host_db_tx_scope(":memory:") if db_target is None else nullcontext()
        with mem_scope_2, jobs.project.transaction(write=True) as db:
            jobs._check(db, task)
            if recheck["tier"] == "HARD_DENY":
                row = permits.request(db, who, task.id, call["id"], call["name"], call["input"])
                new_rev = int(row["revision"]) + 1
                db.execute("UPDATE tool_requests SET status='denied',revision=? WHERE id=?", (new_rev, row["id"]))
                permits._patch_request_row(db_target or db, str(row["id"]), status="denied", revision=new_rev)
                deny_reason = recheck["reason"]
                status = "denied"
            else:
                row = permits.request(db, who, task.id, call["id"], call["name"], call["input"])
                if row["status"] == "allowed":
                    permits.start(db, who, row["id"])
                status = row["status"]

    if deny_reason and not diagnostic:
        raise permits.ToolDenied(deny_reason)
    return status


def wait(jobs, task, call, body):
    from .turns import LiveReplies
    diagnostic = _optional_diagnostic(call)
    with jobs.project.transaction(write=True) as db:
        jobs._check(db, task)
        tool_events.requested(db, task.id, call)
    if not any(s["name"] == call["name"] for s in body.get("tools", [])):
        raise permits.ToolDenied("模型请求了本次任务未提供的工具")
    status = once(jobs,task,call)
    if status == "pending":
        # Only advertise an approval after the pending row has committed.
        LiveReplies.tool_status(task.id, call, "waiting")
        try:
            while status == "pending":
                sleep(.15)
                status = once(jobs,task,call)
        finally:
            if status != "allowed":
                LiveReplies.tool_status(task.id, call, "failed")
    if diagnostic and status in ("denied", "expired"):
        with jobs.project.transaction(write=True) as db:
            jobs._check(db, task)
            if status == "expired":
                # effective() computes expiration without persisting it. Otherwise
                # settling the main task would mark the unanswered request done.
                scope = permits.scope(task.chat, task.lease)
                key = permits.request_key(scope, task.id, call["id"])
                changed = db.execute("UPDATE tool_requests SET status='expired' WHERE id=? AND status='pending'", (key,))
                if changed.rowcount:
                    permits._patch_request_row(db, key, status="expired")
            tool_events.finish(db, task.id, "result", "未获准执行可选诊断，继续主任务。", call["id"])
        return False
    if status != "allowed":
        raise permits.ToolDenied("本次工具操作未获授权")
    LiveReplies.tool_status(task.id, call, "running")
    if diagnostic:
        return call.receipt


def validate(db,job):
    if not permits.exists(db,permits.REQUEST):return
    denied = db.execute("""SELECT id,chat,actor,generation,tool,status FROM tool_requests
                         WHERE job=? AND status IN ('revoked','denied','expired','stopped')""", (job,))
    for key, chat, actor, generation, tool, status in denied:
        if (status in ("denied", "expired") and tool == DiagnosticRequest.tool and
                key == permits.request_key((chat, actor, generation), job, DiagnosticRequest.action)):
            continue
        raise permits.ToolDenied("工具授权已撤回或拒绝")


def settle(db,job,status):
    if permits.exists(db,permits.REQUEST):
        ids=[str(r[0]) for r in db.execute("SELECT id FROM tool_requests WHERE job=? AND status IN ('pending','allowed','running')",(job,)).fetchall()]
        db.execute("UPDATE tool_requests SET status=? WHERE job=? AND status IN ('pending','allowed','running')",(status,job))
        for k in ids:
            permits._patch_request_row(db, k, status=status)
