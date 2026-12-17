"""Project actions, recovery and evidence-aware research tools for the desktop RPC."""
from __future__ import annotations

from copy import deepcopy
import os
import secrets

_DOCTOR_CACHE: dict = {}


def _doctor_snapshot(lib, refresh, runtime):
    from workbench import process_monitor
    from local_storage_check import preflight

    report = process_monitor.doctor_check(lib, refresh=refresh, runtime=runtime)
    if getattr(lib, "personal_path", None) is None:
        return report
    storage = preflight(lib)
    lib.storage_preflight = storage
    return {**report, "ok": report["ok"] and storage["status"] == "ok",
            "checks": [*report["checks"], storage]}


def _science_route(lib, project, runtime):
    """Scope the cached probe to the runner that can serve this project."""
    from workbench import container_rpc

    container, services = runtime
    other = tuple(service for service in services if service[0] != "science-runner")
    if len(other) == len(services):
        return runtime, None
    # Inspecting setup without a project must never create the default workspace.
    if not project or project == "default":
        return runtime, "service"
    with lib.lane_reader(project) as (opened, _, _):
        mapped = container_rpc.can_use_project_sandbox(opened.path, is_typeset=False)
    if mapped:
        return runtime, "project"
    return (container, other), "unmapped"


def _scoped_status(report, scope, r_available):
    # The same cached service report can represent setup or a mapped project.
    result = deepcopy(report)
    if scope:
        result["scienceScope"] = scope
    if "scienceCapabilities" in result:
        result["scienceCapabilities"]["projectR"] = r_available is True if scope == "project" else None
    if scope in ("service", "unmapped") and "agentRReady" in report:
        result["agentRReady"] = False
    return result


def _cached_doctor_check(lib, *, refresh, project=None) -> dict:
    from workbench import process_monitor

    runtime, scope = _science_route(lib, project, process_monitor.diagnostic_runtime())
    key = (os.environ.get("PATH", ""), process_monitor.runtime_paths.locate_science_python(),
           process_monitor.is_safe_mode(lib), id(lib.endpoint),
           process_monitor.gateway_observations(), runtime, getattr(lib, "personal_path", None))
    report = process_monitor.cached_probe(
        _DOCTOR_CACHE, key, lambda: _doctor_snapshot(lib, refresh, runtime),
        ttl=20, capacity=16, refresh=refresh)
    if refresh:
        import local_laboratory

        local_laboratory.invalidate_runtime_status()
    r_available = any(c["id"] == "r" and c["status"] == "ok" for c in report["checks"])
    return _scoped_status(report, scope, r_available)


def _r16_flag(args, name, default=None):
    value = args.get(name, default)
    if type(value) is not bool:
        raise ValueError(f"{name} 必须是布尔值")
    return value


def _r16_monitor(lib, key, args):
    from workbench import process_monitor
    action = args.get("action", "snapshot")
    if action == "snapshot":
        return process_monitor.snapshot_all_pools(lib)
    if action != "stop":
        raise ValueError("未知的进程操作")
    return process_monitor.stop_pool_item(
        lib, _text_arg(args, "pool"), _text_arg(args, "itemId"), project=str(args.get("project") or key or ""),
        chat=_text_arg(args, "chat"), job_id=_text_arg(args, "jobId"))


def _text_arg(args, name):
    return str(args.get(name) or "")


def _r16_project(lib, key, args):
    act = _text_arg(args, "action")
    if act in ("clone", "clone-project"):
        return lib.clone_project(key, str(args.get("name") or args.get("title") or ""), include_history=_r16_flag(args, "includeHistory", True))
    if act == "delete-project":
        return lib.delete_project(key, confirm_name=args.get("confirmName"))
    if act == "delete-task":
        return lib.delete_task(key, _text_arg(args, "chat"))
    raise ValueError(f"未知的工程操作: {act}")


def _r16_preset(lib, target_key, args):
    import local_tool_permissions

    chat_id, preset = _text_arg(args, "chat"), args.get("preset")
    if not isinstance(preset, str) or not preset.strip():
        raise ValueError("请明确选择工具权限预设")
    if not isinstance(args.get("expected"), str):
        raise ValueError("请刷新取得整组策略版本")
    out = local_tool_permissions.apply_preset(lib, target_key, chat_id, preset, args["expected"])
    lib._publish_event("turn", project=target_key, chat=chat_id)
    return out


