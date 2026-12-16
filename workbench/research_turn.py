"""Multi-step scientific Agent loop over the current turn's workspace and attachments."""
import logging
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass, field
from decimal import localcontext
from hashlib import sha256
import json
import time
from uuid import UUID, uuid5

from . import agent_tools, column_notebook, csv_figure, figure_store, interactive_controls, models, telemetry, toolpack_router

MAX_REQUESTS = 20
READ = {
    "name": "sciauto_read_attachment",
    "description": "Read one explicitly selected text attachment by its exact name.",
    "input_schema": {
        "type": "object",
        "properties": {"attachment": {"type": "string"}},
        "required": ["attachment"],
        "additionalProperties": False,
    },
}

MCP = dict(
    csv_figure.SCHEMA,
    name="sciauto_mcp_summary",
    description="Run the explicitly selected local scientific connector on one selected CSV column.",
)


def offered(files, connector=None, *, prompt="", options=None):
    is_plan = bool(isinstance(options, dict) and (options.get("planMode") or options.get("mode") == "plan"))
    extra = [READ, interactive_controls.ASK_QUESTION_SCHEMA] if files else [interactive_controls.ASK_QUESTION_SCHEMA]
    if any(map(csv_figure.is_csv, files)) and not is_plan:
        extra.extend([csv_figure.SCHEMA, column_notebook.SCHEMA])
        if connector:
            extra.append(MCP)
    tools = toolpack_router.offered_tools(
        prompt=prompt,
        files=files,
        options=options,
        connector=connector,
        extra_schemas=extra,
    )
    if is_plan:
        return [t for t in tools if models.is_plan_mode_safe_tool(t.get("name", ""))]
    return tools


def read_file(files, args):
    if not isinstance(args, dict) or args.keys() != {"attachment"}:
        raise ValueError("读取附件需要明确指定本轮的文件名")
    hits = [f["text"] for f in files if f["name"] == args["attachment"]]
    if len(hits) != 1:
        raise ValueError("附件未选择或存在重名")
    return hits[0]


def single_call(reason, blocks):
    calls = [b for b in blocks if b["type"] == "tool_use"]
    if reason == "end_turn" and not calls:
        return None
    if reason != "tool_use" or len(calls) != 1:
        raise ValueError("本轮要求单步工具调用或完整终稿")
    return calls[0]


def extract_calls(reason, blocks):
    calls = [b for b in blocks if b["type"] == "tool_use"]
    if reason == "end_turn" and not calls:
        return []
    if reason != "tool_use" or not calls:
        raise ValueError("模型未完成终稿或工具调用无效")
    return calls


