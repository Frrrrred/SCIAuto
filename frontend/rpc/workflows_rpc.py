"""DAG Workflow & Node Breakpoint Domain RPC Router (`frontend/rpc/workflows_rpc.py`)."""
from __future__ import annotations

import re
from os.path import normcase
from uuid import uuid4

from sciauto.contracts import DomainError
from sciauto.json_codec import strict_loads
from workbench import agent_tools, dag_executor, dag_receipts, goal_plan


def _execute_now(args, default=False):
    value = args.get("executeNow", default)
    if type(value) is not bool:
        raise DomainError("invalid_execution_flag", "executeNow 必须是 JSON 布尔值", http_status=422)
    return value


def _parse_override_args(args: dict) -> dict | None:
    raw_override = args.get("overrideArgs")
    if raw_override is None or raw_override == "":
        return None
    if isinstance(raw_override, dict):
        return raw_override
    if isinstance(raw_override, str):
        try:
            parsed = strict_loads(raw_override)
        except ValueError as exc:
            raise DomainError("invalid_override_json", f"断点参数覆写须为合法 JSON 对象: {exc}", http_status=422) from exc
        if not isinstance(parsed, dict):
            raise DomainError("invalid_override_json", "断点参数覆写须为 JSON 对象（例如 {\"lr\": 1e-4}）", http_status=422)
        return parsed
    raise DomainError("invalid_override_json", "断点参数覆写格式无效", http_status=422)


RESULTS_BATCH_LIMIT = 5


def _handle_workflows_list(lib, key, args: dict) -> dict:
    target_key = lib._home_target_key(key)
    with lib.lane_reader(target_key) as (project, lease, _jobs):
        project.check(lease, "read")
        chat_id = str(args.get("chat") or "").strip()
        reply = {
            "ok": True,
            "maxConcurrency": goal_plan.default_dag_concurrency(),
            "resultsBatchLimit": RESULTS_BATCH_LIMIT,
            "workflows": dag_executor.list_active_workflows(project.path, chat_id=chat_id, lease=lease),
        }
        if args.get("includeSemanticSlot") is True and chat_id and lease.role in ("owner","editor"):
            token = _semantic_slot(lib,project,lease,_jobs,args)
            if token:
                reply["semanticSlotId"] = token
        return reply


def _semantic_slot(lib,project,lease,jobs,args,*,forget=False):
    from local_semantic_recovery import Slot
    from workbench import process_monitor
    if getattr(lib,"safe_mode",False) or process_monitor.project_safe_mode(project.path):
        if forget:
            raise PermissionError("安全模式下不能清除恢复记录。")
        return None
    with project.transaction(write=forget) as db:
        project.authorize(db,lease,"write")
        jobs._chat(db,lease,args.get("chat"))
        slot = Slot(project,lease)
        return slot.forget(db,args) if forget else slot.token(db)


def _forget_progress(lib,key,args):
    with lib.lane_reader(lib._home_target_key(key)) as (project,lease,jobs):
        return dict(ok=True,forgottenId=_semantic_slot(lib,project,lease,jobs,args,forget=True))


def _creation_id(args):
    if "intent" not in args:
        return str(args.get("workflowId") or f"wf_{uuid4().hex[:8]}").strip()
    intent = args["intent"]
    if not isinstance(intent, str) or not re.fullmatch("[a-f0-9]{32}", intent):
        raise DomainError("invalid_creation_intent", "工作流提交标识无效", http_status=422)
    wf_id = "wf_" + intent
    if args.get("workflowId", wf_id) != wf_id:
        raise DomainError("invalid_creation_intent", "工作流编号与提交标识不一致", http_status=422)
    return wf_id


def _existing_creation(ctx, spec, digest):
    ws, wf_id = ctx.project_path, spec["workflow_id"]
    if not dag_executor._workflow_file(ws, wf_id).is_file():
        return None
    state = dag_executor.load_workflow_state(ws, wf_id, include_relay=False)
    dag_executor.check_workflow_scope(ws, state, ctx.lease, ctx.chat_id)
    if digest and state.get("creationDigest") != digest:
        raise DomainError("creation_conflict", "本次提交与原工作流内容不一致", http_status=409)
    return state


