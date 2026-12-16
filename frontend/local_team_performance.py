"""Host-side adaptive receipts. Only redacted, scoped measurements reach planning."""
import json
from time import monotonic, time

from sciauto.catalog import ServiceResponseError
from sciauto.messages import ProviderTerminalError
from workbench.project import Busy


HISTORY_LIMIT = 64
PUBLIC = ("status", "durationMs", "inputTokens", "outputTokens", "cacheReadInputTokens",
          "estimated", "costUsd", "feedback", "revision")


def price_map(items):
    return {item["model"]:{"input":item["input"], "output":item["output"]} for item in items}


def _prices(items, allowed):
    from workbench.team_performance import validate_prices
    if not isinstance(items,list) or len(items)>len(allowed):
        raise ValueError("请仅填写本轮已选择的模型单价")
    for item in items:
        if not isinstance(item,dict) or set(item)!={"model","input","output"} or not isinstance(item["model"],str):
            raise ValueError("每个模型需要输入及输出两项美元单价")
    prices = price_map(items)
    if len(prices) != len(items):
        raise ValueError("请勿重复填写同一模型的单价")
    validate_prices(prices, allowed)
    return [dict(item) for item in items]


def options(value, allowed):
    from workbench.team_performance import validate_limit
    extra = {}
    if "learn" in value:
        if type(value["learn"]) is not bool:
            raise ValueError("请明确是否允许本次学习")
        extra["learn"] = value["learn"]
    if "maxOutputTokens" in value:
        extra["maxOutputTokens"] = validate_limit(value["maxOutputTokens"])
    if "prices" in value:
        extra["prices"] = _prices(value["prices"],allowed)
    return extra


def _eligible(sample, routes, seen):
    if not isinstance(sample,dict) or sample.get("admitted") is not True or sample.get("status") not in ("succeeded","failed"):
        return False
    child, route = sample.get("child"), sample.get("route")
    if not isinstance(child,str) or not child or child in seen:
        return False
    if not isinstance(sample.get("model"), str) or not route or routes.get(sample["model"]) != route:
        return False
    seen.add(child)
    return True


def history(db, lease, catalogue, allowed):
    """Read just local team receipts within a bounded window, never chat transcripts."""
    routes = {m.id:getattr(m,"route_sha256","") for m in catalogue.items if m.id in allowed}
    rows = db.execute("""
        SELECT json_extract(state,'$.teamMeasurements') FROM (
            SELECT state FROM research_goals WHERE actor=? AND generation=? ORDER BY rowid DESC LIMIT ?
        ) WHERE json_valid(state) AND json_type(state,'$.adaptive.learn')='true'
          AND json_extract(state,'$.status') IN ('complete','blocked')
          AND json_type(state,'$.teamMeasurements')='object'
        """,(lease.sid,lease.generation,HISTORY_LIMIT))
    result, seen = [], set()
    for row in rows:
        for sample in json.loads(row[0]).values():
            if _eligible(sample,routes,seen):
                result.append(dict(model=sample["model"], topics=sample.get("topics"),
                                   success=sample["status"]=="succeeded", rating=sample.get("feedback"),
                                   inputTokens=sample.get("inputTokens"), outputTokens=sample.get("outputTokens"),
                                   estimated=sample.get("estimated",True), timestamp=sample.get("timestamp")))
    return result


def sent(state, run, child):
    """Record only after the guarded write. Unknown survives an interrupted response."""
    if not run.role:
        return
    member = next(m for m in state["teamMembers"] if m["role"]==run.role)
    model = member["model"]
    revision = state.get("teamRevisionFloor",{}).get(run.role,0)
    sample = dict(child=child, model=model, topics=member.get("topics",[]), route=state["teamRoutes"][model][1],
                  timestamp=int(time()), status="unknown", durationMs=None, inputTokens=None, outputTokens=None,
                  cacheReadInputTokens=None, estimated=True, costUsd=None, feedback=None, revision=revision)
    state.setdefault("teamMeasurements",{})[run.role] = sample


def _count(value):
    return value if type(value) is int and value>=0 else None


