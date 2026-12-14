"""The effective relay policy is frozen into each submitted turn."""
import hashlib
import json
import os
from . import turns
from .project import Busy


MIN_SOFT_PCT, MAX_SOFT_PCT, MAX_HARD_PCT = 50, 92, 97


def check_watermarks(values):
    soft, hard = values["softWatermarkPct"], values["hardWatermarkPct"]
    if not (type(soft) is int and type(hard) is int and MIN_SOFT_PCT <= soft <= MAX_SOFT_PCT
            and soft < hard <= MAX_HARD_PCT):
        raise ValueError(f"自动整理阈值须为 {MIN_SOFT_PCT} 至 {MAX_SOFT_PCT} 的整数，"
                         f"交接阈值须为更大的整数，最高 {MAX_HARD_PCT}%")


def effective(db,prefs,chat=None):
    from .process_handoff import resolve_watermarks
    prefs=prefs or {}
    fresh=bool(turns.exists(db,"handoff_project_defaults"))
    personal=prefs.get("explicitAutoHandoff",prefs.get("version") is not None)
    configured=bool(prefs.get("autoHandoff")) if personal else fresh or os.environ.get("SCIAUTO_AUTO_HANDOFF")=="1"
    soft,hard=resolve_watermarks(None,prefs)
    body=dict(autoHandoff=configured,softWatermarkPct=round(soft*100),hardWatermarkPct=round(hard*100),
              maxRelayDepth=3,source="personal" if personal else ("new_project" if fresh else "legacy"))
    if turns.exists(db,"handoff_policy"):
        row=db.execute("SELECT body FROM handoff_policy WHERE id=1").fetchone()
        if row:
            body.update(json.loads(row[0]),source="project")
    body["version"]=hashlib.sha256(json.dumps(body,sort_keys=True).encode()).hexdigest()
    depth=None
    if chat and turns.exists(db,"clean_handoffs"):
        depth=db.execute("SELECT result FROM clean_handoffs WHERE chat=?",(chat,)).fetchone()
    body["relayDepth"]=int(json.loads(depth[0]).get("relayDepth",0)) if depth else 0
    return body


def save(db,prefs,args):
    previous=effective(db,prefs)
    if "version" in args and args["version"]!=previous["version"]:
        raise Busy("项目策略版本已变化")
    body={k:args.get(k,previous[k]) for k in ("autoHandoff","softWatermarkPct","hardWatermarkPct","maxRelayDepth")}
    check_watermarks(body)
    cap = body["maxRelayDepth"]
    if not (type(cap) is int and 0 <= cap <= 32 and type(body["autoHandoff"]) is bool):
        raise ValueError("无效的项目接力设置")
    db.execute("CREATE TABLE IF NOT EXISTS handoff_policy(id INTEGER PRIMARY KEY CHECK(id=1),body TEXT NOT NULL)")
    db.execute("INSERT OR REPLACE INTO handoff_policy VALUES(1,?)",(json.dumps(body),))
    return effective(db,prefs)


def can_continue(opts,policy):
    auto=opts.get("autoHandoff",policy.get("autoHandoff",os.environ.get("SCIAUTO_AUTO_HANDOFF")=="1"))
    return bool(auto) and int(policy.get("relayDepth",opts.get("relayDepth",0)))<int(policy.get("maxRelayDepth",3))
