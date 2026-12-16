"""One read-only first wave, bound to this goal's model selection and grant."""

from workbench import goal_plan, model_catalog, models
from workbench import team_planner
from workbench.parallel_subagents import reviewer_policy
import local_team_performance as performance


def _adaptive_selection(value, primary):
    required = {"mode","models","maxAgents"}
    if not required <= set(value) <= required | {"learn","prices","maxOutputTokens"}:
        raise ValueError("请指定本轮候选模型与并行上限")
    pool, limit = value["models"], value["maxAgents"]
    if type(limit) is not int or not 2 <= limit <= 4:
        raise ValueError("并行上限应为 2 至 4")
    if not isinstance(pool,list) or len(pool) > 8:
        raise ValueError("最多可指定八个额外候选模型")
    seen = {primary}
    for model in pool:
        reviewer_policy({"mode":"model", "model":model})
        if model != model.strip() or model in seen:
            raise ValueError("请移除重复模型、主模型或无效的模型名称")
        seen.add(model)
    return {"mode":"adaptive", "models":list(pool), "maxAgents":limit, **performance.options(value,seen)}


def selection(value, primary):
    if isinstance(value, dict) and value.get("mode") == "adaptive":
        return _adaptive_selection(value, primary)
    if not isinstance(value, dict) or value.get("mode") != "team":
        return reviewer_policy(value)
    if set(value) != {"mode", "analyst", "model"}:
        raise ValueError("请指定分析与审校模型")
    for key in ("model", "analyst"):
        reviewer_policy({"mode": "model", "model": value[key]})
    if value["model"] in (primary, value["analyst"]):
        raise models.ChoiceError("审校需使用不同于主模型和分析模型的独立渠道")
    return {"mode":"team", "analyst":value["analyst"], "model":value["model"]}


def _routes(catalogue, ids):
    return {m.id: [m.display_name, getattr(m, "route_sha256", "")]
            for m in catalogue.items if m.id in ids}


CHANGED = "协作模型渠道已改变或未获授权，请重新选择后发起新任务"
REQUEST_LIMIT = 80


def routes_match(state, catalogue, requested):
    saved = state.get("teamRoutes", state.get("adaptiveRoutes"))
    if saved is None:
        return not (state.get("adaptive") or state.get("teamMembers"))
    return requested in saved and saved == _routes(catalogue, saved)


def dispatch_error(state, step, catalogue, model):
    if step.get("tool") in team_planner.DELEGATION_TOOLS and team_planner.delegation_locked(state):
        if step.get("id") != "team" or not state.get("teamRoutes") or team_planner.lead_only(state):
            return "本轮未授权额外协作，请由主模型处理。"
    if not routes_match(state, catalogue, model):
        return CHANGED
    if "teamRoutes" in state and step["id"] == "team":
        tasks = step["args"].get("tasks", [])
        if step["tool"] != "sciauto_delegate_parallel" or not goal_plan.team_matches(state, tasks):
            return "协作角色与已确认的计划不符"
        if state.get("reviewRequests", 0) + len(tasks) > REQUEST_LIMIT:
            return f"并行任务需要 {len(tasks)} 次请求，剩余额度不足"
        if state["requests"] >= state["spec"]["maxRequests"]:
            return "主模型综合请求额度不足"
    return ""


incomplete = goal_plan.team_incomplete


def _first_wave(state, members, reason, catalogue):
    tasks = []
    for member in members:
        reviewer_policy({"mode":"model", "model":member["model"]}, catalogue)
        tasks.append({"role":member["role"], "model":member["model"], "data_access_level":"none", "max_rounds":1,
                      "max_tokens":member.get("maxOutputTokens",4096),
                      "system_prompt":"仅根据本次目标独立作答。没有工程文件访问权，不能假设已核查数据。",
                      "objective":f"{member['instruction']}\n{state['objective']}"})
    channels = {m["model"] for m in members}
    routes = _routes(catalogue, channels | {state["model"]})
    state["teamRoutes"] = routes
    state["teamMembers"] = [{"role":m["role"], "model":m["model"], "label":routes[m["model"]][0],
                             "reason":m.get("reason",""),"topics":m.get("topics",[]),
                             "historyCount":m.get("historyCount",0),"feedbackCount":m.get("feedbackCount",0)}
                            for m in members]
    state["teamReason"] = reason
    state["teamSameModel"] = len({model_catalog.normalize_model_identity(mid) for mid in channels}) == 1
    title = "与".join(t["role"] for t in tasks) if reason else "独立分析与审校"
    state["tasks"]["team"] = {"title":title, "after":[]}
    state["pending"] = [{"id":"team", "tool":"sciauto_delegate_parallel", "args":{"tasks":tasks}}]


def _planned(state, catalogue, pool, limit, *, explicit_only, **options):
    primary = state["model"]
    plan = team_planner.plan(state["objective"], primary, catalogue, list(pool), limit,
                             explicit_only=explicit_only, **options)
    if plan is None:
        return None
    members = plan["members"]
    if not 2 <= len(members) <= limit or len({m["role"] for m in members}) != len(members):
        raise ValueError("协作计划超出人数上限或角色重复")
    if any(m["model"] not in {primary,*pool} for m in members):
        raise models.ChoiceError("协作计划使用了本轮未选择的模型")
    _first_wave(state, members, plan["reason"], catalogue)
    return plan