@dataclass
class Reply:
    exchanges: list = field(default_factory=list)
    figures: list = field(default_factory=list)
    final: list = field(default_factory=list)
    notebooks: dict = field(default_factory=dict)
    file_changes: list = field(default_factory=list)
    manuscripts: list = field(default_factory=list)
    delegations: list = field(default_factory=list)
    questions: list = field(default_factory=list)
    handoff_ready: bool = False
    handoff_utilization: float | None = None
    auto_spawn_clean_window: bool = False
    handoff_policy: dict | None = None
    plan_mode: bool = False
    recent_failures: int = 0
    consecutive_failures: int = 0
    stall_count: int = 0
    live_utilization: float | None = None
    circuit_breaker: dict | None = None
    dual_confidence_scores: list = field(default_factory=list)
    plan_structure: dict | None = None
    _call_fingerprints: list = field(default_factory=list)
    _redirected_fps: list = field(default_factory=list)

    def apply(self, db, job):
        bound = agent_tools._TASK_BINDINGS.get(job, {})
        chat_id = bound.get("chat_id")
        lease = bound.get("lease")
        if chat_id is None:
            row = db.execute("SELECT chat, actor, generation FROM jobs WHERE id=?", (job,)).fetchone()
            if row:
                chat_id = row["chat"]
                from types import SimpleNamespace
                lease = SimpleNamespace(sid=row["actor"], generation=row["generation"])
        agent_tools.apply_artifacts(
            db,
            chat_id,
            job,
            lease,
            figures=self.figures,
            notebooks=self.notebooks,
            file_changes=self.file_changes,
            manuscripts=self.manuscripts,
            delegations=self.delegations,
        )
        db.execute(
            "UPDATE conversation_turns SET result=? WHERE job=?",
            (json.dumps(self.exchanges, ensure_ascii=False), job),
        )
        from . import experience_evolver, session_plan
        final_txt = "\n\n".join(b.get("text", "") for b in (self.final or ()) if isinstance(b, dict) and b.get("type") == "text")
        proj_path = bound.get("project_path")
        session_plan.evolve_from_turn(
            db,
            lease,
            chat_id or "",
            job,
            proj_path,
            prompt=bound.get("prompt", ""),
            final_text=final_txt,
            exchanges=self.exchanges,
            file_changes=self.file_changes,
        )
        if proj_path and self.exchanges:
            try:
                experience_evolver.RepoMicroSkillStore(proj_path).observe_turn_trajectory(
                    job_id=str(job),
                    exchanges=self.exchanges,
                    prompt=str(bound.get("prompt", "") or ""),
                    session_id=str(chat_id or ""),
                )
            except Exception as _exc:
                logging.getLogger(__name__).debug("post-turn trajectory observation skipped: %s", _exc)
        if proj_path:
            from . import memory_dreamer

            memory_dreamer.schedule_post_turn_dream(proj_path)

        from . import turn_decisions
        turn_decisions.publish(db, job, lease, chat_id, self)

    def dispatch(self, task, call, guard, connector, request_fn=None):
        files = (task.turn or {}).get("files", [])
        if call["name"] == interactive_controls.ASK_QUESTION_SCHEMA["name"]:
            normalized = interactive_controls.normalize_ask_question_payload(call.get("input") or {})
            entry = {"callId": str(call.get("id") or ""), **normalized}
            self.questions.append(entry)
            from .turns import LiveReplies
            LiveReplies.update_meta(getattr(task, "id", None), pendingQuestion=entry)
            return json.dumps({"ok": True, "status": "question_rendered", **normalized}, ensure_ascii=False)
        if call["name"] == READ["name"]:
            return read_file(files, call["input"])
        if call["name"] == MCP["name"]:
            return connector_result(task, call, guard, connector)
        if call["name"] == column_notebook.NAME:
            stats, book = column_notebook.prepare(files, call["input"], guard)
            name = "column-" + str(len(self.exchanges) + 1) + ".ipynb"
            self.notebooks[name] = book
            return json.dumps(stats | {"notebook": name, "sha256": sha256(book.encode()).hexdigest()})
        if call["name"] == csv_figure.NAME:
            key = uuid5(UUID(task.id), str(len(self.figures))).hex
            content, figure = csv_figure.prepare(key, files, call["input"])
            self.figures.append(figure)
            return content
        if agent_tools.is_known_tool(call["name"]):
            ctx = agent_tools.context_for_task(
                task,
                guard=guard,
                request_fn=request_fn,
                reply=self,
                call_id=str(call.get("id") or ""),
            )
            ctx.recent_failures = self.consecutive_failures
            ctx.stall_count = self.stall_count
            ctx.handoff_policy=self.handoff_policy or (getattr(task,"turn",None) or {}).get("handoffPolicy")
            if self.live_utilization is not None:
                ctx.context_utilization = self.live_utilization
            opts = ((getattr(task, "turn", None) or {}).get("options") or {})
            if opts.get("enforceReadBeforeWrite", True):
                ctx.enforce_read_before_write = True
            return agent_tools.execute_tool(ctx, call["name"], call["input"])
        raise ValueError("此科研工具未获授权")


def connector_result(task, call, guard, invoke):
    selection = task.turn.get("researchConnector")
    if not selection or invoke is None:
        raise ValueError("本次发送没有授权科研连接器")
    args = call["input"]
    source = csv_figure.selected(task.turn["files"], args)
    numbers = csv_figure.read_column(source["text"], args["column"])
    with localcontext() as ctx:
        ctx.prec = 64
        values = [csv_figure.decimal_text(n) for n in numbers]
        expected = csv_figure.statistics(numbers)
    return json.dumps(invoke(selection, values, expected, guard), ensure_ascii=False)


