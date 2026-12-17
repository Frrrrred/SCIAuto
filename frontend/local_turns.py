"""Authorized session options, attachment snapshots, and provisional replies."""
import logging
from uuid import UUID, uuid5
import json
import re
import local_home
import local_memory_auto
import local_delegation
import local_data_figures
import local_models
import local_relay
from workbench import handoff_policy, task_state
from workbench import turns, supplements, tool_events, agent_exchange, compaction
from workbench.jobs import AlreadySubmitted, Jobs
from workbench.models import ChoiceError
from workbench.project import Busy


def fork(library,key,source,intent,turn=None):
    if not isinstance(intent,str) or not re.fullmatch(r"[a-f0-9]{32}",intent):
        raise ValueError("无效的分叉标识")
    with library.selected(key) as (project,lease,jobs),project.transaction(write=True) as db:
        project.authorize(db,lease,"write")
        parent=jobs._chat(db,lease,source)
        branch=uuid5(UUID(key),"fork/"+lease.sid+"/"+intent).hex
        db.execute("""CREATE TABLE IF NOT EXISTS chat_forks(branch TEXT PRIMARY KEY REFERENCES chats(id),
                   parent TEXT NOT NULL REFERENCES chats(id),generation INTEGER NOT NULL)""")
        db.execute("""CREATE TABLE IF NOT EXISTS fork_boundaries(branch TEXT PRIMARY KEY REFERENCES chat_forks(branch),
                   job TEXT NOT NULL REFERENCES jobs(id))""")
        previous=db.execute("""SELECT parent,generation,job FROM chat_forks LEFT JOIN fork_boundaries USING(branch)
                            WHERE branch=?""",(branch,)).fetchone()
        if previous and tuple(previous)!=(source,lease.generation,turn):
            raise Busy("分叉意图或工程授权已更改")
        if not previous:
            snapshot_branch(db,lease,parent,branch,turn)
        return {"project":key,"id":branch}


def snapshot_branch(db,lease,parent,branch,turn):
    db.execute("INSERT INTO chats VALUES(?,?,?,?)",(branch,lease.sid,parent["model"],parent["label"]))
    db.execute("INSERT INTO chat_forks VALUES(?,?,?)",(branch,parent["id"],lease.generation))
    db.execute("""CREATE TABLE IF NOT EXISTS fork_jobs(branch TEXT NOT NULL REFERENCES chats(id),
               job TEXT NOT NULL REFERENCES jobs(id), PRIMARY KEY(branch,job))""")
    completed=f"""FROM {turns.history_jobs(db)} scope JOIN jobs j ON j.id=scope.id
                  JOIN messages m ON m.job=j.id WHERE scope.chat=? AND j.actor=? AND j.status='done'
                  AND m.role='assistant'"""
    args=(parent["id"],lease.sid)
    if turn is not None:
        end=db.execute("SELECT m.n "+completed+" AND j.id=?",(*args,turn)).fetchone()
        if not end:
            raise ValueError("所选轮次不属于此会话的已完成回复")
        db.execute("INSERT INTO fork_boundaries VALUES(?,?)",(branch,turn))
        completed+=" AND m.n<=?"
        args+=tuple(end)
    db.execute("INSERT INTO fork_jobs SELECT ?,j.id "+completed,(branch,*args))
    turns.save(db,branch,parent["model"],turns.settings(db,parent["id"],parent["model"]))
    turns.save_routing_stage(db, branch, turns.routing_stage(db, parent["id"], parent["model"]))


def options(library, key, chat, version, model, values):
    with library.selected(key) as (project, lease, jobs):
        project.check(lease, "write")
        catalogue = library.manager.catalogue(library.endpoint)
        chosen = local_models.published(catalogue, version, model)
        with project.transaction(write=True) as db:
            project.authorize(db, lease, "write")
            row = jobs._chat(db, lease, chat)
            if (row["model"],row["label"]) != (chosen.id,chosen.display_name):
                raise ChoiceError("当前模型已改变")
            turns.save(db, chat, model, values, published=chosen)
    return {"options":values}


def context(project,lease,secret,prompt,files):
    return local_home.prepare_turn(project,lease,secret,prompt,None,files)


