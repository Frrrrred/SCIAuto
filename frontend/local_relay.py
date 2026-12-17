"""Durable first-send intents for clean chat handoffs."""
import hashlib
import json
import logging
import threading

import local_models
from workbench import memory_policy, turns
from workbench.project import Busy

TABLE="""CREATE TABLE IF NOT EXISTS relay_outbox(chat TEXT PRIMARY KEY REFERENCES chats(id),
actor TEXT,generation INTEGER,source_job TEXT,intent TEXT,send_key TEXT UNIQUE,fingerprint TEXT,
payload TEXT,state TEXT,job TEXT,reason TEXT)"""


def _memory_jobs(db,source,publication):
    if not turns.exists(db,"turn_memory_sources"):
        return []
    if not source and publication:
        row=db.execute("SELECT chat FROM jobs WHERE id=?",(publication,)).fetchone()
        source=row[0] if row else None
    rows=db.execute(f"""SELECT s.job FROM turn_memory_sources s WHERE s.job=? OR s.job IN (
        SELECT h.id FROM {turns.history_jobs(db)} h JOIN messages m ON m.job=h.id WHERE h.chat=?
    ) ORDER BY s.job""",(publication,source))
    return [row[0] for row in rows]


def reserve(db,lease,rec,model,options,policy):
    db.execute(TABLE)
    chat=rec["id"]
    intent=hashlib.sha256(("relay-v1/"+chat).encode()).hexdigest()[:32]
    payload=dict(chat=chat,model=model,options=options,prompt=rec["bootstrapPrompt"],
                 sha=rec["handoffSha256"],policy={**policy,"relayDepth":rec["relayDepth"]})
    if jobs := _memory_jobs(db,rec.get("sourceChat"),rec["publicationJob"]):
        payload["memoryJobs"]=jobs
    key,fp=local_models.submission(chat,intent,model,[payload["prompt"],options["effort"],options["mode"],[]])
    db.execute("INSERT INTO relay_outbox VALUES(?,?,?,?,?,?,?,?,?,NULL,NULL)",
               (chat,lease.sid,lease.generation,rec["publicationJob"],intent,key,fp,json.dumps(payload),"pending"))


def legacy_status(db,lease,chat):
    if not turns.exists(db,"clean_handoffs"):
        return None
    item=db.execute("""SELECT h.result,j.generation FROM clean_handoffs h JOIN chats c ON c.id=h.chat
        LEFT JOIN jobs j ON j.id=h.job WHERE h.chat=? AND c.actor=?""",(chat,lease.sid)).fetchone()
    if not item:
        return None
    saved=json.loads(item[0])
    manual = saved.get("requestedAuto") is False and saved.get("continuationStatus")=="manual"
    if ("requestedAuto" in saved and not manual) or not saved.get("bootstrapPrompt"):
        return None
    view=dict(legacy=True,generation=item[1],job=None,state="effect_unknown",reason="旧版交接缺少可核验的首次发送回执")
    if item[1] is not None and item[1]!=lease.generation:
        return dict(view,state="revoked",reason="来源任务授权代次已变化")
    if manual:
        jobs=db.execute("SELECT id,generation FROM jobs WHERE chat=? AND actor=? ORDER BY rowid",(chat,lease.sid)).fetchall()
        if not jobs:
            return None
        if any(r[1]!=lease.generation for r in jobs):
            return dict(view,state="revoked",reason="接手任务授权代次已变化")
        view["generation"]=lease.generation
    if (item[1] is None and not manual) or not all(turns.exists(db,t) for t in ("send_intents","conversation_turns")):
        return view
    matches=db.execute("""SELECT j.id,j.status FROM jobs j JOIN send_intents s ON s.job=j.id
        JOIN conversation_turns t ON t.job=j.id WHERE j.chat=? AND j.actor=? AND j.generation=? AND t.draft=?""",
        (chat,lease.sid,lease.generation,saved["bootstrapPrompt"])).fetchall()
    if len(matches)==1 and (not manual or matches[0][0]==jobs[0][0]):
        job,state=matches[0]
        return dict(view,job=job,state={"unknown":"effect_unknown","failed":"failed","stopped":"stopped"}.get(state,"accepted"),reason=state)
    return view


