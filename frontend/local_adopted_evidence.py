"""Reconcile a saved adoption against its immutable comparison and live workflow files."""
import json
import os
from os.path import normcase
import sqlite3
import zipfile
import zlib

from sciauto.contracts import DomainError
from workbench import agent_tools, dag_executor as dag, file_evidence, member_io, rule_files, turns, workflow_recompute
import local_result_versions as versions
import local_workflow_recompute as comparisons

AUTO_HISTORY = 128
INVALID = (DomainError, file_evidence.Deferred, KeyError, ValueError, TypeError, AttributeError,
           OSError, sqlite3.Error, zipfile.BadZipFile, zlib.error, EOFError, RecursionError)


def _budget(check, size):
    if check.remaining is not None:
        check.remaining -= size
        if check.remaining < 0:
            raise file_evidence.Deferred


def _records(db, chat, check):
    if not turns.exists(db, "workflow_versions"):
        return
    sql = """SELECT * FROM workflow_versions WHERE chat=?
             AND status IN ('done','pending') ORDER BY rowid DESC"""
    for index, row in enumerate(db.execute(sql, (chat,))):
        if check.remaining is not None and index >= AUTO_HISTORY:
            raise file_evidence.Deferred
        _budget(check, len(row["summary"].encode()))
        yield versions._record(row, (chat, row["workflow"], row["revision"]))


def history(db, chat, check, *, workflow=None, identity=None):
    """A restored, superseded or half-written result remains a historical link only."""
    seen, links = set(), {}
    for record in _records(db, chat, check):
        # A later write by any workflow retires the whole multi-file adoption.
        paths = {normcase(item["path"]) for item in record["files"]}
        live = seen.isdisjoint(paths) and record["status"] == "done"
        seen.update(paths)
        if record["intent"] != "adopt" or workflow is not None and workflow != record["workflowId"]:
            continue
        for item in record["files"]:
            key = normcase(item["path"]), item["afterSha256"]
            if identity is None or key == identity:
                links.setdefault((record["workflowId"], key), record if live else None)
    return links


def same_file(project, item):
    with member_io.open_file(project.path, item["path"], project.key) as stream:
        return rule_files.identity(os.fstat(stream.fileno())) == item["fileKey"]


def _archive(db, check, scope, key):
    query = " FROM workflow_comparisons WHERE chat=? AND workflow=? AND revision=? AND id=?"
    params = (*scope, key)
    size = db.execute("SELECT length(bundle)+length(CAST(summary AS BLOB))" + query, params).fetchone()
    if not size:
        raise file_evidence.Deferred
    _budget(check, size[0])
    row = db.execute("SELECT summary,bundle,sha" + query, params).fetchone()
    return comparisons._verified_comparison(row,key,*scope[1:],budget=lambda size:_budget(check,size))


def _branch(result, manifest, trace):
    steps = manifest["steps"]
    rows = [row for row in trace["rows"] if row["id"] in result["nodes"]]
    if [row["id"] for row in rows] != result["nodes"] or [s["id"] for s in steps] != result["nodes"]:
        raise file_evidence.Deferred
    for row, step in zip(rows, steps, strict=True):
        if set(row["inputs"]) != set(step["inputs"]) or set(row["outputs"]) != set(step["outputs"]):
            raise file_evidence.Deferred
    inputs, outputs = workflow_recompute._dependencies(steps)
    previous = {path:digest for row in rows for path, digest in row["outputs"].items()}
    if previous != manifest["previousOutputs"] or inputs != set(manifest["inputs"]):
        raise file_evidence.Deferred
    return outputs


def verify_outputs(record, result, manifest):
    changed = {r["path"]:(r["beforeSha256"], r["afterSha256"]) for r in result["outputs"]
               if r["beforeSha256"] != r["afterSha256"]}
    if len(changed) != len(record["files"]) or changed != {
            r["path"]:(r["beforeSha256"], r["afterSha256"]) for r in record["files"]}:
        raise file_evidence.Deferred
    new = {r["path"]:r["afterSha256"] for r in result["outputs"]}
    if len(new)!=len(result["outputs"]) or any(manifest["files"]["after/" + p] != digest for p, digest in new.items()):
        raise file_evidence.Deferred
    return new


def _identities(record, result, manifest, trace):
    outputs = _branch(result, manifest, trace)
    new = verify_outputs(record,result,manifest)
    if outputs != set(new):
        raise file_evidence.Deferred
    return {**manifest["inputs"], **new}


def _parent_changed(result, manifest, trace, check, state):
    # A retained producer can become stale without its intermediate file changing.
    dirty = set(trace["changedNodes"]) - set(result["nodes"])
    if not dirty:
        return False
    for row in trace["rows"]:
        if row["id"] in dirty and set(row["outputs"]).intersection(manifest["inputs"]):
            return True
    if state is None:
        name = ".sciauto/workflows/" + result["workflowId"] + ".json"
        status, raw = rule_files.read(check.project.path, name, check.project, limit=32 << 20)
        if status != "ok":
            raise file_evidence.Deferred
        state = json.loads(raw)
        if dag.workflow_revision(state) != result["workflowRevision"]:
            raise file_evidence.Deferred
    return any(dirty.intersection(state["tasks"][node].get("after", ())) for node in result["nodes"])


def status(db, scope, record, trace, check, state=None, *, confirmed=None):
    if not record or record["workflowRevision"] != scope[2]:
        return "unverified"
    try:
        result, manifest = _archive(db, check, scope, record["sourceId"])
        expected = _identities(record, result, manifest, trace)
        if _parent_changed(result, manifest, trace, check, state):
            return "changed"
        for path, digest in expected.items():
            target, _ = agent_tools.resolve_workspace_path(check.project.path, path)
            if not target.is_file() or check.digest(target) != digest:
                return "changed"
        if not all(same_file(check.project, item) for item in record["files"]):
            return "changed"
        if confirmed is not None:
            confirmed.update(result["nodes"])
        return "current"
    except INVALID:
        return "unverified"