def _submitted_job(db, lease, chat, key):
    Jobs._chat(db, lease, chat)
    if turns.exists(db, "send_intents"):
        return db.execute("""SELECT j.id,j.status FROM send_intents s JOIN jobs j ON j.id=s.job
                             WHERE s.key=? AND j.chat=? AND j.actor=? AND j.generation=?""",
                          (key, chat, lease.sid, lease.generation)).fetchone()


def _outcome(db, lease, chat, key, status):
    notice = turns.failure_notice(db, lease, chat, key) if status == "failed" else None
    return {"status": status, **({"notice": notice} if notice else {})}


def turn_status(project, lease, chat, intent):
    key = local_models.submission_key(chat, intent)
    with project.transaction() as db:
        project.authorize(db, lease)
        job = _submitted_job(db, lease, chat, key)
        if not job:
            return {}
        return dict(_outcome(db, lease, chat, key, job["status"]), project=project.id, id=chat, intent=intent)


def ack_turn(project, lease, chat, intent):
    key = local_models.submission_key(chat, intent)
    with project.transaction(write=True) as db:
        project.authorize(db, lease, "write")
        job = _submitted_job(db, lease, chat, key)
        if not job or job["status"] not in {"done", "failed", "stopped"}:
            raise Busy("无法确认原消息的最终状态，请稍后核对。")
        if turns.exists(db, "turn_pending"):
            db.execute("DELETE FROM turn_pending WHERE job=? AND intent=?", (job["id"], intent))
    return {"acknowledged": True}


def _release_receipts(db, lease, chat, job):
    """Retire reminders for this submission only. Keep both idempotency records."""
    released = {}
    if turns.exists(db, "turn_pending"):
        row = db.execute("SELECT intent FROM turn_pending WHERE job=?", (job,)).fetchone()
        if row:
            released["turnIntent"] = row[0]
            db.execute("DELETE FROM turn_pending WHERE job=?", (job,))
    if local_home._pending(db, chat):
        row = db.execute("SELECT intent FROM home_submissions WHERE chat=? AND actor=? AND generation=?",
                         (chat, lease.sid, lease.generation)).fetchone()
        if row:
            first = _submitted_job(db, lease, chat, local_models.submission_key(chat, row[0]))
            if first and first["id"] == job:
                released["homeIntent"] = row[0]
                db.execute("DELETE FROM home_pending WHERE chat=?", (chat,))
    return released


def _unconfirmed_owner(db, lease, chat, job):
    Jobs._chat(db, lease, chat)
    row = db.execute("""SELECT owner_pid,owner_birth FROM jobs
        WHERE id=? AND chat=? AND actor=? AND generation=? AND status='unknown'""",
        (job, chat, lease.sid, lease.generation)).fetchone()
    if not row:
        raise Busy("原任务状态或授权已变化，请刷新会话。")
    if turns.exists(db, "finished_research") and db.execute(
            "SELECT 1 FROM finished_research WHERE job=?", (job,)).fetchone():
        raise Busy("本轮仍有待恢复的结果，已保留原任务。")
    return tuple(row)


def release_unconfirmed_turn(library, key, chat, job):
    """Human acknowledgement ends the local wait. Never infer a remote cancellation."""
    from workbench import identity, turn_permission

    local_home.validate_intent(chat)
    local_home.validate_intent(job)
    with library.lane_reader(key) as (project, lease, _), library.uncertain_lock:
        retained = library.uncertain.get(job)
        with project.transaction(write=True) as db:
            project.authorize(db, lease, "write")
            owner = _unconfirmed_owner(db, lease, chat, job)
            ended = (retained[0].retained_after_run(job, project, lease, chat, owner) if retained
                     else identity.definitely_exited(*owner))
            if not ended:
                raise Busy("还不能确认本地执行已结束，请稍后刷新。")
            receipts = _release_receipts(db, lease, chat, job)
            db.execute("UPDATE jobs SET status='stopped',stopped=1 WHERE id=?", (job,))
            db.execute("INSERT INTO changes(event,actor,subject) VALUES('released_unknown_turn',?,?)",
                       (lease.sid, job))
            turn_permission.settle(db, job, "stopped")
        if retained:
            jobs, grant = retained
            jobs.release_retained(job)
            jobs.project.leave(grant)
            jobs.project.close()
            del library.uncertain[job]
    library._publish_event("turn", project=key, chat=chat)
    return dict(project=key, chat=chat, job=job, released=True, **receipts)