def status(db,lease,chat):
    if not turns.exists(db,"relay_outbox"):
        return legacy_status(db,lease,chat)
    row=db.execute("SELECT * FROM relay_outbox WHERE chat=? AND actor=?",(chat,lease.sid)).fetchone()
    if not row:
        return legacy_status(db,lease,chat)
    row=dict(row)
    if row["generation"]!=lease.generation:
        return dict(row,state="revoked",reason="所属授权已变化")
    sent=None
    if turns.exists(db,"send_intents"):
        sent=db.execute("SELECT s.fingerprint,j.id,j.chat,j.actor,j.generation,j.status,j.stopped FROM send_intents s JOIN jobs j ON j.id=s.job WHERE s.key=?",(row["send_key"],)).fetchone()
    if sent:
        if (sent["chat"],sent["actor"],sent["generation"],sent["fingerprint"])!=(chat,lease.sid,lease.generation,row["fingerprint"]):
            return dict(row,state="conflict",reason="发送标识与负载冲突")
        return dict(row,state={"unknown":"effect_unknown","stopped":"stopped","failed":"failed"}.get(sent["status"],"accepted"),
                    job=sent["id"],reason=sent["status"])
    if row["state"]=="pending" and row["source_job"]:
        src=db.execute("SELECT status,stopped FROM jobs WHERE id=? AND actor=? AND generation=?",(row["source_job"],lease.sid,lease.generation)).fetchone()
        if not src or src["stopped"] or src["status"]!="done":
            return dict(row,state="stopped",reason="来源任务取消或无法验证")
    return row


def reconcile(db,lease,chat):
    row=status(db,lease,chat)
    if row and not row.get("legacy"):
        db.execute("UPDATE relay_outbox SET state=?,reason=?,job=? WHERE chat=? AND (state IS NOT ? OR reason IS NOT ? OR job IS NOT ?)",
                   (row["state"],row["reason"],row["job"],chat,row["state"],row["reason"],row["job"]))
    return row


def verify_send(db,lease,chat,submission,payload):
    row=reconcile(db,lease,chat)
    if not row or row["state"]!="pending" or (row["send_key"],row["fingerprint"])!=submission or json.loads(row["payload"])!=payload:
        raise Busy("续作已受理、取消或负载已改变")
    return row


def check_memory(db,lease,chat,submission,payload,sources):
    row=verify_send(db,lease,chat,submission,payload)
    jobs=payload.get("memoryJobs")
    if jobs is None:
        # Legacy handoffs do not pin their contributors. Recheck their source chat.
        ref=None
        if turns.exists(db,"clean_handoffs"):
            ref=db.execute("SELECT source FROM clean_handoffs WHERE chat=?",(chat,)).fetchone()
        jobs=_memory_jobs(db,ref[0] if ref else None,row["source_job"])
    if memory_policy.collect_replay(db,lease,jobs,sources,require_receipts=True):
        return True
    db.execute("UPDATE relay_outbox SET state='stopped',reason=? WHERE chat=? AND state='pending'",
               ("交接包含仅限原轮次或已失效的记忆，请重新核对来源",chat))
    return False


def public(row):
    return dict(continuationStatus=row["state"],continuationJobId=row["job"],reason=row["reason"],
                autoContinued=row["state"]=="accepted") if row else {}


