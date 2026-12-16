"""Per-member, revision-specific consent for implicit project memory."""
import json
from pathlib import Path
from . import knowledge_history, turns
from .project import AccessDenied, Busy

SCHEMA = """CREATE TABLE IF NOT EXISTS memory_consent(
    actor TEXT, generation INTEGER, filename TEXT, version TEXT, revision INTEGER, enabled INTEGER,
    PRIMARY KEY(actor,generation,filename))"""


def flag(row):
    return dict(version=row["version"],revision=row["revision"],enabled=bool(row["enabled"]))


def state(db,lease):
    notes={}
    if turns.exists(db,"memory_consent"):
        for row in db.execute("SELECT * FROM memory_consent WHERE actor=? AND generation=?",(lease.sid,lease.generation)):
            notes[row["filename"]]=flag(row)
    return {"project":notes.pop("",dict(version=None,revision=0,enabled=True)),"notes":notes}


def active_fabric(db):
    main = next((row[2] for row in db.execute("PRAGMA database_list") if row[1]=="main"),"")
    return workspace_fabric(Path(main).parent.parent) if main else None


def workspace_fabric(workspace):
    if not (Path(workspace) / ".sciauto" / "memory_fabric.sqlite3").is_file():
        return None
    from .memory_fabric import MemoryFabric
    return MemoryFabric(workspace)


_CLAIM_TO_LEGACY_TYPE = {
    "preference": "user",
    "negative_result": "feedback",
    "working_hypothesis": "feedback",
    "dataset_quirk": "project",
    "env_pitfall": "project",
    "calibration_constant": "reference",
    "verified_observation": "reference",
}


def fabric_version(item):
    return {"filename": "fabric:" + item["id"], "version": str(item["revision"])}


def fabric_row(item):
    ctype = str(item.get("claim_type") or "verified_observation")
    legacy_type = _CLAIM_TO_LEGACY_TYPE.get(ctype, "reference")
    fields = dict(
        title=item["title"],
        description=ctype,
        type=legacy_type,
        claimType=ctype,
        body=item["body"],
        sourceKind="fabric",
        provenance=item["provenance"],
    )
    return dict(**fabric_version(item),
                modified=item["updated_ms"],fields=json.dumps(fields,ensure_ascii=False))


def synthesis_row(card):
    """Share the adopted text only. Queries and underlying sources stay in history."""
    fields = dict(title=card["title"], body=card["body"], description="综合记忆",
                  type="reference", sourceKind="synthesis")
    return dict(filename=card["filename"], version=card["version"], modified=card["modified"],
                fields=json.dumps(fields, ensure_ascii=False))


def current(db,filename):
    if filename.startswith("fabric:"):
        fabric = active_fabric(db)
        if fabric:
            fabric.refresh_provenance_validity()
            item = fabric.get_entry(filename[7:])
            if item and item["review_state"]=="approved" and not item["needsClassification"]:
                return fabric_row(item)
        return None
    if turns.exists(db, "project_memory"):
        note = db.execute("SELECT * FROM project_memory WHERE filename=?", (filename,)).fetchone()
        if note:
            return note
    cards = knowledge_history.active(db, {filename})
    return synthesis_row(cards[0]) if cards else None


def check_input(db,filename,version):
    if filename=="" and version is None:
        return
    row=current(db,filename)
    if not row or row["version"]!=version:
        raise Busy("记忆版本已改变，请刷新")


def change(db,lease,filename,version,revision,enabled):
    if type(enabled) is not bool or type(revision) is not int or not isinstance(filename,str):
        raise ValueError("自动记忆设置无效")
    check_input(db,filename,version)
    settings=state(db,lease)
    previous=settings["notes"].get(filename,{"revision":0}) if filename else settings["project"]
    if previous["revision"]!=revision:
        raise Busy("自动记忆授权已改变，请刷新")
    db.execute(SCHEMA)
    db.execute("INSERT OR REPLACE INTO memory_consent VALUES(?,?,?,?,?,?)",
               (lease.sid,lease.generation,filename,version,revision+1,enabled))
    return state(db,lease)