def turn_result(project, lease, chat, submission, status, intent=None):
    if intent:
        receipt = turn_status(project, lease, chat, intent)
        if not receipt:
            raise Busy("发送回执与当前会话或授权不符")
        return receipt
    if status != "failed":
        return {"status": status}
    with project.transaction() as db:
        project.authorize(db, lease)
        return _outcome(db, lease, chat, submission[0], status)


def send(library,key,chat,version,model,intent,prompt,options,files,reviewer=None,decision=None,track_receipt=False,*,relay=None):
    from workbench.parallel_subagents import reviewer_policy
    if type(track_receipt) is not bool or (track_receipt and (decision is not None or relay is not None)):
        raise ValueError("消息回执跟踪选项无效")
    tracked = intent if track_receipt else None
    policy=reviewer_policy(reviewer)
    local_home.validate_draft(prompt,files)
    validated_opts = turns.validate(model,options)
    response_style = str(validated_opts.get("responseStyle") or "")
    core_options = {"effort": validated_opts["effort"], "mode": validated_opts["mode"]}
    submission = local_models.submission(
        chat,
        intent,
        model,
        [prompt, core_options["effort"], core_options["mode"], files]
        + ([response_style] if response_style else [])
        + ([decision] if decision is not None else [])
        + ([policy] if policy["mode"] != "auto" else []),
    )
    with library.selected(key) as (project,lease,jobs):
        previous = jobs.submitted(lease,chat,submission)
        if previous:
            return turn_result(project,lease,chat,submission,previous,tracked)
        user_draft = decision is None and relay is None
        refs,connector=research_selection(project,lease,core_options if user_draft else None,files,library.connector_trust)
        sources=[]
        explicit=[]
        inputs = [] if model.startswith("ccs-via-official--") else None
        mention_context = {}
        if relay is not None:
            # Stored handoff text can quote @file: syntax. It has no authority to expand attachments.
            with project.transaction(write=True) as db:
                project.authorize(db,lease,"write")
                if not local_relay.check_memory(db,lease,chat,submission,relay,explicit):
                    return {"status":"stopped"}
            attachments,text=[],prompt
        else:
            attachments, text = local_home.prepare_turn(
                project, lease, library.member_key, prompt, None, refs, library=library, sources=sources,
                chat=chat, memory_sources=explicit, official_inputs=inputs,
                mention_context=mention_context,
                reuse_turn_history=user_draft, allow_turn_refs=user_draft, allow_page_selection=user_draft)
        text=local_delegation.with_role(project,lease,jobs,chat,text,memory_sources=explicit)
        cat = library.manager.catalogue(library.endpoint)
        choice = local_models.published(cat,version,model)
        import local_host_desktop
        prefs_snap = local_host_desktop.preferences(library)
        with project.transaction() as db:
            project.authorize(db,lease)
            effective_policy=handoff_policy.effective(db,prefs_snap,chat)
        turn = {
            "draft": prompt,
            "files": attachments,
            **mention_context,
            "options": core_options,
            "skillSources": sources,
            "reviewerPolicy": reviewer_policy(policy, cat),
            "handoffPolicy": effective_policy,
        }
        if inputs:
            turn["officialInputs"] = inputs
        if tracked:
            turn["receiptIntent"] = tracked
        if response_style:
            turn["responseStyle"] = response_style
        if decision is not None:
            turn["decision"] = decision
        if relay is not None:
            turn["relay"] = True
        db_prompt = local_home.queue_prompt(text, turn)
        # Automatic handoffs can include a transcript, and decisions can quote prior actions.
        recall_library = library if user_draft else None
        turn["memorySources"]=local_memory_auto.for_turn(project,lease,prompt,text,explicit,library=recall_library)
        if connector:turn["researchConnector"]=connector
        try:
            check_relay=(lambda db:local_relay.verify_send(db,lease,chat,submission,relay)) if relay is not None else None
            task = jobs.enqueue(lease,chat,cat,db_prompt,submission=submission,expected=choice,turn=turn,open_chat=check_relay)
        except AlreadySubmitted as previous:
            return turn_result(project,lease,chat,submission,previous.status,tracked)
        return turn_result(project,lease,chat,submission,jobs.run(task),tracked)


