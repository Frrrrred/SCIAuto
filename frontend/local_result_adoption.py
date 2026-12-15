"""Only reviewed comparison outputs and verified original snapshots can become working data."""
from contextlib import contextmanager
import io
import os
import re
import zipfile

import local_result_versions as versions
import local_update_preview
import local_workflow_recompute as comparisons
from workbench import (dag_executor as dag, dag_receipts, file_evidence, hooks, member_io,
                       process_monitor, program_review, rule_files, turns, workflow_recompute as runs)
from workbench.workflow_recompute import conflict


def _id(key):
    if not isinstance(key, str) or not re.fullmatch("[a-f0-9]{32}", key):
        raise conflict("无效的成果版本。")
    return key


def _candidate(db, scope, key):
    if not turns.exists(db, "workflow_comparisons"):
        raise conflict("请先重算并核对结果。")
    row = db.execute("""SELECT summary,bundle,sha FROM workflow_comparisons
        WHERE chat=? AND workflow=? AND revision=? AND id=?""", (*scope, key)).fetchone()
    result, manifest = comparisons._verified_comparison(row, key, *scope[1:])
    after = {}
    remaining = runs.MAX_BYTES
    with zipfile.ZipFile(io.BytesIO(row["bundle"])) as archive:
        for item in result["outputs"]:
            path = item["path"]
            info = archive.getinfo("after/" + path)
            if info.file_size > remaining or path in after or not item["beforeSha256"]:
                raise conflict("输出过大、重复或缺少原件，不能安全采用。可下载对比包检查。")
            data = archive.read(info)
            if versions.sha(data) != item["afterSha256"] or manifest["files"][info.filename] != item["afterSha256"]:
                raise conflict("候选成果校验失败。")
            after[path] = data
            remaining -= len(data)
    return result, manifest, after


def _adopt(db, project, scope, state, key):
    result, manifest, after = _candidate(db, scope, key)
    prepared = runs.prepare(project, state, scope[2])
    rows = result["outputs"]
    baseline = {r["path"]:r["beforeSha256"] for r in rows}
    if (prepared["inputs"] != manifest["inputs"] or prepared["outputs"] != manifest["previousOutputs"]
            or set(prepared["outputs"]) != set(after) or result["nodes"] != [n["id"] for n in prepared["plan"]["nodes"]]
            or any(prepared["live"].get(p) != sha for p, sha in baseline.items())):
        raise conflict("当前输入或原件与重算时不符，请重新核对并重算。")
    linked = local_update_preview.preview(db, scope[0], result)
    checks = {rel:sha for _, sha, rel in prepared["check"].files.values() if rel not in after}
    return after, baseline, checks, linked, result


def _prior(db, scope, paths):
    """The latest successful write to each path is the only safe starting point for a restore."""
    current = {}
    for row in db.execute("SELECT * FROM workflow_versions" + versions.WHERE +
                          " AND status='done' ORDER BY rowid DESC", scope):
        for f in versions._record(row, scope)["files"]:
            if f["path"] in paths:
                current.setdefault(f["path"], (f["fileKey"], f["afterSha256"]))
        if len(current) == len(paths):
            break
    return current


def _restore(db, scope, key, recovery):
    item, target = versions.originals(db, scope, key)
    if item["status"] != ("pending" if recovery else "done"):
        raise conflict("只能恢复已完成版本或当前中断操作。其他备份仅供下载核对。")
    if recovery:
        previous = {f["path"]:(f["fileKey"], f["beforeSha256"]) for f in item["files"]}
    else:
        previous = _prior(db, scope, target)
    if set(previous) != set(target):
        raise conflict("未找到对应的已采用版本，请下载备份核对。")
    return target, previous, item


def _live(project, path, remaining):
    versions.allowed(project, path)
    with member_io.open_file(project.path, path, project.key) as src:
        st = os.fstat(src.fileno())
        if st.st_size > remaining:
            raise conflict("现有文件超出备份容量。")
        data = src.read(remaining + 1)
        if len(data) != st.st_size:
            raise conflict("原件读取期间发生变化。")
    return rule_files.identity(st), rule_files.signature(st), data


def _check_baseline(key, current, previous, interrupted):
    if isinstance(previous, tuple):
        identity, previous = previous
        if identity != key:
            raise conflict("工作文件已被替换，请下载备份单独核对。")
    if current != previous and current != interrupted:
        raise conflict("工作文件有额外改动，未覆盖。请先下载原件备份，单独核对后再恢复。")


def _files(project, target, baseline, pending):
    before, rows, stamps = {}, [], {}
    # A stopped group can contain both the larger new file and the larger old one.
    remaining = runs.MAX_BYTES * (2 if pending else 1)
    for path in sorted(target):
        key, stamp, data = _live(project, path, remaining)
        current = versions.sha(data)
        _check_baseline(key, current, baseline[path], pending.get(path))
        stamps[path] = stamp
        if target[path] != data or isinstance(baseline[path], tuple):
            before[path] = data
            rows.append(dict(path=path, fileKey=key, beforeSha256=current, afterSha256=versions.sha(target[path]),
                             beforeBytes=len(data), afterBytes=len(target[path])))
        remaining -= len(data)
    if not pending and all(row["beforeSha256"] == row["afterSha256"] for row in rows):
        raise conflict("所选版本与当前文件内容一致，无需写入。")
    return rows, before, stamps


