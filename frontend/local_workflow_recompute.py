"""Versioned result bundles for a single explicitly confirmed local comparison."""
import base64
from datetime import datetime, timezone
import hashlib
import io
import json
import re
from uuid import uuid4
import zipfile

from sciauto.contracts import DomainError
from workbench import (dag_executor as dag, dag_receipts, file_evidence, process_monitor,
                       program_review, turns, workflow_recompute as runs)


HISTORY_READS = ("workflow-recompute-result", "workflow-recompute-versions", "workflow-recompute-backup")
SAVE_PROGRESS = "workflow-recompute-semantic-checkpoint"
TABLE = """CREATE TABLE IF NOT EXISTS workflow_comparisons(
    id TEXT PRIMARY KEY, chat TEXT NOT NULL REFERENCES chats(id) ON DELETE CASCADE, workflow TEXT NOT NULL,
    revision TEXT NOT NULL, created TEXT NOT NULL, summary TEXT NOT NULL, bundle BLOB NOT NULL, sha TEXT NOT NULL)"""


def _sha(data):
    return hashlib.sha256(data).hexdigest()


def _scope(state, revision):
    return state["chatId"], state["id"], revision


def _confirm_revision(project, scope):
    fresh = dag.load_workflow_state(project.path, scope[1], include_relay=False)
    if _scope(fresh, dag.workflow_revision(fresh)) != scope:
        raise runs.conflict("核对期间流程版本已变化，请刷新后重新核对。")


def latest(project, lease, state, revision):
    with project.transaction() as db:
        project.authorize(db, lease, "read")
        if turns.exists(db, "workflow_comparisons"):
            row = db.execute("""SELECT id,created FROM workflow_comparisons
                WHERE chat=? AND workflow=? AND revision=? ORDER BY rowid DESC LIMIT 1""",
                             _scope(state, revision)).fetchone()
            if row:
                return dict(id=row["id"], createdAt=row["created"])


def _verified_comparison(row, key, workflow, revision, *, budget=None):
    if not row or _sha(row["bundle"]) != row["sha"]:
        raise runs.conflict("重算结果不存在或对比包已损坏。")
    result = json.loads(row["summary"])
    archive_sha = result.pop("archiveSha256")
    with zipfile.ZipFile(io.BytesIO(row["bundle"])) as archive:
        info = archive.getinfo("manifest.json")
        if info.file_size > 4 << 20:
            raise runs.conflict("对比包清单过大。")
        if budget:
            budget(info.file_size)
        manifest = json.loads(archive.read(info))
    identity = result["id"], result["workflowId"], result["workflowRevision"]
    if (identity != (key, workflow, revision) or archive_sha != row["sha"]
            or dag_receipts.digest(result) != manifest["comparisonSha256"]):
        raise runs.conflict("对比记录与归档不符。")
    if any(manifest[k] != result[k] for k in ("id", "workflowId", "workflowRevision")):
        raise runs.conflict("对比包与所选工作流不符。")
    return dict(result, archiveSha256=archive_sha), manifest


def _source_step(step, execution):
    data = dict(id=step["id"])
    if "codeSha256" in step:
        data["codeSha256"] = step["codeSha256"]
    if execution:
        data.update({k:execution[k] for k in ("transport","version","packageRevision") if k in execution})
    return data


def _source_steps(manifest, nodes):
    steps = manifest["steps"]
    if [s["id"] for s in steps] != nodes or len(set(nodes)) != len(nodes):
        raise runs.conflict("归档步骤与重算记录不符。")
    scripted = {s["id"] for s in steps if "codeSha256" in s}
    executions = {}
    for row in manifest.get("executions", []):
        node = row["node"]
        if node not in scripted or node in executions or row["transport"] != "host":
            raise runs.conflict("执行回执重复或与重算脚本不符。")
        executions[node] = row
    return [_source_step(step, executions.get(step["id"])) for step in steps]


def _version_source(db, scope, version_id, result, manifest):
    import local_adopted_evidence as adopted
    import local_result_versions as versions
    record = versions.read_version(db,scope,version_id)
    if record["intent"]!="adopt" or record["status"]!="done" or record["sourceId"]!=result["id"]:
        raise runs.conflict("所选版本与重算来源不符。")
    try:
        adopted.verify_outputs(record,result,manifest)
    except file_evidence.Deferred as exc:
        raise runs.conflict("采用版本与重算成果不符。") from exc
    steps = _source_steps(manifest, result["nodes"])
    return dict(versionId=version_id,resultId=result["id"],inputs=manifest["inputs"],steps=steps)