def _connector_ref(options,files):
    connectors=[item for item in files if isinstance(item,dict) and "researchConnector" in item]
    if not connectors:return None
    if len(connectors)!=1 or (options or {}).get("mode")!="research" or connectors[0].keys()!={"researchConnector"}:
        raise ValueError("一次科研发送仅能授权一个连接器")
    return connectors[0]


def research_selection(project,lease,options,files,trust_for=None):
    import local_mcp
    ref=_connector_ref(options,files)
    if ref is None:return files,None
    selection=ref["researchConnector"]
    config=local_mcp.selected_config(project,lease,selection)
    local_mcp.approved(config,trust_for(selection["name"]) if trust_for else None)
    return [item for item in files if item is not ref],selection.copy()


def active_job(db, lease, chat):
    return db.execute("""SELECT CASE WHEN generation=:generation THEN id END AS id,
        CASE WHEN generation=:generation THEN j.status ELSE 'unknown' END AS status,stopped,generation
        FROM jobs j WHERE chat=:chat AND actor=:sid AND status IN ('queued','armed','sent','unknown')
        ORDER BY generation<>:generation DESC,j.status='unknown' DESC,rowid DESC LIMIT 1""",
        dict(chat=chat,sid=lease.sid,generation=lease.generation)).fetchone()


def _inbox_state(db, lease, chat, model, preferences):
    from workbench import turn_decisions
    row = active_job(db, lease, chat)
    faults = set()
    state = task_state.by_chat(db,lease,[chat],faults=faults)[chat]
    result = {"options": turns.settings(db,chat,model), "active": row and row["status"],
              "taskState": state,
              "handoffPolicy": handoff_policy.effective(db,preferences,chat),
              "turnDecision": None if faults else turn_decisions.current(db,lease,chat,model)}
    target = None
    if turns.exists(db,"clean_handoffs"):
        target = db.execute("SELECT chat,result FROM clean_handoffs WHERE source=? ORDER BY rowid DESC LIMIT 1",(chat,)).fetchone()
        if target:
            result["handoffTargetChat"] = target[0]
    if turns.exists(db,"context_samples"):
        sample=db.execute("SELECT s.stats FROM context_samples s WHERE s.chat=? AND s.actor=? AND s.generation=? AND s.job=(SELECT id FROM jobs WHERE chat=s.chat AND actor=s.actor AND generation=s.generation ORDER BY rowid DESC LIMIT 1)",(chat,lease.sid,lease.generation)).fetchone()
        sample=json.loads(sample[0]) if sample else {}
        result["contextSample"]=sample if sample.get("model")==model else None
    return result, row, target


def inbox_summary(db, jobs, lease, chat, preferences):
    from workbench import tool_permissions
    model = jobs._chat(db, lease, chat)["model"]
    result, _, _ = _inbox_state(db, lease, chat, model, preferences)
    # The full tool history decorates these same scoped calls with display labels.
    calls = tool_permissions.listing(db, tool_permissions.scope(chat,lease))["calls"]
    result["toolPermissions"] = {"calls": calls}
    return result


def _progress_fields(db, chat, lease):
    import local_goal_store
    import local_tool_permissions
    goals = [local_goal_store.public(s) for s in local_goal_store.rows(db, chat, lease)]
    return goals, local_tool_permissions.history(db, chat, lease, goals)


def _validate_progress_revision(revision):
    if revision is not None and (not isinstance(revision, dict) or set(revision) != {"past","latest","permissions"}
            or not all(isinstance(v, str) and re.fullmatch("[0-9a-f]{64}", v) for v in revision.values())):
        raise ValueError("进度版本无效，请重新读取。")


def _goal_delta(revision, version, goals, latest):
    if not revision or revision["past"] != version["past"]:
        return {"goals": goals}
    if revision["latest"] == version["latest"]:
        return {}
    return {"latestGoal": latest} if latest else {"goals": goals}


