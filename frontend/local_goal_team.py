"""Explicit, per-goal model choices for the first parallel analysis and review."""
from workbench import goal_plan, models
from workbench.parallel_subagents import reviewer_policy


def selection(value, primary):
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
    saved = state.get("teamRoutes")
    return saved is None or (requested in saved and saved == _routes(catalogue, saved))


def dispatch_error(state, step, catalogue, model):
    if not routes_match(state, catalogue, model):
        return CHANGED
    if "teamRoutes" in state and step["id"] == "team":
        if state.get("reviewRequests", 0) + 2 > REQUEST_LIMIT:
            return "独立分析与审校需要两次请求，剩余额度不足"
        if state["requests"] >= state["spec"]["maxRequests"]:
            return "主模型综合请求额度不足"
    return ""


def incomplete(state):
    return "teamRoutes" in state and ("team" not in state["done"] or len(state.get("teamOpinions", [])) != 2)


def configure(state, policy, catalogue):
    """Admit the first wave via the same tool, permissions and receipts as a planned delegation."""
    if policy["mode"] != "team":
        return reviewer_policy(policy, catalogue)
    if not goal_plan.agent_mode(state) or state["spec"].get("contract") or state["spec"].get("researchAction"):
        raise ValueError("专项工作流自带核验流程，请关闭指定并行分析后再发送")
    roles = (
        ("独立分析", policy["analyst"], "提出可实施的解决方案，区分已知事实与假设。"),
        ("独立审校", policy["model"], "独立检查前提、反例、证据缺口和可验证条件。"),
    )
    tasks = []
    for role, model, instruction in roles:
        reviewer_policy({"mode":"model", "model":model}, catalogue)
        tasks.append({"role":role, "model":model, "data_access_level":"none", "max_rounds":1,
                      "system_prompt":"仅根据本次目标独立作答。没有工程文件访问权，不能假设已核查数据。",
                      "objective":instruction+"\n"+state["objective"]})
    state["teamRoutes"] = _routes(catalogue, {state["model"], policy["model"], policy["analyst"]})
    state["tasks"]["team"] = {"title":"独立分析与审校", "after":[]}
    state["pending"] = [{"id":"team", "tool":"sciauto_delegate_parallel", "args":{"tasks":tasks}}]
    return {"mode":"model", "model":policy["model"]}


def collect(state, step, result):
    if "teamRoutes" not in state or step["id"] != "team" or not result.get("ok"):
        return
    rows = result.get("results", [])
    expected = state["teamRoutes"]
    targets = step["args"]["tasks"]
    if (len(rows) != 2 or any(not row.get("ok") or not row.get("summary")
                              or row.get("model") != target["model"] or row.get("role") != target["role"]
                              for row, target in zip(rows, targets))):
        result.update(ok=False, error="并行分析或审校未按指定模型完成")
        return
    state["teamOpinions"] = [
        {"role":row["role"], "model":row["model"], "label":expected[row["model"]][0],
         "summary":row["summary"][:3000]} for row in rows
    ]
