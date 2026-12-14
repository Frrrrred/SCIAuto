"""DAG Workflow & Node Breakpoint Domain RPC Router (`frontend/rpc/workflows_rpc.py`)."""
from __future__ import annotations

import re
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


def _handle_workflows_list(lib, key, args: dict) -> dict:
    target_key = lib._home_target_key(key)
    with lib.selected(target_key) as (project, lease, _jobs):
        project.check(lease, "read")
        chat_id = str(args.get("chat") or "").strip()
        return {
            "ok": True,
            "maxConcurrency": goal_plan.default_dag_concurrency(),
            "workflows": dag_executor.list_active_workflows(project.path, chat_id=chat_id, lease=lease),
        }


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


def _save_creation(ctx, spec, execute, digest):
    ws, wf_id = ctx.project_path, spec["workflow_id"]
    with dag_executor.workflow_lock(ws, wf_id):
        if dag_executor._workflow_file(ws, wf_id).is_file():
            state = dag_executor.load_workflow_state(ws, wf_id)
            dag_executor.check_workflow_scope(ws, state, ctx.lease, ctx.chat_id)
            if digest:
                if state.get("creationDigest") != digest:
                    raise DomainError("creation_conflict", "本次提交与原工作流内容不一致", http_status=409)
                return state, True
        state = dag_executor._build_or_merge_workflow_state(ws, ctx, spec)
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


def _handle_workflow_create(lib, key, args: dict) -> dict:
    import local_goal_graph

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
            st_c = dag_executor.load_workflow_state(ws, wf_id)
        else:
            digest = dag_receipts.digest([chat_id, exec_now, spec]) if "intent" in args else None
            st_c, replayed = _save_creation(ctx_c, spec, exec_now, digest)
            ok = not exec_now or st_c["status"] in ("complete", "awaiting_human_gate")
            res_wf = {"ok": ok, "workflowId": st_c["id"], "status": st_c["status"], "replayed": replayed}
        lib._publish_event("turn", project=target_key, chat=chat_id)
        return {**res_wf, "topology": local_goal_graph.dag_topology_view(st_c, project_path=ws)}


def _handle_workflow_topology(lib, key, args: dict) -> dict:
    import local_goal_graph

    target_key = lib._home_target_key(key)
    with lib.selected(target_key) as (project, lease, _jobs):
        project.check(lease, "read")
        wf_id = str(args.get("workflowId") or "").strip()
        st = dag_executor.load_workflow_state(project.path, wf_id, include_relay=False)
        dag_executor.check_workflow_scope(project.path,st,lease,args.get("chat"))
        topo = local_goal_graph.dag_topology_view(st, project_path=project.path)
        topo["workflowRevision"] = dag_executor.workflow_revision(st)
        topo["workflowId"] = st.get("id", wf_id)
        topo["objective"] = st.get("objective", "")
        return topo


def _handle_workflow_node(lib, key, args: dict) -> dict:
    import local_goal_graph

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
            topo = local_goal_graph.dag_topology_view(st, project_path=ws)
            topo["workflowRevision"] = dag_executor.workflow_revision(st)
            return {"ok": True, "recovery": recovery, "topology": topo}

        if node_op == "inspect":
            st = dag_executor.load_workflow_state(ws, wf_id)
            return {
                "ok": True,
                "node": dict(goal_plan.inspect_node_detail(st,node_id),receipt=st.get("nodeReceipts",{}).get(node_id),
                             attempts=dag_receipts.history(ws,wf_id,node_id)),
                "topology": local_goal_graph.dag_topology_view(st, project_path=ws),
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
            topo = local_goal_graph.dag_topology_view(st, project_path=ws)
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
            return {"ok": True, "topology": local_goal_graph.dag_topology_view(st, project_path=ws)}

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
        topo = local_goal_graph.dag_topology_view(st, project_path=ws)
        topo["workflowId"] = st.get("id", wf_id)
        topo["objective"] = st.get("objective", "")
        return {"ok": True, "node": dict(goal_plan.inspect_node_detail(st,node_id),receipt=st.get("nodeReceipts",{}).get(node_id)), "topology": topo}


def register_actions(reg) -> None:
    from .registry import RpcActionSpec

    reg.register(RpcActionSpec("workflows-list", _handle_workflows_list, access_mode="read", domain="workflows"))
    reg.register(RpcActionSpec("workflow-create", _handle_workflow_create, access_mode="write", domain="workflows"))
    reg.register(RpcActionSpec("workflow-topology", _handle_workflow_topology, access_mode="read", domain="workflows"))
    reg.register(RpcActionSpec("workflow-node", _handle_workflow_node, access_mode="write", domain="workflows"))