def unclaimed_publications(db,lease):
    if lease.role == "reader" or not turns.exists(db,"handoff_publications"):
        return []
    if "auto_spawn" not in {r[1] for r in db.execute("PRAGMA table_info(handoff_publications)")}:
        return []
    pending = """SELECT j.chat,j.id FROM jobs j JOIN handoff_publications p ON p.job=j.id
        WHERE j.actor=? AND j.generation=? AND j.status='done' AND NOT j.stopped
        AND p.status='published' AND p.auto_spawn=1"""
    if turns.exists(db,"clean_handoffs"):
        pending += " AND NOT EXISTS (SELECT 1 FROM clean_handoffs h WHERE h.source=j.chat AND h.job=j.id)"
    return list(db.execute(pending,(lease.sid,lease.generation)))


def cancel(db,lease,chat):
    row = reconcile(db,lease,chat)
    if not row or row["generation"] != lease.generation:
        raise PermissionError("找不到当前授权的续作意图")
    if row["state"]=="pending":
        db.execute("UPDATE relay_outbox SET state='stopped',reason='用户取消续作' WHERE chat=?",(chat,))
    return public(status(db,lease,chat))


def drain(lib,key,chat):
    import local_turns
    with lib.selected(key) as (p,lease,_),p.transaction(write=True) as db:
        p.authorize(db,lease,"write")
        row=reconcile(db,lease,chat)
    if not row or row["state"]!="pending" or not lib.endpoint or not lib.manager:
        return
    payload=json.loads(row["payload"])
    try:
        cat=lib.manager.catalogue(lib.endpoint)
        local_turns.send(lib,key,chat,local_models.version(cat),payload["model"],row["intent"],
                         payload["prompt"],payload["options"],[],relay=payload)
    except (OSError,RuntimeError,ValueError) as exc:
        logging.getLogger(__name__).info("Continuation %s: %s",chat,type(exc).__name__)
    finally:
        with lib.selected(key) as (p,lease,_),p.transaction(write=True) as db:
            p.authorize(db,lease,"write")
            final=reconcile(db,lease,chat)
        if final and hasattr(lib,"_publish_event"):
            lib._publish_event("handoff", project=key,chat=chat,payload=public(final))


def continue_first(lib,key,chat):
    """Manual clicks and automatic recovery share the original outbox intent."""
    from local_host_desktop import preferences
    from workbench import handoff_policy
    prefs = preferences(lib)
    with lib.selected(key) as (project,lease,jobs), project.transaction(write=True) as db:
        project.authorize(db,lease,"write")
        jobs._chat(db,lease,chat)
        if not turns.exists(db,"clean_handoffs"):
            raise ValueError("找不到原交接记录")
        entry=db.execute("SELECT result FROM clean_handoffs WHERE chat=?", (chat,)).fetchone()
        if not entry:
            raise ValueError("请选择原接手会话")
        rec=json.loads(entry[0])
        row=reconcile(db,lease,chat)
        if not row:
            if rec.get("continuationStatus")!="manual" or rec.get("requestedAuto") is not False:
                return dict(continuationStatus="blocked",reason=rec.get("reason") or "缺少可核验的首续作")
            model=db.execute("SELECT model FROM chats WHERE id=? AND actor=?",(chat,lease.sid)).fetchone()[0]
            if not model:
                raise ValueError("请先选择接手会话模型")
            reserve(db,lease,rec,model,turns.settings(db,chat,model),handoff_policy.effective(db,prefs,chat))
            row=reconcile(db,lease,chat)
        if row["state"]!="pending":
            return public(row)
    drain(lib,key,chat)
    with lib.selected(key) as (project,lease,jobs), project.transaction() as db:
        project.authorize(db,lease,"read")
        jobs._chat(db,lease,chat)
        return public(status(db,lease,chat))


def wake(lib,key,chat):
    def notify():
        import sqlite3
        try: drain(lib,key,chat)
        except (OSError,RuntimeError,ValueError,sqlite3.DatabaseError) as exc:
            logging.getLogger(__name__).info("Relay reopen deferred: %s",type(exc).__name__)
    threading.Thread(target=notify,name="sciauto-relay-"+chat[:8],daemon=True).start()
