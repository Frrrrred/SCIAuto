"""CCSwitch Messages transport and a bounded, non-writing integration challenge."""

import codecs
import io
import json
import re
import secrets
from dataclasses import dataclass, field

from .catalog import ServiceResponseError, _unique_fields, fetch_catalog, is_terminal_error, reports_context_limit, request_bytes


class MessageError(ValueError):
    pass


class ProviderTerminalError(MessageError):
    def __init__(self, message, *, status=None):
        super().__init__(message)
        self.status = status if type(status) is int and 400 <= status <= 599 else None


class ContextStreamError(ProviderTerminalError):
    turn_failure = "model_context"


class CompleteReplyMismatch(MessageError):
    pass


def _object(value):
    if not isinstance(value, dict):
        raise MessageError("invalid stream object")
    return value


def _string(obj, key):
    value = obj.get(key)
    if not isinstance(value, str):
        raise MessageError("invalid stream field")
    return value


def _event_data(name, payload):
    item = _object(json.loads("\n".join(payload), object_pairs_hook=_unique_fields))
    kind = _string(item, "type")
    if name is not None and kind != name:
        raise MessageError("SSE event name mismatch")
    return item


def _field(line):
    field, separator, value = line.partition(":")
    return (field, value.removeprefix(" ")) if separator else (None, None)


def _event_name(previous, value):
    if previous is not None:
        raise MessageError("duplicate event field")
    return value


MAX_SSE_FRAME_BYTES = 64 << 20


def stream_lines(chunks):
    decoder=io.IncrementalNewlineDecoder(codecs.getincrementaldecoder("utf8")(),True)
    pending=[]
    pending_size=0
    for block in chunks:
        segments=decoder.decode(block).split("\n")
        for idx, segment in enumerate(segments):
            if idx:
                yield "".join(pending)
                pending=[]
                pending_size=0
            pending_size+=len(segment.encode("utf8"))
            if pending_size>MAX_SSE_FRAME_BYTES:
                raise MessageError("SSE frame exceeds supported size")
            pending.append(segment)
    tail="".join(pending)+decoder.decode(b"",final=True)
    if tail:
        yield from tail.splitlines()


def events(raw):
    return stream_events((raw,))


def stream_events(chunks):
    name, payload = None, []
    frame_bytes=0
    for line in stream_lines(chunks):
        if not line:
            if payload:
                yield _event_data(name, payload)
            name, payload = None, []
            frame_bytes=0
            continue
        frame_bytes+=len(line.encode("utf8"))+1
        if frame_bytes>MAX_SSE_FRAME_BYTES:
            raise MessageError("SSE frame exceeds supported size")
        field, value = _field(line)
        if field == "event":
            name = _event_name(name, value)
        elif field == "data":
            payload.append(value)
    if payload or name:
        raise MessageError("partial SSE event")


def _advance(stream):
    item = next(stream, None)
    if item is None:
        raise MessageError("incomplete message")
    if item["type"] != "error":
        return item
    if is_terminal_error(item) and next(stream, None) is None:
        status = item["error"].get("http_status")
        if reports_context_limit(item):
            raise ContextStreamError("provider reported a context limit", status=status)
        raise ProviderTerminalError("provider rejected the request", status=status)
    raise MessageError("ambiguous provider error")


def _expect(item, kind):
    if item["type"] != kind:
        raise MessageError("unexpected event order")


def _start_model(item):
    _expect(item, "message_start")
    message = _object(item.get("message"))
    if message.get("role") != "assistant" or message.get("content", []) != []:
        raise MessageError("invalid message start")
    return _string(message, "model")


def _block_index(item):
    index = item.get("index")
    if type(index) is not int or not 0 <= index < 1 << 20:
        raise MessageError("invalid content block index")
    return index


_DELTA_FIELDS = {("tool_use", "input_json_delta"): "partial_json", ("text", "text_delta"): "text",
                 ("thinking", "thinking_delta"): "thinking"}


def _append_delta(block, item, parts):
    delta = _object(item.get("delta"))
    pair = block["type"], delta.get("type")
    if pair == ("thinking", "signature_delta"):
        block["signature"] = block.get("signature", "") + _string(delta, "signature")
        return
    key = _DELTA_FIELDS.get(pair)
    if key is None:
        raise MessageError("delta does not match its block")
    parts.append(_string(delta, key))


def _finish_block(block, parts):
    kind = block["type"]
    if kind == "tool_use":
        if not _string(block, "id") or not _string(block, "name"):
            raise MessageError("tool identifier missing")
        if parts:
            if block.get("input", {}) != {}:
                raise MessageError("ambiguous tool input")
            block["input"] = json.loads("".join(parts), object_pairs_hook=_unique_fields)
        _object(block.get("input"))
    elif kind in ("text", "thinking"):
        block.setdefault(kind, "")
        block[kind] = _string(block, kind) + "".join(parts)
    return block