def _saved(project, lease, jobs, state, revision, args):
    import local_result_adoption as adoption
    # A saved comparison includes copies of old data. Reapply blind and chat permissions on every read.
    check = file_evidence.FileCheck(project, full=True)
    with project.transaction() as db:
        project.authorize(db, lease, "read")
        jobs._chat(db, lease, state["chatId"])
        if not turns.exists(db, "workflow_comparisons"):
            raise runs.conflict("没有对应的重算结果。")
        key = adoption._id(args.get("resultId"))
        row = db.execute("""SELECT summary,bundle,sha FROM workflow_comparisons
                    WHERE chat=? AND workflow=? AND revision=? AND id=?""", (*_scope(state, revision), key)).fetchone()
        result, manifest = _verified_comparison(row, key, state["id"], revision)
        reply = dict(result=result)
        if "versionId" in args:
            version = adoption._id(args["versionId"])
            reply["source"] = _version_source(db, _scope(state, revision), version, result, manifest)
        if "figureOffset" in args:
            import local_recompute_compare as compare
            if args.get("download") is True:
                raise runs.conflict("请分别请求图件复核和归档下载。")
            page = compare.figure_page(db, state["chatId"], result, row["bundle"], args["figureOffset"])
            reply = dict(workflowId=state["id"], workflowRevision=revision, resultId=key,
                         archiveSha256=row["sha"], figurePage=page)
    check.finish()
    project.check(lease, "read")
    if args.get("download") is True:
        return dict(resultId=key, name=f"{state['id']}-{key[:12]}-comparison.zip",
                    base64=base64.b64encode(row["bundle"]).decode("ascii"), sha256=row["sha"])
    return reply


def _read_history(project, lease, jobs, state, revision, args):
    import local_result_adoption
    scope = _scope(state, revision)
    read = _saved if args["action"] == "workflow-recompute-result" else local_result_adoption.request
    reply = read(project, lease, jobs, state, revision, args)
    # The historical entry may predate the workflow revision at the start of this request.
    _confirm_revision(project, scope)
    return reply


def _impact(db, chat, figures, origins, partial):
    import local_research_impact as impact
    progress = {}
    documents, omitted = impact._manuscripts(db, chat, figures, progress)
    papers = [dict(kind=doc["kind"],rev=doc["rev"],
                   ambiguous=sorted({item["name"] for item in doc["attachments"] if item.get("ambiguous")}),
                   attachments=sorted({item["name"] for item in doc["attachments"]})) for doc in documents]
    return dict(outputs=sorted(origins),papers=papers,partial=partial or omitted,attachmentScan=progress or None)


def _verify_adoption(db, chat, prepared, record):
    import local_adopted_evidence as adopted
    plan = prepared["plan"]
    scope = (chat,plan["workflowId"],plan["workflowRevision"])
    try:
        result, manifest = adopted._archive(db,prepared["check"],scope,record["sourceId"])
        return adopted._identities(record,result,manifest,prepared["trace"])
    except adopted.INVALID as exc:
        raise runs.conflict("无法核验已采用记录的对比包，请先检查成果版本及备份。") from exc


def _figures(db, chat, prepared):
    import local_recompute_compare as compare
    import local_result_versions as versions
    from os.path import normcase
    import local_adopted_evidence as adopted
    versions.require_settled(db, prepared["live"].keys() | prepared["outputs"].keys())
    plan = prepared["plan"]
    origins = dict(prepared["outputs"])
    active, checked = None, {}
    for path, digest in prepared["outputs"].items():
        live = prepared["live"].get(path)
        if live and live != digest:
            if active is None:
                active = adopted.history(db, chat, prepared["check"])
            record = active.get((plan["workflowId"], (normcase(path), live)))
            if record and record["workflowRevision"] == plan["workflowRevision"]:
                key = record["id"]
                if key not in checked:
                    checked[key] = _verify_adoption(db,chat,prepared,record)
                if checked[key].get(path)!=live:
                    raise runs.conflict("采用记录与工程文件不一致，请先检查成果版本。")
                origins[path] = live
    snapshot = compare.capture(db, chat, origins)
    figures = compare.metadata(snapshot)
    return snapshot, dict(figures=figures, figuresPartial=snapshot["partial"],
                          impact=_impact(db,chat,figures,origins,snapshot["partial"]),
                          verifiedOutputs=origins)