def block(note):
    return "\n\n【自动工程记忆 "+note["title"]+"】\n"+note["body"]


def claim(note,consent,project):
    return dict(filename=note["filename"],version=note["version"],title=note["title"],
                revision=consent["revision"],projectRevision=project["revision"])


def valid(settings,source):
    scope=settings["project"]
    note=settings["notes"].get(source["filename"])
    return (scope["enabled"] and scope["revision"]==source["projectRevision"]
            and note==dict(version=source["version"],revision=source["revision"],enabled=True))


def context(db,lease,sources):
    if not sources:
        return ""
    settings=state(db,lease)
    parts=[]
    for source in sources:
        row=current(db,source["filename"])
        explicit=source.get("mode")=="explicit"
        if (not explicit and not valid(settings,source)) or not row or row["version"]!=source["version"]:
            raise AccessDenied("自动引用的记忆或授权已更改，请重新发送")
        note=json.loads(row["fields"])
        parts.append(("\n\n【用户点名的工程记忆 "+note["title"]+"】\n"+note["body"]) if explicit else block(note))
    return "".join(parts)


def record(db,job,sources):
    if sources:
        db.execute("CREATE TABLE IF NOT EXISTS turn_memory_sources(job TEXT PRIMARY KEY REFERENCES jobs(id), sources TEXT NOT NULL)")
        db.execute("INSERT INTO turn_memory_sources VALUES(?,?)",(job,json.dumps(sources,ensure_ascii=False)))


def _source_status(source, version, settings):
    status = "unavailable" if version is None else "current" if version==source["version"] else "superseded"
    explicit = source.get("mode") == "explicit"
    selection = "explicit" if explicit else source.get("ranking","local")
    consent = "explicit" if explicit else "unknown"
    if not explicit and settings is not None:
        consent = "active" if status=="current" and valid(settings,source) else "inactive"
    label = {"explicit":"本轮点名","title":"本地标题匹配","hindsight":"SCIAutoMemory 排序"}.get(selection,"本地检索")
    if status != "current":
        label += " · 版本已更新" if status=="superseded" else " · 来源已不可用"
    elif consent=="inactive":
        label += " · 自动授权已失效"
    return dict(filename=source["filename"],injectedVersion=source["version"],status=status,
                selection=selection,consent=consent,label=label)


def decorate(db,chat,messages,*,lease=None):
    if turns.exists(db,"turn_experience_sources"):
        path=next((r[2] for r in db.execute("PRAGMA database_list") if r[1]=="main"),"")
        if path:
            from .experience_evolver import RepoMicroSkillStore,_rule_sha
            experience=RepoMicroSkillStore(Path(path).parent.parent)._load_state()
            current_rules={v["id"]:v for v in experience.get("active",[])}
            for msg in messages:
                if msg.get("role")!="assistant":continue
                row=db.execute("SELECT sources FROM turn_experience_sources WHERE job=?",(msg.get("turn"),)).fetchone()
                if row:
                    msg["experienceSources"]=[dict(s,status=("current" if s["id"] in current_rules and
                        _rule_sha(current_rules[s["id"]]["rule"])==s["ruleSha"] and not current_rules[s["id"]].get("flaggedWarning")
                        else "invalidated")) for s in json.loads(row[0])]
    if not turns.exists(db,"turn_memory_sources"):
        return
    rows=db.execute(f"""SELECT s.job,s.sources FROM turn_memory_sources s JOIN {turns.history_jobs(db)} j
                         ON j.id=s.job WHERE j.chat=?""",(chat,))
    sources={job:json.loads(data) for job,data in rows}
    settings = state(db,lease) if lease is not None else None
    versions = {}
    for msg in messages:
        if msg.get("role")=="assistant" and msg.get("turn") in sources:
            msg["memorySources"]=sources[msg["turn"]]
            statuses=[]
            for source in msg["memorySources"]:
                key = source["filename"]
                if key not in versions:
                    row = current(db,key)
                    versions[key] = row["version"] if row else None
                statuses.append(_source_status(source,versions[key],settings))
            msg["memorySourceStatus"]=statuses