def _guard(project, scope, checks, *, inspection=None):
    if process_monitor.project_safe_mode(project.path) or hooks._is_workspace_emergency_locked(project.path):
        raise PermissionError("工程处于保护状态，不能更改成果。")
    fresh = dag.load_workflow_state(project.path, scope[1], include_relay=False)
    if dag.workflow_revision(fresh) != scope[2] or fresh.get("chatId") != scope[0]:
        raise conflict("流程已变化，请重新预览。")
    files = file_evidence.FileCheck(project, full=True) if inspection is None else inspection.recheck()
    for path, digest in checks.items():
        if files.digest(project.path / path) != digest:
            raise conflict("输入或保留文件再次发生变化，请重新核对。")
    files.finish()


def _review(db, project, lease, scope, state, args):
    intent, key = args.get("intent"), _id(args.get("sourceId"))
    head = versions.head(db, scope)
    recovery = bool(head and head["status"] == "pending")
    if recovery and (intent != "restore" or key != head["id"]):
        raise conflict("上次写入中断，请先到成果版本中核对并恢复原件。")
    pending, checks, result, updates = {}, {}, None, None
    if intent == "adopt":
        target, baseline, checks, updates, result = _adopt(db, project, scope, state, key)
    elif intent == "restore":
        target, baseline, item = _restore(db, scope, key, recovery)
        if recovery:
            pending = {f["path"]:f["afterSha256"] for f in item["files"]}
    else:
        raise conflict("请明确选择采用或恢复。")
    if not recovery:
        versions.require_settled(db, target.keys() | checks.keys())
    rows, before, stamps = _files(project, target, baseline, pending)
    checks.update({p:versions.sha(data) for p, data in target.items() if p not in before})
    _guard(project, scope, checks)
    change = dict(workflowId=scope[1], workflowRevision=scope[2], sourceId=key, intent=intent,
                  files=rows, recovery=recovery, updates=updates)
    fingerprint = dag_receipts.digest(["workflow-change-v1", project.id, project.key, lease.sid, lease.generation,
                                       scope, head, change, checks, stamps, result and result["archiveSha256"]])
    return change, before, target, checks, result, fingerprint


def _confirm(approval, fingerprint, files):
    if not isinstance(approval, dict):
        raise conflict("必须先预览并明确确认文件范围。")
    program_review.consume_once(approval.get("reviewId"), fingerprint)
    if approval.get("paths") != [f["path"] for f in files]:
        raise conflict("确认的文件范围不匹配。")


def request(project, lease, jobs, state, revision, args):
    scope = comparisons._scope(state, revision)
    action = args["action"]
    read = action in ("workflow-recompute-versions", "workflow-recompute-backup")
    apply = action == "workflow-recompute-change"
    access = file_evidence.FileCheck(project, full=True)

    @contextmanager
    def transaction():
        with project.transaction(write=apply) as db:
            project.authorize(db, lease, "read" if read else "write")
            jobs._chat(db, lease, scope[0])
            yield db

    with transaction() as db:
        if read:
            if action == "workflow-recompute-backup":
                key = _id(args.get("versionId"))
                reply = (versions.reviewed_pdf(db, scope, key, args["reviewed"]) if "reviewed" in args
                         else versions.export(db, scope, key))
            else:
                items = versions.timeline(db, scope, offset=args.get("offset", 0), limit=versions.PAGE + 1)
                versions.include_reviews(db, items)
                reply = dict(workflowId=scope[1], workflowRevision=scope[2], versions=items[:versions.PAGE],
                             more=len(items) > versions.PAGE)
            access.finish()
            return reply
        change, before, after, checks, result, fingerprint = _review(db, project, lease, scope, state, args)
        if not apply:
            return dict(change=dict(change, reviewId=program_review._issue(fingerprint)))
        _confirm(args.get("approval"), fingerprint, change["files"])
        key = change["sourceId"] if change["recovery"] else versions.stage(db, scope, change, before)
    # The original bytes must survive a process exit between the first and last file.
    with transaction() as db:
        def guard():
            project.authorize(db, lease, "write")
            # Another flow could stage an input change between the two transactions.
            versions.require_settled(db, checks)
            _guard(project, scope, checks)
            if result and local_update_preview.preview(db, scope[0], result) != change["updates"]:
                raise conflict("关联图件或附件已变化，请再次核对。")
        version = versions.finish(db, scope, key, project, change, before, after, guard)
    if version["status"] == "conflict":
        raise conflict("原件被占用或已改变，未开始写入。请重新核对。")
    if version["status"] == "rolledBack":
        raise conflict("文件写入未完成，已核对原件未变。请检查文件占用和权限后重新预览。")
    return dict(version=version)