def _output_baselines(prepared):
    """Only a verified adoption establishes provenance beyond the producer's receipt."""
    plan = prepared["plan"]
    rows = []
    for path in plan["modifiedOutputs"]:
        working = prepared["live"][path]
        source = "adopted" if plan["verifiedOutputs"].get(path) == working else "working"
        producer = next(n["id"] for n in plan["nodes"] if path in n["outputs"])
        consumers = [n["id"] for n in plan["nodes"] if path in n["inputs"]]
        rows.append(dict(path=path, source=source, producer=producer, consumers=consumers,
                         recordedSha256=prepared["outputs"][path], workingSha256=working))
    return rows


def _review(project, lease, jobs, state, revision):
    from workbench import program_recovery, tool_permissions
    generation = program_recovery.stop_generation()
    prepared = runs.prepare(project, state, revision)
    prepared["stopGeneration"] = generation
    with project.transaction() as db:
        project.authorize(db, lease, "write")
        jobs._chat(db, lease, state["chatId"])
        if tool_permissions.sandbox_required(db, tool_permissions.scope(state["chatId"], lease)):
            raise runs.conflict("当前会话仅允许沙箱执行，不能在本机副本重算。请在原环境核对。")
        snapshot, info = _figures(db, state["chatId"], prepared)
    prepared["plan"].update(info)
    if prepared["plan"]["modifiedOutputs"]:
        prepared["plan"]["outputBaselines"] = _output_baselines(prepared)
    prepared["snapshot"] = snapshot
    fingerprint = dag_receipts.digest(["workflow-recompute-v2", generation, project.id, project.key, lease.sid, lease.generation,
                                       state["chatId"], prepared["plan"], prepared["live"]])
    return prepared, fingerprint


def _archive(result, prepared, before, after, images):
    files = {"before/" + name: data for name, data in before.items()}
    files.update({"after/" + name: data for name, data in after.items()})
    files.update(images)
    diff = result["comparison"]
    figures = [{k:v for k, v in f.items() if k not in ("oldSvg", "newSvg")} for f in diff["figures"]]
    files["comparison.json"] = json.dumps(dict(diff, figures=figures), ensure_ascii=False, indent=2).encode()
    plan = prepared["plan"]
    steps = [dict(id=node["id"], tool=node["tool"], inputs=node["inputs"], outputs=node["outputs"],
                  **(dict(codeSha256=_sha(node["code"].encode()), launcherStamp=node["launcherStamp"])
                     if "code" in node else {})) for node in plan["nodes"]]
    manifest = dict(format="sciauto.workflow-comparison.v1", id=result["id"], workflowId=result["workflowId"],
                    workflowRevision=result["workflowRevision"], createdAt=result["createdAt"], steps=steps,
                    kept=plan["kept"], changes=plan["changes"], inputs=prepared["inputs"],
                    executions=prepared["executions"],
                    previousOutputs=prepared["outputs"], figures=plan["figures"],
                    comparisonSha256=dag_receipts.digest(result), files={name:_sha(raw) for name, raw in files.items()})
    if "outputBaselines" in plan:
        manifest["outputBaselines"] = plan["outputBaselines"]
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w", zipfile.ZIP_DEFLATED) as archive:
        archive.writestr("manifest.json", json.dumps(manifest, ensure_ascii=False, indent=2).encode())
        for name, data in files.items():
            archive.writestr(name, data)
    return buffer.getvalue()


def _comparison(scope, prepared, before, after):
    _, workflow, revision = scope
    import local_recompute_compare as compare
    comparison, images = compare.compare(prepared["snapshot"], before, after)
    outputs = [dict(path=path, recordedSha256=prepared["outputs"][path],
                    beforeSha256=_sha(before[path]) if path in before else None,
                    afterSha256=_sha(data)) for path, data in after.items()]
    marked = {e["path"] for e in prepared["plan"].get("outputBaselines", []) if e.get("manualCorrection")}
    for row in outputs:
        if row["path"] in marked:
            row["manualCorrection"] = True
    result = dict(id=uuid4().hex, workflowId=workflow, workflowRevision=revision,
                  createdAt=datetime.now(timezone.utc).isoformat(),
                  nodes=[n["id"] for n in prepared["plan"]["nodes"]], kept=prepared["plan"]["kept"],
                  outputs=outputs, comparison=comparison)
    bundle = _archive(result, prepared, before, after, images)
    result["archiveSha256"] = _sha(bundle)
    return result, bundle


