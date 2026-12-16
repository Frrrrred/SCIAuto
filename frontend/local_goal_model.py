"""Run exactly one budgeted planning inference through the existing verified transport."""
from contextlib import contextmanager
from time import monotonic

from sciauto.messages import Round
from workbench import goal_plan, tool_permissions, wire
from workbench.models import process_key, ChoiceError
from local_goal_store import event

MAX_REQUESTS = 12
ELASTIC_MAX_REQUESTS = 128


class DelegatedRun:
    """Bind every child read and wire write to its live tool ticket and invocation."""
    def __init__(self, guarded, call_id):
        run = guarded.run
        self.project, self.lease = run.project, run.lease
        self.chat, self.identity = run.chat, run.identity
        self.guarded, self.call_id = guarded, call_id
        self.send_started = False
        self.role = None

    @contextmanager
    def edit(self, *, owned):
        with self.guarded.edit(owned=owned) as state:
            if state.get("toolInflight") != self.call_id:
                raise tool_permissions.ToolDenied("目标工具调用状态已变更")
            yield state


def planning_body(state):
    """Codex progress is not part of the JSON decision consumed by the planner."""
    body = goal_plan.model_body(state, state["model"])
    if state["model"].startswith("ccs-via-official--"):
        body["sciautoFinalOnly"] = True
    return body


def reserve(run):
    with run.edit(owned=True) as state:
        requested = state["spec"].get("maxRequests")
        limit = max(1, min(int(requested), ELASTIC_MAX_REQUESTS)) if type(requested) is int else MAX_REQUESTS
        if state["requests"] >= limit:
            state["status"] = "budget"
            event(state, "额度耗尽", {"requests":state["requests"]})
            return None
        body = planning_body(state)
        state["requests"] += 1
        event(state,"请求",{"number":state["requests"],"maxOutputTokens":1024})
        return body


def observe(library, run):
    library.live.check()
    with run.edit(owned=True):
        pass


def dispatch(run, send, child=None):
    if child and not isinstance(run, DelegatedRun):
        raise tool_permissions.ToolDenied("子请求未绑定委派授权")
    with run.edit(owned=True) as state:
        if child:
            state.setdefault("subInflight",[]).append(child)
        else:
            state["inflight"] = True
    # The durable mark precedes the write. Recheck grant while holding the write lock.
    with run.edit(owned=True) as state:
        if child:
            run.send_started = True
            run.started_at = monotonic()
        send()
        if child and run.role:
            from local_team_performance import sent
            sent(state,run,child)


def infer(library, run, body, receipt, *, child=None):
    import local_goal_team as team
    catalogue = library.manager.catalogue(library.endpoint)
    with run.edit(owned=True) as state:
        if not team.routes_match(state, catalogue, body.get("model")):
            raise ChoiceError(team.CHANGED)
        model = catalogue.match(state["model"],state["label"])
        if body.get("model") != model.id:
            if not child:
                raise ChoiceError("主任务的型号已改变")
            from sciauto import route_policy
            model = next((m for m in catalogue.items if m.id==body.get("model") and not route_policy.paid(m.id,m.display_name)),None)
            if model is None:
                raise ChoiceError("评审或子模型已下线或未获准，请重新选择")
    with library.manager.connect(catalogue.endpoint) as owner:
        if process_key(owner) != catalogue.process:
            raise ChoiceError("模型服务已改变")
        from workbench import parallel_subagents
        def check():
            observe(library,run)
            parallel_subagents.checked_lane()
        from workbench import request_scope
        lane=parallel_subagents.current_lane.get()
        with request_scope.scope(run.project,run.lease,run.chat,run.identity,model,child=lane[1] if lane else ""):
            answer = wire.streaming(owner,body,model,lambda send:dispatch(run,send,child),receipt,
                                    parallel_subagents.publish_delta,check)
    # Parallel workers already record their own receipt under their child chat.
    if not child and lane is None:
        from workbench import telemetry
        telemetry.record_turn_telemetry(run.chat, run.identity, model=model.id, phase="goal", usage=receipt.usage)
    return answer


def finish(run, state, decision):
    from local_goal_files import confirmed
    evidence = decision["evidence"]
    if not isinstance(evidence,list) or not evidence or not set(evidence) <= set(state["done"]):
        raise ValueError("终稿缺少有效的已执行子任务依据")
    from workbench.joint_plan import joint
    if joint(state):
        return finish_research(run,state,decision,evidence)
    if not state.get("checked") or set(state["tasks"]) != set(state["done"]):
        raise ValueError("所有子任务和独立验证均须完成")
    checked = confirmed(run.project,state)
    state["status"] = "complete"
    event(state,"完成",{"summary":str(decision["summary"])[:500],"evidence":evidence,"check":checked})


def finish_research(run,state,decision,evidence):
    from local_joint_research import verified
    reports=[row["detail"]["id"] for row in state["events"] if row["kind"]=="工具"
             and row["detail"]["tool"]=="report" and row["detail"]["result"].get("ok")]
    if not reports or reports[-1] not in evidence:
        raise ValueError("完成依据需包含实际写入工程报告的子任务 ID")
    checked=verified(run.project,state)
    if not checked["passed"]:
        raise ValueError("当前报告与选定输入或最新观测不一致，请重新生成报告")
    unused=[key for key in state["tasks"] if key not in state["done"]]
    state["status"]="complete"
    event(state,"完成",{"summary":str(decision["summary"])[:500],"evidence":evidence,
                        "check":checked,"unexecuted":unused})


def apply(run, state, item):
    if item.get("complete") is True:
        return finish(run,state,item)
    if isinstance(item.get("blocked"),str) and item["blocked"].strip():
        state["status"]="blocked"
        event(state,"无法继续",{"reason":item["blocked"][:320]})
        return
    tasks, actions = goal_plan.decode(item, state)
    state["tasks"], state["pending"] = tasks, actions
    event(state,"计划",{"tasks":tasks,"run":actions})


def accept(run, answer, usage):
    reason, blocks = answer
    text = "".join(block["text"] for block in blocks if block["type"]=="text")
    with run.edit(owned=True) as state:
        state["inflight"] = False
        event(state,"模型返回",{"stop":reason,"usage":usage})
        try:
            apply(run,state,goal_plan.response_object(text))
        except (ValueError, KeyError, TypeError) as err:
            return rejected(state,err)
        return state["status"]


def rejected(state, error):
    reason = str(error)[:220]
    previous = state.get("rejection")
    fingerprint = [len(state["done"]),reason]
    state["rejection"] = fingerprint
    event(state,"计划未通过",{"error":reason})
    if previous == fingerprint:
        state["status"] = "blocked"
        event(state,"无法继续",{"reason":"同一执行位置连续收到相同的无效计划"})
    return state["status"]


def decide(library, run):
    body = reserve(run)
    if body is None:
        return "budget"
    receipt = Round()
    receipt.usage = {}
    try:
        answer = infer(library, run, body, receipt)
    except Exception:
        if receipt.message_complete:
            with run.edit(owned=True) as state:
                state["inflight"] = False
        raise
    return accept(run, answer, receipt.usage)