def progress(db, project, chat, lease, revision):
    from workbench.dag_receipts import digest
    _validate_progress_revision(revision)
    goals, permissions = _progress_fields(db, chat, lease)
    # A changed order, removed goal or new identity requires a fresh goal list.
    # Recompute public state before hashing: the process owner may have exited.
    scope = (project, chat, lease.sid, lease.generation, lease.role)
    latest = goals[-1] if goals else None
    # Keep the three existing cursor fields. A task-only transition must invalidate
    # the approval snapshot, while idle polls keep the original four-field envelope.
    state = task_state.by_chat(db,lease,[chat])[chat]
    version = dict(past=digest([scope, goals[:-1], latest and latest["id"]]),
                   latest=digest([scope, latest]), permissions=digest([scope, permissions, state]))
    job = active_job(db, lease, chat)
    result = dict(project=project, id=chat, stopId=_stop_id(job, lease), revision=version)
    result.update(_goal_delta(revision, version, goals, latest))
    if not revision or revision["permissions"] != version["permissions"]:
        result["toolPermissions"] = permissions
        result["taskState"] = state
    return result


def view(db, jobs, lease, chat, model, preferences):
    import local_file_changes
    jobs._chat(db, lease, chat)
    result, row, target = _inbox_state(db, lease, chat, model, preferences)
    result.update(stopId=None, messages=turns.history(db,chat,display=True))
    result["pendingTurn"] = turns.pending_receipt(db, lease, chat)
    if row and row["status"] == "unknown" and row["generation"] == lease.generation and lease.role != "reader":
        result["unconfirmedJob"] = row["id"]
    result["ownContinuation"] = local_relay.public(local_relay.status(db,lease,chat))
    result.update(result["ownContinuation"])
    if target:
        original=json.loads(target[1])
        result.update({k:original[k] for k in ("continuationStatus","reason") if k in original})
        result.update(local_relay.public(local_relay.status(db,lease,target[0])))
    pending(db, jobs.live, lease, row, result)
    result["canSupplement"]=bool(row and result["stopId"] and turns.exists(db,"research_runs") and db.execute("SELECT 1 FROM research_runs WHERE job=?",(row["id"],)).fetchone())
    result["goals"], result["toolPermissions"] = _progress_fields(db, chat, lease)
    from workbench import instruction_layers
    instruction_layers.decorate(db,chat,result["messages"])
    from workbench import skill_sources
    skill_sources.decorate(db,chat,result["messages"])
    from workbench import memory_policy
    memory_policy.decorate(db,chat,result["messages"],lease=lease)
    result["compaction"] = compaction.current(db, lease, chat)
    result["agentMessages"]=agent_exchange.history(db,lease,chat)
    result["fileChanges"]=local_file_changes.history(db,lease,chat)
    result["toolEventStream"]={"head":tool_events.head(db,lease,chat),"generation":lease.generation}
    sample = result.get("contextSample") or {}
    handoff = None
    if sample.get("job") and turns.exists(db,"handoff_publications"):
        handoff = db.execute("SELECT status FROM handoff_publications WHERE job=?",(sample["job"],)).fetchone()
    result["handoffPublication"] = handoff[0] if handoff else None
    result["autoHandoffEnabled"] = result["handoffPolicy"]["autoHandoff"]
    return result | local_delegation.overview(db,chat) | {"join":local_delegation.local_join.latest(db,chat,lease),
            "supplements":supplements.listing(db,lease,chat),"dataFigures":local_data_figures.chat_figures(db,chat)}


def workspace_details(path, chat):
    from workbench import harness_chat
    return {"pendingPlan": harness_chat.pending_plan_card(path,chat),
            "handoffBanner": _read_handoff_banner(path,chat),
            "handoffBootstrap": get_chat_bootstrap(path,chat)}


def _save_chat_bootstrap(project_path, clean_id: str, payload: dict) -> None:
    from pathlib import Path
    if project_path is None or not re.fullmatch(r"[A-Za-z0-9_-]{4,64}", str(clean_id or "")):
        return
    bdir = Path(project_path).resolve() / ".sciauto" / "chat_bootstraps"
    bdir.mkdir(parents=True, exist_ok=True)
    target = bdir / f"{clean_id}.json"
    tmp = bdir / f".{clean_id}.tmp"
    tmp.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
    tmp.replace(target)


