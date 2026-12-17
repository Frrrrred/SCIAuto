"""Append-only variant evidence. The caller owns the authorized project transaction.

Only a private, unpublished restore may change the lookup scope and version.
The original version, ZIP bytes and result stay immutable across later restores.
"""
import base64
from datetime import datetime
import hashlib
from io import BytesIO
import json
import re
import sqlite3
import stat
import struct
import zipfile
import zlib

from sciauto.contracts import DomainError
from sciauto.json_codec import strict_loads
from . import dag_executor as dag, dag_receipts, project_recovery_records as records, rule_files

MAX_BUNDLE = 68 << 20
MAX_JSON = 1 << 20
_FORMAT = "sciauto.experiment-variant.v1"
_COLUMNS = ("id", "scope", "workflow", "revision", "version", "origin_scope", "origin_version",
            "summary", "bundle", "checksum")
_CREATE = """CREATE TABLE IF NOT EXISTS experiment_variants(
    id TEXT PRIMARY KEY, scope TEXT NOT NULL, workflow TEXT NOT NULL,
    revision TEXT NOT NULL, version TEXT NOT NULL, origin_scope TEXT NOT NULL,
    origin_version TEXT NOT NULL, summary TEXT NOT NULL, bundle BLOB NOT NULL, checksum TEXT NOT NULL)"""
_FILTER = "scope=? AND workflow=? AND revision=? AND version=?"
_INVALID = (ValueError, TypeError, LookupError, AttributeError, OverflowError, RuntimeError, EOFError, OSError,
            zipfile.BadZipFile, zlib.error, struct.error)


def _require(value):
    if not value:
        raise ValueError("实验变体归档校验失败。")


def _present(db):
    cols = db.execute("PRAGMA table_xinfo(experiment_variants)").fetchall()
    if not cols:
        return False
    _require(tuple(c[1] for c in cols) == _COLUMNS)
    for c in cols:
        _require(c[2] == ("BLOB" if c[1] == "bundle" else "TEXT"))
        _require(c[3] == (c[1] != "id") and c[5] == (c[1] == "id") and c[6] == 0)
    return True


def _key(scope, identity):
    _require(identity.keys() == {"workflowId", "workflowRevision", "versionId"})
    _require(dag.WF_ID_RE.fullmatch(identity["workflowId"]))
    for value in (scope, identity["workflowRevision"], identity["versionId"]):
        _require(re.fullmatch("[a-f0-9]{64}", value))
    return scope, identity["workflowId"], identity["workflowRevision"], identity["versionId"]


def _source(db, key):
    cursor = db.cursor()
    cursor.row_factory = sqlite3.Row
    row = cursor.execute("""SELECT id,body,fingerprint,checksum FROM experiment_versions
        WHERE scope=? AND id=? AND length(CAST(body AS BLOB)) <= ?""", (key[0],key[3],MAX_JSON)).fetchone()
    _require(row is not None)
    return records.decode(row, key[0])["snapshot"]


def _members(archive):
    names, size = set(), 0
    _require(len(archive.filelist) <= 4096)
    for item in archive.infolist():
        name = item.filename
        _require(name == item.orig_filename and all(rule_files.valid_component(p) for p in name.split("/")))
        _require(name.casefold() not in names and not item.flag_bits & 1)
        _require(stat.S_IFMT(item.external_attr >> 16) in (0,stat.S_IFREG))
        _require(item.compress_type in (zipfile.ZIP_STORED, zipfile.ZIP_DEFLATED))
        names.add(name.casefold())
        size += item.file_size
    _require(size <= MAX_BUNDLE and archive.getinfo("manifest.json").file_size <= MAX_JSON)


def _output_hashes(comparison, snapshot):
    _require(snapshot["status"] == "verified" and snapshot["reusable"] is True)
    originals = {path:sha for node in snapshot["nodes"] for path,sha in node["outputs"].items()}
    outputs = comparison["outputs"]
    _require(isinstance(outputs, list) and outputs)
    hashes = {}
    for row in outputs:
        path = row["path"]
        _require(row["beforeSha256"] == originals[path] and "before/"+path not in hashes)
        hashes["before/"+path] = row["beforeSha256"]
        hashes["after/"+path] = row["afterSha256"]
    return hashes