def _save_creation(ctx, spec, execute, digest):
    ws, wf_id = ctx.project_path, spec["workflow_id"]
    with dag_executor.workflow_lock(ws, wf_id):
        previous = _existing_creation(ctx, spec, digest)
        if previous and digest:
            return previous, True
        state = dag_executor._build_or_merge_workflow_state(ws, ctx, spec)
        if previous:
            from workbench import experiment_protection
            revision = dag_executor.workflow_revision(previous)
            if revision == dag_executor.workflow_revision(state):
                return previous, True
            experiment_protection.preflight(ws, state, revision=revision, checkpoint_only=True)
        if digest:
            state["creationDigest"] = digest
        # Persist the accepted intent before dispatch. Even a lost response or
        # interrupted launch must reopen this workflow without starting it again.
        dag_executor.save_workflow_state(ws, state)
        if execute:
            # The dispatch lock is already held across both creation and startup.
            state = dag_executor._run_workflow_from_rpc(
                ws, wf_id, chat_id=ctx.chat_id, lease=ctx.lease, host_project=ctx.host_project, guard=ctx.guard)
        return state, False


def _view(project, state, results_only):
    if results_only:
        # The results tab needs neither the script arguments nor the editor's full history.
        nodes = [dict(id=name, tool=task["tool"]) for name, task in state["tasks"].items()]
        return dict(status=state["status"], nodes=nodes)
    import local_goal_graph
    return local_goal_graph.dag_topology_view(state, project_path=project.path)


def _attach_history(topo, project, lease, state, revision, results_only):
    if not results_only:
        from local_workflow_recompute import latest as latest_comparison
        saved = latest_comparison(project, lease, state, revision)
        if saved:
            topo["lastRecompute"] = saved
    if state.get("chatId"):
        import local_result_versions
        with project.transaction() as db:
            project.authorize(db, lease, "read")
            history = local_result_versions.timeline(db, (state["chatId"], state["id"], revision), limit=1)
            if history:
                topo["lastVersion"] = {k:history[0][k] for k in ("id", "status", "createdAt", "workflowRevision")}


def _same_checkpoint(project, state, revision):
    latest = dag_executor.load_workflow_state(project.path, state["id"], include_relay=False)
    return dag_executor.workflow_revision(latest) == revision


def _topology(project, lease, state, *, expected=None, full=False, impact_scope=None, results_only=False, batch=None):
    from workbench import workflow_evidence

    revision = dag_executor.workflow_revision(state)
    if expected is not None and revision != expected:
        raise DomainError("checkpoint_changed", "流程已变化，请刷新流程后再核对。", http_status=409)
    if results_only and not impact_scope:
        raise DomainError("invalid_scope", "请在原会话中核对指定版本的关联成果。", http_status=422)
    topo = _view(project, state, results_only)
    topo.update(workflowId=state["id"], workflowRevision=revision, objective=state.get("objective", ""))
    if state.get("pending"):
        _protect_pending(project, lease, state, topo)
    if state.get("status") == "complete":
        trace = {} if impact_scope else None
        evidence = workflow_evidence.report(project, state, revision, full=full, trace=trace, batch=batch)
        if trace:
            from local_research_impact import associated_results
            topo["impact"] = associated_results(project, lease, *impact_scope, evidence, trace)
            try:
                trace["fileCheck"].finish()
            except (OSError, ValueError) as exc:
                raise DomainError("files_changed", "关联核对期间文件或权限已变化，请重新核对。", http_status=409) from exc
        # Batch mode rechecks every checkpoint via protected handles before returning any rows.
        if batch is not None or _same_checkpoint(project, state, revision):
            topo["evidence"] = evidence
            if evidence["status"] in ("changed", "verified", "deferred"):
                _attach_history(topo, project, lease, state, revision, results_only)
        elif full:
            raise DomainError("checkpoint_changed", "核对期间流程已变化，请刷新流程。", http_status=409)
        project.check(lease, "read")
    return topo