def get_chat_bootstrap(project_path, chat_id: str) -> dict | None:
    from pathlib import Path
    if project_path is None or not re.fullmatch(r"[A-Za-z0-9_-]{4,64}", str(chat_id or "")):
        return None
    import sqlite3
    from contextlib import closing
    db_file=Path(project_path)/".sciauto/project.sqlite3"
    if db_file.is_file():
        with closing(sqlite3.connect(db_file.resolve().as_uri()+"?mode=ro",uri=True)) as db:
            if turns.exists(db,"clean_handoffs"):
                row=db.execute("SELECT result FROM clean_handoffs WHERE chat=?",(chat_id,)).fetchone()
                if row:
                    return dict(json.loads(row[0]),chatId=chat_id)
    target = Path(project_path).resolve() / ".sciauto" / "chat_bootstraps" / f"{chat_id}.json"
    if not target.is_file():
        return None
    try:
        data = json.loads(target.read_text(encoding="utf-8"))
        return data if isinstance(data, dict) else None
    except Exception:
        return None


class _OtherSessionHandoff(ValueError):
    pass


def _handoff_file(root, chat):
    from workbench import manuscript_io
    from workbench.process_handoff import BEGIN as begin, END as end
    selected = None
    expected_block = None
    for rel in ("Process.md", "docs/HANDOFF.md"):
        path, _ = manuscript_io.check_path(root, rel, write=False)
        if not path.is_file():
            continue
        text = path.read_text(encoding="utf-8-sig")
        if begin in text or end in text:
            if text.count(begin) != 1 or text.count(end) != 1 or text.index(begin) > text.index(end):
                raise ValueError("交接文档的自动维护段不完整")
            block = text.split(begin, 1)[1].split(end, 1)[0]
            marker = re.search(r"^- 来源会话标识: \x60([^\x60]+)\x60", block, re.M)
            if not marker:
                raise ValueError("交接文档缺少来源会话标识")
            if marker[1] not in (chat, chat[:16], "workspace-manual"):
                raise _OtherSessionHandoff("交接文档属于另一来源会话")
            if expected_block is not None and block != expected_block:
                raise ValueError("两份交接文档的发布版本不一致")
            expected_block = block
        if selected is None:
            selected = rel, text
    return selected


def _read_handoff_banner(proj_path, chat):
    if proj_path is None:
        return None
    try:
        selected = _handoff_file(proj_path, chat)
    except (ValueError, OSError):
        return None
    if selected:
        path, text = selected
        return dict(ready=True, path=path, lines=len(text.splitlines()), preview=text[:600], sourceChat=chat)


def _build_clean_bootstrap_and_relay_dags(project_path, source_chat: str, clean_id: str, handoff_path: str, handoff_text: str, custom_note: str = "") -> tuple[str, list[str]]:
    from pathlib import Path
    from workbench import dag_executor

    parts: list[str] = []
    agents_file = Path(project_path) / "AGENTS.md"
    if agents_file.is_file():
        try:
            agents_snip = agents_file.read_text(encoding="utf-8", errors="replace").strip()[:1200]
            if agents_snip:
                parts.append(f"【工程协作规范 `AGENTS.md` 摘要】\n{agents_snip}")
        except OSError:
            pass
    if handoff_text:
        parts.append(f"请阅读工程交接文档 `{handoff_path}`（包含已完成事项、关键决策与阴性结论、未完成待办）并继续推进：\n\n{handoff_text}")
    else:
        parts.append("此来源会话尚无交接文档。")

    relayed_workflows = [wf["id"] for wf in dag_executor.list_active_workflows(project_path,source_chat)
                         if wf.get("status") != "complete"]
    if relayed_workflows:
        parts.append(
            f"【已绑定跨窗口可恢复 DAG 工作流句柄】：`{', '.join(relayed_workflows)}`"
            "（可直接调用 `sciauto_dag_workflow(action='resume', workflow_id=...)` 零损耗续跑剩余波次）。"
        )
    if custom_note.strip():
        parts.append("补充指示：" + custom_note.strip())
    return "\n\n".join(parts), relayed_workflows


def _verified_snapshot(snap):
    from workbench import commit_queue
    commit_queue.verify_snapshot(snap[0], snap[1])
    return "Process.md", snap[0]


