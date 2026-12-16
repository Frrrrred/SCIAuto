"""Pure planning for a single read-only wave. The catalogue is not permission to use it."""
from itertools import product
import re
from typing import NamedTuple

from . import model_catalog, models, team_performance
from .parallel_subagents import reviewer_policy


class Topic(NamedTuple):
    title: str
    focus: str
    stage: str
    pattern: str


_TOPICS = (
    Topic("定量分析", "检查统计假设、效应量和不确定性", "statistical_inference",
          r"统计|效应量|显著性|置信区间|\bstatistic\w*\b|effect sizes?|confidence intervals?"),
    Topic("实验设计", "比较对照条件、混杂因素和抽样偏差", "architecture_plan",
          r"实验设计|实验方法|研究设计|方法学|\bmethods?\b|methodology|(?:study|experimental) design"),
    Topic("数据质量", "检查缺失、异常及样本排除条件", "statistical_inference",
          r"数据质量|缺失值|异常值|数据完整性|data (?:quality|integrity)|missing values|outliers?"),
    Topic("图件", "核对图例、坐标单位、样本量和误差展示", "final_review",
          r"图表|图件|绘图|作图|可视化|\b(?:figures?|plots?|charts?|visuali[sz]ations?)\b"),
    Topic("文献证据", "核对主张、来源与可能的反证", "literature_screen",
          r"文献|引用|引文|\b(?:citations?|references?|literature)\b"),
    Topic("代码", "核查分析逻辑、输入输出及复现步骤", "coding_edit",
          r"代码|脚本|程序实现|\b(?:code|scripts?|implementation)\b"),
    Topic("可复现性", "检查数据版本、参数、随机种子和运行环境", "architecture_plan",
          r"复现|可重复|reproducib|replicab"),
    Topic("论文结构", "核对论证层次、结论边界与证据衔接", "final_review",
          r"论文(?!的|中)|行文|写作|\bmanuscript\b"),
)

_ACTION = r"核查|核对|检查|审查|审阅|复核|分析|评估|比较|验证|审校|核验|审计"
_OPEN = re.compile(
    rf"^(?:(?:请你?|帮我|麻烦|为我|安排|让|使用|分头|并行|多智能体|专家组|两路|独立|同时|分别|综合|全面)\s*)*(?:{_ACTION})"
    r"|^(?:please\s+)?(?:independently\s+|parallel\s+)?(?:reviews?|checks?|assess(?:ments?)?|audits?|analy[sz]e|analyses|verify|evaluate|compare)\b", re.I)
_PARALLEL = re.compile(r"并行|分头|两路|多智能体|专家组|\bin parallel\b|^(?:please\s+)?parallel\b", re.I)
_HOLD = re.compile(
    r"(?:不|别|禁止|无需|勿|拒绝|避免).{0,16}(?:并行|同时|分头|两路|分别|智能体|专家组|委派|分派|外委|调用|模型|子任务)"
    r"|(?:是否|能否|可否).{0,12}(?:并行|委派|智能体)|(?:以下|下列|这段|如下)(?:文本|话|内容|文字|要求|命令)"
    r"|(?:单|一个)(?:智能体|模型)|只用主|仅由主|仅主模型|串行|依次|顺序|先.{0,100}(?:再|后)|然后|之后|根据.{0,20}结果"
    r"|如何|怎么|翻译|解释|示例|例句|转述|指令|提示词|[?？]"
    r"|预算|费用|花费|收费|付费|免费|额外|成本|开销|限次|额度|限额|计费|次请求|次调用"
    r"|(?:仅|只|限|至多|最多|不超过|控制).{0,14}(?:次|请求|调用|轮|条|模型|一人)"
    r"|\b(?:no|not|don['’]t|never|without|sequentially|serially|single.agent|then|after|how|explain|translate|example|prompt|instructions?|phrase)\b"
    r"|\b(?:budgets?|costs?|expenses?|charges?|fees?|spend|paid|free|quota|tokens?|requests?|calls?|once)\b"
    r"|\b(?:one|single|1)[ -](?:model|agent|round|turn|pass|response|answer)\b"
    r"|\b(?:on your own|by yourself|(?:following|this) (?:statement|text|command))\b", re.I)
