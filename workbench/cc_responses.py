"""Translate CC Switch's Responses channels to the workbench Messages stream."""
from sciauto.json_codec import strict_loads
from sciauto.messages import canonical_model
from .model_effort import wire_effort


def _input_items(messages):
    for message in messages:
        role, content = message["role"], message["content"]
        if role == "tool":
            yield {"type": "function_call_output", "call_id": message["tool_call_id"], "output": content}
            continue
        if role not in ("user", "assistant"):
            continue
        if content:
            kind = "output_text" if role == "assistant" else "input_text"
            parts = [{"type": "text", "text": content}] if isinstance(content, str) else content
            yield {"role": role, "content": [
                {"type": "input_image", "image_url": part["image_url"]["url"]}
                if part["type"] == "image_url" else {"type": kind, "text": part["text"]}
                for part in parts
            ]}
        for call in message.get("tool_calls", ()):
            yield {"type": "function_call", "call_id": call["id"], **call["function"]}


def build_payload(slug, body):
    from .provider_hub import _build_openai_chat_payload

    chat = _build_openai_chat_payload(slug, body, for_responses=True)
    messages = chat["messages"]
    payload = {"model": slug, "stream": True, "store": False, "input": list(_input_items(messages))}
    effort = wire_effort(body, "responses")
    if effort:
        payload["reasoning"] = {"effort": effort}
    limit = body.get("max_tokens")
    if type(limit) is int and limit > 0:
        payload["max_output_tokens"] = limit
    if messages and messages[0]["role"] == "system":
        payload["instructions"] = messages[0]["content"]
    if chat.get("tools"):
        payload["tools"] = [{"type": "function", **tool["function"], "strict": False} for tool in chat["tools"]]
        choice = body.get("tool_choice") or {"type": "auto"}
        kind = choice.get("type")
        if kind == "tool":
            payload["tool_choice"] = {"type": "function", "name": choice["name"]}
        elif kind in ("auto", "none", "any"):
            payload["tool_choice"] = "required" if kind == "any" else kind
        else:
            raise ValueError("模型工具选择无效")
        payload["parallel_tool_calls"] = not choice.get("disable_parallel_tool_use", False)
    return payload


def _read_document(resp, is_cancelled):
    if is_cancelled():
        raise ConnectionAbortedError("downstream client disconnected")
    limit = 8 * 1024 * 1024
    raw = resp.read(limit + 1)
    if len(raw) > limit:
        raise ValueError("模型响应超出大小上限")
    doc = strict_loads(raw)
    if not isinstance(doc, dict) or doc.get("status") != "completed":
        raise ValueError("模型响应未完成")
    return doc


def _decode_event(data, event):
    frame = strict_loads(data)
    if not isinstance(frame, dict) or frame.get("error"):
        raise ValueError("模型返回错误或未知数据")
    kind = frame.get("type") or event
    if event not in ("", "message", kind):
        raise ValueError("模型响应事件不一致")
    return kind, frame


def _frames(resp, is_cancelled):
    from .provider_hub import _iter_sse_lines

    if "application/json" in (resp.getheader("Content-Type") or "").lower():
        yield "response.completed", {"response": _read_document(resp, is_cancelled)}
        return

    event = ""
    for line in _iter_sse_lines(resp, is_cancelled):
        if line.startswith("event:"):
            event = line[6:].strip()
        elif line.startswith("data:"):
            data = line[5:].strip()
            if data == "[DONE]":
                break
            yield _decode_event(data, event)
            event = ""


def _same_namespace(actual, slug):
    # CC Switch may echo its full route, the upstream name, or a bare model.
    if "/" not in actual:
        return True
    if slug.startswith("ccs-") and not actual.startswith("ccs-"):
        slug = slug.partition("/")[2]
    return actual.rpartition("/")[0] == slug.rpartition("/")[0]


def _verify_model(frame, slug):
    if "model" not in frame:
        return
    actual = frame["model"]
    name = canonical_model(actual)
    if not name or name != canonical_model(slug) or not _same_namespace(actual, slug):
        raise ValueError("上游返回的模型与所选模型不匹配")


