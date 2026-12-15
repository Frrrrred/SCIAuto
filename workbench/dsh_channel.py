"""Restricted host-only control plane for the optional DeepSeek Harness."""
import re
import uuid

from sciauto.contracts import DomainError

PROTOCOL = "deepseek_harness"
URL = "https://api.deepseek.com/v1"
ACTIONS = ("probe", "save", "toggle", "delete")


def available():
    from . import dsh_client
    return bool(dsh_client.executable())


def require():
    if not available():
        raise DomainError("dsh_missing", "宿主机未找到兼容的 dsh，请使用 DeepSeek API 或先在宿主机配置 DeepSeek Harness。", http_status=409)


def owns_id(pid):
    return bool(re.fullmatch("scidsh-[a-f0-9]{32}", str(pid or "").strip()))


def manage(hub, op, fields):
    """A paired client may manage only records created for this runtime."""
    pid = str(fields.get("id") or "").strip()
    if op not in ACTIONS or str(fields.get("protocol", PROTOCOL)).strip().lower() != PROTOCOL:
        raise DomainError("invalid_protocol", "请单独配置 DeepSeek Harness。", http_status=400)
    if pid or op in ("delete", "toggle"):
        with hub._lock:
            if not owns_id(pid) or not any(
                    p.get("id") == pid and p.get("protocol") == PROTOCOL for p in hub._load_store()["providers"]):
                raise DomainError("unknown_provider", "未找到对应的 Harness 渠道。", http_status=404)
            if op == "delete":
                return hub.delete_provider(pid)
            if op == "toggle":
                return hub.toggle_provider(pid, bool(fields.get("enabled", True)))
    elif op == "save":
        pid = "scidsh-" + uuid.uuid4().hex
    request = dict(fields, id=pid, protocol=PROTOCOL, inFailoverQueue=False)
    return hub.probe_provider(request) if op == "probe" else hub.save_provider(request)


def check_models(models):
    if any(not re.fullmatch(r"deepseek-[a-zA-Z0-9._-]{1,90}", m["slug"]) or
           m.get("responseModel", m["slug"]) != m["slug"] for m in models):
        raise DomainError("invalid_model", "Harness 只接受 deepseek- 开头的原始模型 ID。", http_status=400)


def infer(slug, api_key, body, reply, cancelled):
    from . import dsh_client
    from .cc_official import _text
    from .official_inputs import turn_input

    require()
    check_models([{"slug": slug}])
    if (body.get("tool_choice") or {}).get("type") in ("any", "tool") or any(
        isinstance(m["content"], list) and any(block["type"] not in ("text", "thinking", "redacted_thinking")
                                              for block in m["content"]) for m in body["messages"]
    ):
        raise ValueError("DeepSeek Harness 仅支持纯文本任务，图片或工具调用请选用其他渠道。")
    system = _text(body.get("system") or "")
    text = turn_input(body)[0]["text"]
    prompt = f"SCIAuto instructions:\n{system}\n\nConversation:\n{text}" if system else text
    dsh_client.stream(slug, api_key, prompt, reply, cancelled)
