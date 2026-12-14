"""Durable ordinary-turn tool events. Subscription reads never dispatch tools."""
import json
import time
from sciauto.sqlite_utils import table_exists
from . import event_log

TABLE = "conversation_tool_events"
SCOPE = "FROM conversation_tool_events e JOIN jobs j ON e.job=j.id WHERE j.chat=? AND j.actor=? AND j.generation=?"
PAGE_SIZE = 32


class UnconfirmedToolResult(ValueError):
    turn_failure = "tool_unknown"


def requested(db, job, call):
    db.execute("""CREATE TABLE IF NOT EXISTS conversation_tool_events(
        seq INTEGER PRIMARY KEY, job TEXT NOT NULL REFERENCES jobs(id), callId TEXT NOT NULL,
        tool TEXT NOT NULL, kind TEXT NOT NULL, value TEXT NOT NULL,
        terminal INTEGER NOT NULL, UNIQUE(job,callId,terminal))""")
    inserted = db.execute("""INSERT INTO conversation_tool_events(job,callId,tool,kind,value,terminal)
                             VALUES(?,?,?,'request',?,0) ON CONFLICT(job,callId,terminal) DO NOTHING""",
                          (job, call["id"], call["name"], json.dumps(call["input"], ensure_ascii=False)))
    if not inserted.rowcount:
        raise PermissionError("此调用标识已登记，不能再次执行")
    db.execute("CREATE TABLE IF NOT EXISTS tool_timings(job TEXT, callId TEXT, started REAL, finished REAL, PRIMARY KEY(job,callId))")
    db.execute("INSERT INTO tool_timings(job,callId,started) VALUES(?,?,?)", (job,call["id"],time.time()))
    event_log.append_event(
        db,
        run_id=str(job),
        actor="host",
        kind="tool_call",
        origin="host",
        payload={"callId": call["id"], "tool": call["name"], "input": call["input"]},
        coalesce_window_ms=0,
    )


def finish(db, job, kind, value, call_id=None):
    if not table_exists(db, TABLE):
        return
    if kind=="result":
        try:result=json.loads(value)
        except (TypeError,ValueError):result=None
        if isinstance(result,dict) and (result.get("ok") is False or result.get("isError") is True):
            kind="error"
    rows = db.execute("""INSERT INTO conversation_tool_events(job,callId,tool,kind,value,terminal)
                  SELECT job,callId,tool,?,?,1 FROM conversation_tool_events e
                  WHERE job=? AND terminal=0 AND (? IS NULL OR callId=?)
                  ON CONFLICT(job,callId,terminal) DO NOTHING RETURNING callId,tool""",
                  (kind, value, job, call_id, call_id)).fetchall()
    for identity, tool in rows:
        elapsed = None
        if table_exists(db, "tool_timings"):
            timing = db.execute("UPDATE tool_timings SET finished=? WHERE job=? AND callId=? RETURNING finished-started",
                                (time.time(), job, identity)).fetchone()
            if timing:
                elapsed = max(0, round(timing[0] * 1000))
        event_log.append_event(db, run_id=str(job), actor="host", kind="tool_result", origin="host",
                               payload={"callId": identity, "tool": tool, "resultKind": kind,
                                        "elapsedMs": elapsed, "artifacts": artifacts(value), "value": str(value)[:4000]},
                               coalesce_window_ms=0)


def artifacts(value):
    try:
        result = json.loads(value)
    except (ValueError, TypeError):
        return []
    if not isinstance(result, dict):
        return []
    references = result.get("artifacts", [])
    refs = list(references) if isinstance(references, list) else []
    change=result.get("change")
    if isinstance(change,dict) and change.get("id") and change.get("path"):
        refs.append({k:change[k] for k in ("id","path","oldsha","newsha") if k in change})
    return refs + [result[k] for k in ("artifactId", "artifactPath", "caseDir") if isinstance(result.get(k), str)]


def failed(db, job, status, error):
    if isinstance(error, UnconfirmedToolResult):
        status = "unknown"
    messages = {"unknown":"工具执行结果未确认。", "stopped":"本次工具操作已停止。"}
    detail = str(error)
    public = {"附件未选择或存在重名", "工具或参数不在授权范围", "本次工具操作未获授权",
              "模型请求了本次任务未提供的工具", "工具授权已撤回或拒绝", "无权读取此版本或版本不存在",
              "请先打开此版本再反馈", "不能向此会话交付产物"}
    value = detail if detail in public else messages.get(status, "工具执行失败，请核对参数和所选文件。")
    finish(db, job, "unknown" if status == "unknown" else "error", value)


def head(db, lease, chat):
    if not table_exists(db, TABLE):
        return 0
    return db.execute("SELECT coalesce(max(e.seq),0) "+SCOPE, (chat, lease.sid, lease.generation)).fetchone()[0]


def page(db, lease, chat, after):
    if type(after) is not int or not 0 <= after < 2**63:
        raise ValueError("工具事件游标无效")
    if not table_exists(db, TABLE):
        return []
    query = "SELECT e.seq,e.job,e.callId,e.tool,e.kind,e.value "+SCOPE+" AND e.seq>? ORDER BY e.seq LIMIT ?"
    rows = [dict(row) for row in db.execute(query,(chat, lease.sid, lease.generation, after, PAGE_SIZE))]
    has_clock = table_exists(db, "tool_timings")
    for row in rows:
        timing = db.execute("SELECT finished-started FROM tool_timings WHERE job=? AND callId=?",
                            (row["job"],row["callId"])).fetchone() if has_clock and row["kind"] != "request" else None
        row["elapsedMs"] = max(0,round(timing[0]*1000)) if timing and timing[0] is not None else None
        row["artifacts"] = artifacts(row["value"]) if row["kind"] != "request" else []
    return rows
