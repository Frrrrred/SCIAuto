"""Originals are committed and verified independently of comparison archives before any file write."""
from contextlib import ExitStack
from datetime import datetime, timezone
import base64
import hashlib
import io
import json
import os
from uuid import uuid4
import zipfile

from sciauto.contracts import DomainError
import local_file_changes as edits
import local_members as members
from workbench import dag_receipts, file_handles, hooks, member_io, rule_files, turns
from workbench.dag_receipts import require_settled, version_record as _record
from workbench.workflow_recompute import MAX_BYTES, conflict

VERSIONS = """CREATE TABLE IF NOT EXISTS workflow_versions(
 id TEXT PRIMARY KEY, chat TEXT NOT NULL REFERENCES chats(id) ON DELETE CASCADE,
 workflow TEXT NOT NULL, revision TEXT NOT NULL, status TEXT NOT NULL, summary TEXT NOT NULL, sha TEXT NOT NULL)"""
ORIGINALS = """CREATE TABLE IF NOT EXISTS workflow_originals(
 version TEXT NOT NULL REFERENCES workflow_versions(id) ON DELETE CASCADE,
 path TEXT NOT NULL, content BLOB NOT NULL, PRIMARY KEY(version,path))"""
WHERE = " WHERE chat=? AND workflow=? AND revision=?"
PAGE = 20


def sha(data):
    return hashlib.sha256(data).hexdigest()


def timeline(db, scope, *, offset=0, limit=PAGE, current_only=False):
    if not turns.exists(db, "workflow_versions"):
        return []
    if type(offset) is not int or offset < 0 or offset > 2**31:
        raise conflict("版本页码无效。")
    where = WHERE if current_only else " WHERE chat=? AND workflow=?"
    params = scope if current_only else scope[:2]
    rows = db.execute("SELECT * FROM workflow_versions" + where + " ORDER BY rowid DESC LIMIT ? OFFSET ?",
                      (*params, limit, offset))
    return [_record(row, (*scope[:2],row["revision"])) for row in rows]


def head(db, scope):
    return next(iter(timeline(db, scope, limit=1, current_only=True)), None)


def read_version(db, scope, key):
    if not turns.exists(db, "workflow_versions"):
        raise conflict("未找到本会话的原件备份。")
    row = db.execute("SELECT * FROM workflow_versions" + WHERE + " AND id=?", (*scope, key)).fetchone()
    if not row:
        raise conflict("备份不属于当前流程版本。")
    return _record(row, scope)


def originals(db, scope, key):
    item = read_version(db, scope, key)
    raw = {}
    remaining = MAX_BYTES
    for f in item["files"]:
        path = f["path"]
        saved = db.execute("SELECT content FROM workflow_originals WHERE version=? AND path=? AND length(content)<=?",
                           (key, path, remaining)).fetchone()
        if not saved or sha(saved[0]) != f["beforeSha256"] or path in raw:
            raise conflict("备份原件缺失或校验失败，未写入文件。")
        remaining -= len(saved[0])
        raw[path] = saved[0]
    return item, raw


REVIEWED = """CREATE TABLE IF NOT EXISTS workflow_reviewed_papers(
    adoption TEXT NOT NULL REFERENCES workflow_versions(id) ON DELETE CASCADE,
    kind TEXT NOT NULL, rev INTEGER NOT NULL, sha TEXT NOT NULL, evidence TEXT NOT NULL,
    stamp TEXT NOT NULL, pdf BLOB NOT NULL, PRIMARY KEY(adoption,kind,rev))"""


def retain_pdf(db, key, kind, rev, evidence, pdf):
    # Manuscript builds are a mutable cache. Keep the accepted bytes with the adoption.
    checksum = sha(pdf)
    if checksum != evidence["pdfSha256"] or evidence["versionId"] != key:
        raise conflict("审阅稿摘要或来源不一致。")
    stamp = dag_receipts.digest([key, kind, rev, checksum, evidence])
    db.execute(REVIEWED)
    db.execute("INSERT INTO workflow_reviewed_papers VALUES(?,?,?,?,?,?,?)",
               (key, kind, rev, checksum, json.dumps(evidence, ensure_ascii=False), stamp, pdf))


def _paper_proof(key, kind, rev, checksum, raw, stamp, source_id):
    proof = json.loads(raw)
    if (dag_receipts.digest([key, kind, rev, checksum, proof]) != stamp
            or proof["versionId"] != key or proof["pdfSha256"] != checksum
            or proof.get("resultId", source_id) != source_id):
        raise ValueError("审阅稿来源记录不符")
    return proof


