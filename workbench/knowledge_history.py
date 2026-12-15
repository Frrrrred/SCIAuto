"""Append-only, user-adopted Reflect cards in the caller's authorized project transaction."""
from __future__ import annotations

from contextlib import closing
import json
from pathlib import Path
import re
import sqlite3
import time
from uuid import uuid4

from . import memory_sources, turns
from .identity import is_reparse_or_link
from .project import Busy


_SCHEMA = """CREATE TABLE IF NOT EXISTS memory_synthesis(
    filename TEXT NOT NULL, revision INTEGER NOT NULL, version TEXT UNIQUE NOT NULL,
    title TEXT NOT NULL, body TEXT NOT NULL, sources TEXT NOT NULL, query TEXT NOT NULL,
    modified INTEGER NOT NULL, archived INTEGER NOT NULL CHECK(archived IN (0,1)),
    PRIMARY KEY(filename,revision))"""
_SELECT = """SELECT filename,revision,version,title,body,sources,query,modified,archived
             FROM memory_synthesis"""
_TOKEN = re.compile(r"[a-f0-9]{32}")
_SOURCE = re.compile(r"(?:[a-f0-9]{32}|fabric:mem_[a-z0-9_]{1,64})")
_CHANGED = "综合记忆版本已更改，请刷新后重试"
_STALE = "综合记忆的来源已更改、未获批准或已失效，请重新选择"


def _require_text(value, limit):
    if not isinstance(value, str) or not value.strip() or len(value) > limit or "\x00" in value:
        raise ValueError("综合记忆内容为空、格式无效或超出长度限制")


def _require_token(value):
    if not isinstance(value, str) or not _TOKEN.fullmatch(value):
        raise ValueError("综合记忆或版本标识无效")


def _validate_sources(sources):
    if not isinstance(sources, list) or not 1 <= len(sources) <= 32:
        raise ValueError("请选择 1 至 32 条原始记忆")
    seen = set()
    for ref in sources:
        if not isinstance(ref, dict) or set(ref) != {"filename", "version", "title"}:
            raise ValueError("来源字段无效")
        name = ref["filename"]
        _require_text(ref["title"], 200)
        _require_text(ref["version"], 32)
        if not isinstance(name, str) or not _SOURCE.fullmatch(name) or name in seen:
            raise ValueError("来源标识无效或重复")
        seen.add(name)


def _plain_source(db, filename):
    if turns.exists(db, "project_memory"):
        row = db.execute("SELECT version,json_extract(fields,'$.title') FROM project_memory WHERE filename=?",
                         (filename,)).fetchone()
        if row:
            return row[0], row[1]
    return None


def _verify_files(root, prov, cache):
    # Approved file evidence already has a ledger. Do not initialize a missing
    # ledger on a read or assume an unavailable blind-lock list is empty.
    if ("file_line" in prov or "data_sha256" in prov) and "locks" not in cache:
        ledger = root / ".sciauto" / "provenance.sqlite3"
        if not ledger.is_file() or is_reparse_or_link(ledger):
            return False
        with closing(sqlite3.connect(ledger.as_uri() + "?mode=ro", uri=True)) as db:
            db.execute("PRAGMA trusted_schema=OFF")
            db.execute("SELECT path FROM blind_locks LIMIT 0")
    resolved = memory_sources.resolve(root, prov, cache)
    return resolved == prov.get("_resolved") or set(prov) == {"data_sha256"}


def fabric_current(root, item, cache):
    """Verify a Fabric list entry without approving or marking it stale on disk."""
    if not item or item["review_state"] != "approved" or item["needsClassification"]:
        return False
    prov = item["provenance"]
    if prov.get("_legacyFilename"):
        return False
    if prov.get("_legacySource") == "on_demand_jsonl" and not prov.get("data_sha256"):
        return True
    try:
        return _verify_files(Path(root), prov, cache)
    except (OSError, ValueError, KeyError, TypeError, sqlite3.Error):
        return False


def _fabric_source(db, filename, cache):
    from .memory_fabric import MemoryFabric

    path = next((r[2] for r in db.execute("PRAGMA database_list") if r[1] == "main"), "")
    if not path:
        return None
    fabric = MemoryFabric(Path(path).parent.parent, read_only=True)
    if not fabric.db_path.is_file() or is_reparse_or_link(fabric.db_path):
        return None
    item = fabric.get_entry(filename[7:])
    if not fabric_current(fabric.root, item, cache):
        return None
    return str(item["revision"]), item["title"]