def _r16_handoff(lib, target_key, args):
    action = args.get("action", "maintain")
    if action == "clean-window":
        import local_turns

        chat_id, intent = _text_arg(args, "chat"), str(args.get("intent") or secrets.token_hex(16))
        if args.get("retryPublication") is True:
            from workbench.commit_queue import retry_handoff

            with lib.selected(target_key) as (project, lease, _jobs):
                retry_handoff(project, lease, chat_id, args.get("job"))
        return local_turns.handoff_clean_chat(lib, target_key, chat_id, intent, custom_note=_text_arg(args, "note"), job=args.get("job"))
    if action == "continue-first":
        import local_relay
        return local_relay.continue_first(lib, target_key, _text_arg(args, "chat"))
    if action == "set-auto":
        enabled = _r16_flag(args, "enabled")
        expected_ver = args["version"] if "version" in args else lib.preferences()["version"]
        updated = lib.set_preference("autoHandoff", enabled, expected_ver)
        return {"ok": True, "autoHandoffEnabled": bool(updated["autoHandoff"]), "version": updated["version"]}
    if action not in ("maintain", "cancel-continuation", "vibe-scaffold"):
        raise ValueError("未知的交接操作")
    return _r16_maintain(lib, target_key, args, action)


def _r16_maintain(lib, target_key, args, action):
    with lib.selected(target_key) as (project, lease, jobs):
        chat_id = _text_arg(args, "chat")
        if action == "cancel-continuation":
            import local_relay
            with project.transaction(write=True) as db:
                project.authorize(db, lease, "write")
                jobs._chat(db, lease, chat_id)
                return local_relay.cancel(db, lease, chat_id)
        import local_host_desktop
        from workbench import handoff_policy, process_handoff
        prefs = local_host_desktop.preferences(lib)
        with project.transaction() as db:
            project.authorize(db, lease, "write")
            if chat_id:
                jobs._chat(db, lease, chat_id)
            policy = handoff_policy.effective(db, prefs, chat_id)
        if action == "vibe-scaffold":
            return _r16_scaffold(lib, target_key, project, lease, args, policy)
        ratio = args.get("utilization")
        if ratio is not None and (type(ratio) not in (float, int) or not 0 <= ratio <= 2):
            raise ValueError("上下文占用率无效")
        res = process_handoff.auto_maintain_process_md(project.path, chat_id=chat_id, utilization=ratio,
            latest_summary=_text_arg(args, "summary"), policy=dict(policy, observation="estimated" if ratio is not None else "unknown"))
        return {**res, "autoHandoffEnabled": policy["autoHandoff"]}


def _r16_scaffold(lib, target_key, project, lease, args, policy):
    from workbench import process_handoff
    ws = project.path
    if args.get("arxivSourcePath") is not None:
        raise PermissionError("请通过附件选择器选择来源文件")
    selected = None
    if args.get("sourceAttachment") is not None:
        import local_home
        attachment = args["sourceAttachment"]
        if not isinstance(attachment, dict):
            raise ValueError("来源附件无效")
        selected = (attachment.get("name"), local_home.staged_bytes(project, lease, attachment))
    out = process_handoff.initialize_vibe_research_scaffold(
        ws, project_title=ws.name, research_topic=_text_arg(args, "topic"),
        selected_source=selected, project=project, lease=lease, policy=policy)
    lib._publish_event("files", project=target_key)
    return out


def _r16_dag(lib, target_key, args):
    if args.get("action") == "node-action":
        import local_goals

        chat_id = _text_arg(args, "chat")
        res = local_goals.node_action(lib, target_key, chat_id, _text_arg(args, "goal"), _text_arg(args, "node"), str(args.get("nodeOp") or "inspect"))
        lib._publish_event("turn", project=target_key, chat=chat_id)
        return res
    import local_goal_graph
    import local_goal_store

    with lib.selected(target_key) as (project, lease, _):
        chat_id = _text_arg(args, "chat")
        project.check(lease)
        with project.transaction() as db:
            rows = local_goal_store.rows(db, chat_id, lease)
        goal_row = next((r for r in rows if r["id"] == args.get("goal")), None) if args.get("goal") else (rows[-1] if rows else None)
        return local_goal_graph.dag_topology_view(goal_row) if goal_row else {"nodes": [], "edges": []}


def _r16_mentions(ws, lease, chat_id, args):
    from workbench import interactive_controls

    result = interactive_controls.search_fuzzy_mentions(
        ws, lease=lease, query=_text_arg(args, "query"), kind=args.get("scope") or args.get("kind") or None,
        chat_id=chat_id, limit=int(args.get("limit") or 20))
    for item in result.get("items", []):
        if item.get("kind") in ("file", "folder"):
            item.setdefault("path", item["value"])
    return result