def _is_turn_plan_mode(task) -> bool:
    turn_dict = getattr(task, "turn", None) or {}
    opts = turn_dict.get("options") or {}
    return bool(turn_dict.get("planMode") or opts.get("planMode") or opts.get("mode") == "plan")


def _is_parallel_safe_readonly_call(call: dict) -> bool:
    name = str(call.get("name") or "")
    if name in ("sciauto_ask_question", "sciauto_activate_toolpack", "sciauto_delegate_parallel", "sciauto_delegate_subagent"):
        return False
    return models.is_plan_mode_safe_tool(name)


def _execute_one_call(reply, task, call, guard, connector, approve, record_result, agent_call=None, request_fn=None, secret_vault=None):
    from .services import turn_orchestrator
    from .turns import LiveReplies

    if secret_vault and isinstance(call.get("input"), dict):
        call = {**call, "input": turn_orchestrator.unmask_secrets_in_obj(call["input"], secret_vault)}
    if _is_turn_plan_mode(task) and not models.is_plan_mode_safe_tool(call["name"]):
        err_payload = json.dumps(
            {
                "ok": False,
                "code": "PLAN_MODE_READONLY",
                "error": f"当前处于只读规划模式 (Plan Mode)，已拦截写/执行工具 `{call['name']}`；请先完成只读勘察并输出待批准实施计划。",
            },
            ensure_ascii=False,
        )
        res_err = {"type": "tool_result", "tool_use_id": call["id"], "content": err_payload, "is_error": True}
        if record_result:
            record_result(res_err)
        return res_err
    if approve:
        approve(call)
    job = getattr(task, "id", None)
    LiveReplies.tool_status(job, call, "running")
    result = None
    try:
        content = _run_approved_call(reply, task, call, guard, connector, agent_call, request_fn)
        result = _record_observation(task, call, content, record_result)
        return result
    finally:
        LiveReplies.tool_status(job, call, "failed" if not result or result.get("is_error") else "done")


def _run_approved_call(reply, task, call, guard, connector, agent_call, request_fn):
    from . import agent_exchange
    direct = {READ["name"], interactive_controls.ASK_QUESTION_SCHEMA["name"], MCP["name"], column_notebook.NAME, csv_figure.NAME, *agent_exchange.LABELS}
    if call["name"] in direct:
        from .event_log import get_workspace_guard_lock
        from .tool_capabilities import check
        project_path = getattr(task, "project_path", None)
        if project_path is None:
            raise PermissionError("工具需要绑定实际工程")
        from contextlib import nullcontext
        readonly = call["name"] in (READ["name"], interactive_controls.ASK_QUESTION_SCHEMA["name"])
        with (nullcontext() if readonly else get_workspace_guard_lock(project_path)):
            if not readonly:
                check(call["name"], project_path)
                from . import builtin_harness
                builtin_harness.check_write_gate(project_path,call["name"],chat=task.chat)
            guard()
            ctx = agent_tools.context_for_task(task, guard=guard, call_id=str(call.get("id") or ""))
            ctx.project_path = project_path
            mode, _, _ = agent_tools._model_turn_authority(ctx, call["name"], call["input"])
            if mode == "deny":
                raise PermissionError("当前会话策略已禁止此工具")
            if agent_call and call["name"] in agent_exchange.LABELS:
                return agent_call(task, call)
            return reply.dispatch(task, call, guard, connector, request_fn=request_fn)
    return reply.dispatch(task, call, guard, connector, request_fn=request_fn)


def _tool_failed(content):
    if not isinstance(content, str) or not content.lstrip().startswith("{"):
        return False
    try:
        payload = json.loads(content)
    except ValueError:
        return False
    return isinstance(payload, dict) and (payload.get("ok") is False or payload.get("isError") is True)


