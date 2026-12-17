"""Pure-MIT Codex-inspired Mission Control & Cross-Session Attention Inbox (`workbench/mission_control.py`).

Aggregates live blocking decisions across projects/sessions (Plan approvals, `sciauto_ask_question`,
tool permissions, policy-driven context handoffs, `MemoryFabric` proposals, and scheduled automation alerts)
alongside concurrent session/DAG/subagent Mission Control cards with Step k/N progress, humanized
live Focus, and +additions/-deletions diff metrics.
"""
from __future__ import annotations

from contextlib import ExitStack, contextmanager, suppress
from hashlib import sha256
import json
import math
from pathlib import Path
import sqlite3
import time
from uuid import uuid4

from . import automations, dag_executor, experience_evolver, memory_fabric, parallel_subagents, turn_decisions
from . import file_diff, handoff_policy, mission_pending, session_plan, task_state
from .project import Busy, Project


_READ_ERRORS = (OSError, ValueError, TypeError, KeyError, AttributeError, sqlite3.Error, Busy)

HUMANIZED_TOOL_NAMES: dict[str, str] = {
    "sciauto_list_files": "浏览工程目录",
    "sciauto_read_file": "读取工程文件",
    "sciauto_write_file": "写入工程文件",
    "sciauto_edit_file": "修订工程文件",
    "sciauto_run_python": "运行 Python 科研计算",
    "sciauto_run_r": "运行 R 统计分析",
    "sciauto_run_command": "执行受控终端命令",
    "sciauto_notebook_cell": "运行 Notebook 单元",
    "sciauto_persistent_notebook_cell": "运行持久 Jupyter 内核单元",
    "sciauto_literature_search": "检索学术文献数据库",
    "sciauto_literature_read": "研读文献全文",
    "sciauto_compile_manuscript": "编译学术文稿 PDF",
    "sciauto_delegate_subagent": "委派专职子智能体",
    "sciauto_delegate_parallel": "并行调度异构评审子智能体",
    "sciauto_harness_manage": "更新科研阶段契约",
    "sciauto_verify_references": "逐条核验引文与 DOI",
    "sciauto_humanize_prose": "精修学术表达语感",
    "sciauto_plan_update": "更新当前研究步骤清单",
    "sciauto_memory_store": "记录工程科研记忆",
    "sciauto_memory_recall": "检索工程科研记忆",
    "sciauto_handoff_pack": "生成 Process.md 交接摘要",
    "sciauto_ask_question": "等待研究者决策确认",
}


def humanize_focus_phrase(raw_text: str) -> str:
    txt = str(raw_text or "").strip()
    if not txt:
        return "就绪待命"
    for key, label in HUMANIZED_TOOL_NAMES.items():
        if key in txt:
            txt = txt.replace(key, label)
    if txt.startswith("sciauto_"):
        clean = txt.removeprefix("sciauto_").replace("_", " ")
        return f"执行科研操作 ({clean})"
    return txt[:96]


def _count(value):
    try:
        return max(0, int(value or 0))
    except (TypeError, ValueError, OverflowError):
        return 0


def _tools(message):
    return message.get("tools") or ([message["tool"]] if message.get("tool") else [])


def _inline_diff(change):
    added = _count(change.get("addedLines") or change.get("additions"))
    removed = _count(change.get("deletedLines") or change.get("deletions"))
    if added or removed or not isinstance(change.get("diff"), str):
        return added, removed
    lines = change["diff"].splitlines()
    return (sum(line.startswith("+") and not line.startswith("+++") for line in lines),
            sum(line.startswith("-") and not line.startswith("---") for line in lines))


def _diff_stats(conv):
    changes = conv.get("fileChanges") or []
    if changes:
        counts = [_inline_diff(change) for change in changes]
        return dict(filesChanged=len(changes), additions=sum(a for a, _ in counts), deletions=sum(d for _, d in counts))
    tools = [t for msg in (conv.get("messages") or [])[-6:] for t in _tools(msg) if isinstance(t, dict)]
    paths = {str(t["path"]) for t in tools if (t.get("diffAdd") or t.get("diffDel")) and t.get("path")}
    return dict(filesChanged=len(paths), additions=sum(_count(t.get("diffAdd")) for t in tools),
                deletions=sum(_count(t.get("diffDel")) for t in tools))


def _session_details(db, lease, cid, conv):
    # Only fill in missing data, using the same actor and generation as the task list.
    if not isinstance(conv.get("sessionPlan"), dict):
        with suppress(*_READ_ERRORS):
            conv["sessionPlan"] = session_plan._read_raw_plan(db, lease, cid)
    stats = conv["diffStats"]
    if stats["filesChanged"] and not stats["additions"] and not stats["deletions"] and conv.get("fileChanges"):
        with suppress(*_READ_ERRORS):
            rows = db.execute("""SELECT before, after FROM session_file_changes
                WHERE chat=? AND actor=? AND generation=? ORDER BY rowid LIMIT 12""", (cid, lease.sid, lease.generation))
            for before, after in rows:
                for hunk in file_diff.hunks(before, after):
                    stats["additions"] += hunk["added"]
                    stats["deletions"] += hunk["removed"]


def _progress(done, total, label=None):
    return {"done": done, "total": total, "label": label or f"{done} / {total}"}


def _plan_progress(steps):
    remaining = [s for s in steps if s.get("status") not in ("done", "completed", "verified")]
    done = len(steps) - len(remaining)
    current = next((s for s in remaining if s.get("status") in ("in_progress", "running")),
                   remaining[0] if remaining else steps[-1])
    return _progress(done, len(steps)), humanize_focus_phrase(current.get("title"))