def _metadata(reply, response, slug):
    if not isinstance(response, dict) or response.get("error"):
        raise ValueError("模型返回错误或未知数据")
    _verify_model(response, slug)
    if response.get("id"):
        reply.message_id = response["id"]
    usage = response.get("usage") or {}
    details = usage.get("input_tokens_details")
    reply.tokens(usage.get("input_tokens"), usage.get("output_tokens"),
                 cached=details.get("cached_tokens") if isinstance(details, dict) else None,
                 estimated=usage.get("estimated", False))


def _tool_field(tool, field, value):
    if not isinstance(value, str) or not value.strip():
        raise ValueError("模型工具调用字段无效")
    if field == "arguments":
        value = strict_loads(value)
        if not isinstance(value, dict):
            raise ValueError("模型工具参数无效")
    if tool.setdefault(field, value) != value:
        raise ValueError("模型工具调用与已接收的内容不一致")


class _Output:
    def __init__(self, reply):
        self.reply = reply
        self.emitted = set()

    def text(self, index, part, text, *, delta=False):
        key = (index, part)
        if text and (delta or key not in self.emitted):
            self.reply.append("text", text)
            self.emitted.add(key)

    def _call(self, index, item):
        tool = self.reply.tools.setdefault(index, {})
        for key in ("call_id", "name", "arguments"):
            if item.get(key):
                _tool_field(tool, "id" if key == "call_id" else key, item[key])

    def item(self, index, item, *, done=True):
        kind = item.get("type")
        if kind not in ("function_call", "message"):
            return
        if done and item.get("status", "completed") != "completed":
            raise ValueError("模型输出项目未完成")
        if kind == "function_call":
            self._call(index, item)
        elif done:
            self._message(index, item)

    def _message(self, index, item):
        for part, block in enumerate(item.get("content") or ()):
            if block.get("type") in ("output_text", "refusal"):
                self.text(index, part, block.get("text") or block.get("refusal"))

    def consume(self, event, frame):
        index = frame.get("output_index", 0)
        if type(index) is not int or index < 0:
            raise ValueError("模型输出序号无效")
        if event in ("response.output_text.delta", "response.refusal.delta"):
            self.text(index, frame.get("content_index", 0), frame.get("delta"), delta=True)
        elif event in ("response.output_text.done", "response.refusal.done"):
            self.text(index, frame.get("content_index", 0), frame.get("text") or frame.get("refusal"))
        elif event in ("response.output_item.added", "response.output_item.done"):
            self.item(index, frame["item"], done=event.endswith(".done"))
        elif event == "response.function_call_arguments.delta":
            self.reply.tools.setdefault(index, {}).setdefault("fragments", []).append(frame["delta"])
        elif event == "response.function_call_arguments.done":
            _tool_field(self.reply.tools.setdefault(index, {}), "arguments", frame["arguments"])

    def finish(self, response):
        if response.get("status", "completed") != "completed":
            raise ValueError("模型响应未完成")
        for index, item in enumerate(response.get("output") or ()):
            self.item(index, item)
        seen = set()
        for tool in self.reply.tools.values():
            raw = "".join(tool.pop("fragments", []))
            if raw:
                _tool_field(tool, "arguments", raw)
            if not {"id", "name", "arguments"} <= tool.keys() or tool["id"] in seen:
                raise ValueError("模型工具调用不完整")
            seen.add(tool["id"])
        self.reply.finish(True)


def read_reply(resp, reply, is_cancelled, slug):
    """Only response.completed can commit a turn, including any queued tools."""
    output = _Output(reply)
    for event, frame in _frames(resp, is_cancelled):
        if event in ("error", "response.failed", "response.incomplete", "response.cancelled"):
            raise ValueError("模型响应失败或未完成")
        _verify_model(frame, slug)
        response = frame.get("response", {})
        _metadata(reply, response, slug)
        if event == "response.completed":
            output.finish(response)
            return
        output.consume(event, frame)
    raise ValueError("模型响应缺少结束事件")