_SPLIT = re.compile(r"[和与及、，,；;&]|\band\b", re.I)
_SENTENCE = re.compile(r"[\r\n。！？!?]+|\.(?:\s+|$)")
_MORE = re.compile(r"^(?:另外|另|同时|还|也|并且|以及|also\b|additionally\b)[,，\s]*", re.I)
_QUOTE = re.compile(r"""["'“‘「『《`>]""")
_REFUSE = re.compile(
    r"(?:不要|不能|不可|不得|不必|不再|不允许|不|别|禁止|无需|勿|拒绝|避免|取消|关闭|停止)\s*"
    r"(?:(?:再|进行|使用|创建|启用|调用|安排|派发|启动|其他|额外|任何|自动|继续|用)\s*){0,4}"
    r"(?:并行|分头|两路|多智能体|子智能体|专家组|委派|分派|外委|其他模型|子任务)"
    r"|仅由主模型|只用主模型|仅主模型|单智能体|只用一个模型|串行处理|串行执行|单独完成"
    r"|\b(?:no|not|don['’]t|never|without)\s+(?:(?:use|run|launch|any|other|in|a)\s+){0,4}"
    r"(?:delegat\w*|parallel\w*|(?:sub[ -]?)?agents?|models?)\b|\b(?:by yourself|on your own|sequentially|serially)\b", re.I)


def refused(objective):
    return bool(_REFUSE.search(objective))


def _subjects(command):
    for part in _SPLIT.split(command):
        # A compound noun, e.g. statistical methods, isn't two independent tasks.
        topic = next((t for t in _TOPICS if re.search(t.pattern, part, re.I)), None)
        if topic:
            yield topic


def suggestion(state):
    """Local labels for the goal card. No prompts, models, persisted plans or tool grants."""
    if not general_agent(state) or state.get("teamRoutes") or (state.get("reviewerPolicy") or {}).get("mode") == "off":
        return []
    text = state.get("objective", "").strip()
    if not _OPEN.match(text) or refused(text) or _HOLD.search(text):
        return []
    # A quotation or example may contain several commands. Never parse its text as a task.
    text = _QUOTE.split(text, maxsplit=1)[0]
    topics = {}
    for sentence in _SENTENCE.split(text):
        command = _MORE.sub("", sentence.strip())
        if _OPEN.match(command):
            topics.update((t.title, None) for t in _subjects(command))
    return list(topics) if len(topics) > 1 else []


def general_agent(state):
    spec = state.get("spec", {})
    return spec.get("workflow") == "agent" and not (spec.get("contract") or spec.get("researchAction"))


DELEGATION_TOOLS = frozenset(("sciauto_delegate_parallel", "sciauto_delegate_subagent",
                              "sciauto_specialist_review", "sciauto_idea_challenger"))


def lead_only(state):
    """Apply the same boundary at menu, model-plan and actual request admission."""
    if not general_agent(state):
        return False
    if refused(state.get("objective", "")) or (state.get("reviewerPolicy") or {}).get("mode") == "off":
        return True
    return bool(suggestion(state) or (state.get("adaptive") and not state.get("teamMembers")))


def delegation_locked(state):
    """Only the host-created, confirmed first wave may spend an adaptive grant."""
    return (general_agent(state) and bool(state.get("adaptive"))) or lead_only(state)


def _topics(objective, explicit_only):
    # Only the opening command can authorize a wave. Later caveats still veto it.
    text = objective.strip()
    first = _QUOTE.split(_SENTENCE.split(text, maxsplit=1)[0], maxsplit=1)[0]
    if not _OPEN.match(first) or _HOLD.search(text) or refused(text):
        return []
    if explicit_only and not _PARALLEL.search(first):
        return []
    return list(dict.fromkeys(_subjects(first)))


def _groups(topics, limit):
    groups = [[t] for t in topics]
    while len(groups) > limit:
        def distance(pair):
            left, right = pair
            a, b = groups[left], groups[right]
            related = {t.stage for t in a}.intersection(t.stage for t in b)
            return not related, len(a) + len(b), right - left
        options = ((i, j) for i in range(len(groups)) for j in range(i + 1, len(groups)))
        left, right = min(options, key=distance)
        groups[left].extend(groups.pop(right))
    return groups


def _authorized(primary, catalogue, pool):
    if not isinstance(pool, (list, tuple)) or len(pool) > 8:
        raise ValueError("每次最多授权八个候选模型")
    result = []
    for model in (primary, *pool):
        reviewer_policy({"mode":"model", "model":model}, catalogue)
        if sum(item.id == model for item in getattr(catalogue, "items", ())) != 1:
            raise models.ChoiceError("协作模型渠道缺失或不唯一")
        if model not in result:
            result.append(model)
    return result


def _matches_stage(model, stage):
    # Consult the published routing preferences only. This wave cannot run a
    # formal review, change a project policy or authorize an emergency downgrade.
    try:
        route = model_catalog.route_model_for_stage(
            stage=stage, available_ids=[model], policies=model_catalog.DEFAULT_STAGE_POLICIES)
    except model_catalog.DowngradeForbiddenError:
        return False
    return bool(route["matchedPreference"])


def _quality_choices(row):
    """Never trade away a role's better historical quality for a cheaper team."""
    best = max(v.quality for v in row.values())
    return [mid for mid, stats in row.items() if stats.quality == best]