def _adaptive(state, policy, catalogue, reviewer_explicit, history):
    if not reviewer_explicit:
        raise ValueError("请为本次目标重新确认自适应候选模型")
    pool, limit = policy["models"], policy["maxAgents"]
    primary = {"mode":"model", "model":state["model"]}
    for model in pool:
        reviewer_policy({"mode":"model", "model":model}, catalogue)
    general = team_planner.general_agent(state)
    prices = performance.price_map(policy.get("prices",[]))
    learn = policy.get("learn",False)
    tokens = policy.get("maxOutputTokens",4096)
    plan = _planned(state, catalogue, pool, limit, explicit_only=False, learn=learn, prices=prices,
                    maxOutputTokens=tokens,history=history if learn else ()) if general else None
    if plan:
        detail = {"complexity":plan["complexity"], "reason":plan["reason"]}
        if prices:
            state["teamPrices"] = {mid:price for mid,price in prices.items() if mid in state["teamRoutes"]}
    else:
        state["adaptiveRoutes"] = _routes(catalogue, {state["model"]})
        detail = ({"complexity":"单项任务", "reason":"未识别出适合独立并行的任务，保留主模型处理。"} if general else
                  {"complexity":"专项流程", "reason":"按专项流程执行已有核验，不增加并行分工。"})
    state["adaptive"] = {**detail, "maxAgents":limit, "learn":learn, "maxOutputTokens":tokens}
    return primary


def configure(state, policy, catalogue, *, reviewer_explicit, history=()):
    """A goal can only spend another channel's quota with a choice made this turn."""
    if team_planner.general_agent(state) and team_planner.refused(state["objective"]):
        if policy["mode"] == "team":
            raise ValueError("任务中已拒绝并行，请先取消指定的并行分工，或修改目标。")
        return {"mode":"off"}
    if policy["mode"] == "adaptive":
        return _adaptive(state, policy, catalogue, reviewer_explicit, history)
    if policy["mode"] == "team":
        if not reviewer_explicit:
            raise ValueError("请为本次目标重新确认并行分工。")
        if not team_planner.general_agent(state):
            raise ValueError("专项工作流自带核验流程，请关闭指定并行分析后再发送")
        _first_wave(state, [
            dict(role="独立分析", model=policy["analyst"], instruction="提出可实施的解决方案，区分已知事实与假设。"),
            dict(role="独立审校", model=policy["model"], instruction="独立检查前提、反例、证据缺口和可验证条件。"),
        ], "", catalogue)
        return {"mode":"model", "model":policy["model"]}
    return _optional_pair(state, reviewer_policy(policy), catalogue, reviewer_explicit)


def _optional_pair(state, policy, catalogue, reviewer_explicit):
    if team_planner.general_agent(state) and policy["mode"] != "off":
        pool = [policy["model"]] if reviewer_explicit and policy["mode"] == "model" else []
        plan = _planned(state, catalogue, pool, 2, explicit_only=True)
        if plan:
            return {"mode":"model", "model":plan["members"][1]["model"]}
    return reviewer_policy(policy, catalogue)


def reserve_child(state, step, model, call_id):
    if team_planner.lead_only(state):
        raise PermissionError("本轮没有授权协作，不会发起子模型请求。")
    role = None
    used = state.get("reviewRequests",0)
    if used >= REQUEST_LIMIT:
        raise ValueError("独立评审请求额度已用尽")
    if state.get("adaptive") and team_planner.general_agent(state):
        from workbench.parallel_subagents import current_lane
        lane = current_lane.get()
        members = {m["role"]:m["model"] for m in state.get("teamMembers",[])}
        if step["id"] != "team" or not lane or members.get(lane[2]) != model:
            raise PermissionError("本轮只允许已确认的首批协作任务")
        submitted = state.setdefault("teamSubmitted", {})
        if lane[2] in submitted:
            raise PermissionError("该角色已发起过本次请求")
        submitted[lane[2]] = call_id
        role = lane[2]
    state["reviewRequests"] = used + 1
    return role


def _completed(row, target):
    return (row.get("ok") and isinstance(row.get("summary"),str) and row["summary"].strip()
            and row.get("model") == target["model"] and row.get("role") == target["role"])


def collect(state, step, result):
    if "teamRoutes" not in state or step["id"] != "team" or not result.get("ok"):
        return
    rows = result.get("results", [])
    expected = state["teamRoutes"]
    targets = step["args"]["tasks"]
    if (not goal_plan.team_matches(state, rows) or len(rows) != len(targets)
            or not all(_completed(row,target) for row,target in zip(rows,targets))):
        result.update(ok=False, error="并行分析或审校未按指定模型完成")
        return
    state["teamOpinions"] = [
        {"role":row["role"], "model":row["model"], "label":expected[row["model"]][0],
         "summary":row["summary"][:3000]} for row in rows
    ]