def _handle_workflow_create(lib, key, args: dict) -> dict:
    exec_now = _execute_now(args)
    target_key = lib._home_target_key(key)
    with lib.selected(target_key) as (project, lease, _jobs):
        project.check(lease, "write")
        ws = project.path
        chat_id = str(args.get("chat") or "").strip()
        wf_id = _creation_id(args)
        nodes = args.get("nodes") if isinstance(args.get("nodes"), list) else []
        spec = {"workflow_id": wf_id, "objective": str(args.get("objective") or "科研实验工作流"), "nodes": nodes}
        ctx_c = agent_tools.ToolContext(project_path=ws, chat_id=chat_id or "lab-ui", job_id=uuid4().hex, lease=lease, guard=lambda:project.check(lease,"write"))
        ctx_c.host_project = project
        if exec_now and "intent" not in args:
            res_wf = dag_executor.execute_dag_workflow(ctx_c, dict(spec, action="execute"))
            st_c = dag_executor.load_workflow_state(ws, wf_id, include_relay=False)
        else:
            digest = dag_receipts.digest([chat_id, exec_now, spec]) if "intent" in args else None
            st_c, replayed = _save_creation(ctx_c, spec, exec_now, digest)
            ok = not exec_now or st_c["status"] in ("complete", "awaiting_human_gate")
            res_wf = {"ok": ok, "workflowId": st_c["id"], "status": st_c["status"], "replayed": replayed}
        lib._publish_event("turn", project=target_key, chat=chat_id)
        return {**res_wf, "topology": _topology(project, lease, st_c)}


def _preview_history(project, lease, jobs, state, chat):
    if state.get("status") != "ready" or state.get("done") or state.get("actor") != lease.sid:
        return False
    if not chat or chat != state.get("chatId"):
        return False
    from local_experiment_recipe import supported
    if not supported(state):
        return None
    from local_experiments import has_history
    return has_history(project, lease, jobs, chat)


def _protect_pending(project, lease, state, result):
    from workbench import experiment_protection as protection
    try:
        with project.transaction() as db:
            project.authorize(db, lease, "read")
            paths = protection.conflicts(db, project.path, state)
    except protection.ProtectionError:
        paths = []  # The project history cannot be trusted. Keep the ordinary run controls closed.
    else:
        if not paths:
            return
    result["outputProtection"] = dict(blocked=True, paths=paths)


def _handle_workflow_topology(lib, key, args: dict) -> dict:
    target_key = lib._home_target_key(key)
    with lib.lane_reader(target_key) as (project, lease, _jobs):
        project.check(lease, "read")
        wf_id = str(args.get("workflowId") or "").strip()
        st = dag_executor.load_workflow_state(project.path, wf_id, include_relay=False)
        dag_executor.check_workflow_scope(project.path,st,lease,args.get("chat"))
        scope = None
        if args.get("includeImpact") is True:
            chat = args.get("chat")
            if not chat or chat != st.get("chatId") or not args.get("workflowRevision") or args.get("verifyFiles") is not True:
                raise DomainError("invalid_scope", "请在原会话选择对应版本的流程后核对成果。", http_status=422)
            scope = (_jobs, chat)
        result = _topology(project, lease, st, expected=args.get("workflowRevision"),
                           full=args.get("verifyFiles") is True, impact_scope=scope, results_only=args.get("resultsOnly") is True)
        preview = _preview_history(project, lease, _jobs, st, args.get("chat"))
        if preview is None:
            result["reuseSupported"] = False
        elif preview:
            result["hasExperimentHistory"] = True
        return result


def _batch_entries(args):
    chat, flows = args.get("chat"), args.get("flows")
    if not isinstance(chat, str) or not chat.strip() or not isinstance(flows, list) or not 1 <= len(flows) <= RESULTS_BATCH_LIMIT:
        raise DomainError("invalid_batch", "请在原会话选择一至五个流程。", http_status=422)
    seen = set()
    for item in flows:
        if not _valid_entry(item) or normcase(item["workflowId"]) in seen:
            raise DomainError("invalid_batch", "流程编号、版本无效或重复。", http_status=422)
        seen.add(normcase(item["workflowId"]))
    return chat, flows


