"""One bounded CCSwitch request per connection. The supplied callback owns the wire write."""
import io
import select
import json
import re
import socket
from . import request_scope
from .official_session import FIELD as _CONTINUATION

from sciauto.catalog import CatalogError, _response, service_error, response_head, body_parts, gateway_headers
from sciauto.route_policy import require_local_gateway
from sciauto.messages import CompleteReplyMismatch, ProviderTerminalError, parse_chunks
from .models import upstream


class RequestBodyTooLarge(ValueError):
    turn_failure = "request_size"


MAX_MESSAGE_PAYLOAD_BYTES = 32 << 20
MAX_SSE_STREAM_BYTES = 64 << 20


def _packet_and_size(port, body, *, max_bytes=None, owner=None, model=None):
    method, path, media = ("GET", "/v1/models", "application/json") if body is None else ("POST", "/v1/messages", "text/event-stream")
    payload = b"" if body is None else json.dumps(body, ensure_ascii=False).encode("utf-8")
    limit = max_bytes if max_bytes is not None else (
        MAX_MESSAGE_PAYLOAD_BYTES if isinstance(body, dict) and isinstance(body.get("messages"), list) else (1 << 20)
    )
    if len(payload) > limit:
        raise RequestBodyTooLarge(f"请求正文超过 {limit // (1 << 20)} MiB，请精简上下文或使用 /compact 压缩历史")
    head = [f"{method} {path} HTTP/1.1", f"Host: 127.0.0.1:{port}", f"Accept: {media}",
            "Connection: close", "anthropic-version: 2023-06-01"]
    if owner is not None:
        if owner.port != port:
            raise ValueError("Gateway owner and destination do not match")
        head.extend(gateway_headers(owner))
    if body is not None:
        # This local header is consumed by our gateway, never included in a provider payload.
        route = getattr(model, "route_sha256", "")
        if route:
            if model.id != body.get("model") or not re.fullmatch("[a-f0-9]{64}", route):
                raise ValueError("模型渠道与请求不一致，请刷新并重新选择。")
            head.append("X-SCIAuto-Provider-Route: " + route)
        if str(body.get("model", "")).startswith("hub-") and request_scope.provider_failover_allowed():
            head.append("X-SCIAuto-Provider-Failover: balanced")
        if str(body.get("model", "")).startswith("agy-") and request_scope.token():
            head.append("X-SCIAuto-Scope: " + request_scope.token())
        head.extend(["Content-Type: application/json", f"Content-Length: {len(payload)}"])
    return ("\r\n".join(head) + "\r\n\r\n").encode("ascii") + payload, media, len(payload)


def packet_for(port, body, *, max_bytes=None, owner=None, model=None):
    pkt, media, _ = _packet_and_size(port, body, max_bytes=max_bytes, owner=owner, model=model)
    return pkt, media


def exchange(owner, body, send):
    packet, media, wire_bytes = _packet_and_size(owner.port, body, owner=owner)
    if body is not None:
        require_local_gateway(owner, body.get("model", ""))
    def marked(action):
        send(action)
        request_scope.sampled(body, wire_bytes=wire_bytes)
    resp_limit = MAX_SSE_STREAM_BYTES if body is not None else (8 << 20)
    return exchange_packet(owner, packet, media, marked, resp_limit, None if body is not None else 15)


def exchange_packet(owner,packet,media,send,limit,timeout):
    """Verify the listening and connected process around a single guarded write."""
    owner.check_listener()
    with socket.socket(socket.AF_INET,socket.SOCK_STREAM) as sock:
        sock.settimeout(10)
        sock.connect(("127.0.0.1", owner.port))
        owner.check_peer(sock.getsockname()[1])
        send(lambda: sock.sendall(packet))
        sock.settimeout(timeout)
        with sock.makefile("rb") as reader:
            code, received_media, raw = _response(reader, limit)
    owner.check_listener()
    if code != 200:
        raise service_error(code, received_media, raw)
    if received_media != media.encode("ascii"):
        raise CatalogError("服务返回了错误的内容类型")
    return raw


