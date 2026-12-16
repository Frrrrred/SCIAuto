"""SCIAuto's fixed, manually refreshed SCIAutoMemory 1.1.0 mental models."""
from datetime import datetime
import re

from sciauto.contracts import DomainError

from . import hindsight_transport as wire

_TOPICS = {
    "overview": ("工程概况", "概括本工程的研究问题、已知进展、关键限制与尚待完成的验证。"),
    "methods": ("研究方法", "梳理本工程已记录的方法、参数、单位、实验条件与复现步骤，标明尚未确认的选择。"),
    "evidence": ("证据与分歧", "梳理本工程各结论对应的证据、阴性结果、相互冲突的发现与尚缺的验证。"),
}
_OPERATIONS = ("mm_get", "mm_create", "mm_refresh", "mm_history", "mm_operation")
_UUID = re.compile(r"[a-f0-9]{8}-(?:[a-f0-9]{4}-){3}[a-f0-9]{12}")
_STATUS = {"pending": "pending", "processing": "running", "completed": "completed",
           "failed": "failed", "cancelled": "cancelled"}


def template(topic):
    if not isinstance(topic, str) or topic not in _TOPICS:
        wire._reject()
    name, query = _TOPICS[topic]
    trigger = dict(mode="delta", budget="low", refresh_after_consolidation=False,
                   fact_types=["world", "experience"], exclude_mental_models=True,
                   include_chunks=False, keep_trace=False)
    return dict(id=f"sciauto-{topic}-v1", name=f"SCIAuto · {name}",
                source_query=wire.reflection_prompt(query), max_tokens=1024, trigger=trigger)


def _arguments(op, data):
    fields = {"topic", "operation"} if op == "mm_operation" else {"topic"}
    if op not in _OPERATIONS or not isinstance(data, dict) or set(data) != fields:
        wire._reject()
    if op == "mm_operation" and not _is_uuid(data["operation"]):
        wire._reject()
    return template(data["topic"])


def _is_uuid(value):
    return isinstance(value, str) and _UUID.fullmatch(value) is not None


def _same_trigger(actual, expected):
    if not isinstance(actual, dict):
        return False
    # Pydantic emits null for unset optional trigger fields. Reject all other extras.
    configured = {k: v for k, v in actual.items() if v is not None}
    return configured == expected and all(type(configured[k]) is type(v) for k, v in expected.items())


def _verify(row, bank, spec):
    if row.get("bank_id") != bank or row.get("tags", []) != [] or row.get("is_knowledge_page"):
        raise wire.Upstream("此模型不属于当前工程的 SCIAuto 主题")
    if not all(row.get(key) == spec[key] for key in ("id", "name", "source_query", "max_tokens")):
        raise wire.Upstream("同名模型的定义不匹配，已停止读取和刷新")
    if not _same_trigger(row.get("trigger"), spec["trigger"]):
        raise wire.Upstream("同名模型的触发器或预算已改变，已停止读取和刷新")


def _time(value):
    if value is None:
        return None
    if isinstance(value, str) and re.fullmatch(r"[0-9T:Z.+-]{10,40}", value):
        try:
            datetime.fromisoformat(value)
            return value
        except ValueError:
            pass
    raise wire.Upstream("SCIAutoMemory 返回的模型时间无效")


def _content(value):
    if value is None:
        return ""
    if not isinstance(value, str) or len(value) > 8000 or "\0" in value:
        raise wire.Upstream("SCIAutoMemory 返回的模型正文格式无效或过长")
    return value.strip()


def _eligible_fact(fact):
    return isinstance(fact, dict) and fact.get("type", "world") in ("world", "experience")


def _references(response):
    # Native 1.1.0 groups facts by type and normally stores just id/text/type/context.
    # A fact id or similar text cannot prove a match to an authorized local version.
    groups = response.get("based_on") or {}
    if not isinstance(groups, dict):
        raise wire.Upstream("SCIAutoMemory 模型依据格式无效")
    candidates = []
    count = sum(bool(response.get(k)) for k in ("mental_models", "directives"))
    for group, values in groups.items():
        if not isinstance(values, list):
            raise wire.Upstream("SCIAutoMemory 模型依据列表无效")
        count += len(values)
        if group in ("world", "experience", "memories"):
            candidates.extend(fact for fact in values if _eligible_fact(fact))
    records = wire._results({"results": candidates})
    return records, count - len(records)