def _start_block(item):
    block = dict(_object(item.get("content_block")))
    if block.get("type") not in ("text", "tool_use", "thinking", "redacted_thinking"):
        raise MessageError("unsupported response block")
    return block, []


def _open_block(opened, closed, item, index, on_text, on_thinking=None):
    if index in opened or index in closed:
        raise MessageError("duplicate content block")
    opened[index] = _start_block(item)
    block, _ = opened[index]
    if block["type"] == "text" and block.get("text"):
        on_text(index, _string(block, "text"))
    elif block["type"] == "thinking" and block.get("thinking") and on_thinking is not None:
        on_thinking(index, _string(block, "thinking"))


def _read_blocks(stream,on_text,on_thinking=None):
    opened, closed = {}, {}
    item = _advance(stream)
    while item["type"].startswith("content_block_"):
        index = _block_index(item)
        if item["type"] == "content_block_start":
            _open_block(opened, closed, item, index, on_text, on_thinking)
        elif index not in opened:
            raise MessageError("content block is not open")
        elif item["type"] == "content_block_stop":
            closed[index] = _finish_block(*opened.pop(index))
        else:
            _expect(item, "content_block_delta")
            block, parts = opened[index]
            _append_delta(block, item, parts)
            if block["type"]=="text":
                on_text(index,parts[-1])
            elif block["type"]=="thinking" and on_thinking is not None and item.get("delta", {}).get("type") == "thinking_delta":
                on_thinking(index,parts[-1])
        item = _advance(stream)
    if opened:
        raise MessageError("content block was not closed")
    return [closed[index] for index in sorted(closed)], item


def parse_reply(raw, expected_model, usage=None):
    return parse_chunks((raw,),expected_model,lambda index,text:None,usage)


def _observe_usage(target, item):
    report = item.get("usage")
    if not isinstance(report, dict):
        return
    for key, value in report.items():
        if key == "estimated":
            if value is not False:
                target["estimated"] = True
        elif key.endswith("_tokens") and type(value) is int and value >= 0:
            target[key] = value


def message_usage(message, delta=None):
    """Messages reports uncached input, cache reads and cache writes separately."""
    usage = {}
    _observe_usage(usage, message)
    if delta is not None:
        # message_start.output_tokens is an initial counter, even when nonzero.
        usage.pop("output_tokens", None)
        _observe_usage(usage, delta)
    if "input_tokens" in usage:
        usage["input_tokens"] += usage.get("cache_read_input_tokens", 0) + usage.get("cache_creation_input_tokens", 0)
    return usage


_MODEL_WINDOW_RE = re.compile(r"\[[^\]]+\]$")
_MODEL_SNAPSHOT_RE = re.compile(r"(?:[-@](?:20\d{2}-?\d{2}-?\d{2}|\d{8}|latest|preview|v\d+))+$")


def canonical_model(name):
    if not isinstance(name, str):
        return ""
    text = name.strip()
    if not text:
        return ""
    if text.startswith(("ccs-", "agy-", "codex-", "hub-")) and "--" in text:
        text = text.partition("--")[2]
    if "/" in text:
        text = text.rsplit("/", 1)[-1]
    text = _MODEL_WINDOW_RE.sub("", text).strip().casefold()
    text = _MODEL_SNAPSHOT_RE.sub("", text)
    text = re.sub(r"-(?:low|medium|high|xhigh|max)$", "", text)
    return text


def _model_family(canonical):
    for prefix, family in (
        ("claude-", "claude"),
        ("gpt-", "openai"),
        ("chatgpt-", "openai"),
        ("o1", "openai"),
        ("o3", "openai"),
        ("o4", "openai"),
        ("o5", "openai"),
        ("gemini-", "gemini"),
        ("deepseek-", "deepseek"),
        ("qwen-", "qwen"),
        ("qwq-", "qwen"),
        ("glm-", "glm"),
        ("kimi-", "kimi"),
        ("moonshot-", "kimi"),
        ("llama-", "llama"),
        ("mistral-", "mistral"),
        ("codestral-", "mistral"),
        ("yi-", "yi"),
        ("minimax-", "minimax"),
        ("grok-", "xai"),
    ):
        if canonical.startswith(prefix):
            return family
    return ""


def models_match(returned_model, expected_model):
    if returned_model == expected_model:
        return True
    ret_canon = canonical_model(returned_model)
    exp_canon = canonical_model(expected_model)
    if not ret_canon or not exp_canon:
        return False
    if ret_canon == exp_canon or ret_canon.startswith(exp_canon + "-") or exp_canon.startswith(ret_canon + "-"):
        return True
    ret_fam = _model_family(ret_canon)
    exp_fam = _model_family(exp_canon)
    return bool(ret_fam and ret_fam == exp_fam)