def _relay_document(root, source, policy, job, publication, snap):
    from workbench import process_handoff
    # A named job pins its immutable snapshot. Manual continuation honors later edits
    # only when they belong to this conversation or to the whole project.
    if job:
        if snap:
            return _verified_snapshot(snap)
        found = _handoff_file(root, source)
        if not found or publication[2][:200] not in found[1]:
            raise ValueError("旧发布记录与当前文档版本不符")
        return found
    try:
        found = _handoff_file(root, source)
    except _OtherSessionHandoff:
        if not snap:
            return "Process.md", process_handoff.render_process_block(root, source, policy)
        found = None
    if found:
        return found
    if snap:
        return _verified_snapshot(snap)
    maintained = process_handoff.auto_maintain_process_md(root, chat_id=source, policy=policy)
    return "Process.md", maintained["content"]


def _reserve_clean_chat(
    library,
    key,
    source,
    intent,
    *,
    custom_note="",
    job=None,
    auto_continue: bool = False,
    continuation_runner=None,
):
    """Create a clean chat from an immutable, source-scoped handoff with AGENTS.md + Process.md + DAG relay + bounded auto-continuation."""
    import hashlib
    from workbench.event_log import get_workspace_guard_lock
    if not isinstance(intent, str) or not re.fullmatch(r"[a-f0-9]{32}", intent):
        raise ValueError("无效的交接窗口标识")
    from local_host_desktop import preferences
    prefs = preferences(library)
    result = None
    src_depth = 0
    with library.selected(key) as (project, lease, jobs), get_workspace_guard_lock(project.path), project.transaction(write=True) as db:
        project.authorize(db, lease, "write")
        parent = jobs._chat(db, lease, source)
        clean_id = uuid5(UUID(key), "handoff/" + lease.sid + "/" + intent).hex
        db.execute("CREATE TABLE IF NOT EXISTS clean_handoffs(chat TEXT PRIMARY KEY, source TEXT, job TEXT, note TEXT, result TEXT)")
        old = db.execute("SELECT source,job,note,result FROM clean_handoffs WHERE chat=?", (clean_id,)).fetchone()
        if old:
            if (old[0], old[1], old[2]) != (source, job, custom_note):
                raise ValueError("交接请求与已记录的来源或备注不一致")
            prior=json.loads(old[3])
            if bool(prior.get("requestedAuto",False)) != bool(auto_continue) and "requestedAuto" in prior:
                raise ValueError("同一交接请求变更了续作模式")
            return prior
        if db.execute("SELECT 1 FROM chats WHERE id=?", (clean_id,)).fetchone():
            raise ValueError("旧交接请求缺少来源，请使用新的请求标识")
        publication = None
        if turns.exists(db, "handoff_publications"):
            publication = db.execute("""SELECT p.job,p.status,p.summary FROM handoff_publications p JOIN jobs j ON j.id=p.job
                WHERE j.chat=? AND j.actor=? AND j.generation=? AND (? IS NULL OR p.job=?) ORDER BY j.rowid DESC LIMIT 1""",
                (source, lease.sid, lease.generation, job, job)).fetchone()
        if job and not publication or publication and publication[1] != "published":
            raise ValueError("指定交接尚未成功发布")
        snap = None
        if publication and turns.exists(db, "handoff_snapshots"):
            snap = db.execute("SELECT content,sha FROM handoff_snapshots WHERE job=?", (publication[0],)).fetchone()
        policy = handoff_policy.effective(db, prefs, source)
        path, text = _relay_document(project.path, source, policy, job, publication, snap)
        sha = hashlib.sha256(text.encode()).hexdigest()
        prev=db.execute("SELECT result FROM clean_handoffs WHERE chat=?",(source,)).fetchone()
        prev_boot = json.loads(prev[0]) if prev else (get_chat_bootstrap(project.path, source) or {})
        src_depth = int(prev_boot.get("relayDepth") or 0)
        next_depth = src_depth + 1
        bootstrap, relayed_wfs = _build_clean_bootstrap_and_relay_dags(project.path, source, clean_id, path, text, custom_note)
        db.execute("INSERT INTO chats VALUES(?,?,?,?)", (clean_id, lease.sid, parent["model"], parent["label"]))
        if parent["model"]:
            turns.save(db, clean_id, parent["model"], turns.settings(db, source, parent["model"]))
        turns.save_routing_stage(db, clean_id, turns.routing_stage(db, source, parent["model"]))
        result = dict(project=key, id=clean_id, sourceChat=source, handoffPath=path, bootstrapPrompt=bootstrap,
                      relayedWorkflows=relayed_wfs, relayDepth=next_depth,
                      publicationJob=publication[0] if publication else None, handoffSha256=sha)
        result.update(requestedAuto=bool(auto_continue),continuationStatus="manual")
        if auto_continue:
            if not parent["model"] or next_depth>policy["maxRelayDepth"] or not policy["autoHandoff"]:
                result.update(continuationStatus="blocked",reason="未选模型、已关闭自动续接或已达上限")
            else:
                result["continuationStatus"]="pending"
                local_relay.reserve(db,lease,result,parent["model"],turns.settings(db,clean_id,parent["model"]),policy)
        db.execute("INSERT INTO clean_handoffs VALUES(?,?,?,?,?)", (clean_id, source, job, custom_note, json.dumps(result)))
    # This JSON is the legacy export. SQLite is authoritative across a crash.
    _save_chat_bootstrap(project.path,clean_id,dict(result,chatId=clean_id))
    return result


