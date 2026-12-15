"""Versioned reference notes in one authorized project."""
import json
import time
from uuid import uuid4

from workbench import knowledge_history, memory_policy, turns
from workbench.project import Busy
import local_subagents as profiles

SCHEMA = """CREATE TABLE IF NOT EXISTS project_memory(
    filename TEXT PRIMARY KEY, version TEXT NOT NULL, modified INTEGER NOT NULL,
    fields TEXT NOT NULL)"""


def checked(fields):
    limits = {"title":200, "description":500, "body":50000}
    profiles.ensure(isinstance(fields, dict) and fields.keys()==limits.keys()|{"type"}, "记忆字段无效")
    for name, limit in limits.items():
        value = fields[name]
        profiles.ensure(isinstance(value,str) and "\x00" not in value and
                        len(value.encode("utf-16-le"))<=2*limit,"记忆字段超出长度或格式无效")
    profiles.ensure(fields["type"] in ("user","feedback","project","reference"), "未知的记忆类别")
    profiles.ensure(fields["title"].strip() and fields["body"].strip(), "请输入标题和内容")
    return json.dumps(fields | {"title":fields["title"].strip()},ensure_ascii=False)


def record(row):
    return json.loads(row["fields"]) | {"filename":row["filename"], "version":row["version"],
                                       "mtimeMs":row["modified"], "hasFrontmatter":True}


def _read_notes(tx, versions_for):
    entries = []
    if turns.exists(tx, "project_memory"):
        if versions_for is None:
            entries = [record(row) for row in tx.execute("SELECT * FROM project_memory ORDER BY modified DESC, filename")]
        else:
            entries = [dict(row) for row in tx.execute("SELECT filename,version FROM project_memory")
                       if row["filename"] in versions_for]
    if versions_for is None:
        entries.extend(record(memory_policy.synthesis_row(card)) for card in knowledge_history.active(tx))
    else:
        entries.extend(knowledge_history.active_versions(tx, versions_for))
    return entries


def _approved_fabric(project, lease, approved_fabric_entries, recheck):
    if lease.role in ("owner","editor") and (project.control/"on_demand_memory.jsonl").is_file():
        from workbench.memory_fabric import MemoryFabric
        from workbench.event_log import get_workspace_guard_lock
        with get_workspace_guard_lock(project.path):
            project.check(lease,"write")
            MemoryFabric(project.path).migrate_legacy_memories()
            approved_fabric_entries = None
    if approved_fabric_entries is not None:
        return approved_fabric_entries
    fabric = memory_policy.workspace_fabric(project.path)
    if not fabric:
        return ()
    rows = fabric.list_entries(review_state="approved", auto_refresh=True)
    if recheck:
        project.check(lease)
    return rows


def _fabric_entries(approved_fabric_entries, versions_for):
    for item in approved_fabric_entries:
        if (item.get("provenance") or {}).get("_legacyFilename"):
            continue
        if versions_for is None:
            yield record(memory_policy.fabric_row(item))
        else:
            version = memory_policy.fabric_version(item)
            if version["filename"] in versions_for:
                yield version


def listing(project, lease, *, db=None, approved_fabric_entries=None, versions_for=None):
    """With versions_for, recheck visible versions without reloading note bodies."""
    if db is not None:
        entries = _read_notes(db, versions_for)
    else:
        with project.transaction() as tx:
            project.authorize(tx, lease)
            entries = _read_notes(tx, versions_for)
    approved = _approved_fabric(project, lease, approved_fabric_entries, recheck=db is None)
    entries.extend(_fabric_entries(approved, versions_for))
    return {"entries":entries,"canWrite":lease.role in ("owner","editor")}



def save(project,lease,filename,version,fields):
    encoded=checked(fields)
    fresh=uuid4().hex
    now=time.time_ns()//1000000
    with project.transaction(write=True) as db:
        project.authorize(db,lease,"write")
        db.execute(SCHEMA)
        if filename is None and version is None:
            filename=uuid4().hex
            if knowledge_history.exists(db, filename):
                raise Busy("记忆标识已占用，请重试")
            db.execute("INSERT INTO project_memory VALUES(?,?,?,?)",(filename,fresh,now,encoded))
        else:
            profiles.token(filename)
            profiles.token(version)
            profiles.changed(db.execute("UPDATE project_memory SET version=?,modified=?,fields=? WHERE filename=? AND version=?",
                                        (fresh,now,encoded,filename,version)))
        return record(db.execute("SELECT * FROM project_memory WHERE filename=?",(filename,)).fetchone())


def remove(project,lease,filename,version):
    profiles.token(filename)
    profiles.token(version)
    with project.transaction(write=True) as db:
        project.authorize(db,lease,"write")
        db.execute(SCHEMA)
        profiles.changed(db.execute("DELETE FROM project_memory WHERE filename=? AND version=?",(filename,version)))
    return {"removed":True}