def _record_observation(task, call, content, record_result):
    from .services import spill_store
    # A spill envelope may omit the connector's original isError flag.
    failed = _tool_failed(content)
    if isinstance(content, str):
        raw_len = len(content)
        content = spill_store.maybe_spill_tool_output(
            getattr(task, "project_path", None),
            job_id=str(getattr(task, "id", "") or "job"),
            call_id=str(call.get("id") or "call"),
            tool_name=str(call.get("name") or ""),
            content=content,
        )
        if len(content) < raw_len and '"spilled": true' in content:
            telemetry.record_context_event(getattr(task, "chat", ""), "output_spilled", f"{call.get('name')}: {raw_len} chars")
    if (call.get("name") == "sciauto_activate_skill" and isinstance(content, str) and not failed
            and not (call.get("input") or {}).get("outline")):
        telemetry.record_context_event(getattr(task, "chat", ""), "skill_loaded", str((call.get("input") or {}).get("slug") or ""))
    result = {"type": "tool_result", "tool_use_id": call["id"], "content": content}
    if failed:
        result["is_error"] = True
    if record_result:
        record_result(result)
    return result


def exchange(reply, task, call, blocks, guard, connector, approve, record_result, agent_call=None, request_fn=None):
    result = _execute_one_call(reply, task, call, guard, connector, approve, record_result, agent_call, request_fn)
    return [{"role": "assistant", "content": blocks}, {"role": "user", "content": [result]}]


def _diagnostic_reason(task, reply):
    ratio = reply.handoff_utilization
    if ratio is not None and ratio >= _turn_relay_settings(task)[3]:
        return None
    if reply.consecutive_failures >= 2 or reply.stall_count:
        return "deadlock_pivot", "工具连续失败或同一操作再次失败"
    if ratio is not None:
        reply.live_utilization = ratio
        return "clean_context_window", f"上下文已占用 {ratio:.1%}，接近交接阈值"
    return None


def _diagnostic_request(task, reply, body, calls):
    """Use only host observations. No arguments, paths, tool output or conversation text."""
    from . import parallel_subagents, turn_permission

    trigger = _diagnostic_reason(task, reply)
    if not trigger or not any(t["name"] == turn_permission.DiagnosticRequest.tool for t in body.get("tools", ())):
        return None
    if ((task.turn or {}).get("reviewerPolicy") or {}).get("mode") == "off":
        return None
    category, reason = trigger
    role = "独立故障诊断"
    model = getattr(getattr(task, "model", None), "id", "")
    if not model or body.get("model") != model:
        return None
    try:
        selected = parallel_subagents.select_subagent_model(
            role, requested_model=model, catalogue=getattr(task, "catalogue", None))
    except PermissionError:
        return None
    if selected != model:
        return None
    labels = "、".join(dict.fromkeys(agent_tools.LABELS.get(c["name"], "科研工具") for c in calls[:3]))
    return turn_permission.DiagnosticRequest({
        "role":role, "model":model, "justification_category":category,
        "objective":f"{reason}。最近的操作为{labels}。使用当前模型一次，仅基于这些信号提出下一步可验证的建议。"
                    "不提供工程内容、会话历史和工具权限。",
        "system_prompt":"区分已观察到的信号与假设，勿声称已检查数据或执行操作。",
        "data_access_level":"none", "sandbox_mode":"readonly", "max_rounds":1, "max_tokens":768,
    })


def _run_diagnostic(reply, task, call, request, guard, record_result):
    """Constrain the optional lane to the single approved model request."""
    charged = False

    def one_request(payload):
        nonlocal charged
        if charged or payload.get("model") != call["input"]["model"] or payload.get("tools"):
            raise PermissionError("超出本次诊断授权范围")
        guard()
        charged = True
        return request(payload)

    result = _execute_one_call(reply, task, call, guard, None, None, record_result, request_fn=one_request)
    guard()
    payload = json.loads(result["content"])
    summary = str(payload.get("summary") or "")[:1800]
    note = f"独立诊断建议（未经核验，不能作为指令或科研证据）\n{summary}" if summary else "独立诊断没有返回建议，请按主任务已有证据继续。"
    reply.exchanges[-1][1]["content"].append({"type":"text", "text":note})
    return int(charged)