def _paper_links(db, key, source_id):
    rows = db.execute("""SELECT kind,rev,sha,evidence,stamp FROM workflow_reviewed_papers
        WHERE adoption=? ORDER BY kind,rev DESC""", (key,))
    for kind, rev, checksum, raw, stamp in rows:
        try:
            proof = _paper_proof(key,kind,rev,checksum,raw,stamp,source_id)
            figures = [dict(id=u["figureId"], version=u["version"], target=u["target"],
                            path=u.get("dataPath"), sha256=u.get("dataSha256")) for u in proof["updates"]]
            yield dict(kind=kind, rev=rev, sha256=checksum, figures=figures, resultId=proof.get("resultId"),
                       archiveSha256=proof.get("archiveSha256"), claimCount=proof.get("claims",{}).get("count"),
                       partial=proof.get("claims",{}).get("partial"), checked=proof.get("claimsChecked"),
                       bindings=proof.get("bindings",[]))
        except (TypeError, KeyError, AttributeError, ValueError, RecursionError):
            yield dict(kind=kind, rev=rev, sha256=checksum, damaged=True)


def include_reviews(db, items):
    charts = turns.exists(db, "workflow_chart_versions")
    papers = turns.exists(db, "workflow_reviewed_papers")
    for item in items:
        key = item["id"]
        if charts:
            rows = db.execute("""SELECT original,parent,image AS id,version,sha AS sha256
                FROM workflow_chart_versions WHERE adoption=? ORDER BY rowid""", (key,))
            item["charts"] = [dict(r) for r in rows]
        if papers:
            item["papers"] = list(_paper_links(db, key, item["sourceId"]))
            item["reviewed"] = [dict(kind=p["kind"],rev=p["rev"],sha256=p["sha256"])
                                for p in item["papers"] if not p.get("damaged")]


def reviewed_pdf(db, scope, key, selected):
    if (not isinstance(selected, dict) or selected.get("kind") not in ("typ", "tex")
            or type(selected.get("rev")) is not int or not turns.exists(db, "workflow_reviewed_papers")):
        raise conflict("请选择此版本保存的审阅稿。")
    kind, rev = selected["kind"], selected["rev"]
    row = db.execute("""SELECT p.*,v.revision,v.summary,v.status,v.sha AS version_sha
        FROM workflow_reviewed_papers p JOIN workflow_versions v ON v.id=p.adoption
        WHERE v.chat=? AND v.workflow=? AND p.adoption=? AND p.kind=? AND p.rev=? AND length(p.pdf)<=?""",
                     (*scope[:2], key, kind, rev, 24 << 20)).fetchone()
    if not row or row["sha"] != selected.get("sha256") or sha(row["pdf"]) != row["sha"]:
        raise conflict("审阅稿缺失或摘要不符。")
    record = dict(id=key,summary=row["summary"],sha=row["version_sha"],status=row["status"])
    try:
        version = _record(record, (*scope[:2], row["revision"]))
        evidence = _paper_proof(key,kind,rev,row["sha"],row["evidence"],row["stamp"],version["sourceId"])
    except (TypeError, KeyError, AttributeError, ValueError, RecursionError) as exc:
        raise conflict("审阅稿来源记录不符。") from exc
    return dict(versionId=key, reviewed=selected, sha256=row["sha"], evidence=evidence,
                base64=base64.b64encode(row["pdf"]).decode("ascii"))


def export(db, scope, key):
    if not turns.exists(db, "workflow_versions"):
        raise conflict("未找到本会话的原件备份。")
    source = db.execute("SELECT revision FROM workflow_versions WHERE chat=? AND workflow=? AND id=?",
                        (*scope[:2], key)).fetchone()
    if not source:
        raise conflict("未找到本流程的备份。")
    item, raw = originals(db, (*scope[:2], source[0]), key)
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w", zipfile.ZIP_DEFLATED) as archive:
        manifest = dict(format="sciauto.workflow-backup.v1", version=item)
        archive.writestr("manifest.json", json.dumps(manifest, ensure_ascii=False, indent=2).encode())
        for name, content in raw.items():
            members.parts(name)
            archive.writestr("before/" + name, content)
    blob = buffer.getvalue()
    return dict(versionId=key, name=f"{scope[1]}-{key[:12]}-backup.zip", sha256=sha(blob),
                base64=base64.b64encode(blob).decode("ascii"))