def _goal_progress(goal):
    tasks = goal["tasks"]
    states = goal.get("nodeStates") or {}
    running = next((tasks[k] for k, state in states.items() if state == "running" and k in tasks), None)
    focus = running.get("title") if isinstance(running, dict) else goal.get("objective") or "并行 DAG 目标"
    done = tasks.keys() & (goal.get("done") or ())
    return _progress(len(done), len(tasks)), humanize_focus_phrase(focus)


def _tool_progress(tools):
    last = tools[-1] if isinstance(tools[-1], dict) else {}
    focus = last.get("summary") or last.get("label") or last.get("name") or "已完成工具核验"
    return _progress(len(tools), len(tools), f"{len(tools)} 步完成"), humanize_focus_phrase(focus)


def _message_progress(messages, count=None):
    if not messages:
        return _progress(0, 0, "待启动"), "等待输入研究问题"
    tools = _tools(messages[-1])
    if tools:
        return _tool_progress(tools)
    snippet = str(messages[-1].get("content") or "").strip().splitlines()
    turns = max(1, (count or len(messages)) // 2)
    return _progress(turns, turns, f"{turns} 轮对话"), snippet[0][:56] if snippet else "已完成回复"


def _live_progress(conv):
    preview = conv.get("preview") or {}
    total = _count(preview.get("stepTotal"))
    if conv.get("active") and total:
        focus = preview.get("focus") or preview.get("toolLabel") or preview.get("tool") or "正在推理与综合证据…"
        return _progress(min(_count(preview.get("stepIndex")), total), total), humanize_focus_phrase(focus)


def _session_progress(conv):
    if progress := _live_progress(conv):
        return progress
    steps = (conv.get("sessionPlan") or {}).get("steps") or []
    if steps and all(isinstance(s, dict) for s in steps):
        return _plan_progress(steps)
    goals = conv.get("goals")
    if goals and goals[-1].get("tasks"):
        return _goal_progress(goals[-1])
    return _message_progress(conv.get("messages"), conv.get("messageCount"))


def _decision_item_id(pid, cid, decision):
    # Clients key draft answers by item id. A new turn must never inherit those drafts.
    ref = json.dumps(turn_decisions.decision_reference(decision), sort_keys=True)
    category = "ask" if decision["kind"] == "answer" else "plan"
    return f"inbox:{category}:{pid}:{cid}:{sha256(ref.encode()).hexdigest()}"


def _parallel_missions(projects, tasks):
    owners = {}
    for task in tasks:
        project = projects.get(task.get("project"))
        if project and project.get("workdir") and task.get("id"):
            owners[(str(project["workdir"]), task["id"])] = project
    for scope, job, lane in parallel_subagents.active_lanes(owners):
        project = owners[scope]
        used, limit = lane["roundsUsed"], lane["maxRounds"]
        status = "stalled" if lane["stallDetected"] else lane["status"]
        yield {
            "id": f"subagent:{job}:{lane['childId']}", "kind": "subagent",
            "projectId": project["id"], "projectTitle": project.get("title") or project["id"],
            "chatId": scope[1], "title": lane["role"] or lane["childId"], "model": lane["model"],
            "mode": "subagent", "status": status,
            "stepProgress": {"done": used, "total": limit, "label": f"已用 {used} / {limit} 轮"},
            "focus": humanize_focus_phrase(lane.get("objective") or lane["summary"] or lane["role"]),
            "elapsedLabel": {"queued": "排队中", "running": "运行中", "stalled": "进展停滞"}[status],
        }


def _action(scope, item_id, kind, title, detail, **data):
    return {**scope, "id": item_id, "kind": kind, "severity": "action_required",
            "title": title, "subtitle": f"{scope['projectTitle']} · {detail}", **data}


def _memory_card(scope, entry, key):
    fields = dict(subKind="memory_entry", memoryId=key, memoryRevision=entry["revision"])
    if entry["needsClassification"]:
        fields.update(needsClassification=True, claimTypes={
            kind: memory_fabric.CLAIM_LABELS.get(kind, kind) for kind in sorted(memory_fabric.ALLOWED_CLAIM_TYPES)
        })
    return _action(scope, f"inbox:mem_entry:{scope['projectId']}:{key}", "memory_proposal",
                   f"待审科研记忆：{entry.get('title') or key}", str(entry.get("body") or "")[:72], **fields)


def _hypothesis_card(scope, proposal, key):
    title = proposal.get("memoryTitle") or proposal.get("title") or proposal.get("memoryId", key)
    evidence = proposal.get("evidenceNote") or proposal.get("statement")
    action = {"tested": "登记人工意见", "supported": "支持→已核观测", "falsified": "证伪→阴性账本"}
    label = action.get(proposal.get("proposedOutcome"), "待核验")
    prov = proposal.get("provenance", {})
    sources = prov.get("file_line") or list(prov.get("data_sha256") or {})
    source = "、".join(sources) if isinstance(sources, list) else sources
    detail = " · ".join(filter(None, (source, evidence)))
    return _action(scope, f"inbox:hyp_prop:{scope['projectId']}:{key}", "memory_proposal",
                   f"待审假设 · {label} · {title}", detail, subKind="hypothesis_evolution", proposalId=key)


def _skill_card(scope, skill, key):
    return _action(scope, f"inbox:micro:{scope['projectId']}:{key}", "micro_skill_candidate",
                   f"待采纳经验微技能：{skill.get('title') or key}", str(skill.get("rule") or "")[:72], skillId=key)


class _Coverage:
    def __init__(self):
        self.unavailable = 0
        self.sources = set()

    @contextmanager
    def reading(self, label):
        try:
            yield
        except _READ_ERRORS:
            self.sources.add(label)

    def public(self):
        return dict(complete=not (self.unavailable or self.sources), unavailableProjects=self.unavailable,
                    unavailableSources=sorted(self.sources))


def _review_cards(scope, rows, build, coverage, label, id_field="id"):
    for row in rows:
        with coverage.reading(label):
            key = row.get(id_field) or row.get("id")
            if not isinstance(key, str) or not key.strip():
                raise ValueError("缺少审阅对象标识")
            yield build(scope, row, key)


def _project_actions(ws, scope, coverage):
    fabric = memory_fabric.MemoryFabric(ws, read_only=True)
    if fabric.db_path.is_file():
        with coverage.reading("科研记忆"):
            rows = fabric.list_entries(review_state="proposed")
            yield from _review_cards(scope, rows, _memory_card, coverage, "科研记忆")
    with coverage.reading("科研假设"):
        rows = (r for r in fabric.list_hypothesis_proposals(status=None)
                if r.get("status", "pending_human_gate") == "pending_human_gate")
        yield from _review_cards(scope, rows, _hypothesis_card, coverage, "科研假设", "proposalId")
    with coverage.reading("微技能"):
        skills = experience_evolver.RepoMicroSkillStore(ws).snapshot()
        yield from _review_cards(scope, skills.get("candidates") or [], _skill_card, coverage, "微技能", "skillId")


def _checkpoint_status(workflow):
    """A saved running flag alone cannot tell us if the worker is still alive."""
    states = {entry["state"] for entry in workflow.get("unsettledNodes", {}).values()}
    if states & {"effect_unknown", "conflict"}:
        return "attention", "待核对", "请先核对步骤记录和已有文件，避免重复执行。"
    if "accepted" in states:
        return "queued", "等待结果", "任务已提交，可打开流程核对结果，无需再次提交。"
    status = workflow.get("status")
    if (workflow.get("programProgress") or {}).get("active"):
        return "running", "运行中", "打开流程查看当前批次，只有已保存的进度可用于续算。"
    if status == "running" or "running" in states:
        return "unknown", "进度待核对", "打开流程可核对最近保存的进度，不会重复运行。"
    return _saved_checkpoint(workflow, status)


def _saved_checkpoint(workflow, status):
    if status == "complete":
        return "ok", "已完成", "可打开流程查看各步骤的执行结果。"
    if status == "paused":
        return "idle", "已暂停", "请先检查暂停的步骤。"
    if status == "ready":
        if workflow["doneCount"] and workflow.get("pendingNodes"):
            return "idle", "可恢复", "进度已保存，可打开流程确认后继续。"
        return "idle", "就绪", "打开流程可查看就绪步骤。"
    return "attention", "需处理", "请检查未完成的步骤和失败原因。"


def _workflow_alert(scope, workflow, inbox):
    key = workflow["id"]
    done, total = workflow["doneCount"], workflow["totalCount"]
    gates, stale = workflow["gatedNodes"], workflow["staleNodes"]
    name = workflow.get("objective") or key
    if gates or workflow.get("status") == "awaiting_human_gate":
        tag, subkind = "dag", "human_gate"
        title, focus = f"实验工作流门禁待确认：{name}", "等待研究者批准关键实验节点"
        detail = f"已完成 {done}/{total} 节点" + (f" · 门禁：{', '.join(gates[:4])}" if gates else "")
    elif stale:
        tag, subkind = "dag_stale", "stale_invalidation"
        title, focus = f"上游变更触发下游节点待重验：{name}", f"上游变更致 {len(stale)} 个下游节点待重验"
        detail = f"受波及失效节点（{len(stale)}）：{', '.join(stale[:5])}"
    else:
        return None
    revision = workflow["workflowRevision"]
    inbox.append(_action(scope, f"inbox:{tag}:{scope['projectId']}:{key}:{revision}", "dag_breakpoint",
                         title, detail, subKind=subkind, gatedNodes=gates, staleNodes=stale, workflowRevision=revision))
    return "awaiting_human", "待确认" if tag == "dag" else "待重验", focus


def _collect_workflow(scope, workflow, inbox, missions):
    key = workflow["id"]
    scope = dict(scope, workflowId=key, chatId=workflow.get("chatId") or "")
    alert = _workflow_alert(scope, workflow, inbox)
    if missions is None:
        return
    done, total = workflow["doneCount"], workflow["totalCount"]
    status, label, focus = alert or _checkpoint_status(workflow)
    if workflow.get("programProgress"):
        scope["programProgress"] = workflow["programProgress"]
    missions.append(dict(scope, id=f"dag:{key}", kind="dag", title=workflow.get("objective") or f"并行工作流 {key}",
                         model="实验工作流", mode="workflow", status=status, workflowLabel=label,
                         stepProgress=_progress(done, total, f"已完成 {done}/{total}"),
                         focus=focus, diffStats=dict(filesChanged=0, additions=0, deletions=0), elapsedLabel=""))


def _project_snapshot(project, lease, inbox, missions, coverage):
    pid, ws = project["id"], Path(project["workdir"])
    scope = dict(projectId=pid, projectTitle=project.get("title") or pid)
    inbox.extend(_project_actions(ws, scope, coverage))
    with coverage.reading("实验工作流"):
        for workflow in dag_executor.list_active_workflows(ws, lease=lease, with_progress=missions is not None):
            with coverage.reading("实验工作流"):
                _collect_workflow(scope, workflow, inbox, missions)


def _handoff_percent(conv):
    from .process_handoff import resolve_watermarks

    if conv.get("handoffTargetChat"):
        return None
    percent = (conv.get("contextSample") or {}).get("utilizationPct")
    if percent is None and isinstance(conv.get("contextPressure"), dict):
        utilization = conv["contextPressure"].get("utilization")
        if type(utilization) in (int, float):
            percent = round(utilization * 100, 1)
    if type(percent) in (int, float) and math.isfinite(percent):
        _, hard = resolve_watermarks(preferences=conv.get("handoffPolicy"))
        if percent >= round(hard * 100):
            return round(percent)


def _decision_card(scope, title, conv):
    decision = conv.get("turnDecision") or {}
    if decision.get("kind") == "answer":
        questions = decision.get("questions") or []
        question = questions[0].get("question") if questions and isinstance(questions[0], dict) else "需要确认关键研究参数"
        kind, label, detail = "ask_question", "待答研究决策", str(question)[:72]
        fields = dict(questions=questions)
    elif (decision.get("kind") == "proceed" and not conv.get("active")
          and (conv.get("options") or {}).get("mode") == "plan"):
        kind, label, detail = "plan_approval", "研究规划待审阅批准", "只读规划已完成勘察，等待批准进入执行"
        fields = {}
    else:
        return None
    item_id = _decision_item_id(scope["projectId"], scope["chatId"], decision)
    return _action(scope, item_id, kind, f"{label}：{title}", detail, turnDecision=decision, **fields)


def _pending_calls(conv):
    permissions = conv.get("toolPermissions") or {}
    return permissions.get("pending") or [c for c in permissions.get("calls") or [] if c.get("status") == "pending"]


def _permission_cards(scope, title, conv, key):
    for call in _pending_calls(conv):
        if request := call.get("id") or call.get("requestId"):
            label = humanize_focus_phrase(call.get("tool") or call.get("label") or "受控工具")
            yield _action(scope, f"inbox:perm:{key}:{request}", "tool_permission", f"工具执行待授权：{label}",
                          title, requestId=request, revision=call.get("revision", 1))


def _session_actions(scope, title, conv):
    if decision := _decision_card(scope, title, conv):
        yield decision
    key = f"{scope['projectId']}:{scope['chatId']}"
    state = task_state.for_conversation(conv)
    if state.get("raw") == "unknown" and state.get("job"):
        yield _action(scope, f"inbox:unknown:{key}:{state['job']}", "unknown_job", f"任务状态待核对：{title}",
                      "打开原会话核对执行记录，避免重复提交", jobId=state["job"], taskState=state,
                      status="unknown", severity="warn")
    yield from _permission_cards(scope, title, conv, key)
    if (percent := _handoff_percent(conv)) is not None:
        yield _action(scope, f"inbox:handoff:{key}", "context_handoff", f"上下文水位已达 {percent}%：{title}",
                      "建议携带 Process.md 开启净窗接力续跑", severity="warn")


def _session_identity(project, task, conv):
    pid, cid = task["project"], task["id"]
    scope = dict(projectId=pid, projectTitle=task.get("projectTitle") or project.get("title") or pid, chatId=cid)
    title = conv.get("title") or task.get("title") or "未命名研究会话"
    return scope, title


def _session_card(project, task, conv, pending):
    pid, cid = task["project"], task["id"]
    scope, title = _session_identity(project, task, conv)
    state = _display_state(conv, pending)
    progress, focus = _session_progress(conv) if "diffStats" in conv else (_progress(0, 0, "详情待刷新"), state["label"])
    count = conv.get("messageCount", len(conv.get("messages") or []))
    return dict(scope, id=f"session:{pid}:{cid}", kind="session", stopId=conv.get("stopId") or "",
                pendingInboxId=pending, title=title, model=conv.get("label") or conv.get("model") or "默认模型",
                mode=(conv.get("options") or {}).get("mode") or "research",
                status=state["status"], taskState=state, stepProgress=progress, focus=focus, diffStats=conv.get("diffStats"),
                elapsedLabel=state["label"] if state["status"] != "idle" else f"{count} 条消息")


def _visible_project(project, project_filter):
    return (not project.get("personal") and not str(project.get("title") or "").startswith(".personal-")
            and (not project_filter or project["id"] == project_filter))


def _visible_tasks(nav, project_filter):
    rows = nav.get("projects")
    if rows is None:  # Older navigation responses only included tasks.
        rows = [dict(id=t["project"]) for t in nav.get("tasks") or [] if t.get("project")]
    projects = {p["id"]: p for p in rows if _visible_project(p, project_filter)}
    tasks = [t for t in nav.get("tasks") or [] if t.get("project") in projects and t.get("id") and not t.get("personal")]
    tasks.sort(key=lambda t: (not t.get("active"), not t.get("unread")))
    return projects, tasks


def _archived(projects, task):
    return task.get("archived") or projects[task["project"]].get("archived")


def _archive_flags(projects, tasks, rows):
    chats = {(t["project"], t["id"]) for t in tasks if t.get("archived")}
    for row in rows:
        pid = row["projectId"]
        project_archived = bool(projects[pid].get("archived"))
        chat_archived = (pid, row.get("chatId")) in chats
        if project_archived or chat_archived:
            row.update(archived=True, projectArchived=project_archived, chatArchived=chat_archived)


def _alert_card(alert):
    return dict(id=f"inbox:auto:{alert['id']}", kind="automation_alert", severity=alert["severity"],
                title=f"定时巡检提醒：{alert['title']}", subtitle=alert["summary"], projectId=alert["projectId"],
                alertId=alert["id"], runId=alert.get("runId") or "", artifactPath=alert["artifactPath"],
                createdAt=alert["createdAt"])


def _projection(db, lease, ids, library, coverage):
    faults, samples, policy = set(), {}, {}
    requests, decisions = {}, {}
    with coverage.reading("审批"):
        requests = mission_pending.pending_requests(db, lease, ids)
    with coverage.reading("审批"):
        decisions = mission_pending.pending_decisions(db, lease, ids, faults=faults)
    if faults:
        coverage.sources.add("审批")
    states = task_state.by_chat(db, lease, ids, requests=requests, decisions=decisions, faults=faults)
    with coverage.reading("上下文水位"):
        sample_faults = set()
        raw = mission_pending.context_samples(db, lease, ids, sample_faults)
        if sample_faults:
            coverage.sources.add("上下文水位")
        if raw:
            policy = handoff_policy.effective(db, library._mission_preferences())
            samples = raw
    for cid, state in states.items():
        decision = decisions.get(cid)
        proceed = decision and decision["kind"] == "proceed"
        active = state["raw"] in ("sent", "armed", "queued", "unknown")
        yield cid, dict(taskState=state, active=active, turnDecision=decision,
                        options={"mode":"plan"} if proceed else {}, toolPermissions={"pending":requests.get(cid, [])},
                        contextSample=samples.get(cid), handoffPolicy=policy)


def _recent_details(library, db, lease, recent, views, coverage):
    # Navigation, queue aggregation and display can straddle a turn boundary.
    # Reconfirm the visible jobs *inside* the detail read transaction before
    # loading any newer prompt, preview, stop target or file changes.
    current = task_state.by_chat(db, lease, recent)
    stable = {cid for cid in recent if current.get(cid) == views[cid]["taskState"]}
    if stable != recent:
        coverage.sources.add("会话")
    with coverage.reading("会话"):
        for cid, data in mission_pending.recent_messages(db, stable).items():
            views[cid].update(data)
    for cid in stable:
        conv = views[cid]
        with coverage.reading("会话"):
            details = library._mission_details(db, lease, cid, conv.get("model"))
            if details.get("stopId") and details["stopId"] != current[cid]["job"]:
                raise ValueError("任务身份已变化")
            conv.update(details)
        conv["diffStats"] = _diff_stats(conv)
        _session_details(db, lease, cid, conv)


def _read_views(library, db, lease, tasks, coverage):
    records = {t["id"]: t for t in tasks}
    views = {}
    for cid, data in _projection(db, lease, set(records), library, coverage):
        task = records[cid]
        views[cid] = dict(data, model=task.get("model"), label=task.get("label"))
    if records.keys() != views.keys():
        coverage.sources.add("会话")
    return views


def _legacy_views(library, project, tasks, coverage):
    # Older clients with no workspace descriptor can expose only conversation().
    if callable(getattr(type(library), "_mission_details", None)):
        raise PermissionError("工程路径缺失")
    views = {}
    for task in tasks:
        cid = task["id"]
        with coverage.reading("会话"):
            views[cid] = library.conversation(project["id"], cid)
    return views


def _read_project(stack, library, project, tasks, coverage, count_only):
    inbox, missions = [], None if count_only else []
    if not project.get("workdir"):
        views = _legacy_views(library, project, tasks, coverage)
        return views, inbox, missions, None
    opened = stack.enter_context(Project.open(Path(project["workdir"])))
    if opened.id != project["id"]:
        raise PermissionError("工程身份不匹配")
    lease = opened.enter()
    stack.callback(opened.leave, lease)
    with opened.transaction() as db:
        opened.authorize(db, lease)
        views = _read_views(library, db, lease, tasks, coverage)
        _project_snapshot(project, lease, inbox, missions, coverage)
    return views, inbox, missions, (opened, lease)


def _check_grants(staged, coverage):
    # A grant can change while other projects or the automation index are being
    # read. Discard the whole project, including its titles and pending IDs.
    for pid, (_, _, _, grant) in tuple(staged.items()):
        if grant:
            try:
                project, lease = grant
                project.check(lease)
            except _READ_ERRORS:
                coverage.unavailable += 1
                del staged[pid]


def _authorized_projects(library, projects, tasks, coverage, count_only, project_filter, view, offset):
    grouped = {pid: [] for pid in projects}
    for task in tasks:
        grouped[task["project"]].append(task)
    with ExitStack() as stack:
        staged = {}
        for pid, project in projects.items():
            try:
                staged[pid] = _read_project(stack, library, project, grouped[pid], coverage, count_only)
            except _READ_ERRORS:
                coverage.unavailable += 1
        alerts, enabled = [], None
        with coverage.reading("定时巡检"):
            alerts, enabled = _automation_snapshot(library, staged, project_filter)
        if not count_only:
            _hydrate(library, staged, _display_scope(projects, tasks, staged, view, offset), coverage)
        _check_grants(staged, coverage)
    if isinstance(enabled, dict):
        enabled = sum(enabled.get(pid, 0) for pid in staged)
    return staged, alerts, enabled


def _automation_snapshot(library, projects, project_filter):
    if callable(getattr(type(library), "_mission_details", None)):
        return mission_pending.automation_summary(library.root, projects)
    auto = automations.handle_automations(library, project_filter, "list", {})
    return auto.get("alerts") or [], int(auto.get("enabledCount") or 0)


def _project_results(staged, alerts, coverage):
    inbox = []
    with coverage.reading("定时巡检"):
        inbox.extend(_alert_card(a) for a in alerts if a["projectId"] in staged)
    missions, views = [], {}
    for pid, (convs, actions, workflows, _) in staged.items():
        inbox.extend(actions)
        missions.extend(workflows or [])
        views.update({(pid, cid): view for cid, view in convs.items()})
    return inbox, missions, views


def _all_actions(projects, tasks, views, inbox, coverage):
    for task in tasks:
        key = task["project"], task["id"]
        if key in views:
            with coverage.reading("审批"):
                scope, title = _session_identity(projects[key[0]], task, views[key])
                inbox.extend(_session_actions(scope, title, views[key]))


def _pending_offsets(inbox, limit):
    pending = {}
    for index, item in enumerate(inbox):
        if item.get("chatId") and item["severity"] == "action_required":
            pending.setdefault((item["projectId"], item["chatId"]), (item["id"], index // limit * limit))
    return pending


def _session_missions(projects, tasks, views, pending, coverage):
    for task in tasks:
        key = task["project"], task["id"]
        if key in views:
            key_id, offset = pending.get(key, ("", None))
            with coverage.reading("会话"):
                card = _session_card(projects[key[0]], task, views[key], key_id)
                yield dict(card, pendingInboxOffset=offset)


def _page_bounds(total, offset, limit):
    offset = min(offset, max(total - 1, 0) // limit * limit)
    end = offset + limit
    return dict(offset=offset, limit=limit, total=total, nextOffset=end if end < total else None)


def _page(inbox, offset, limit):
    page = _page_bounds(len(inbox), offset, limit)
    start = page["offset"]
    return dict(inbox=inbox[start:start + limit], inboxPage=page)


def _navigation(library, project_filter, coverage):
    nav = {}
    with coverage.reading("工程"):
        if callable(getattr(type(library), "supervision_navigation", None)):
            nav = library.supervision_navigation()
        else:
            nav = library.navigation("")
    projects, tasks = _visible_tasks(nav, project_filter)
    if project_filter:
        coverage.unavailable = int(project_filter not in projects)
    else:
        coverage.unavailable = _count(nav.get("unavailableProjects"))
    return projects, tasks


def _recent_tasks(projects, tasks):
    return [t for t in tasks if not _archived(projects, t)][:20]


def _display_scope(projects, tasks, staged, view, offset):
    """Choose from the same grant snapshots as the counts. Navigation may be older."""
    views = {(pid, cid): conv for pid, (rows, _, _, _) in staged.items() for cid, conv in rows.items()}
    visible = [t for t in tasks if (t["project"], t["id"]) in views]
    if view == "running":
        rows, _ = _session_states(visible, views, {})
        start = _page_bounds(len(rows), offset, 20)["offset"]
        rows = rows[start:start + 20]
    else:
        rows = _recent_tasks(projects, visible)
    scope = {}
    for task in rows:
        scope.setdefault(task["project"], set()).add(task["id"])
    return scope


def _hydrate(library, staged, scope, coverage):
    for pid, ids in scope.items():
        views, _, _, grant = staged[pid]
        if not grant:
            for cid in ids:
                views[cid]["diffStats"] = _diff_stats(views[cid])
            continue
        project, lease = grant
        with coverage.reading("会话"), project.transaction() as db:
            project.authorize(db, lease)
            _recent_details(library, db, lease, ids, views, coverage)


def _display_state(conv, pending):
    state = task_state.for_conversation(conv)
    # A gate on a separate workflow can coexist with a live turn. Job-owned
    # tool permissions and decisions already take precedence in task_state.
    if state["running"]:
        return state
    return task_state.for_conversation(conv, pending=bool(pending))


def _session_states(tasks, views, pending):
    running = []
    gated = 0
    for task in tasks:
        key = task["project"], task["id"]
        if key not in views:
            continue
        state = _display_state(views[key], key in pending)
        if state["running"]:
            running.append(task)
        gated += state["status"] == "awaiting_human"
    return running, gated


def _mission_window(projects, tasks, views, extras, inbox, coverage, *, view, offset, inbox_limit):
    pending = _pending_offsets(inbox, inbox_limit)
    running, gated = _session_states(tasks, views, pending)
    live = [m for m in extras if m["status"] == "running"]
    active = len(running) + len(live)
    gated += sum(m["status"] == "awaiting_human" for m in extras)
    recent = _recent_tasks(projects, [t for t in tasks if (t["project"], t["id"]) in views])
    result = {}
    if view == "running":
        page = _page_bounds(active, offset, 20)
        start = page["offset"]
        selected = running[start:start + 20]
        cards = list(_session_missions(projects, selected, views, pending, coverage))
        left = max(0, start - len(running))
        cards.extend(live[left:left + 20 - len(selected)])
        result["missionPage"] = dict(page, filter=view)
    else:
        cards = extras + list(_session_missions(projects, recent, views, pending, coverage))
    _archive_flags(projects, tasks, cards)
    result["missions"] = cards
    result["summary"] = dict(activeCount=active, gatedCount=gated, missionCount=len(recent) + len(extras),
                             allMissionCount=len(views) + len(extras), inboxCount=len(inbox))
    return result


def _validate_window(inbox_offset, inbox_limit, mission_filter, mission_offset):
    if type(inbox_offset) is not int or inbox_offset < 0:
        raise ValueError("待办偏移量必须为非负整数")
    if type(inbox_limit) is not int or not 1 <= inbox_limit <= 100:
        raise ValueError("每页待办数应在 1 至 100 之间")
    if mission_filter not in ("recent", "running") or type(mission_offset) is not int or mission_offset < 0:
        raise ValueError("任务筛选或分页参数无效")


def snapshot_mission_control(library, project_filter: str = "", *, inbox_count_only=False,
                             inbox_offset=0, inbox_limit=50, mission_filter="recent", mission_offset=0) -> dict:
    _validate_window(inbox_offset, inbox_limit, mission_filter, mission_offset)
    coverage = _Coverage()
    projects, tasks = _navigation(library, project_filter, coverage)
    staged, alerts, enabled = _authorized_projects(library, projects, tasks, coverage, inbox_count_only, project_filter,
                                                   mission_filter, mission_offset)
    inbox, extras, views = _project_results(staged, alerts, coverage)
    _all_actions(projects, tasks, views, inbox, coverage)
    if inbox_count_only:
        return dict(ok=True, summary=dict(inboxCount=len(inbox)), coverage=coverage.public(), generatedAt=time.time())
    _archive_flags(projects, tasks, inbox)
    with coverage.reading("智能体"):
        extras.extend(_parallel_missions({pid:projects[pid] for pid in staged}, tasks))
    result = _mission_window(projects, tasks, views, extras, inbox, coverage,
                             view=mission_filter, offset=mission_offset, inbox_limit=inbox_limit)
    result["summary"]["automationsEnabledCount"] = enabled
    return dict(ok=True, generatedAt=time.time(), coverage=coverage.public(), **result, **_page(inbox, inbox_offset, inbox_limit))


_ITEM_FIELDS = {"auto": "alertId", "mem_entry": "memoryId", "hyp_prop": "proposalId",
                "micro": "skillId", "perm": "requestId", "dag": "workflowId"}
_REVIEW = {"approve", "reject", "dismiss", "deny"}
_GATE_REVIEW = _REVIEW | {"halt", "pause", "stop"}
_DECISIONS = {"handoff": {"approve"}, "ask": {"approve"}, "plan": _REVIEW | {"revise"},
              "dag": _GATE_REVIEW, "dag_stale": _GATE_REVIEW}
_EXPIRED = "待办已过期，请刷新收件箱"


def _decode_item(item_id, supplied):
    if not item_id and len(supplied) == 1:
        return supplied[0], "", "", ""
    parts = item_id.split(":")
    if not all(parts):
        raise ValueError("无效的待办标识")
    match parts:
        case ["inbox", "auto", key]:
            return "auto", "", "", key
        case ["inbox", "perm", pid, chat, key]:
            return "perm", pid, chat, key
        case ["inbox", "handoff", pid, chat]:
            return "handoff", pid, chat, ""
        case ["inbox", ("ask" | "plan") as kind, pid, chat, *digest] if len(digest) <= 1:
            return kind, pid, chat, ""
        case ["inbox", ("dag" | "dag_stale") as kind, pid, key, _revision]:
            return kind, pid, "", key
        case ["inbox", ("mem_entry" | "hyp_prop" | "micro") as kind, pid, key]:
            # Older context rails used the memory prefix for hypothesis proposals.
            if kind == "mem_entry" and supplied == ["hyp_prop"]:
                kind = "hyp_prop"
            return kind, pid, "", key
    raise ValueError("无效的待办标识")


def _consistent(*values):
    targets = {str(v).strip() for v in values if v}
    if len(targets) > 1:
        raise ValueError("待办所属工程、会话或对象不匹配")
    return next(iter(targets), "")


def _item_target(item_id, project, args):
    supplied = [k for k, field in _ITEM_FIELDS.items() if args.get(field)]
    kind, pid, chat, key = _decode_item(item_id, supplied)
    resource = "dag" if kind == "dag_stale" else kind
    if supplied and supplied != [resource]:
        raise ValueError("待办类型不匹配")
    if kind == "auto":
        pid = automations._automation_project(project, str(args.get("projectId") or "").strip())
    else:
        pid = _consistent(project, args.get("projectId"), pid)
        if not pid or pid == "default":
            raise ValueError("请明确指定待办所属工程")
    chat = _consistent(chat, args.get("chatId"))
    if kind == "perm" and not chat:
        raise ValueError("请明确指定工具请求所属会话")
    if supplied:
        key = _consistent(key, args[_ITEM_FIELDS[resource]])
    return kind, pid, chat, key


def _decision(kind, args):
    if kind in ("dag", "dag_stale") and type(args.get("executeNow", False)) is not bool:
        raise ValueError("executeNow 必须是布尔值")
    value = args.get("decision")
    if not isinstance(value, str) or value.strip().lower() not in _DECISIONS.get(kind, _REVIEW):
        raise ValueError("请明确提交有效的审核决定")
    return value.strip().lower()


def _review_proposal(ws, kind, key, reject, args):
    if kind == "micro":
        skills = experience_evolver.RepoMicroSkillStore(ws)
        return skills.dismiss_candidate(key) if reject else skills.promote_candidate(key)
    fabric = memory_fabric.MemoryFabric(ws)
    return fabric.decide_proposal(key, action="reject" if reject else "approve", reviewer="user",
                                  expected_revision=args.get("memoryRevision"), edited_claim_type=args.get("claimType"))


def _review_nodes(ws, state, kind, decision, args):
    note = str(args.get("note") or "").strip()
    events = state.setdefault("events", [])
    if decision != "approve":
        state["status"] = "paused"
        events.append(dict(kind="人工暂停门禁", sequence=len(events) + 1, detail=dict(note=note)))
        return state
    states = state.setdefault("nodeStates", {})
    gated = [k for k, v in states.items() if v == "awaiting_human_gate"]
    stale = [k for k, v in states.items() if v == "stale"]
    if (kind == "dag_stale" and gated) or args.get("gatedNodes", gated) != gated or args.get("staleNodes", stale) != stale:
        raise ValueError(_EXPIRED)
    for node in gated:
        dag_executor.approve_gate(ws, state, node, steering_note=note)
    if stale:
        for node in stale:
            states.pop(node, None)
        state["done"] = [node for node in state.get("done") or [] if node not in stale]
        events.append(dict(kind="选择性重验失效节点", sequence=len(events) + 1, detail=dict(nodes=stale, note=note)))
    dag_executor._rebuild_topological_pending(state)
    if state.get("status") in ("awaiting_human_gate", "paused", "blocked", "ready", "stale"):
        state["status"] = "ready"
    return state


def _resolve_workflow(library, pid, chat, key, kind, decision, args):
    with library.selected(library._home_target_key(pid)) as (project, lease, _):
        ws = project.path
        project.check(lease, "write")

        def review(state):
            dag_executor.check_workflow_scope(ws, state, lease, chat)
            # The card binds the entire checkpoint, including tool arguments and evidence.
            revision = dag_executor.workflow_revision(state)
            item = str(args.get("itemId") or "").strip()
            shown = _consistent(args.get("workflowRevision"), item.rpartition(":")[2])
            if shown != revision:
                raise ValueError(_EXPIRED)
            return _review_nodes(ws, state, kind, decision, args)

        # One dispatch lock, one checkpoint. A failed later pilot must not leave earlier gates approved.
        with dag_executor.workflow_lock(ws, key):
            state = dag_executor._update_workflow_state_atomic(ws, key, review)
            result = dict(workflowStatus=state.get("status"))
            if decision == "approve":
                result["execution"] = None
                if args.get("executeNow"):
                    result["execution"] = dag_executor._run_workflow_from_rpc(
                        ws, key, chat_id=chat, lease=lease, guard=lambda: project.check(lease, "write"), host_project=project)
    for topic in ("dag", "supervision"):
        library._publish_event(topic, project=pid, chat=chat)
    return result


def _turn_prompt(kind, mode, decision, td, args):
    note = str(args.get("note") or "").strip()
    payload = turn_decisions.decision_reference(td)
    if kind == "ask":
        questions = td.get("questions")
        answers = args.get("answers") or {}
        if isinstance(answers, dict):
            answers = {k: [v] if isinstance(v, str) else v for k, v in answers.items()}
        turn_decisions.validate_answers(questions, answers)
        payload["answers"] = answers
        lines = [f"{q.get('question') or q['id']}：{'、'.join(answers[q['id']])}" for q in questions]
        if note:
            lines.append(f"补充说明：{note}")
        return "\n".join(lines), payload
    if mode != "plan":
        raise ValueError("当前会话已退出规划模式")
    if decision == "approve":
        return "批准本次只读规划，请按已审阅方案进入执行。" + note, payload
    return "请修订研究方案，保持只读规划，暂不执行写入。" + note, None


def _resolve_turn(library, pid, chat, item_id, kind, decision, args):
    automations._require_project_write_lease(library, pid)
    conv = library.conversation(pid, chat)
    td = conv.get("turnDecision") or {}
    if conv.get("active") or td.get("kind") != ("answer" if kind == "ask" else "proceed"):
        raise ValueError(_EXPIRED)
    allowed = {_decision_item_id(pid, chat, td)}
    if "turnDecision" in args:
        if not turn_decisions.matches(td, args["turnDecision"]):
            raise ValueError(_EXPIRED)
        allowed.add(f"inbox:{kind}:{pid}:{chat}")
    if item_id not in allowed:
        raise ValueError(_EXPIRED)
    options = conv.get("options") or {}
    send_opts = {"mode": options.get("mode", "research"), "effort": options.get("effort", "high")}
    prompt, payload = _turn_prompt(kind, send_opts["mode"], decision, td, args)
    cat = library.models(pid, chat)
    model = conv.get("model") or cat.get("recommended") or ((cat.get("items") or [{}])[0].get("id") or "")
    result = library.send_turn(pid, chat, cat.get("version") or "", model, uuid4().hex, prompt, send_opts, [], None, payload)
    library._publish_event("supervision", project=pid, chat=chat)
    return result


def _relay(library, pid, chat, note):
    automations._require_project_write_lease(library, pid)
    if callable(getattr(library, "handoff_clean_chat", None)):
        return library.handoff_clean_chat(pid, chat, uuid4().hex, custom_note=note)
    if callable(getattr(library, "lab_resources", None)):
        return library.lab_resources(pid, "r16-handoff", dict(action="clean-window", chat=chat, note=note))
    raise ValueError("当前服务实例未绑定净窗接力端口")


def _answer_tool(library, pid, chat, key, revision, reject):
    if type(revision) is not int or revision < 0:
        raise ValueError("工具请求版本无效")
    return library.answer_tool(pid, chat, key, "deny" if reject else "allow", revision)


def resolve_inbox_item(library, project_id: str, args: dict) -> dict:
    item_id = str(args.get("itemId") or "").strip()
    kind, pid, chat, key = _item_target(item_id, project_id, args)
    if kind == "auto":
        return automations.dismiss_alert(library, key, pid)
    decision = _decision(kind, args)
    response = dict(ok=True, resolved=item_id)
    if kind in ("dag", "dag_stale"):
        return response | _resolve_workflow(library, pid, chat, key, kind, decision, args)
    if kind in ("ask", "plan"):
        return dict(response, result=_resolve_turn(library, pid, chat, item_id, kind, decision, args))
    reject = decision != "approve"
    if kind == "perm":
        result = _answer_tool(library, pid, chat, key, args.get("revision", 1), reject)
    elif kind == "hyp_prop":
        with library.selected(library._home_target_key(pid)) as (project, lease, _):
            project.check(lease, "write")
            fabric = memory_fabric.MemoryFabric(project.path)
            review = fabric.reject_hypothesis_proposal if reject else fabric.approve_hypothesis_proposal
            result = review(key, reviewer="user", check_write=lambda: project.check(lease, "write"))
        library._publish_event("supervision", project=pid)
    elif kind in ("mem_entry", "micro"):
        _, ws = automations._require_project_write_lease(library, pid)
        if not ws:
            raise ValueError("未找到待办所属工程")
        result = _review_proposal(ws, kind, key, reject, args)
        library._publish_event("rail" if kind == "micro" else "supervision", project=pid)
    elif kind == "handoff":
        relay = _relay(library, pid, chat, str(args.get("note") or ""))
        return dict(response, targetChatId=(relay or {}).get("id"))
    else:
        raise ValueError(f"不支持的内联收件箱处理项: {item_id}")
    return dict(response, result=result)


def handle_mission_control(library, project_id: str = "", op: str = "snapshot", args: dict | None = None) -> dict:
    safe_op = str(op or "snapshot").strip().lower()
    payload = args if isinstance(args, dict) else {}
    if safe_op == "snapshot":
        scope_proj = str(payload.get("projectFilter") or "").strip()
        return snapshot_mission_control(library, scope_proj, inbox_count_only=payload.get("inboxCountOnly") is True,
                                        inbox_offset=payload.get("inboxOffset", 0), inbox_limit=payload.get("inboxLimit", 50),
                                        mission_filter=payload.get("missionFilter", "recent"),
                                        mission_offset=payload.get("missionOffset", 0))
    if safe_op == "resolve-inbox":
        return resolve_inbox_item(library, project_id, payload)
    raise ValueError(f"未知的总控台操作: {safe_op}")