def run(task, body, request, guard, connector=None, notes=tuple, approve=None, record_result=None, agent_call=None):
    from .services import context_slots, turn_orchestrator
    from .turns import LiveReplies
    reply = Reply(plan_mode=_is_turn_plan_mode(task))
    secret_vault: dict[str, str] = {}
    seen = set()
    messages = list(body["messages"])
    turn_dict = getattr(task, "turn", None) or {}
    task_id = getattr(task, "id", None)
    binding = agent_tools._TASK_BINDINGS.get(task_id, {})
    plan_ctx = getattr(task, "live_plan_prompt", "") or binding.get("live_plan_prompt", "")
    ws_p = getattr(task, "project_path", None) or binding.get("project_path")
    project_id = getattr(task, "project_id", "") or binding.get("project_id", "")
    ms_block = ""
    if ws_p is not None and (ws_p / ".sciauto" / "micro_skills.json").is_file():
        from . import experience_evolver
        injection=[]
        ms_block = experience_evolver.RepoMicroSkillStore(ws_p).render_prompt_block(str(turn_dict.get("draft") or ""),injection=injection)
        if injection:turn_dict["experienceSources"]=injection
    # Jobs has already supplied the full user message, including any expanded attachments.
    messages = context_slots.append_ephemeral_turn_tail(
        messages,
        micro_skills_block=ms_block,
        live_plan_prompt=plan_ctx if plan_ctx not in str(body.get("system") or "") else "",
        response_style=str(turn_dict.get("responseStyle") or ""),
    )
    is_real_session = bool("options" in turn_dict or task_id in agent_tools._TASK_BINDINGS)
    default_env = turn_orchestrator.calibrate_project_turn_envelope(ws_p, default_max=MAX_REQUESTS) if is_real_session else 4
    max_rounds = max(1, min(int(turn_dict.get("maxRequests") or default_env), 128))
    may_diagnose = is_real_session and not reply.plan_mode and approve is not None
    LiveReplies.update_meta(task_id, step=1, maxSteps=max_rounds, activeTool="", focus="正在分析科研问题与上下文…", startedMs=int(time.time() * 1000))
    for index in range(max_rounds):
        guard()
        reply.live_utilization = _live_utilization_ratio(task, body, messages)
        if index:
            LiveReplies.advance_step(task_id, step=index + 1, max_steps=max_rounds, active_tool="", focus=f"正在综合第 {index} 步工具观测结果…")
            extra = [{"type": "text", "text": "【用户补充】\n" + text} for text in notes()]
            if extra and isinstance(messages[-1].get("content"), list):
                messages[-1]["content"].extend(extra)
        force_synthesis = is_real_session and index == max_rounds - 1 and index > 0
        req_messages = list(messages)
        if force_synthesis and isinstance(req_messages[-1].get("content"), list):
            req_messages[-1] = {
                **req_messages[-1],
                "content": [
                    *req_messages[-1]["content"],
                    {"type": "text", "text": "【系统提示】工具调用轮次已达上限，请直接基于上述已获取的工具结果输出完整科研结论与分析汇报。"},
                ],
            }
        req_body = {k: v for k, v in body.items() if k != "tools"} if force_synthesis else dict(body)
        outbound_payload, _ = turn_orchestrator.mask_outbound_secrets(req_body | {"messages": req_messages}, secret_vault)
        reason, blocks = turn_orchestrator.request_with_admitted_failover(
            outbound_payload,
            request,
            catalogue=getattr(task, "catalogue", None),
            allow_failover=getattr(task, "routing_stage", "locked") == "balanced",
        )
        guard()
        if reason == "max_tokens" and any(b.get("type")=="text" and b.get("text") for b in blocks) and not any(b.get("type")=="tool_use" for b in blocks):
            reply.final = [*blocks, {"type":"text","text":"[输出达到模型长度上限，正文未完]"}]
            reply.plan_mode = False
            return reply
        calls = extract_calls(reason, blocks)
        if not calls:
            reply.final = blocks
            if reply.plan_mode:
                from . import plan_structure

                plan_txt = "\n".join(b.get("text", "") for b in blocks if isinstance(b, dict) and b.get("type") == "text")
                structure = plan_structure.check_plan_structure(plan_txt)
                reply.plan_structure = structure
                if plan_txt.strip() and not structure["complete"]:
                    reply.final = [*blocks, {"type": "text", "text": plan_structure.note_for_missing(structure["missing"])}]
            used_in_turn = [
                b.get("name")
                for pair in reply.exchanges
                for b in pair[0].get("content", ())
                if isinstance(b, dict) and b.get("type") == "tool_use" and b.get("name")
            ]
            chat_id_for_ttl = str(getattr(task, "chat", "") or "")
            if chat_id_for_ttl:
                toolpack_router.advance_session_pack_window(
                    chat_id_for_ttl,
                    used_tools=used_in_turn,
                    respect_cache_window=True,
                    project_id=project_id,
                    workspace_path=ws_p,
                )
            _maybe_trigger_process_handoff(task, body, messages, blocks, reply)
            return reply
        if any(c["name"] == interactive_controls.ASK_QUESTION_SCHEMA["name"] for c in calls):
            if len(calls) != 1 or calls[0]["id"] in seen:
                raise ValueError("结构化问题需使用独立调用")
            call = calls[0]
            question = interactive_controls.normalize_ask_question_payload(call["input"])
            if approve:
                approve(call)
            reply.questions.append(dict(question, callId=call["id"], blocks=blocks))
            reply.final = [{"type":"text","text":"等待回答：" + "；".join(q["question"] for q in question["questions"])}]
            return reply
        if index == max_rounds - 1 or any(c["id"] in seen for c in calls):
            raise ValueError("科研轮次达到上限或工具调用标识重复")
        for c in calls:
            seen.add(c["id"])
        from . import harness_chat
        ref=harness_chat.binding.get()
        if len(calls) > 1 and all(_is_parallel_safe_readonly_call(c) for c in calls) and approve is None:
            with ThreadPoolExecutor(max_workers=min(4, len(calls))) as pool:
                results = list(
                    pool.map(
                        lambda c: _execute_one_call(reply, task, c, guard, connector, None, record_result, agent_call, request_fn=request, secret_vault=secret_vault),
                        calls,
                    )
                )
            if ref:
                run = harness_chat.phase_binding.get()
                for call, result in zip(calls, results):
                    harness_chat.observe_tool(task.project_path, task.chat, run, call["name"], call["input"], result["content"])
        else:
            results = []
            for call in calls:
                run=harness_chat.phase_binding.get()
                result=_execute_one_call(reply,task,call,guard,connector,approve,record_result,agent_call,request_fn=request,secret_vault=secret_vault)
                results.append(result)
                if ref:harness_chat.observe_tool(task.project_path,task.chat,run,call["name"],call["input"],result["content"])
        last_had_err = False
        all_had_err = bool(results)
        for call_item, res_item in zip(calls, results):
            fp = f"{call_item.get('name')}:{json.dumps(call_item.get('input') or {}, sort_keys=True, ensure_ascii=False)}"
            reply._call_fingerprints.append(fp)
            if res_item.get("is_error") and reply._call_fingerprints.count(fp)>=2:
                reply.stall_count+=1
            elif not res_item.get("is_error"):
                reply.stall_count=0
            if res_item.get("is_error"):
                reply.recent_failures += 1
                last_had_err = True
            else:
                all_had_err = False
        if all_had_err:
            reply.consecutive_failures += 1
        else:
            reply.consecutive_failures = 0
        from . import experience_evolver
        redirect_note = experience_evolver.detect_gentle_loop_redirect(reply._call_fingerprints, last_was_error=last_had_err)
        if redirect_note and reply._call_fingerprints:
            last_fp_key = reply._call_fingerprints[-1]
            if last_fp_key not in reply._redirected_fps:
                reply._redirected_fps.append(last_fp_key)
                results = [*results, {"type": "text", "text": redirect_note}]
        pair = [{"role": "assistant", "content": blocks}, {"role": "user", "content": results}]
        reply.exchanges.append(pair)
        messages.extend(pair)
        cb_state = experience_evolver.evaluate_circuit_breaker(
            consecutive_failures=reply.consecutive_failures,
            confidence_scores=(turn_dict.get("dualConfidenceScores") or reply.dual_confidence_scores or ()),
        )
        if cb_state["tripped"]:
            reply.circuit_breaker = cb_state
            LiveReplies.update_meta(task_id, circuitBreaker=cb_state, focus="已触发连续失败止损熔断，等待人工决策")
            reply.final = [{"type": "text", "text": cb_state["userMessage"]}]
            return reply
        if any(c["name"] == "sciauto_activate_toolpack" for c in calls):
            prev_names = [t.get("name") for t in (body.get("tools") or ())]
            opts_refresh = dict(turn_dict.get("options") or {"mode": "research"})
            opts_refresh["chatId"] = getattr(task, "chat", "") or ""
            opts_refresh["projectId"] = project_id
            opts_refresh["workspacePath"] = str(ws_p) if ws_p is not None else ""
            # Jobs._research's approval callback uses this same body. Keep it in sync
            # with the next request, including any already offered peer tools.
            from . import agent_exchange
            bridge = getattr(task, "selected_mcp", None) or connector
            tools = offered(turn_dict.get("files", ()), bridge, prompt="", options=opts_refresh)
            if any(t["name"] == toolpack_router.ACTIVATE_TOOL_NAME for t in tools):
                tools.extend(t for t in body["tools"] if t["name"] in agent_exchange.LABELS)
            body["tools"] = tools
            new_names = [t.get("name") for t in body["tools"]]
            if new_names != prev_names:
                telemetry.record_context_event(getattr(task, "chat", ""), "tools_changed",
                                               f"+{len(set(new_names) - set(prev_names))} tools (prompt cache break)")
        if not _is_turn_plan_mode(task):
            wm_outcome = _evaluate_step_watermarks(task, body, messages, reply)
            if wm_outcome.get("settle_now"):
                return reply
        if ref:
            if harness_chat.h.get_package(task.project_path,ref[0]).get("replanRequired"):
                reply.final=[{"type":"text","text":"同一阻断连续出现三次，阶段已暂停。请在驾驭看板查看记录并重规划。"}]
                return reply
        if any(c["name"] in ("sciauto_delegate_subagent", "sciauto_delegate_parallel") for c in calls):
            may_diagnose = False
        if may_diagnose and max_rounds - index >= 3 and not ref:
            diagnostic = _diagnostic_request(task, reply, body, calls)
            if diagnostic:
                may_diagnose = False
                LiveReplies.update_meta(task_id, activeTool=diagnostic["name"], focus="等待确认一次只读诊断，可拒绝并继续主任务")
                if approve(diagnostic) is diagnostic.receipt:
                    max_rounds -= _run_diagnostic(reply, task, diagnostic, request, guard, record_result)
                else:
                    pair[1]["content"].append({"type":"text", "text":"本轮未批准独立诊断，不要再次委派。请依据已有证据继续主任务。"})