def _publish(project, lease, jobs, state, prepared, result, bundle):
    chat, wf, revision = _scope(state, result["workflowRevision"])
    text = json.dumps(result, ensure_ascii=False, allow_nan=False, separators=(",", ":"))
    with project.transaction(write=True) as db:
        project.authorize(db, lease, "write")
        jobs._chat(db, lease, chat)
        _, metadata = _figures(db, chat, prepared)
        if any(prepared["plan"][k] != value for k, value in metadata.items()):
            raise runs.conflict("重算期间图件、已保存稿件或成果来源已变化，请重新预览。")
        db.execute(TABLE)
        db.execute("""INSERT INTO workflow_comparisons(id,chat,workflow,revision,created,summary,bundle,sha)
                   VALUES(?,?,?,?,?,?,?,?)""", (result["id"], chat, wf, revision, result["createdAt"],
                                               text, bundle, result["archiveSha256"]))
        _still_current(project, prepared)


def _still_current(project, prepared):
    runs.check_stop(prepared)
    plan = prepared["plan"]
    state = dag.load_workflow_state(project.path, plan["workflowId"], include_relay=False)
    if dag.workflow_revision(state) != plan["workflowRevision"]:
        raise runs.conflict("流程在核对期间发生变化，请刷新。")
    prepared["check"].finish()
    for path in prepared["outputs"].keys() - prepared["live"].keys():
        if (project.path / path).exists():
            raise runs.conflict("缺失的输出文件已恢复，请重新预览。")


def _semantic_control(project, lease, jobs, state, revision, args):
    import local_semantic_tasks as tasks
    check = file_evidence.FileCheck(project, full=True)
    with project.transaction() as db:
        project.authorize(db, lease, "read")
        jobs._chat(db, lease, state["chatId"])
        check.finish()
        progress = tasks.control(project, lease, _scope(state, revision), args)
    return dict(workflowId=state["id"], workflowRevision=revision, resultId=args["resultId"],
                path=args["path"], requestId=args["requestId"], progress=progress)


def _semantic(project, lease, jobs, state, revision, args):
    import local_semantic_recovery as recovery
    import local_semantic_tasks as tasks
    if args["action"] == SAVE_PROGRESS:
        recovery.validate(args)
    elif "restartId" in args and (not isinstance(args["restartId"],str) or
            not re.fullmatch("[0-9a-f]{32}",args["restartId"]) or args.get("temporaryIndex") is not True or
            not args.get("requestId") or "resumeId" in args or "discardId" in args):
        raise runs.conflict("请单独确认恢复本次临时索引核对。")
    with tasks.request(project, lease, _scope(state, revision), args) as task:
        reply = _inspect_table(project, lease, jobs, state, revision, args, task)
        if args["action"] != SAVE_PROGRESS:
            tasks.complete(task, reply["table"], args)
    if "requestId" in args:
        reply["requestId"] = args["requestId"]
    return reply