def published(owner, send):
    from sciauto.catalog import paged_catalog,MAX_CATALOG_BYTES
    def page(path):
        if path == "/v1/models":
            return exchange(owner,None,send)
        packet,media=packet_for(owner.port,None,owner=owner)
        packet=packet.replace(b"GET /v1/models HTTP/",b"GET "+path.encode("ascii")+b" HTTP/",1)
        return exchange_packet(owner,packet,media,send,MAX_CATALOG_BYTES,15)
    return paged_catalog(page)


def answer(owner, body, model, send, receipt, *, usage=None):
    reason, blocks = streaming(owner, body, model, send, receipt, lambda index, part: None, lambda: None, usage=usage)
    if any(b["type"] == "tool_use" for b in blocks):
        raise ValueError("模型未完成文本回答")
    text = "".join(b["text"] for b in blocks if b["type"] == "text")
    if reason == "max_tokens" and text:
        return text + "\n\n[输出达到模型长度上限，正文未完]"
    if reason != "end_turn":
        raise ValueError("模型未完成文本回答")
    return text


class GuardedSocket(io.RawIOBase):
    def __init__(self, sock, check):
        self.sock, self.check = sock, check

    def readable(self):
        return True

    def readinto(self, buffer):
        while not select.select([self.sock], [], [], 0.35)[0]:
            self.check()
        self.check()
        return self.sock.recv_into(buffer)


def framed(reader, headers, owner, receipt, *, limit=MAX_SSE_STREAM_BYTES):
    yield from body_parts(reader, headers, limit)
    owner.check_listener()
    receipt.http_complete = True


def read_reply(reader, owner, model, receipt, publish, usage=None):
    receipt.usage.clear()
    if usage is not None:
        usage.clear()
    code, media, headers = response_head(reader)
    parts = framed(reader, headers, owner, receipt,limit=None if code==200 and media==b"text/event-stream" else MAX_SSE_STREAM_BYTES)
    if code != 200:
        data = b"".join(parts)
        error = service_error(code, media, data)
        receipt.message_complete = error.terminal
        raise error
    if media != b"text/event-stream":
        raise CatalogError("模型回复的内容类型无效")
    try:
        # A routed selection must not accept a cheaper sibling from the same model family.
        answer = parse_chunks(parts, upstream(model), publish, receipt.usage,
                              strict_model=model.id.startswith(("ccs-", "agy-", "codex-", "hub-")))
    except (CompleteReplyMismatch, ProviderTerminalError):
        receipt.message_complete = receipt.http_complete
        raise
    counts = {"input_tokens", "output_tokens"} & receipt.usage.keys()
    if len(counts) == 1 and not receipt.usage.get("estimated"):
        # Retain an observed side of a partial report, but never use it as an exact total.
        receipt.usage["reported_partial"] = True
    receipt.usage["estimated"] = bool(receipt.usage.get("estimated")) or len(counts) < 2
    if usage is not None:
        usage.update(receipt.usage)
    receipt.message_complete = True
    return answer


def streaming(owner, body, model, send, receipt, publish, check, *, usage=None):
    require_local_gateway(owner, body.get("model", ""))
    if _CONTINUATION in body:
        body = {k:v for k,v in body.items() if k != _CONTINUATION}
    continuation = request_scope.official_continuation(body, model)
    outgoing = {**body, _CONTINUATION:continuation} if continuation else body
    try:
        packet, _, wire_bytes = _packet_and_size(owner.port, outgoing, owner=owner, model=model)
    except RequestBodyTooLarge:
        if not continuation:
            raise
        packet, _, wire_bytes = _packet_and_size(owner.port, body, owner=owner, model=model)
    owner.check_listener()
    with socket.create_connection(("127.0.0.1", owner.port), timeout=10) as sock:
        owner.check_peer(sock.getsockname()[1])
        send(lambda: sock.sendall(packet))
        request_scope.sampled(body, wire_bytes=wire_bytes)
        sock.settimeout(None)
        with io.BufferedReader(GuardedSocket(sock, check)) as reader:
            return read_reply(reader, owner, model, receipt, publish, usage)
