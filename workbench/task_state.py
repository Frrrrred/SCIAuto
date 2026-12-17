"""Read-only display state for a chat's own latest job, independent of selection."""
import json

from . import mission_pending, turns


_LABELS = {
    "idle": "空闲", "queued": "排队中", "running": "运行中", "stopping": "正在停止",
    "stopped": "已停止", "cancelled": "已取消", "failed": "执行失败",
    "unknown": "状态待核对", "awaiting_human": "待处理", "done": "上轮已完成",
}
_RAW = {**{name:name for name in _LABELS}, "armed":"running", "sent":"running", "canceled":"cancelled"}


def _state(status,job=None,raw=None,label=None):
    return dict(status=status,label=label or _LABELS[status],job=job,raw=raw,
                running=status=="running",needsAttention=status in ("unknown","awaiting_human","failed"))


def _job_state(row,committed):
    raw = row["status"]
    status = _RAW.get(raw,"unknown") if raw is not None else "idle"
    if status in ("running","queued") and row["stopped"]:
        status = "stopping"
    if status=="done" and row["job"] not in committed:
        status = "unknown"
    return _state(status,row["job"],raw)


def _approval(state,label):
    if state["status"] in ("stopping","unknown"):
        return state
    return _state("awaiting_human",state.get("job"),state.get("raw"),label)


def _project(row,committed,requests,decision,fault):
    if row["previous_grant"]:
        return dict(_state("unknown",raw="unknown",label="旧授权任务待核对"),reason="previous_grant")
    state = _job_state(row,committed)
    if fault:
        return _state("unknown",row["job"],row["status"],"审批状态待核对")
    if requests:
        return _approval(state,"待审批")
    if decision and decision["kind"]=="answer":
        return _approval(state,"待答复")
    if decision and state["status"] not in ("running","queued"):
        return _approval(state,"待审批")
    return state


def _latest(db,lease,chat_ids):
    """Choose one job per visible chat. Unresolved requests outrank terminal history."""
    scope = "" if chat_ids is None else " AND c.id IN (SELECT value FROM json_each(:ids))"
    rewind = ""
    if turns.exists(db,"rewound_jobs"):
        rewind = "AND NOT EXISTS(SELECT 1 FROM rewound_jobs r WHERE r.chat=j.chat AND r.job=j.id)"
    # Enqueue is blocked across grants. Expose that fact without granting control or revealing old ids.
    return db.execute(f"""WITH heads AS (
        SELECT j.chat, coalesce(max(CASE WHEN j.generation<>:generation THEN j.rowid END),
               max(CASE WHEN j.status='unknown' THEN j.rowid END),
               max(CASE WHEN j.status IN ('queued','armed','sent') THEN j.rowid END),max(j.rowid)) AS n
        FROM jobs j JOIN chats c ON c.id=j.chat AND c.actor=j.actor
        WHERE j.actor=:sid {scope} AND (j.status IN ('queued','armed','sent','unknown')
           OR (j.generation=:generation {rewind})) GROUP BY j.chat
    )
    SELECT c.id AS chat,CASE WHEN j.generation=:generation THEN j.id END AS job,
           CASE WHEN j.generation=:generation THEN j.status END AS status,j.stopped,
           j.generation<>:generation AS previous_grant
    FROM chats c LEFT JOIN heads h ON h.chat=c.id LEFT JOIN jobs j ON j.rowid=h.n
    WHERE c.actor=:sid {scope}""",
    dict(sid=lease.sid,generation=lease.generation,ids=json.dumps(list(chat_ids or ())))).fetchall()


def _committed(db,rows):
    # Skip the unindexed messages table entirely on hot polling paths.
    jobs = [row["job"] for row in rows if row["status"]=="done"]
    if not jobs:
        return set()
    replies = db.execute("""SELECT job FROM messages WHERE job IN (SELECT value FROM json_each(?))
        GROUP BY job HAVING max(role='user') AND max(role='assistant')""",(json.dumps(jobs),))
    return {row[0] for row in replies}


def by_chat(db,lease,chat_ids=None,*,requests=None,decisions=None,faults=None):
    """Project many chats from the same database snapshot and grant as their pending actions."""
    wanted = set(chat_ids) if chat_ids is not None else None
    if wanted is not None and not wanted:
        return {}
    if faults is None:
        faults = set()
    if requests is None:
        requests = mission_pending.pending_requests(db,lease,wanted)
    if decisions is None:
        decisions = mission_pending.pending_decisions(db,lease,wanted,faults=faults)
    rows = _latest(db,lease,wanted)
    committed = _committed(db,rows)
    return {row["chat"]:_project(row,committed,requests.get(row["chat"]),decisions.get(row["chat"]),row["chat"] in faults)
            for row in rows}


def for_conversation(conv,pending=False):
    """Adapt older snapshots without interpreting unknown values as activity."""
    state = conv.get("taskState")
    if not state:
        active = conv.get("active")
        raw = "running" if active in (1,True) else active
        status = _RAW.get(raw,"unknown") if raw else "idle"
        state = _state(status,conv.get("stopId") or conv.get("unconfirmedJob"),raw)
    if pending and state.get("status")!="awaiting_human":
        return _approval(state,"待处理")
    return state