def _model(row):
    stale = row.get("is_stale")
    response = row.get("reflect_response") or {}
    if (stale is not None and type(stale) is not bool) or not isinstance(response, dict):
        raise wire.Upstream("SCIAutoMemory 模型状态格式无效")
    refs, unmatched = _references(response)
    return dict(content=_content(row.get("content")), stale=stale, updated=_time(row.get("last_refreshed_at")),
                failed=_time(row.get("last_refresh_failed_at")), results=refs, unmatched=unmatched,
                usage=wire._usage(response))


def _history(rows, bank, spec):
    versions = []
    for row in rows:
        if not isinstance(row, dict) or row.get("bank_id", bank) != bank:
            raise wire.Upstream("SCIAutoMemory 历史格式无效")
        if row.get("mental_model_id", spec["id"]) != spec["id"]:
            raise wire.Upstream("SCIAutoMemory 返回的历史不属于当前主题")
        if row.get("kind") == "refresh_failed":
            continue
        content = _content(row.get("previous_content"))
        if not content:
            continue
        if len(versions) >= 10:
            return dict(versions=versions, truncated=True)
        versions.append(dict(content=content, updated=_time(row.get("changed_at"))))
    return dict(versions=versions, truncated=False)


def _operation(row, bank, spec, operation):
    if row is None:
        return {"status": "not_found"}
    if row.get("operation_id") != operation or row.get("bank_id", bank) != bank:
        raise wire.Upstream("SCIAutoMemory 返回的操作与请求不符")
    status = row.get("status")
    if status == "not_found":
        return {"status": status}
    if row.get("operation_type") != "refresh_mental_model" or row.get("mental_model_id") != spec["id"]:
        raise wire.Upstream("SCIAutoMemory 返回的操作不属于当前主题")
    if not isinstance(status, str) or status not in _STATUS:
        raise wire.Upstream("SCIAutoMemory 返回的操作状态无效")
    return {"status": _STATUS[status]}


def _submitted(row, bank, spec, create):
    model_id = row.get("mental_model_id", None if create else spec["id"])
    if model_id != spec["id"] or (not create and row.get("status") != "queued"):
        raise wire.Upstream("SCIAutoMemory 未确认当前主题的提交，请先刷新状态")
    if not _is_uuid(row.get("operation_id")) or row.get("bank_id", bank) != bank:
        raise wire.Upstream("SCIAutoMemory 未确认操作编号，请先刷新状态，避免重复提交")
    return {"operation": row["operation_id"]}


def _load(path, bank, spec, send_scope):
    row = wire._exchange("mm_get", path, None, send_scope)
    if row is not None:
        _verify(row, bank, spec)
    return row


def _preflight(path, bank, spec, send_scope, create):
    # Only this read is provably before the potentially billable POST. Paired
    # callers need a machine-readable distinction from lost write responses.
    try:
        row = _load(path, bank, spec, getattr(send_scope, "preflight", send_scope))
        if create and row is not None:
            raise wire.Upstream("当前主题已有同名模型，未重复创建")
        if not create and row is None:
            raise wire.Upstream("当前主题尚未创建，请先刷新状态")
    except wire.Upstream as exc:
        raise DomainError("mental_not_sent", exc.message, http_status=exc.http_status) from None


def dispatch(op, bank, data, send_scope):
    spec = _arguments(op, data)
    base = "/v1/default/banks/" + bank
    if op == "mm_operation":
        operation = data["operation"]
        row = wire._exchange(op, base + "/operations/" + operation, None, send_scope)
        return _operation(row, bank, spec, operation)
    collection = base + "/mental-models"
    path = collection + "/" + spec["id"]
    if op in ("mm_create", "mm_refresh"):
        create = op == "mm_create"
        _preflight(path, bank, spec, send_scope, create)
        # Creation schedules the first refresh. Manual refresh omits the 'full' override.
        target, payload = (collection, spec) if create else (path + "/refresh", {})
        return _submitted(wire._exchange(op, target, payload, send_scope), bank, spec, create)
    row = _load(path, bank, spec, send_scope)
    if op == "mm_get":
        return {"model": _model(row) if row is not None else None}
    if row is None:
        raise wire.Upstream("当前主题尚未创建，请先刷新状态")
    return _history(wire._exchange(op, path + "/history", None, send_scope), bank, spec)