def _inspect_table(project, lease, jobs, state, revision, args, task):
    import local_result_adoption as adoption
    import local_semantic_tasks as tasks
    from local_semantic_recovery import Recovery
    name = args.get("path")
    check = file_evidence.FileCheck(project, full=True)
    key = adoption._id(args.get("resultId"))
    with project.transaction() as db:
        project.authorize(db, lease, "read")
        jobs._chat(db, lease, state["chatId"])
        tasks.release_previous_grant(project,lease)
        scope = _scope(state, revision)
        if not turns.exists(db, "workflow_comparisons"):
            raise runs.conflict("未找到重算记录。")
        row = db.execute("""SELECT summary,bundle,sha FROM workflow_comparisons
            WHERE chat=? AND workflow=? AND revision=? AND id=?""", (*scope, key)).fetchone()
        result, _ = _verified_comparison(row, key, *scope[1:])
        output = next((f for f in result["outputs"] if f["path"] == name), None)
        if not output or not output["beforeSha256"] or not name.lower().endswith((".csv", ".tsv")):
            raise runs.conflict("请选择具有新旧两份快照的 CSV 或 TSV 表。")
        # A resumed cursor owns both immutable snapshots. Reverify the full bundle
        # and signed-off comparison above, then require its exact digest in task.inspect.
        digest = result["archiveSha256"]
        source = digest, row["summary"]
        storage = Recovery(project,lease,task.owner,digest,output)
        table = task.paused_headers(digest, args)
        before = after = None
        if table is None and "resumeId" not in args and args["action"]!=SAVE_PROGRESS:
            before, after = (_table_bytes(row["bundle"], name, output, side) for side in ("before", "after"))
    del row
    reply = dict(workflowId=scope[1], workflowRevision=revision, resultId=key)
    if args["action"]==SAVE_PROGRESS:
        snapshot = task.snapshot(args["checkpointId"]) if args["intent"]=="save" else None
        with project.transaction(write=True) as db:
            project.authorize(db,lease,"write")
            _confirm_table_source(db,project,lease,jobs,scope,key,source,check)
            token = storage.change(db,args,snapshot)
        return dict(reply,path=name,savedId=token)
    restart = None
    if "restartId" in args:
        import local_semantic_compare as compare
        fields = compare.inspect(before,after,name,None)
        if fields["status"] != "fields":
            raise runs.conflict("无法核验恢复记录对应的表头。")
        with project.transaction() as db:
            project.authorize(db,lease,"read")
            restart = storage.restart(db,args,fields["columns"])
    if table is None:
        table = task.inspect(before, after, digest, args, restart)
    with project.transaction() as db:
        project.authorize(db,lease,"read")
        if table["status"] in ("fields","paused"):
            storage.describe(db,table)
        if restart is not None:
            storage.confirm(db,args["restartId"])
        _confirm_table_source(db,project,lease,jobs,scope,key,source,check)
    return dict(reply,table=table)


def _confirm_table_source(db,project,lease,jobs,scope,key,source,check):
    # The comparison runs outside the read transaction. Recheck the scope and
    # immutable archive reference before returning any rows, including headers.
    jobs._chat(db, lease, scope[0])
    digest, summary = source
    row = db.execute("""SELECT rowid FROM workflow_comparisons
        WHERE chat=? AND workflow=? AND revision=? AND id=? AND sha=? AND summary=?""",
        (*scope, key, digest, summary)).fetchone()
    if not row:
        raise runs.conflict("核对期间归档已变化，请重新选择结果。")
    current = hashlib.sha256()
    with db.blobopen("workflow_comparisons","bundle",row[0],readonly=True) as blob:
        while part := blob.read(256 * 1024):
            current.update(part)
    if current.hexdigest() != digest:
        raise runs.conflict("核对期间归档内容已变化，请重新选择结果。")
    _confirm_revision(project,scope)
    check.finish()


def _table_bytes(bundle, name, output, side):
    from local_semantic_compare import Snapshot
    with zipfile.ZipFile(io.BytesIO(bundle)) as archive:
        entry = archive.getinfo(side + "/" + name)
        if entry.file_size > runs.MAX_BYTES:
            raise runs.conflict("表格超过重算容量。")
        pair_size = sum(archive.getinfo(prefix + "/" + name).file_size for prefix in ("before","after"))
        with archive.open(entry) as stream:
            data = Snapshot(bundle if len(bundle) <= pair_size else None, entry, stream)
    if data.sha256 != output[side + "Sha256"]:
        raise runs.conflict("表格与归档摘要不一致。")
    return data


def _mark_corrections(plan, paths):
    working = {e["path"]: e for e in plan.get("outputBaselines", []) if e["source"] == "working"}
    if (not isinstance(paths, list) or len(paths) > len(working)
            or any(not isinstance(p, str) or p not in working for p in paths)
            or len(set(paths)) != len(paths)):
        raise runs.conflict("人工修正标记与已核对的工作文件不一致，请重新预览。")
    for path in paths:
        working[path]["manualCorrection"] = True