def _valid_entry(item):
    return (isinstance(item, dict) and item.keys() == {"workflowId","workflowRevision"}
            and isinstance(item["workflowId"], str) and dag_executor.WF_ID_RE.fullmatch(item["workflowId"])
            and isinstance(item["workflowRevision"], str) and re.fullmatch("[a-f0-9]{64}", item["workflowRevision"]))


def _batch_state(project, lease, chat, item):
    from local_research_impact import CHECKPOINT_BYTES
    from workbench import rule_files
    # Only probe the requested checkpoint, without creating a workflow directory on a miss.
    name = item["workflowId"]
    status, raw = rule_files.read(project.path, ".sciauto/workflows/"+name+".json", project, limit=CHECKPOINT_BYTES)
    if status != "ok":
        return None
    try:
        state = strict_loads(raw)
    except ValueError:
        return None
    if not isinstance(state, dict) or state.get("id") != name or state.get("chatId") != chat:
        return None
    if state.get("status") != "complete" or state.get("actor", lease.sid) != lease.sid:
        return None
    dag_executor.check_workflow_scope(project.path, state, lease, chat)
    return state if dag_executor.workflow_revision(state) == item["workflowRevision"] else None


def _check_batch_access(project, lease, jobs, chat):
    with project.transaction() as db:
        project.authorize(db, lease, "read")
        jobs._chat(db, lease, chat)


def _batch_results(project, lease, jobs, chat, flows):
    from workbench.file_evidence import FileCheck
    shared = FileCheck(project, full=True)
    states = [_batch_state(project, lease, chat, item) for item in flows]
    results = []
    for state, item in zip(states, flows):
        result = None
        if state is not None:
            graph = _topology(project, lease, state, expected=item["workflowRevision"], full=True,
                              impact_scope=(jobs,chat), results_only=True, batch=shared)
            # A dependency warning deliberately has no impact data. Keep the
            # same scoped diagnostic as the single-flow inspection.
            if "impact" in graph or graph["evidence"].get("dependencyIssues"):
                result = graph
        results.append(result)
    for state, item in zip(states, flows):
        if state is not None and _batch_state(project, lease, chat, item) is None:
            raise DomainError("checkpoint_changed", "核对期间流程已变化，请刷新清单。", http_status=409)
    shared.finish()
    _check_batch_access(project, lease, jobs, chat)
    return dict(results=results)


def _handle_results_batch(lib, key, args):
    chat, flows = _batch_entries(args)
    with lib.lane_reader(lib._home_target_key(key)) as (project,lease,jobs):
        _check_batch_access(project, lease, jobs, chat)
        try:
            return _batch_results(project, lease, jobs, chat, flows)
        except DomainError:
            raise
        except (OSError, ValueError) as exc:
            raise DomainError("files_changed", "核对期间文件或权限已变化，请重新核对本页。", http_status=409) from exc


