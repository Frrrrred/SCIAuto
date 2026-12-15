"""One read-only first wave for explicit teams or unambiguous parallel research goals."""
import re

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


_PARALLEL = re.compile(
    r"(?:并行|分头|两路|多智能体|专家组).{0,16}(?:核查|核对|检查|审查|审阅|复核|分析|评估|比较|验证|审校)"
    r"|\b(?:review|check|assess|audit|analyze)\b.{0,100}\bin parallel\b"
    r"|\bparallel(?:ly)?\s+(?:reviews?|checks?|assessments?|audits?|analyses)\b", re.I)
_HOLD = re.compile(
    r"(?:不|别|禁止|无需|勿|拒绝|避免).{0,16}(?:并行|同时|分头|两路|分别|智能体|专家组|委派|分派|调用|模型|子任务)"
    r"|(?:单|一个)(?:智能体|模型)|只用主|仅由主|串行|依次|顺序|先.{0,100}再|然后|之后|根据.{0,20}结果|如何|怎么|翻译|解释|[?？]"
    r"|预算|费用|花费|收费|付费|免费|额外|成本|开销|限次|额度|限额|计费|次请求|次调用"
    r"|(?:仅|只|限|至多|最多|不超过|控制).{0,14}(?:次|请求|调用|轮|条|模型)"
    r"|\b(?:no|not|don't|never|without|sequentially|single.agent|then|how|explain|translate)\b"
    r"|\b(?:budgets?|costs?|expenses?|charges?|fees?|spend|paid|free|quota|tokens?|requests?|calls?|once)\b"
    r"|\b(?:one|single|1)[ -](?:model|agent|round|turn|pass)\b", re.I)
_TOPICS = (
    (r"实验设计|实验方法|研究设计|方法学|\bmethods?\b|study design", "实验设计", "比较对照条件、混杂因素和抽样偏差"),
    (r"统计|效应量|显著性|\bstatistic\w*\b", "定量分析", "检查统计假设、效应量和不确定性"),
    (r"数据质量|缺失值|异常值|数据完整性|data quality|missing values", "数据质量", "检查缺失、异常及样本排除条件"),
    (r"图表|图件|绘图|作图|可视化|\b(?:figures?|plots?|charts?)\b", "图件", "核对图例、坐标单位、样本量和误差展示"),
    (r"文献|引用|引文|\b(?:citations?|references?|literature)\b", "文献证据", "核对主张、来源与可能的反证"),
    (r"复现|可重复|reproducib", "可复现性", "检查数据版本、参数、随机种子和运行环境"),
    (r"论文(?!的|中)|行文|写作|\bmanuscript\b", "论文结构", "核对论证层次、结论边界与证据衔接"),
)


def _topics(objective):
    # Ignore quoted text or pasted material after the opening instruction.
    first = re.match(r'[^\n。！？!?"“「]*', objective).group()
    if _HOLD.search(objective) or not _PARALLEL.search(first):
        return None
    matches = [(hit, (title, focus)) for pattern, title, focus in _TOPICS
               if (hit := re.search(pattern, first, re.I))]
    if len(matches) != 2:
        return None
    (left, analysis), (right, review) = sorted(matches, key=lambda match: match[0].start())
    if re.search(r"[和与及、，,；;]|\band\b", first[left.end():right.start()], re.I):
        return analysis, review
    return None


def _first_wave(state, roles, reason, catalogue):
    tasks = []
    for role, model, instruction in roles:
        reviewer_policy({"mode":"model", "model":model}, catalogue)
        tasks.append({"role":role, "model":model, "data_access_level":"none", "max_rounds":1,
                      "system_prompt":"仅根据本次目标独立作答。没有工程文件访问权，不能假设已核查数据。",
                      "objective":f"{instruction}\n{state['objective']}"})
    routes = _routes(catalogue, {state["model"], *(t["model"] for t in tasks)})
    state["teamRoutes"] = routes
    state["teamMembers"] = [{"role":t["role"], "model":t["model"], "label":routes[t["model"]][0]} for t in tasks]
    state["teamReason"] = reason
    state["teamSameModel"] = tasks[0]["model"] == tasks[1]["model"]
    title = "与".join(t["role"] for t in tasks) if reason else "独立分析与审校"
    state["tasks"]["team"] = {"title":title, "after":[]}
    state["pending"] = [{"id":"team", "tool":"sciauto_delegate_parallel", "args":{"tasks":tasks}}]
    return {"mode":"model", "model":tasks[1]["model"]}


def _general_agent(state):
    return goal_plan.agent_mode(state) and not (state["spec"].get("contract") or state["spec"].get("researchAction"))


def configure(state, policy, catalogue, *, reviewer_explicit):
    """An automatic wave never acquires another account from a previous turn."""
    generic = _general_agent(state)
    if policy["mode"] == "team":
        if not generic:
            raise ValueError("专项工作流自带核验流程，请关闭指定并行分析后再发送")
        return _first_wave(state, (
            ("独立分析", policy["analyst"], "提出可实施的解决方案，区分已知事实与假设。"),
            ("独立审校", policy["model"], "独立检查前提、反例、证据缺口和可验证条件。"),
        ), "", catalogue)
    policy = reviewer_policy(policy)
    topics = _topics(state["objective"]) if generic and policy["mode"] != "off" else None
    if not topics:
        return reviewer_policy(policy, catalogue)
    (first, analysis), (second, review) = topics
    reviewer = policy["model"] if reviewer_explicit and policy["mode"] == "model" else state["model"]
    return _first_wave(state, (
        (f"{first}研判", state["model"], f"仅处理{first}，{analysis}。说明仍需哪些证据。"),
        (f"{second}核验", reviewer, f"仅处理{second}，{review}。列出局限和待验证事项。"),
    ), f"目标明确要求并行核对{first}与{second}，两路仅读取目标描述。", catalogue)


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