def _r16_interactive(lib, target_key, op, args):
    from workbench import interactive_controls

    with lib.selected(target_key) as (project, lease, jobs):
        ws, chat_id = project.path, _text_arg(args, "chat")
        project.check(lease)
        row = None
        if chat_id:
            with project.transaction() as db:
                row = jobs._chat(db, lease, chat_id)
        if op == "r16-mentions":
            result = _r16_mentions(ws, lease, chat_id, args)
            project.check(lease)
            return result
        import local_host_skills
        import local_panel_model

        bound_model = (row["model"] if row else "") or ""
        model_id = bound_model or args.get("model")
        expected_label = row["label"] if (row and bound_model) else None
        if not model_id:
            return {"ephemeral": True, "available": False, "answer": "当前没有选中的可用模型"}
        memory_sources = []
        mentioned_paths = []
        return interactive_controls.run_side_chat(
            memory_sources=memory_sources, mentioned_paths=mentioned_paths,
            requester=lambda messages, system: local_panel_model.side_answer(
                lib, project, lease, jobs, chat_id, model_id, expected_label, messages, system,
                memory_sources=memory_sources, mentioned_paths=mentioned_paths),
            lease=lease, skill_resolver=lambda slug: local_host_skills.resolved(lib, project, lease, slug),
            workspace_path=ws, chat_id=chat_id or "ephemeral", question=_text_arg(args, "question"),
            context_file=_text_arg(args, "contextFile"), selection=_text_arg(args, "selection"), turn_id=_text_arg(args, "turnId"),
        )


def _r16_reproduction(project, lease, chat_id, args, guard, publish):
    from workbench import academic_closures, agent_tools, metric_evidence
    ref, run = args.get("evidence"), args.get("runId")
    if ref is not None and (not isinstance(ref, dict) or ref.get("run") != run):
        raise ValueError("运行选择与指标引用不一致")
    target = _text_arg(args, "targetCommand")
    ctx = agent_tools.ToolContext(project_path=project.path, chat_id=chat_id, job_id="", lease=lease,
                                  guard=lambda: project.check(lease))
    assessment = metric_evidence.assessment(ctx, ref, "reproduction", target=target)
    result = academic_closures.generate_rigor_repro_bundle(
        project.path, target_command=target, dataset_note=_text_arg(args, "datasetNote"), guard=guard,
        seed=int(args.get("seed", 42)), publish=publish, assessment=assessment,
        execution=academic_closures.bound_reproduction(project, lease, chat_id, run))
    return dict(result, evidence=assessment, resultMatch=assessment.get("resultMatch", False))


def _r16_strings(args, name):
    values = args.get(name, [])
    if not isinstance(values, (list, tuple)) or any(not isinstance(v, str) or not v.strip() for v in values):
        raise ValueError(f"{name} 必须是非空文本组成的列表")
    return [v.strip() for v in values]


def _r16_check_card_sources(args):
    history = args.get("historical")
    if history is not None:
        dims = history.get("dimensions", []) if isinstance(history, dict) else None
        if not isinstance(dims, list) or any(not isinstance(row, dict) for row in dims):
            raise ValueError("历史评价和维度记录格式无效")
    assessments = args.get("assessments")
    if assessments is None:
        return
    if not isinstance(assessments, dict) or any(not isinstance(row, dict) for row in assessments.values()):
        raise ValueError("论文评价记录格式无效")
    for row in assessments.values():
        source = row.get("source")
        if isinstance(source, dict) and "noteId" in source:
            fields = (args.get("chat"), args.get("paperId"), source["noteId"], source.get("quote"))
            if any(not isinstance(value, str) or not value.strip() for value in fields):
                raise ValueError("归档引用需要当前会话、论文标识、引用标识和引文原文")


def _r16_paper_card(project, lease, chat_id, args):
    from types import SimpleNamespace
    from workbench import academic_closures

    mode = args.get("mode", "comprehensive")
    dims = _r16_strings(args, "dimensions")
    if mode not in ("comprehensive", "targeted") or (mode == "targeted" and not dims):
        raise ValueError("请指定有效的论文评价模式和维度")
    _r16_check_card_sources(args)
    ctx = SimpleNamespace(host_project=project, lease=lease, chat_id=chat_id)
    card = academic_closures.build_paper_card(
        project.path, ctx=ctx, title=_text_arg(args, "title"), abstract_or_notes=_text_arg(args, "notes"),
        claims=_r16_strings(args, "claims"), scholars=_r16_strings(args, "scholars"),
        evaluation_mode=mode, target_dimensions=dims, paper_id=args.get("paperId", ""),
        historical=args.get("historical"), assessments=args.get("assessments"))
    if "protocol" in args and args["protocol"] != card["scholarRubric"]["protocol"]:
        raise ValueError("所选评审协议与实际评分协议不符")
    if mode == "targeted" and set(dims) != {d["id"] for d in card["scholarRubric"]["dimensions"]}:
        raise ValueError("未知的论文评价维度")
    return card