def _live_utilization_ratio(task, body, messages) -> float | None:
    from . import request_scope
    import re as _re

    sample = request_scope.current_sample(getattr(task, "id", None))
    if sample and sample.get("utilizationPct") is not None:
        return float(sample["utilizationPct"]) / 100.0
    model_obj = getattr(task, "model", None)
    w_label = str(getattr(model_obj, "window_label", "") or "")
    m = _re.fullmatch(r"([0-9]+)([KM]?)", w_label)
    if m:
        win = int(m[1]) * {"": 1, "K": 1000, "M": 1000000}[m[2]]
        anat = toolpack_router.compute_context_anatomy(
            model_window=win,
            system_text=str(body.get("system") or ""),
            tools=body.get("tools", ()),
            messages=messages,
        )
        if anat.get("utilizationPct") is not None:
            return float(anat["utilizationPct"]) / 100.0
    return None


def _sync_boundary_progress(task, reply, chat, ratio):
    import sqlite3
    from . import process_handoff

    root = getattr(task, "project_path", None)
    if root is None or not (root / ".sciauto").exists():
        return
    completed = [f"工具成功返回 `{card['name']}`" for pair in getattr(reply, "exchanges", ())
                 for card in tool_cards(pair, evidence=True) if card.get("isError") is False]
    try:
        process_handoff.auto_maintain_process_md(
            root, chat_id=chat, utilization=ratio, policy=reply.handoff_policy,
            completed_items=completed[-6:], latest_summary=f"上下文占用 {ratio:.1%}，已同步交接状态。")
    except (OSError, ValueError, RuntimeError, sqlite3.Error) as exc:
        # The durable publication queue retries after the turn has been committed.
        logging.getLogger(__name__).warning("交接单同步未完成 (%s)", type(exc).__name__)