def _error_status(error):
    from workbench.parallel_subagents import LaneStopped
    code = getattr(error,"status",None)
    if isinstance(error,(PermissionError,Busy,LaneStopped)) or code in (401,403):
        return "cancelled"
    terminal = isinstance(error,ProviderTerminalError) or (isinstance(error,ServiceResponseError) and error.terminal)
    if terminal and type(code) is int and (code==429 or 500<=code<600):
        return "failed"
    return "unknown"


def _status(answer, error):
    if error is not None:
        return _error_status(error)
    reason, blocks = answer
    text = any(b.get("type")=="text" and b.get("text","").strip() for b in blocks)
    complete = reason=="end_turn" and text and not any(b.get("type")=="tool_use" for b in blocks)
    return "succeeded" if complete else "failed"


def settle(state, run, child, usage, answer, error):
    from workbench.team_performance import cost_usd
    sample = state.get("teamMeasurements",{}).get(run.role)
    if not sample or sample["child"]!=child or sample["durationMs"] is not None:
        return
    incoming = _count(usage.get("input_tokens"))
    outgoing = _count(usage.get("output_tokens"))
    cached = _count(usage.get("cache_read_input_tokens"))
    estimated = bool(usage.get("estimated")) or incoming is None or outgoing is None
    price = state.get("teamPrices",{}).get(sample["model"])
    sample.update(status=_status(answer,error), durationMs=max(0,round((monotonic()-run.started_at)*1000)),
                  inputTokens=incoming, outputTokens=outgoing, cacheReadInputTokens=cached, estimated=estimated,
                  costUsd=cost_usd(price,incoming,outgoing,estimated=estimated) if price else None)


def admit(state, step, call_id, result):
    """Only a completed, still-authorized tool transaction can release samples for reuse."""
    if step["id"]!="team" or not state.get("teamMeasurements"):
        return
    stopped = {r["role"] for r in result.get("results",[]) if r.get("status")=="stopped"}
    for role,sample in state.get("teamMeasurements",{}).items():
        if state["teamSubmitted"].get(role)!=call_id:
            continue
        if role in stopped:
            sample["status"] = "cancelled"
        elif state["adaptive"].get("learn") is True and sample["status"] in ("succeeded","failed"):
            sample["admitted"] = True


def _public(sample):
    data = {key:sample.get(key) for key in PUBLIC}
    if (data["estimated"] is not False or _count(data["inputTokens"]) is None
            or _count(data["outputTokens"]) is None):
        data.update(estimated=True, costUsd=None)
    return data


def members(state):
    rows = []
    for member in state.get("teamMembers",[]):
        row = dict(member)
        sample = state.get("teamMeasurements",{}).get(row["role"])
        if sample:
            row["performance"] = _public(sample)
        rows.append(row)
    return rows


def _rating_target(state, role):
    if state["status"]!="complete" or state.get("adaptive",{}).get("learn") is not True:
        raise PermissionError("仅可评价已开启学习且完整完成的目标")
    sample = state.get("teamMeasurements",{}).get(role)
    if not sample or sample.get("admitted") is not True or sample["status"]!="succeeded":
        raise ValueError("未找到可评价的成功分支")
    if not any(row["role"]==role and row["model"]==sample["model"] for row in state.get("teamOpinions",[])):
        raise ValueError("分支意见与计量记录不匹配")
    return sample


def _validate_feedback(role,feedback,revision):
    if type(revision) is not int or revision<0 or not isinstance(role,str) or not 1<=len(role)<=80:
        raise ValueError("分支或反馈版本无效")
    if feedback is not None and (type(feedback) is not int or not 1<=feedback<=5):
        raise ValueError("请提供 1 至 5 分或清除评分")


def feedback(library,key,chat,goal,role,feedback,revision):
    import local_goal_store as store
    _validate_feedback(role,feedback,revision)
    with library.selected(key) as (project,lease,jobs):
        with store.Run(project,lease,chat,goal).transaction() as (db,state):
            jobs._chat(db,lease,chat)
            sample = _rating_target(state,role)
            if revision < state.get("teamRevisionFloor",{}).get(role,0):
                raise Busy("该协作任务已重新执行，请查看最新结果后评价")
            if sample["revision"]==revision:
                sample.update(feedback=feedback,revision=revision+1)
            elif sample["revision"]!=revision+1 or sample["feedback"]!=feedback:
                raise Busy("该角色的评价已更新，请刷新后重试")
            return store.public(state)