def handoff_clean_chat(library,key,source,intent,*,custom_note="",job=None,auto_continue=False,continuation_runner=None):
    result=_reserve_clean_chat(library,key,source,intent,job=job,custom_note=custom_note,auto_continue=auto_continue)
    with library.selected(key) as (p,lease,_),p.transaction(write=True) as db:
        p.authorize(db,lease,"write")
        row=local_relay.reconcile(db,lease,result["id"])
    result.update(local_relay.public(row))
    if row and row["state"]=="pending":
        if callable(continuation_runner):
            continuation_runner(result["id"],result["bootstrapPrompt"])
        elif getattr(library,"endpoint",None) and getattr(library,"manager",None):
            local_relay.wake(library,key,result["id"])
    if result is not None and hasattr(library, "_publish_event"):
        library._publish_event(
            "handoff",
            project=key,
            chat=source,
            payload={
                "sourceChat": source,
                "targetChat": result["id"],
                "nextChatId": result["id"],
                "job": job or "",
                "handoffPath": result["handoffPath"],
                "relayedWorkflows": result.get("relayedWorkflows", []),
                "autoContinued": bool(result.get("autoContinued")),
            },
        )
    return result


def auto_relay_clean_chat(
    library,
    key: str,
    source: str,
    *,
    job: str | None = None,
    custom_note: str = "",
    auto_continue: bool = True,
    continuation_runner=None,
) -> dict:
    """Deterministic claim-once automatic clean-session relay triggered at the hard context watermark (82%)."""
    import hashlib
    deterministic_intent = hashlib.sha256(f"auto-relay:{key}:{source}:{job or 'latest'}".encode("utf-8")).hexdigest()[:32]
    return handoff_clean_chat(
        library,
        key,
        source,
        deterministic_intent,
        custom_note=custom_note,
        job=job,
        auto_continue=auto_continue,
        continuation_runner=continuation_runner,
    )


def change_note(library,key,chat,job,intent,action,*args):
    local_home.validate_intent(intent)
    with library.selected(key) as (project,lease,jobs), project.transaction(write=True) as db:
        project.authorize(db,lease,"write")
        jobs._chat(db,lease,chat)
        supplements.editable(db,lease,chat,job)
        action(db,job,intent,*args)
        return {"supplements":supplements.listing(db,lease,chat)}


def _live_job(row, lease):
    return row and not row["stopped"] and row["generation"] == lease.generation and row["status"] != "unknown"


def _stop_id(row, lease):
    return row["id"] if _live_job(row, lease) and lease.role != "reader" else None


def pending(db, live, lease, row, result):
    if not _live_job(row, lease):
        return
    result["stopId"] = _stop_id(row, lease)
    if not turns.exists(db, "conversation_turns"):
        return
    draft = db.execute("SELECT draft FROM conversation_turns WHERE job=?", (row["id"],)).fetchone()
    if draft:
        if hasattr(live, "has_meta") and live.has_meta(row["id"]):
            rich = live.read_rich(row["id"])
            result["preview"] = {"prompt": draft[0], **rich}
        else:
            result["preview"] = {"prompt": draft[0], "text": live.read(row["id"])}