def _handle_workflow_node(lib, key, args: dict) -> dict:
    node_op = str(args.get("nodeOp") or "inspect").strip()
    run_requested = node_op in ("run", "resume_workflow", "run_next_wave")
    exec_now = _execute_now(args, run_requested or node_op == "approve_gate")
    if run_requested and not exec_now:
        raise DomainError("invalid_execution_flag", "运行操作与 executeNow=false 冲突", http_status=422)
    target_key = lib._home_target_key(key)
    with lib.selected(target_key) as (project, lease, _jobs):
        ws = project.path
        chat_id = str(args.get("chat") or "").strip()
        project.check(lease, "read" if node_op == "inspect" else "write")
        wf_id = str(args.get("workflowId") or "").strip()
        node_id = str(args.get("node") or "").strip()
        dag_executor.check_workflow_scope(ws,dag_executor.load_workflow_state(ws,wf_id),lease,chat_id)
        override_args = _parse_override_args(args)
        steering_note = str(args.get("steeringNote") or "").strip()

        if node_op == "recover_checkpoint":
            ctx = agent_tools.ToolContext(project_path=ws, lease=lease, chat_id=chat_id or "lab-ui",
                                          job_id=uuid4().hex, guard=lambda: project.check(lease, "write"))
            ctx.host_project = project
            st, recovery = dag_executor.recover_checkpoint(ws, wf_id, ctx, args.get("workflowRevision"))
            topo = _topology(project, lease, st)
            return {"ok": True, "recovery": recovery, "topology": topo}

        if node_op == "inspect":
            st = dag_executor.load_workflow_state(ws, wf_id, include_relay=False)
            return {
                "ok": True,
                "node": dict(goal_plan.inspect_node_detail(st,node_id),receipt=st.get("nodeReceipts",{}).get(node_id),
                             attempts=dag_receipts.history(ws,wf_id,node_id)),
                "topology": _topology(project, lease, st),
            }

        from workbench.program_review import DesktopReview, ReviewRequested

        def _continue_after_edit():
            # The graph edit is already durable. The confirmation must resume
            # from its new revision without submitting the same edit again.
            try:
                return dag_executor.run_workflow_from_rpc(
                    ws, wf_id, chat_id=chat_id, lease=lease, host_project=project,
                    desktop_review=DesktopReview("resume_workflow", None),
                    guard=lambda: project.check(lease, "write")), None
            except ReviewRequested as request:
                lib._publish_event("turn", project=target_key, chat=chat_id)
                return None, dict(ok=False, programReview=dict(request.review, continuation="resume_workflow"))

        if node_op in ("add_node", "update_node", "delete_node", "toggle_breakpoint", "approve_gate"):
            st, resolved_nid = dag_executor.mutate_workflow_graph(
                ws,
                wf_id,
                node_op,
                node_id=node_id,
                node_spec=args.get("nodeSpec") if isinstance(args.get("nodeSpec"), dict) else None,
                override_args=override_args,
                steering_note=steering_note,
            )
            if exec_now:
                st, review = _continue_after_edit()
                if review:
                    return review
            lib._publish_event("turn", project=target_key, chat=chat_id)
            topo = _topology(project, lease, st)
            node_detail = (
                goal_plan.inspect_node_detail(st, resolved_nid)
                if resolved_nid and resolved_nid in (st.get("tasks") or {})
                else None
            )
            return {"ok": True, "node": node_detail, "topology": topo}

        if run_requested:
            one_wave = node_op == "run_next_wave"

            def _prep_resume(cur):
                dag_executor.check_workflow_scope(ws, cur, lease, chat_id)
                if one_wave or "workflowRevision" in args:
                    if dag_executor.workflow_revision(cur) != args.get("workflowRevision"):
                        raise DomainError("checkpoint_changed", "流程已更新，请刷新后再继续。", http_status=409)
                if one_wave:
                    statuses = set(cur.get("nodeStates", {}).values())
                    if cur.get("status") != "ready" or statuses & {"accepted", "effect_unknown", "running"}:
                        raise DomainError("checkpoint_blocked", "请先核对正在执行或尚未确认的步骤。", http_status=409)
                    return
                for nid_k, st_v in list((cur.get("nodeStates") or {}).items()):
                    if st_v in ("failed", "stale", "paused"):
                        try:
                            goal_plan.apply_node_action(cur, nid_k, "resume_node" if st_v == "paused" else "retry")
                        except ValueError:
                            pass

            try:
                st = dag_executor.run_workflow_from_rpc(
                    ws, wf_id, chat_id=chat_id, lease=lease, host_project=project, one_wave=one_wave,
                    desktop_review=DesktopReview(node_op, args.get("programApproval")),
                    prepare=_prep_resume, guard=lambda: project.check(lease, "write"))
            except ReviewRequested as request:
                return {"ok": False, "programReview": request.review}
            lib._publish_event("turn", project=target_key, chat=chat_id)
            return {"ok": True, "topology": _topology(project, lease, st)}

        norm_op = "rerun" if node_op in ("rerun_node", "requeue_reviewed") else node_op

        def _apply_op(cur: dict) -> dict:
            if node_op == "requeue_reviewed":
                dag_executor.check_workflow_scope(ws, cur, lease, chat_id)
                if (exec_now or override_args is not None or cur.get("nodeStates", {}).get(node_id) != "effect_unknown"
                        or dag_executor.workflow_revision(cur) != args.get("workflowRevision")):
                    raise DomainError("checkpoint_changed", "节点状态已变化，请刷新流程后重新核对。", http_status=409)
            if norm_op in ("rerun", "recover_stale", "retry"):
                for tid, tmeta in (cur.get("tasks") or {}).items():
                    if tid not in (cur.get("retryActions") or {}) and isinstance(tmeta, dict) and tmeta.get("tool"):
                        cur.setdefault("retryActions", {})[tid] = {
                            "id": tid,
                            "tool": tmeta["tool"],
                            "args": dict(tmeta.get("args") or {}),
                            "writeScope": list(tmeta.get("writeScope") or ()),
                        }
            goal_plan.apply_node_action(cur, node_id, norm_op, override_args=override_args)
            return cur

        st = dag_executor.update_workflow_state_atomic(ws, wf_id, _apply_op)
        if exec_now and norm_op in ("rerun", "recover_stale", "retry", "resume", "resume_node"):
            st, review = _continue_after_edit()
            if review:
                return review
        lib._publish_event("turn", project=target_key, chat=chat_id)
        topo = _topology(project, lease, st)
        topo["workflowId"] = st.get("id", wf_id)
        topo["objective"] = st.get("objective", "")
        return {"ok": True, "node": dict(goal_plan.inspect_node_detail(st,node_id),receipt=st.get("nodeReceipts",{}).get(node_id)), "topology": topo}


