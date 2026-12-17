"""Grant-bound, set-based pending actions shared by the sidebar and Mission Control."""
from contextlib import closing
import json
import os
from pathlib import Path
import sqlite3
from time import time

from . import turns
from .event_log import is_reparse_or_link


def _scope(lease, chat_ids):
    wanted = None if chat_ids is None else set(chat_ids)
    args = [lease.sid, lease.generation]
    # A small projection can skip unrelated rows. Large scopes stay below SQLite's
    # variable limit, with the visible set checked before any payload is decoded.
    if wanted is None or len(wanted) > 256:
        return wanted, "", args
    args.extend(wanted)
    return wanted, " AND c.id IN (" + ",".join("?" for _ in wanted) + ")", args


def pending_requests(db, lease, chat_ids=None):
    if not turns.exists(db, "tool_requests"):
        return {}
    wanted, scope, args = _scope(lease, chat_ids)
    rows = db.execute(f"""SELECT r.chat,r.id,r.tool,r.revision,r.job,r.expires,r.status
        FROM tool_requests r JOIN chats c ON c.id=r.chat AND c.actor=r.actor
        WHERE r.actor=? AND r.generation=? AND r.status='pending' {scope}
            AND r.expires>? ORDER BY r.rowid DESC""", [*args, time()])
    pending = {}
    for row in rows:
        if wanted is None or row["chat"] in wanted:
            pending.setdefault(row["chat"], []).append(dict(row))
    return pending


def _decision_rows(db, lease, chat_ids):
    wanted, scope, args = _scope(lease, chat_ids)
    plan_join, revision = "", "0"
    if turns.exists(db, "session_plans"):
        plan_join = "LEFT JOIN session_plans p ON p.chat=j.chat AND p.actor=j.actor AND p.generation=j.generation"
        revision = "coalesce(p.revision,0)"
    options_join, options = "", "NULL"
    if turns.exists(db, "chat_options"):
        options_join = "LEFT JOIN chat_options o ON o.chat=j.chat AND o.model=j.model"
        options = "o.options"
    # Match turn_decisions.current: choose the latest completed reply *before*
    # testing its model, offer, consumption and current plan revision.
    rows = db.execute(f"""WITH latest AS (
        SELECT max(j.rowid) AS n FROM jobs j JOIN chats c ON c.id=j.chat AND c.actor=j.actor
        WHERE j.actor=? AND j.generation=? AND j.status='done' {scope} GROUP BY j.chat)
        SELECT j.chat, d.job, d.call, d.kind, d.revision, d.digest, d.payload, {options} AS options
        FROM latest l JOIN jobs j ON j.rowid=l.n JOIN chats c ON c.id=j.chat AND c.model=j.model
        JOIN turn_decisions d ON d.job=j.id {plan_join} {options_join}
        WHERE d.consumed IS NULL AND d.revision={revision}""", args)
    return (row for row in rows if wanted is None or row["chat"] in wanted)


def _decision(row):
    if row["kind"] == "proceed" and json.loads(row["options"] or "{}").get("mode") != "plan":
        return None
    question = json.loads(row["payload"])["question"]
    return dict(sourceJob=row["job"], callId=row["call"], kind=row["kind"],
                revision=row["revision"], digest=row["digest"], questions=question.get("questions", []))


def pending_decisions(db, lease, chat_ids=None, *, faults=None):
    if not turns.exists(db, "turn_decisions"):
        return {}
    result = {}
    for row in _decision_rows(db, lease, chat_ids):
        try:
            if decision := _decision(row):
                result[row["chat"]] = decision
        except (ValueError, TypeError, KeyError, AttributeError):
            if faults is None:
                raise
            faults.add(row["chat"])
    return result


def context_samples(db, lease, chat_ids, faults):
    if not turns.exists(db, "context_samples"):
        return {}
    no_target = ""
    if turns.exists(db, "clean_handoffs"):
        no_target = "AND NOT EXISTS (SELECT 1 FROM clean_handoffs t WHERE t.source=c.id AND t.chat!='')"
    rows = db.execute(f"""WITH latest AS (
        SELECT max(rowid) AS n FROM jobs WHERE actor=? AND generation=? GROUP BY chat)
        SELECT c.id, c.model, s.stats FROM latest l JOIN jobs j ON j.rowid=l.n
        JOIN chats c ON c.id=j.chat AND c.actor=j.actor
        JOIN context_samples s ON s.job=j.id AND s.actor=j.actor AND s.generation=j.generation AND s.chat=c.id
        WHERE 1 {no_target}""", (lease.sid, lease.generation))
    samples = {}
    for chat, model, raw in rows:
        if chat not in chat_ids:
            continue
        try:
            sample = json.loads(raw)
            if sample.get("model") == model:
                samples[chat] = sample
        except (ValueError, TypeError, AttributeError):
            faults.add(chat)
    return samples


def recent_messages(db, chat_ids):
    """Keep a six-message tail and the real total for the display window only."""
    if not chat_ids:
        return {}
    rows = db.execute(f"""WITH visible AS (
        SELECT j.chat, m.n, row_number() OVER (PARTITION BY j.chat ORDER BY m.n DESC) AS pos,
               count(*) OVER (PARTITION BY j.chat) AS total
        FROM messages m JOIN {turns.history_jobs(db)} j ON j.id=m.job
        WHERE j.chat IN (SELECT value FROM json_each(?)))
        SELECT v.chat, v.total, substr(m.text,1,256) FROM visible v JOIN messages m ON m.n=v.n
        WHERE pos<=6 ORDER BY v.n""", (json.dumps(list(chat_ids)),))
    result = {}
    for chat, total, text in rows:
        result.setdefault(chat, dict(messageCount=total, messages=[]))["messages"].append(dict(content=text))
    return result


def automation_summary(root, project_ids):
    """Do not initialize the scheduler database, recover jobs or apply the panel's 40-row limit."""
    path = Path(root) / ".sciauto-control" / "automations.sqlite3"
    if not project_ids or not os.path.lexists(path):
        return [], {}
    if is_reparse_or_link(path.parent) or is_reparse_or_link(path) or path.stat().st_nlink != 1:
        raise PermissionError("定时巡检记录不可核对")
    ids = (json.dumps(list(project_ids)),)
    scope = "project_id IN (SELECT value FROM json_each(?))"
    with closing(sqlite3.connect(path.as_uri() + "?mode=ro", uri=True, timeout=.5)) as db:
        db.row_factory = sqlite3.Row
        db.execute("PRAGMA trusted_schema=OFF")
        db.execute("BEGIN")
        rows = db.execute(f"""SELECT id, project_id AS projectId, run_id AS runId,
            severity, title, summary, artifact_path AS artifactPath, created_at AS createdAt
            FROM automation_alerts WHERE resolved_at IS NULL AND {scope}
            ORDER BY created_at DESC, rowid DESC""", ids).fetchall()
        enabled = dict(db.execute(f"SELECT project_id, count(*) FROM automations WHERE enabled=1 AND {scope} "
                                  "GROUP BY project_id", ids))
    return [dict(row) for row in rows], enabled