def _environment(facts):
    from .experiment_environment import MAX_ENTRIES
    hashes = {"launcherStamp", "launcherPathSha256", "executableSha256", "cudaConfigSha256"}
    body = dict(facts)
    token = body.pop("environmentSha256")
    _require(body.keys() == hashes | {"schemaVersion", "pythonVersion", "platform", "condaStatus",
                                     "condaCount", "condaSha256", "cudaVisibility"})
    _require(dag_receipts.digest(body) == token)
    _require(type(body["schemaVersion"]) is int and body["schemaVersion"] == 1)
    _require(all(re.fullmatch("[0-9a-f]{64}", body[k]) for k in hashes))
    _require(body["platform"] in ("win32", "linux", "darwin", "other"))
    _require(body["cudaVisibility"] in ("unset", "configured", "disabled"))
    count, package = body["condaCount"], body["condaSha256"]
    _require(type(count) is int and 0 <= count <= MAX_ENTRIES)
    _require(body["condaStatus"] == ("present" if count else "absent"))
    _require(re.fullmatch("[0-9a-f]{64}", package) if count else package is None)


def _executions(manifest, facts):
    nodes = [s["id"] for s in manifest["steps"] if s["tool"] == "sciauto_run_python"]
    _require(nodes and len(set(nodes)) == len(nodes))
    runs = manifest["executions"]
    _require([r["node"] for r in runs] == nodes)
    for run in runs:
        _require(run["transport"] == "host" and run["language"] == "python")
        _require(all(run[k] == facts[k] for k in ("launcherPathSha256", "launcherStamp")))
        _require(re.fullmatch("[0-9a-f]{64}", run["inputSha256"]))
        _require(re.fullmatch(r"[0-9]{1,3}\.[0-9]{1,3}\.[0-9]{1,3}", run["version"]))
        _require(facts["pythonVersion"] in (None, run["version"]))


def _snapshot(archive, manifest, comparison):
    """C5.3 had neither section. Validate C5.4 entirely against the archived evidence."""
    fields = {"environment", "isolation"}
    if fields.isdisjoint(manifest) and fields.isdisjoint(comparison):
        return
    from . import experiment_io
    for key in fields:
        _require(dag_receipts.digest(manifest[key]) == dag_receipts.digest(comparison[key]))
    _environment(manifest["environment"])
    _executions(manifest, manifest["environment"])
    original = sum(item.file_size for item in archive.infolist() if item.filename.startswith("before/"))
    source = manifest["isolation"]["inputBytes"]
    _require(type(source) is int and source >= 0)
    isolation = experiment_io.describe({"input":source, "original":original}, ["input"], ["original"])
    _require(dag_receipts.digest(isolation) == dag_receipts.digest(manifest["isolation"]))


def _payload(archive, comparison, snapshot):
    _members(archive)
    manifest = strict_loads(archive.read("manifest.json"))
    files = manifest["files"]
    _require(files.keys() == set(archive.namelist()) - {"manifest.json"})
    expected = _output_hashes(comparison, snapshot)
    _require(files.keys() == set(expected) | {"comparison.json"})
    _require(all(files[name] == sha for name,sha in expected.items()))
    _require(archive.getinfo("comparison.json").file_size <= MAX_JSON)
    embedded = strict_loads(archive.read("comparison.json"))
    _require(dag_receipts.digest(embedded) == dag_receipts.digest(comparison))
    _snapshot(archive, manifest, comparison)
    if "changes" in manifest:
        _require(dag_receipts.digest(manifest["changes"]) == dag_receipts.digest(comparison["changes"]))
    for name, sha in files.items():
        with archive.open(name) as stream:
            _require(hashlib.file_digest(stream, "sha256").hexdigest() == sha)
    return manifest


def _verify(key, result, bundle, snapshot):
    _require(type(bundle) is bytes and 0 < len(bundle) <= MAX_BUNDLE)
    _require(re.fullmatch("[a-f0-9]{32}",result["id"]))
    _require({"createdAt","changes","outputs","metrics","cost"} <= result.keys())
    datetime.fromisoformat(result["createdAt"])
    comparison = dict(result)
    _require(comparison.pop("archiveSha256") == hashlib.sha256(bundle).hexdigest())
    with zipfile.ZipFile(BytesIO(bundle)) as archive:
        manifest = _payload(archive, comparison, snapshot)
    expected = dict(format=_FORMAT, workflowId=key[1], workflowRevision=key[2], versionId=key[3],
                    id=result["id"], comparisonSha256=dag_receipts.digest(comparison))
    _require(all(manifest[name]==value for name,value in expected.items()))
    optional = dict(createdAt=result["createdAt"], sourceWorkflowId=snapshot["workflowId"],
                    sourceWorkflowRevision=snapshot["workflowRevision"])
    _require(all(manifest.get(name,value)==value for name,value in optional.items()))