def _handle_recompute(lib, key, args):
    import local_workflow_recompute
    return local_workflow_recompute.handle(lib, key, args)


def _handle_experiment(lib, key, args):
    import local_experiments
    return local_experiments.handle(lib, key, args)


def register_actions(reg) -> None:
    from .registry import RpcActionSpec

    reg.register(RpcActionSpec("workflows-list", _handle_workflows_list, access_mode="read", domain="workflows"))
    reg.register(RpcActionSpec("workflow-forget-semantic-checkpoint",_forget_progress,access_mode="write",domain="workflows"))
    reg.register(RpcActionSpec("workflow-create", _handle_workflow_create, access_mode="write", domain="workflows"))
    reg.register(RpcActionSpec("workflow-topology", _handle_workflow_topology, access_mode="read", domain="workflows"))
    reg.register(RpcActionSpec("workflow-results-batch", _handle_results_batch, access_mode="read", domain="workflows"))
    for op in ("list", "record", "check", "compare", "reuse", "fork", "candidates", "assess", "cite",
               "variant-preview", "variant-run", "variant-result"):
        mode = "write" if op in ("record", "fork", "variant-preview", "variant-run") else "read"
        reg.register(RpcActionSpec("workflow-experiment-"+op, _handle_experiment, access_mode=mode, domain="workflows"))
    reg.register(RpcActionSpec("workflow-node", _handle_workflow_node, access_mode="write", domain="workflows"))
    for action in ("workflow-recompute-preview", "workflow-recompute", "workflow-recompute-result",
                   "workflow-recompute-change-preview", "workflow-recompute-change",
                   "workflow-recompute-versions", "workflow-recompute-backup", "workflow-recompute-semantic",
                   "workflow-recompute-semantic-control", "workflow-recompute-semantic-checkpoint",
                   "workflow-recompute-publication", "workflow-recompute-figure-apply",
                   "workflow-recompute-paper-preview", "workflow-recompute-paper-apply",
                   "workflow-recompute-revision-options", "workflow-recompute-revision-preview",
                   "workflow-recompute-revision-apply"):
        mode = "read" if action.endswith(("-result", "-versions", "-backup", "-semantic", "-semantic-control")) else "write"
        reg.register(RpcActionSpec(action, _handle_recompute, access_mode=mode, domain="workflows"))