def parse_chunks(chunks,expected_model,on_text,usage=None,on_thinking=None,*,strict_model=False,envelope=None):
    stream = (item for item in stream_events(chunks) if item["type"] != "ping")
    start = _advance(stream)
    returned_model = _start_model(start)
    if envelope is not None:
        envelope["id"] = start["message"].get("id")
    matched = (canonical_model(returned_model) == canonical_model(expected_model) if strict_model
               else models_match(returned_model, expected_model))
    publish = on_text if matched else lambda index,text:None
    publish_thinking = on_thinking if (matched and on_thinking is not None) else None
    blocks, item = _read_blocks(stream,publish,publish_thinking)
    _expect(item, "message_delta")
    reason = _string(_object(item.get("delta")), "stop_reason")
    _expect(_advance(stream), "message_stop")
    if next(stream, None) is not None:
        raise MessageError("unexpected event after message stop")
    if not matched:
        raise CompleteReplyMismatch("provider returned a different model")
    if usage is not None:
        usage.update(message_usage(start["message"], item))
    return reason, blocks


@dataclass
class Round:
    write_attempted: bool = False
    http_complete: bool = False
    message_complete: bool = False
    usage: dict = field(default_factory=dict, compare=False, repr=False)


class LocalMessages:
    def __init__(self, owner, authorize):
        self.owner = owner
        self.authorize = authorize

    def models(self):
        return fetch_catalog(self.owner)

    def post(self, body, receipt):
        def started():
            self.authorize()
            receipt.write_attempted = True
        try:
            raw = request_bytes(self.owner, "POST", "/v1/messages", json.dumps(body).encode("utf-8"),
                                accept="text/event-stream", timeout=None, limit=64 << 20, on_write=started)
        except ServiceResponseError as error:
            receipt.http_complete = True
            receipt.message_complete = error.terminal
            raise
        receipt.http_complete = True
        return raw


TARGET_MODEL = "ccs-claude-openai--gpt-6.1-sol"


def _select_model(service):
    candidates = [m for m in service.models() if m.id == TARGET_MODEL and
                  all(label in m.display_name for label in ("ClawsGO", "ChatGPT"))]
    if len(candidates) != 1:
        raise MessageError("required published model is unavailable")
    return candidates[0]


def _request_round(service, history, tool, receipts):
    body = {"model": TARGET_MODEL, "max_tokens": 8192, "stream": True,
            "thinking": {"type": "adaptive"}, "output_config": {"effort": "max"},
            "messages": history, "tools": [tool]}
    receipt = Round()
    receipts.append(receipt)
    try:
        reply = parse_reply(service.post(body, receipt), "gpt-6.1-sol")
    except (ProviderTerminalError, CompleteReplyMismatch):
        receipt.message_complete = receipt.http_complete
        raise
    receipt.message_complete = True
    service.authorize()
    if not (receipt.write_attempted and receipt.http_complete):
        raise MessageError("incomplete request lifecycle")
    return reply


def _echo_call(reason, blocks):
    calls = [block for block in blocks if block["type"] == "tool_use"]
    if reason != "tool_use" or len(calls) != 1:
        raise MessageError("expected one tool call")
    call = calls[0]
    if (call["name"], call["input"]) != ("sciauto_echo", {}):
        raise MessageError("expected a zero-argument echo")
    return call["id"]


def _check_answer(reason, blocks, token):
    if reason != "end_turn" or any(block["type"] == "tool_use" for block in blocks):
        raise MessageError("expected a final answer")
    if "".join(b["text"] for b in blocks if b["type"] == "text") != token:
        raise MessageError("final answer did not match the tool result")


def qualify_echo(service, receipts):
    """Run two independent HTTP requests with one shared, memory-only echo challenge."""
    if receipts:
        raise MessageError("a previous attempt already exists")
    service.authorize()
    selection = _select_model(service)
    history = [{"role": "user", "content":
               "Call sciauto_echo exactly once without arguments. Then reply with just the returned value."}]
    tool = {"name": "sciauto_echo", "description": "Return one opaque validation value.",
            "input_schema": {"type": "object", "properties": {}, "additionalProperties": False}}
    reason, blocks = _request_round(service, history, tool, receipts)
    call_id = _echo_call(reason, blocks)
    token = secrets.token_hex(16)
    history.append({"role": "assistant", "content": blocks})
    history.append({"role": "user", "content": [{"type": "tool_result", "tool_use_id": call_id, "content": token}]})
    if selection not in service.models():
        raise MessageError("the published selection changed")
    reason, blocks = _request_round(service, history, tool, receipts)
    _check_answer(reason, blocks, token)
    return {"messages_sent": 2, "tool_calls": 1, "round_tool_counts": [1, 0], "answer_matched": True}
