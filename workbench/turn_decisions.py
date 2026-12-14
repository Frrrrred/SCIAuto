"""Persist a human decision with its originating reply, model and plan revision."""
from hashlib import sha256
import json

from . import session_plan, turns, tool_events
from .project import Busy

TABLE = """CREATE TABLE IF NOT EXISTS turn_decisions(
    job TEXT PRIMARY KEY REFERENCES jobs(id), call TEXT, kind TEXT, revision INTEGER,
    digest TEXT, payload TEXT, consumed TEXT REFERENCES jobs(id))"""


def publish(db, job, lease, chat, reply):
    if not reply.questions and not reply.plan_mode:
        return
    question = reply.questions[-1] if reply.questions else {}
    payload = {"final": reply.final, "question": question}
    raw = json.dumps(payload, ensure_ascii=False, sort_keys=True)
    rev = session_plan._read_raw_plan(db, lease, chat)["revision"]
    db.execute(TABLE)
    db.execute("INSERT INTO turn_decisions VALUES(?,?,?,?,?,?,NULL)",
               (job, question.get("callId", ""), "answer" if question else "proceed",
                rev, sha256(raw.encode()).hexdigest(), raw))


def current(db, lease, chat, model):
    if not turns.exists(db, "turn_decisions"):
        return None
    row = db.execute("""SELECT d.* FROM turn_decisions d JOIN jobs j ON j.id=d.job
        WHERE j.chat=? AND j.actor=? AND j.generation=? AND j.model=? AND j.status='done'
        AND d.consumed IS NULL AND j.rowid=(SELECT MAX(rowid) FROM jobs
            WHERE chat=j.chat AND actor=j.actor AND generation=j.generation AND status='done')""",
        (chat, lease.sid, lease.generation, model)).fetchone()
    if not row or row["revision"] != session_plan._read_raw_plan(db, lease, chat)["revision"]:
        return None
    question = json.loads(row["payload"])["question"]
    return dict(sourceJob=row["job"], callId=row["call"], kind=row["kind"], revision=row["revision"],
                digest=row["digest"], questions=question.get("questions", []))


def decision_reference(offered):
    return {k: offered[k] for k in ("sourceJob", "callId", "kind", "revision", "digest")}


def matches(offered, decision):
    return bool(offered) and isinstance(decision, dict) and all(
        k in decision and type(decision[k]) is type(value) and decision[k] == value
        for k, value in decision_reference(offered).items()
    )


def validate_answers(questions, answers):
    if not isinstance(questions, list) or not questions or not isinstance(answers, dict):
        raise ValueError("需要明确回答每个问题")
    ids = [q.get("id") for q in questions if isinstance(q, dict)]
    if (len(ids) != len(questions) or not all(isinstance(k, str) and k for k in ids)
            or len(set(ids)) != len(ids) or set(answers) != set(ids)):
        raise ValueError("需要明确回答每个问题")
    for q in questions:
        picked = answers[q["id"]]
        options = q.get("options")
        if (not isinstance(options, list) or not isinstance(picked, list) or not picked
                or not all(isinstance(v, str) and v in options for v in picked)
                or len(set(picked)) != len(picked)
                or q.get("isMultiSelect") is not True and len(picked) != 1):
            raise ValueError("答案不在本次问题的选项内")


def consume(db, task, decision):
    offered = current(db, task.lease, task.chat, task.model.id)
    if decision is None:
        if offered and offered["kind"] == "answer":
            raise Busy("请先回答本次结构化问题")
        return
    if not matches(offered, decision):
        raise Busy("人工决定已过期，请刷新会话")
    if offered["kind"] == "proceed":
        if task.turn["options"]["mode"] != "plan":
            raise Busy("当前会话已退出规划模式")
        options = {**task.turn["options"], "mode":"research"}
        turns.save(db, task.chat, task.model.id, options)
        task.turn["options"] = options
    else:
        answers = decision.get("answers")
        validate_answers(offered["questions"], answers)
        source = offered["sourceJob"]
        row = db.execute("SELECT payload FROM turn_decisions WHERE job=?", (source,)).fetchone()
        original = json.loads(row[0])["question"]["blocks"]
        value = json.dumps({"answers":answers}, ensure_ascii=False)
        result = {"type":"tool_result","tool_use_id":offered["callId"],"content":value}
        previous = db.execute("SELECT result FROM conversation_turns WHERE job=?", (source,)).fetchone()
        history = json.loads(previous[0] or "[]")
        history.append([{"role":"assistant","content":original},{"role":"user","content":[result]}])
        db.execute("UPDATE conversation_turns SET result=? WHERE job=?", (json.dumps(history,ensure_ascii=False),source))
        tool_events.finish(db,source,"result",value,offered["callId"])
    db.execute("UPDATE turn_decisions SET consumed=? WHERE job=? AND consumed IS NULL",
               (task.id,offered["sourceJob"]))
