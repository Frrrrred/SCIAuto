"""Register MCP connection descriptions for a project or the current host user."""
from contextlib import closing
import json
import sqlite3
from workbench.event_log import host_control_write_scope, host_db_tx_scope
from workbench.project import Busy
from uuid import uuid4

import local_subagents as profiles

SCHEMA="""CREATE TABLE IF NOT EXISTS mcp_connectors(
    name TEXT PRIMARY KEY, config TEXT NOT NULL, version TEXT NOT NULL)"""


from workbench.connector_privacy import checked_config, backup_ready


def _validate(config, name):
    if isinstance(config, dict) and "dshHost" in config:
        from workbench.dsh_transport import binding
        ref = binding(config)
        profiles.ensure(name is None or ref["name"] == name, "DSH 服务名与登记不符")
        profiles.connection({k:v for k,v in config.items() if k != "dshHost"})
        return config
    profiles.connection(config)
    return checked_config(config)


def decoded(encoded, name=None):
    return _validate(json.loads(encoded), name)


def public_row(row):
    try:
        config = decoded(row["config"],row["name"])
    except (TypeError, ValueError):
        return {"name":row["name"],"version":row["version"],"config":{},"migrationRequired":True}
    return {"name":row["name"],"version":row["version"],"config":config}


def prepare_replace(db, name, lease):
    db.execute("PRAGMA secure_delete=ON")
    row = db.execute("SELECT * FROM mcp_connectors WHERE name=?",(name,)).fetchone()
    if row and public_row(row).get("migrationRequired"):
        if lease.role != "owner":
            raise PermissionError("旧 MCP 配置需要所有者重新登记")
        db.execute("CREATE TABLE IF NOT EXISTS mcp_cleanup(id INTEGER PRIMARY KEY)")
        db.execute("INSERT OR IGNORE INTO mcp_cleanup VALUES(1)")
    return bool(db.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='mcp_cleanup'").fetchone()
                and db.execute("SELECT 1 FROM mcp_cleanup").fetchone() and lease.role=="owner")


def compact(project,lease):
    with host_control_write_scope(project.db), host_db_tx_scope(project.db):
        with project.transaction() as reader:
            project.authorize(reader,lease,"manage")
            if not reader.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='mcp_cleanup'").fetchone() or not reader.execute("SELECT 1 FROM mcp_cleanup").fetchone():
                return
        with closing(sqlite3.connect(project.db.as_uri()+"?mode=rw",uri=True,isolation_level=None,timeout=2)) as db:
            db.execute("PRAGMA trusted_schema=OFF")
            db.execute("PRAGMA secure_delete=ON")
            db.execute("PRAGMA journal_size_limit=0")
            mode = db.execute("PRAGMA journal_mode").fetchone()[0].lower()
            if mode != "wal":
                db.execute("PRAGMA journal_mode=DELETE")
            db.execute("VACUUM")
            if mode == "wal" and db.execute("PRAGMA wal_checkpoint(TRUNCATE)").fetchone() != (0,0,0):
                raise Busy("请关闭当前读取器并重试 MCP 配置清理")
            db.execute("DELETE FROM mcp_cleanup")
        project._bound()


def entry(data,shared):
    profiles.ensure(isinstance(data,dict) and data.keys()=={"name","config"},"请提供服务器名和连接配置")
    profiles.server_name({"name":data["name"]})
    _validate(data["config"],data["name"])
    encoded=json.dumps(data["config"],ensure_ascii=False)
    profiles.ensure(len(encoded.encode("utf8"))<=512000,"服务器配置过大")
    return data["name"],encoded


def listing(project,lease):
    with project.transaction() as db:
        project.authorize(db,lease)
        exists=db.execute("SELECT 1 FROM sqlite_master WHERE name='mcp_connectors' AND type='table'").fetchone()
        rows=db.execute("SELECT * FROM mcp_connectors ORDER BY name COLLATE NOCASE,name") if exists else ()
        items=[public_row(row) for row in rows]
        status = {}
        if lease.role=="owner" and db.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='capability_catalogs'").fetchone():
            for item in items:
                row=db.execute("SELECT body,observed,status,error FROM capability_catalogs WHERE version=? AND actor=? AND generation=?",
                               (item["version"],lease.sid,lease.generation)).fetchone()
                if row:item["catalogue"]=dict(lastComplete=json.loads(row[0]) if row[0] else None,observedAt=row[1],status=row[2],error=row[3])
        if lease.role == "owner" and db.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='mcp_cleanup'").fetchone():
            if db.execute("SELECT 1 FROM mcp_cleanup").fetchone():
                status["cleanupPending"] = True
        return {"items":items,"canWrite":lease.role in ("editor","owner"),**status}


def bind_generated(db, name, version, proof):
    db.execute("""CREATE TABLE IF NOT EXISTS paper2agent_connector_artifacts(
        name TEXT NOT NULL, version TEXT NOT NULL, path TEXT NOT NULL, sha256 TEXT NOT NULL,
        PRIMARY KEY(name,version))""")
    db.execute("INSERT OR IGNORE INTO paper2agent_connector_artifacts VALUES(?,?,?,?)",(name,version,*proof))
    row = db.execute("SELECT path,sha256 FROM paper2agent_connector_artifacts WHERE name=? AND version=?",(name,version)).fetchone()
    if tuple(row) != tuple(proof):
        raise ValueError("工程登记的 MCP 摘要已改变，请重新确认新版本")


def store(project,lease,version,name,encoded,*,artifact=None):
    name,encoded=entry({"name":name,"config":json.loads(encoded)},False)
    fresh=uuid4().hex
    with project.transaction(write=True) as db:
        project.authorize(db,lease,"write")
        db.execute(SCHEMA)
        cleanup = prepare_replace(db,name,lease)
        if version is None:
            cursor=db.execute("INSERT INTO mcp_connectors(name,config,version) VALUES(?,?,?) ON CONFLICT(name) DO NOTHING",
                              (name,encoded,fresh))
        else:
            profiles.token(version)
            cursor=db.execute("UPDATE mcp_connectors SET config=?,version=? WHERE name=? AND version=?",
                              (encoded,fresh,name,version))
        profiles.changed(cursor)
        if artifact:
            bind_generated(db,name,fresh,artifact)
    result = {"name":name,"config":json.loads(encoded),"version":fresh}
    return finish(project,lease,cleanup,result)


def remove(project,lease,version,name):
    with project.transaction(write=True) as db:
        project.authorize(db,lease,"write")
        db.execute(SCHEMA)
        cleanup = prepare_replace(db,name,lease)
        profiles.changed(db.execute("DELETE FROM mcp_connectors WHERE name=? AND version=?",(name,version)))
    return finish(project,lease,cleanup,{"removed":True})


def finish(project,lease,cleanup,result):
    if cleanup:
        try:
            compact(project,lease)
        except (sqlite3.OperationalError,Busy):
            result["cleanupPending"] = True
    return result