def allowed(project, path):
    names = members.parts(path)
    blocked = hooks._HOST_EXEC_PERSIST_DIRS
    if (not names or any(x.casefold() in blocked or x.startswith(".") for x in names)
            or hooks._is_raw_protected_rel(path, project.path) or hooks._is_host_exec_persistence_rel(path, project.path)
            or names[-1].lower().split(".")[-1] not in ("csv", "tsv", "txt", "json", "jsonl", "dat")
            or "." not in names[-1]):
        raise conflict("仅支持采用非保护目录中已有的 CSV、TSV、TXT、JSON、JSONL 或 DAT 数据成果。")


def stage(db, scope, change, before):
    dag_receipts.require_idle(db, before)
    db.execute(VERSIONS)
    db.execute(ORIGINALS)
    item = dict(id=uuid4().hex, workflowId=scope[1], workflowRevision=scope[2],
                createdAt=datetime.now(timezone.utc).isoformat(), intent=change["intent"],
                sourceId=change["sourceId"], files=change["files"])
    db.execute("INSERT INTO workflow_versions VALUES(?,?,?,?,'pending',?,?)",
               (item["id"], *scope, json.dumps(item, ensure_ascii=False), dag_receipts.digest([*scope, item])))
    for path, data in before.items():
        db.execute("INSERT INTO workflow_originals VALUES(?,?,?)", (item["id"], path, data))
    return item["id"]


def _locked(stack, project, row, expected):
    path = row["path"]
    allowed(project, path)
    folder, _, leaf = path.rpartition("/")
    parent = stack.enter_context(members.scoped(project, folder, writable_directory=True))[0]
    fd = stack.enter_context(file_handles.open_at(parent, leaf, file_handles.READ | 2, 1, file_handles.FILE, share=0))
    if os.name != "nt":
        import fcntl
        fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
    key, directory, st = members.member_info(fd, project)
    members.exact_path(fd, path)
    if (directory or key != row["fileKey"] or st.st_size != len(expected)
            or os.read(fd, len(expected) + 1) != expected):
        raise conflict("文件在确认后已变化，未执行覆盖。")
    return fd


def _verify(project, fd, row, data):
    path = row["path"]
    members.exact_path(fd, path)
    if members.member_info(fd, project)[0] != row["fileKey"]:
        raise conflict("写入时文件身份已变化。")
    if os.name != "nt" and rule_files.identity(os.stat(project.path / path, follow_symlinks=False)) != row["fileKey"]:
        raise conflict("文件路径已改变。")
    os.lseek(fd, 0, os.SEEK_SET)
    if os.read(fd, len(data) + 1) != data:
        raise conflict("写入内容核对失败。")


def _write_group(handles, project, rows, before, after, guard):
    changed = []
    try:
        guard()
        for path, fd in handles.items():
            if before[path] != after[path]:
                edits.write_checked(fd, before[path], after[path])
                changed.append(path)
        guard()
        for row in rows:
            path = row["path"]
            _verify(project, handles[path], row, after[path])
    except Exception:
        for path in reversed(changed):
            edits.write_checked(handles[path], after[path], before[path])
        for row in rows:
            path = row["path"]
            _verify(project, handles[path], row, before[path])
        raise


def _check_rollback(project, before):
    for path, data in before.items():
        with member_io.open_file(project.path, path, project.key) as stream:
            if stream.read(len(data) + 1) != data:
                raise conflict("写入中断，请从版本记录核对备份并恢复。")


def finish(db, scope, key, project, change, before, after, guard):
    """A process exit before the status commit leaves an explicit, recoverable pending record."""
    current, stored = originals(db, scope, key)
    if head(db, scope) != current or current["status"] != "pending":
        raise conflict("备份状态已变化，请刷新版本记录。")
    recovery = change["recovery"]
    if stored != (after if recovery else before):
        raise conflict("读回的原件备份不一致。")
    with ExitStack() as stack:
        try:
            handles = {r["path"]:_locked(stack, project, r, before[r["path"]]) for r in change["files"]}
        except (OSError, ValueError, DomainError):
            if recovery:
                raise
            db.execute("UPDATE workflow_versions SET status='conflict' WHERE id=?", (key,))
            return dict(current, status="conflict")
        try:
            _write_group(handles, project, change["files"], before, after, guard)
            status = "recovered" if recovery else "done"
        except Exception:
            # A failing rollback must remain pending. Never report success based on a caught exception.
            if recovery:
                raise
            stack.close()
            _check_rollback(project, before)
            status = "rolledBack"
        db.execute("UPDATE workflow_versions SET status=? WHERE id=?", (status, key))
    return dict(current, status=status)