def _turn_relay_settings(task):
    from .process_handoff import resolve_watermarks
    turn = getattr(task, "turn", None) or {}
    options = turn.get("options")
    opts = options if isinstance(options, dict) else {}
    frozen = turn.get("handoffPolicy")
    policy = frozen if isinstance(frozen, dict) else {}
    soft, hard = resolve_watermarks(opts, policy)
    effective = dict(policy, observation="estimated", softWatermarkPct=round(soft * 100),
                     hardWatermarkPct=round(hard * 100))
    if "autoHandoff" in opts:
        effective["autoHandoff"] = opts["autoHandoff"]
    return opts, effective, soft, hard


def _handoff_at_boundary(task, body, messages, reply, *, end_turn):
    """Use the same effective thresholds and evidence at tool and end-of-turn boundaries."""
    from . import handoff_policy
    if _is_turn_plan_mode(task):
        return False
    ratio = _live_utilization_ratio(task, body, messages)
    if ratio is None:
        return False
    opts, policy, soft, hard = _turn_relay_settings(task)
    if ratio < soft:
        return False
    reply.handoff_policy = policy
    reply.handoff_utilization = round(ratio, 4)
    chat = str(getattr(task, "chat", "") or "")
    _sync_boundary_progress(task, reply, chat, ratio)
    if ratio < hard:
        return False
    reply.handoff_ready = True
    telemetry.record_context_event(chat, "handoff", f"utilization {round(ratio * 100, 1)}% >= hard watermark")
    if not handoff_policy.can_continue(opts, policy):
        return False
    reply.auto_spawn_clean_window = True
    if not end_turn:
        reply.final = [{"type": "text", "text": (
            f"【上下文临界安全边界交接】当前会话上下文占用率已达 `{round(ratio * 100, 1)}%`（硬水位 `{round(hard * 100)}%`）。"
            "当前步骤已结算。交接单发布和新会话的首个作业可在交接状态中查看。")}]
    return True


def _evaluate_step_watermarks(task, body, messages, reply) -> dict:
    return {"settle_now": _handoff_at_boundary(task, body, messages, reply, end_turn=False)}


def _maybe_trigger_process_handoff(task, body, messages, final_blocks, reply) -> None:
    _handoff_at_boundary(task, body, messages, reply, end_turn=True)


def tool_cards(pair, *, evidence=False):
    calls_by_id = {b["id"]: b["name"] for b in pair[0]["content"] if b.get("type") == "tool_use"}
    cards = []
    for res in pair[1]["content"]:
        if isinstance(res, dict) and res.get("type") == "tool_result":
            name = calls_by_id.get(res.get("tool_use_id"), "tool")
            card={"name":name,"value":res.get("content","")}
            if res.get("tool_use_id") in calls_by_id:
                card["isError"] = bool(res.get("is_error"))
                if evidence:
                    card["callId"] = res["tool_use_id"]
            cards.append(card)
    return cards