def _choose(ids, fits, effort, evidence):
    """At most 9**4 assignments. Compare routing and diversity before measured cost."""
    identity = {mid:model_catalog.normalize_model_identity(mid) for mid in ids}
    def score(combo):
        matches = sum(row[mid] for row, mid in zip(fits, combo))
        strengths = sum(row[mid] for row, mid in zip(effort, combo))
        base = matches, len({identity[mid] for mid in combo}), strengths, len(set(combo)), -max(map(combo.count, combo))
        if not evidence:
            return base
        selected = [row[mid] for row, mid in zip(evidence, combo)]
        # A topic with any unpriced candidate is excluded for every assignment.
        cost = sum(s.cost for s in selected if s.cost is not None)
        tokens = sum(s.tokens for s in selected if s.tokens is not None)
        return *base, -cost, -tokens

    options = [_quality_choices(row) for row in evidence] if evidence else [ids] * len(fits)
    return max(product(*options), key=score)


def _assignment_reason(preferred, effort, count, observations):
    if preferred:
        return "符合对应科研阶段的默认路由偏好"
    if effort:
        return "定量核查优先选择支持设置推理强度的型号"
    if count == 1:
        return "本轮仅授权主模型，使用独立上下文"
    if any(v.quality or v.tokens is not None for v in observations):
        return "综合同主题历史与全组分工"
    return "按本轮授权顺序分配，尽量减少同一模型重复承担任务"


def _effort_capable(item):
    if getattr(item, "protocol", "") or getattr(item, "effort_levels", None) is not None:
        return models.effort_capabilities(item.id, item)["supportsEffort"]
    return models.supports_effort(item.id)


def _assign(groups, ids, evidence, catalogue):
    stages = {t.stage for group in groups for t in group}
    preferred = {mid:{s for s in stages if _matches_stage(mid, s)} for mid in ids}
    fits = [{mid:len(preferred[mid].intersection(t.stage for t in g)) for mid in ids} for g in groups]
    capable = {m.id for m in catalogue.items if m.id in ids and _effort_capable(m)}
    effort = [{mid:int(mid in capable and any(t.stage == "statistical_inference" for t in g))
               for mid in ids} for g in groups]

    chosen = _choose(ids, fits, effort, evidence)
    for index, mid in enumerate(chosen):
        observations = evidence[index].values() if evidence else ()
        yield mid, _assignment_reason(fits[index][mid], effort[index][mid], len(ids), observations)


def _members(groups, assignments, evidence, max_tokens):
    for index, (group, (model, why)) in enumerate(zip(groups, assignments, strict=True)):
        title = "与".join(t.title for t in group)
        focus = "。".join(f"{t.title}需{t.focus}" for t in group)
        stats = evidence[index][model] if evidence else team_performance.Evidence()
        if evidence:
            why += "。" + stats.explain()
        yield dict(role=title + ("研判" if index == 0 else "核验"), model=model, topics=[t.title for t in group],
                   historyCount=stats.count, feedbackCount=stats.ratings, maxOutputTokens=max_tokens,
                   instruction=f"仅处理{title}。{focus}。列出局限和待验证事项。", reason=why)


def _validate_options(limit, learn, max_tokens):
    if type(limit) is not int or not 2 <= limit <= 4:
        raise ValueError("并行角色上限须为 2 至 4")
    if type(learn) is not bool:
        raise ValueError("请明确是否参考本工程已完成的协作")
    team_performance.validate_limit(max_tokens)


def plan(objective, primary, catalogue, pool, limit, *, explicit_only=False, learn=False,
         history=(), prices=None, maxOutputTokens=team_performance.DEFAULT_LIMIT, now=None):
    """Interpret scope without requesting a model, loading user configuration or reading project files."""
    _validate_options(limit, learn, maxOutputTokens)
    topics = _topics(objective, explicit_only)
    if len(topics) < 2 or (explicit_only and len(topics) != 2):
        return None
    ids = _authorized(primary, catalogue, pool)
    groups = _groups(topics, limit)
    prices = team_performance.validate_prices({} if prices is None else prices, ids)
    evidence = []
    if explicit_only:
        assignments = [(primary, "主模型独立研判"),
                       (ids[-1], "本轮指定的审校模型" if len(ids) > 1 else "主模型在独立上下文核验")]
    else:
        if learn:
            titles = [[topic.title for topic in group] for group in groups]
            evidence = team_performance.compare(history, titles, ids, prices, now=now)
        assignments = _assign(groups, ids, evidence, catalogue)
    members = list(_members(groups, assignments, evidence, maxOutputTokens))
    reason = f"识别出 {len(topics)} 个可独立核查的科研主题"
    if len(topics) > limit:
        reason += f"，按人数上限合并为 {limit} 组"
    return dict(reason=reason, complexity={2:"双主题", 3:"多主题"}.get(len(topics), "综合研究"), members=members)