def _request(project, lease, jobs, args, workflow, preview, secret):
    state = dag.load_workflow_state(project.path, workflow, include_relay=False)
    chat = args.get("chat")
    if not chat or chat != state.get("chatId") or state["id"] != workflow:
        raise runs.conflict("请在原工作流所属的会话中操作。")
    dag.check_workflow_scope(project.path, state, lease, chat)
    if args["action"] == "workflow-recompute-semantic-control":
        # A checkpoint edit invalidates the result, not the owner's ability to
        # stop the exact in-flight request. The control path returns no table.
        running_revision = args.get("workflowRevision")
        if not isinstance(running_revision, str) or not re.fullmatch("[0-9a-f]{64}", running_revision):
            raise runs.conflict("流程版本无效。")
        return _semantic_control(project, lease, jobs, state, running_revision, args)
    revision = dag.workflow_revision(state)
    if args.get("workflowRevision") != revision:
        if args["action"] == "workflow-recompute-semantic":
            import local_semantic_tasks as tasks
            tasks.release_obsolete(project, lease, _scope(state, args.get("workflowRevision")), args)
        raise runs.conflict("流程版本已变化，请刷新后再操作。")
    if args["action"] in HISTORY_READS:
        return _read_history(project, lease, jobs, state, revision, args)
    if args["action"] in ("workflow-recompute-semantic",SAVE_PROGRESS):
        return _semantic(project, lease, jobs, state, revision, args)
    if args["action"] in ("workflow-recompute-publication", "workflow-recompute-figure-apply",
                          "workflow-recompute-paper-preview", "workflow-recompute-paper-apply",
                          "workflow-recompute-revision-options", "workflow-recompute-revision-preview",
                          "workflow-recompute-revision-apply"):
        import local_workflow_publication
        return local_workflow_publication.request((project, lease, jobs), secret, state, revision, args)
    if args["action"] not in ("workflow-recompute-preview", "workflow-recompute"):
        import local_result_adoption
        return local_result_adoption.request(project, lease, jobs, state, revision, args)
    prepared, fingerprint = _review(project, lease, jobs, state, revision)
    plan = prepared["plan"]
    _still_current(project, prepared)
    if preview:
        return dict(plan=dict(plan, reviewId=program_review._issue(fingerprint)))
    approval = args.get("approval")
    if not isinstance(approval, dict):
        raise runs.conflict("重算需要先预览并由用户明确确认。")
    program_review.consume_once(approval.get("reviewId"), fingerprint)
    if approval.get("nodes") != [n["id"] for n in plan["nodes"]]:
        raise runs.conflict("确认的节点与当前计划不一致，请重新预览。")
    _mark_corrections(plan, approval.get("manualCorrections", []))
    before, after = runs.execute(project, lease, state, prepared)
    result, bundle = _comparison(_scope(state, revision), prepared, before, after)
    _publish(project, lease, jobs, state, prepared, result, bundle)
    return dict(result=result)


def handle(lib, key, args):
    target = lib._home_target_key(key)
    workflow = args.get("workflowId")
    if not isinstance(workflow, str) or not dag.WF_ID_RE.fullmatch(workflow):
        raise runs.conflict("无效的流程编号。")
    lookup = args["action"] in HISTORY_READS or args["action"] in (
        "workflow-recompute-semantic", "workflow-recompute-semantic-control")
    # Creating a Jobs instance can recover unrelated chat runs and deliver handoffs.
    select = lib.lane_reader if lookup or args["action"]==SAVE_PROGRESS else lib.selected
    with select(target) as (project, lease, jobs):
        project.check(lease, "read" if lookup else "write")
        if not lookup and (getattr(lib, "safe_mode", False) or process_monitor.project_safe_mode(project.path)):
            raise PermissionError("安全模式下不能重算。")
        try:
            if args["action"] in ("workflow-recompute", "workflow-recompute-change", SAVE_PROGRESS,
                                   "workflow-recompute-figure-apply", "workflow-recompute-paper-apply",
                                   "workflow-recompute-revision-apply"):
                restore = args["action"] == "workflow-recompute-change" and args.get("intent") == "restore"
                with dag.workflow_lock(project.path, workflow, restoring=restore):
                    return _request(project, lease, jobs, args, workflow, False, lib.member_key)
            reply = _request(project, lease, jobs, args, workflow, True, lib.member_key)
            if args["action"]=="workflow-recompute-semantic" and (
                    getattr(lib,"safe_mode",False) or process_monitor.project_safe_mode(project.path)):
                reply["table"].pop("canSaveCheckpoint",None)
            return reply
        except (DomainError, PermissionError):
            raise
        except (OSError, ValueError, KeyError, TypeError, AttributeError, zipfile.BadZipFile) as exc:
            raise runs.conflict("文件、回执或版本信息已变化，未保存部分结果。请重新核对。") from exc