def _checksum(key, origin, result):
    return dag_receipts.digest([_FORMAT,key,origin,result])


def append(db, scope, identity, result, bundle):
    """Validate before the first schema write. No implicit commit and no upsert."""
    try:
        key = _key(scope,identity)
        summary = json.dumps(result,ensure_ascii=False,allow_nan=False,separators=(",",":"))
        _require(len(summary.encode()) <= MAX_JSON)
        _verify(key,result,bundle,_source(db,key))
    except _INVALID as exc:
        raise ValueError("实验变体归档校验失败。") from exc
    origin = (scope,key[3])
    if not _present(db):
        db.execute(_CREATE)
        db.execute("""CREATE INDEX IF NOT EXISTS experiment_variant_history
                    ON experiment_variants(scope,workflow,revision,version)""")
    db.execute("INSERT OR ABORT INTO experiment_variants VALUES(?,?,?,?,?,?,?,?,?,?)",
               (result["id"],*key,*origin,summary,bundle,_checksum(key,origin,result)))


def _read(db, rowid, expected=None):
    # Fetch only one bounded BLOB at a time. Never silently drop an oversized row.
    row = db.execute("""SELECT id,scope,workflow,revision,version,origin_scope,origin_version,
        summary,bundle,checksum FROM experiment_variants WHERE rowid=?
        AND length(id)=32 AND length(scope)=64 AND length(workflow)<=64 AND length(revision)=64
        AND length(version)=64 AND length(origin_scope)=64 AND length(origin_version)=64 AND length(checksum)=64
        AND length(CAST(summary AS BLOB)) <= ? AND typeof(bundle)='blob' AND length(bundle) <= ?""",
        (rowid,MAX_JSON,MAX_BUNDLE)).fetchone()
    _require(row is not None)
    identifier,scope,workflow,revision,version,old_scope,old_version,summary,bundle,checksum = row
    try:
        key = _key(scope,dict(workflowId=workflow,workflowRevision=revision,versionId=version))
        _require(expected is None or key == expected)
        source = _source(db,key)
        origin = (old_scope,old_version)
        _require(re.fullmatch("[a-f0-9]{64}",old_scope) and records.identity(old_scope,source)==old_version)
        result = strict_loads(summary)
        _require(result["id"]==identifier and checksum==_checksum(key,origin,result))
        _verify((*key[:3],old_version),result,bundle,source)
    except _INVALID as exc:
        raise ValueError("实验变体归档校验失败。") from exc
    return key, origin, result, bundle, source


def recent(db, scope, identity):
    if not _present(db):
        return []
    key = _key(scope, identity)
    rows = db.execute("SELECT rowid FROM experiment_variants WHERE "+_FILTER+" ORDER BY rowid DESC LIMIT 5", key)
    return [_read(db,row[0],key)[2] for row in rows]


def download(db, scope, identity, result_id):
    if _present(db):
        key = _key(scope, identity)
        row = db.execute("SELECT rowid FROM experiment_variants WHERE "+_FILTER+" AND id=?",
                         (*key,result_id)).fetchone()
        if row:
            _, _, result, bundle, _ = _read(db,row[0],key)
            _require(result["id"] == result_id)
            return dict(resultId=result_id,name="variant-"+result_id+".zip",sha256=result["archiveSha256"],
                        base64=base64.b64encode(bundle).decode("ascii"))
    raise DomainError("variant_missing", "当前实验版本找不到该变体归档。",http_status=404)


def remap(db, lease, replacement=None):
    """Called before experiment version IDs are remapped, never on an open project."""
    if not _present(db):
        return
    scopes = {records.scope_key(lease,row[0]): row[0] for row in db.execute("SELECT id FROM chats")}
    # Hold only row IDs before updating lookup keys. Never rewrite the archived sources.
    rows = [r[0] for r in db.execute("SELECT rowid FROM experiment_variants")]
    for rowid in rows:
        key, origin, result, bundle, snapshot = _read(db,rowid)
        del bundle
        _require(key[0] in scopes)
        if replacement is not None:
            scope = records.scope_key(replacement,scopes[key[0]])
            version = records.identity(scope,snapshot)
            new = (scope,key[1],key[2],version)
            db.execute("UPDATE experiment_variants SET scope=?,version=?,checksum=? WHERE rowid=?",
                       (scope,version,_checksum(new,origin,result),rowid))