def _r16_academic(project, lease, chat_id, args):
    from workbench import academic_closures

    act = args.get("action")
    apply = _r16_flag(args, "apply", act == "rigor-repro")
    project.check(lease, "write" if apply else "read")
    ws = project.path

    def guard_w():
        project.check(lease, "write")

    if act == "rigor-repro":
        return _r16_reproduction(project, lease, chat_id, args, guard_w, apply)
    if act == "rebuttal":
        cids = args.get("changeIds", [args["changeId"]] if args.get("changeId") else [])
        return academic_closures.build_peer_review_rebuttal(
            ws, comments=_text_arg(args, "comments"), evidence=_text_arg(args, "evidence"),
            changes=academic_closures.reviewed_changes(project, lease, chat_id, cids),
            manuscript_title=str(args.get("title") or ws.name), guard=guard_w, apply=apply)
    if act in ("clean-cot", "humanize"):
        path = _text_arg(args, "path")
        if apply and not path.strip():
            raise ValueError("写入修改前请选择已预览的文稿文件")
        options = dict(path=path, text=_text_arg(args, "text"), expected=args.get("preview"), guard=guard_w, apply=apply)
        if act == "clean-cot":
            return academic_closures.clean_cot_leakage(ws, **options)
        return academic_closures.humanize_bilingual(ws, lang=str(args.get("lang") or "auto"), **options)
    if act == "submission-plan":
        from workbench import research_planning_pack
        from types import SimpleNamespace
        opts = dict(args, gpu_hours=args.get("gpu_hours", args.get("gpuHours", 24)),
                    team_size=args.get("team_size", args.get("teamSize", 1)),
                    current_stage=args.get("current_stage", args.get("currentStage", "experiments")))
        return research_planning_pack._h_submission(SimpleNamespace(project_path=ws), opts)
    if act == "paper-card":
        return _r16_paper_card(project, lease, chat_id, args)
    if act == "feynman-quiz":
        return academic_closures.generate_feynman_quiz(topic=_text_arg(args, "topic"), context_notes=_text_arg(args, "notes"), user_explanation=_text_arg(args, "userExplanation"))
    raise ValueError(f"未知的学术闭环操作: {act}")


def handle_r16_resource(lib, key, op, args) -> dict:
    if op == "r16-science-packages":
        return _science_packages(lib, key, args)
    if op == "r16-process-monitor":
        return _r16_monitor(lib, key, args)
    if op == "r16-doctor":
        if args.get("action") == "science-image":
            from workbench.process_monitor import science_image_status
            return science_image_status()
        return _cached_doctor_check(lib, refresh=_r16_flag(args, "refresh", False), project=key)
    if op == "r16-project-ops":
        return _r16_project(lib, key, args)
    routes = {"r16-permission-preset": _r16_preset, "r16-handoff": _r16_handoff, "r16-dag": _r16_dag}
    if op in routes:
        return routes[op](lib, lib._home_target_key(key), args)
    if op in ("r16-mentions", "r16-side-chat"):
        return _r16_interactive(lib, lib._home_target_key(key), op, args)
    if op == "r16-academic":
        with lib.selected(lib._home_target_key(key)) as (project, lease, _):
            return _r16_academic(project, lease, _text_arg(args, "chat"), args)
    raise ValueError(f"未知的 R16 资源操作: {op}")


def _science_packages(lib, key, args):
    from workbench import process_monitor, container_rpc

    if not isinstance(key, str) or not key.strip():
        raise ValueError("请先选择项目")
    change = args.get("action") != "list"
    if change and args.get("confirmed") is not True:
        raise PermissionError("请确认更改当前项目的依赖")
    if change and process_monitor.is_safe_mode(lib):
        raise PermissionError("安全模式下不能更改项目依赖")
    with lib.selected(key) as (project, lease, _):
        project.check(lease, "write" if change else "read")
        response = container_rpc.try_project_sandbox_exec(
            project.path, kind="project_packages", document=args,
            timeout_sec=120 if args.get("action") == "install" else 12)
    if not response:
        return {"ok": False, "error": "当前项目未接入计算沙箱，请检查运行方式和项目目录。"}
    if not response.get("ok"):
        message = response.get("error") or response.get("stderr") or "请重新检测计算沙箱。"
        return {"ok": False, "error": str(message)[:1200]}
    return response