def _is_current(db, sources, cache):
    try:
        _validate_sources(sources)
        for ref in sources:
            name = ref["filename"]
            key = ("source", name)
            if key not in cache:
                cache[key] = (_fabric_source(db, name, cache) if name.startswith("fabric:")
                              else _plain_source(db, name))
            if cache[key] != (ref["version"], ref["title"]):
                return False
        return True
    except (OSError, ValueError, KeyError, TypeError, sqlite3.Error):
        return False


def exists(db, filename):
    return bool(turns.exists(db, "memory_synthesis") and db.execute(
        "SELECT 1 FROM memory_synthesis WHERE filename=? LIMIT 1", (filename,)).fetchone())


def _snapshot(row):
    name, revision, version, title, body, sources, query, modified, archived = row
    return dict(filename=name, revision=revision, version=version, title=title, body=body,
                sources=json.loads(sources), query=query, modified=modified,
                status="archived" if archived else "current")


def _cards(db, rows):
    cache = {}
    for row in rows:
        card = _snapshot(row)
        if card["status"] != "archived" and not _is_current(db, card["sources"], cache):
            card["status"] = "stale"
        yield card


def _latest(db, versions_for=None, *, versions_only=False):
    if not turns.exists(db, "memory_synthesis"):
        return
    select = "SELECT filename,version,sources,archived FROM memory_synthesis" if versions_only else _SELECT
    sql = select + """ AS m WHERE m.revision=(
        SELECT MAX(v.revision) FROM memory_synthesis AS v WHERE v.filename=m.filename)"""
    args = ()
    if versions_for is not None:
        if not versions_for:
            return
        args = tuple(versions_for)
        sql += " AND m.filename IN (" + ",".join("?" for _ in args) + ")"
    yield from db.execute(sql + " ORDER BY modified DESC, filename", args)


def listing(db):
    """Latest snapshot per card, including stale and archived cards for management."""
    return list(_cards(db, _latest(db)))


def active(db, versions_for=None):
    """Never fall back to an earlier revision when the head becomes stale."""
    return [c for c in _cards(db, _latest(db, versions_for)) if c["status"] == "current"]


def active_versions(db, versions_for):
    cache = {}
    return [dict(filename=name, version=version)
            for name, version, sources, archived in _latest(db, versions_for, versions_only=True)
            if not archived and _is_current(db, json.loads(sources), cache)]


def history(db, filename):
    _require_token(filename)
    if not turns.exists(db, "memory_synthesis"):
        return []
    rows = db.execute(_SELECT + " WHERE filename=? ORDER BY revision DESC", (filename,))
    return list(_cards(db, rows))


def _head(db, filename, version):
    _require_token(filename)
    _require_token(version)
    row = next(_latest(db, {filename}), None)
    if row is None or row[2] != version:
        raise Busy(_CHANGED)
    return _snapshot(row)


def _append(db, filename, previous, content, archived=False):
    if not db.in_transaction:
        raise RuntimeError("综合记忆写入需要工程事务")
    if not archived and not _is_current(db, content["sources"], {}):
        raise Busy(_STALE)
    revision = previous + 1
    version = uuid4().hex
    modified = time.time_ns() // 1_000_000
    row = (filename, revision, version, content["title"], content["body"],
           json.dumps(content["sources"], ensure_ascii=False), content["query"], modified, int(archived))
    db.execute(_SCHEMA)
    try:
        db.execute("INSERT INTO memory_synthesis VALUES(?,?,?,?,?,?,?,?,?)", row)
    except sqlite3.IntegrityError as exc:
        raise Busy(_CHANGED) from exc
    return _snapshot(row)


def adopt(db, *, filename, version, title, body, sources, query):
    _require_text(title, 120)
    _require_text(body, 8000)
    _require_text(query, 512)
    _validate_sources(sources)
    if filename is None and version is None:
        filename, previous = uuid4().hex, 0
        if exists(db, filename) or _plain_source(db, filename):
            raise Busy(_CHANGED)
    else:
        current = _head(db, filename, version)
        if current["status"] == "archived":
            raise Busy("请先恢复已归档的综合记忆")
        previous = current["revision"]
    return _append(db, filename, previous, dict(title=title, body=body, sources=sources, query=query))


def archive(db, filename, version):
    current = _head(db, filename, version)
    if current["status"] == "archived":
        raise Busy("此综合记忆已归档")
    return _append(db, filename, current["revision"], current, archived=True)


def restore(db, filename, version, target):
    current = _head(db, filename, version)
    _require_token(target)
    row = db.execute(_SELECT + " WHERE filename=? AND version=? AND revision<? AND archived=0",
                     (filename, target, current["revision"])).fetchone()
    if row is None:
        raise Busy("请选择有效且未归档的历史版本")
    return _append(db, filename, current["revision"], _snapshot(row))
