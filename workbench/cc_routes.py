"""One live, app-scoped CC Switch catalogue for settings, selection and dispatch."""
from dataclasses import dataclass, field
from hashlib import sha256
from http.client import HTTPException
import json
import re

from sciauto.catalog import CatalogError, paged_catalog
from . import cc_switch_client as cc


@dataclass(frozen=True)
class Route:
    connection: cc.CCSwitchConnection = field(repr=False)
    protocol: str
    upstream: str
    row: dict


@dataclass
class Catalogue:
    routes: dict[str, Route] = field(default_factory=dict)
    issues: list[str] = field(default_factory=list)
    status: str = "not_found"

    @property
    def rows(self):
        return [route.row for route in self.routes.values()]


_LABELS = {"codex": "Codex", "claude-desktop": "Claude Desktop", "gemini": "Gemini", "claude": "Claude Code"}
_PROBLEMS = {"auth_required": "请检查代理授权", "unreachable": "代理未响应", "invalid_catalog": "目录格式异常"}


def _gemini_row(row, protocols):
    name = row.get("name")
    if not isinstance(name, str) or not re.fullmatch(r"models/[a-zA-Z0-9][a-zA-Z0-9_.:-]*", name):
        raise CatalogError("invalid generation model name")
    methods = row.get("supportedGenerationMethods")
    generates = methods is None or bool({"generateContent", "streamGenerateContent"}.intersection(methods))
    protocols[name] = "gemini" if generates else None
    return {"id": name, "type": "model", "display_name": row.get("displayName") or name}


def _codex_protocol(item):
    if item.get("supported_in_api") is False or item.get("visibility") in ("hide", "hidden"):
        return None
    wire = item.get("wire_api", "responses" if item.get("slug") else "chat")
    if wire in ("chat", "chat_completions", "chat.completions"):
        return "chat"
    return "responses" if wire == "responses" else None


def _codex_row(item, protocols):
    slug = item.get("slug") or item.get("id")
    if not isinstance(slug, str):
        raise CatalogError("missing model slug")
    protocols[slug] = _codex_protocol(item)
    row = {"id": slug, "type": "model", "display_name": item.get("display_name") or item.get("name") or slug}
    size = item.get("context_window")
    if type(size) is int and 0 < size < 10**10:
        row["description"] = f"Codex · {size} tokens"
    return row


def _page_path(profile, path):
    if profile == "claude-desktop":
        return "/claude-desktop" + path
    if profile == "gemini":
        return path.replace("/v1/models", "/gemini/v1beta/models", 1).replace("?after_id=", "?pageToken=", 1)
    return path


def _normalize_page(raw, profile, protocols):
    doc = json.loads(raw.decode("utf8"), object_pairs_hook=cc._unique_object)
    if not isinstance(doc, dict):
        raise CatalogError("invalid model catalogue")
    rows = doc.get("data", doc.get("models"))
    if not isinstance(rows, list) or not all(isinstance(r, dict) for r in rows):
        raise CatalogError("invalid model list")
    # Only our gateway can publish the identity of the local connection.
    for row in rows:
        row.pop("sciautoRouteSha256", None)
    # Filter non-generative entries only after pagination. A full page may be embeddings.
    if profile == "gemini":
        return {"data": [_gemini_row(r, protocols) for r in rows],
                "has_more": bool(doc.get("nextPageToken")), "last_id": doc.get("nextPageToken")}
    if profile == "codex" or ("models" in doc and any("slug" in row for row in rows)):
        doc.pop("models", None)
        doc["data"] = [_codex_row(r, protocols) for r in rows]
    return doc


def _route(conn, model, protocol, description):
    row = cc._catalogue_row(model, description, conn.api_key)
    profile = conn.profile
    # Keep existing IDs. Additional profiles must keep their own identity even
    # when an identically named model disappears from a different catalogue.
    if profile == "claude-desktop" or protocol != "messages" or model.id.startswith(("hub-", "ccs-via-")):
        via = profile if protocol == "messages" else protocol
        if profile != "codex" and protocol in ("chat", "responses"):
            via = profile + "-" + protocol
        row["id"] = f"ccs-via-{via}--{model.id}"
        label = "Codex" if protocol in ("chat", "responses") else _LABELS.get(profile, profile)
        row["display_name"] = f"{model.display_name[:475]} · {label}"
        row["description"] = f"{label} · {row['description']}"
        if len(row["id"]) > 512:
            raise CatalogError("oversize routed identifier")
    # Bind the effective destination, not the key, label or discovery method.
    identity = ["cc-switch-v1", conn.host, conn.port, profile, protocol, model.id]
    row["sciautoRouteSha256"] = sha256(json.dumps(identity, separators=(",", ":")).encode()).hexdigest()
    return Route(conn, protocol, model.id, row)


def _read_routes(conn, timeout):
    descriptions, protocols = {}, {}

    def fetch(path):
        raw = cc._http_get_models_page(conn, _page_path(conn.profile, path), timeout=timeout)
        return cc._catalogue_page(_normalize_page(raw, conn.profile, protocols), descriptions)

    for model in paged_catalog(fetch):
        protocol = protocols.get(model.id, "messages")
        if protocol:
            yield _route(conn, model, protocol, descriptions.get(model.id, ""))


def _read_one(conn, timeout):
    try:
        routes = list(_read_routes(conn, timeout))
        return ("ready" if routes else "empty"), routes
    except cc._ProxyResponseError as exc:
        return ("auth_required" if exc.status in (401,403) else "unreachable"), []
    except (OSError, HTTPException):
        return "unreachable", []
    except (ValueError, TypeError, RecursionError):
        return "invalid_catalog", []


def _selected_profile(model_id):
    if not model_id.startswith("ccs-via-"):
        return "claude"
    name = model_id.removeprefix("ccs-via-").partition("--")[0]
    if name in ("chat", "responses"):
        return "codex"
    return name.removesuffix("-responses").removesuffix("-chat")


def discover(connection, *, timeout=3.0, selected=None):
    result = Catalogue()
    if connection is None:
        return result
    sources = (connection, *connection.peers)
    if selected is not None:
        sources = tuple(conn for conn in sources if conn.profile == _selected_profile(selected))
    for conn in sources:
        status, routes = _read_one(conn, timeout)
        if status in _PROBLEMS:
            result.issues.append(f"{_LABELS.get(conn.profile, 'CC Switch')} · {_PROBLEMS[status]}")
        if result.status in ("not_found", "empty"):
            result.status = status
        _merge(result, routes)
    if result.routes:
        result.status = "ready"
    return result


def _merge(result, routes):
    for route in routes:
        mid = route.row["id"]
        if mid in result.routes:
            raise CatalogError("duplicate routed identifier")
        result.routes[mid] = route


def _request(route, body):
    from . import cc_responses, provider_hub

    key = route.connection.api_key
    if route.protocol == "gemini":
        path = "/gemini/v1beta/" + route.upstream + ":streamGenerateContent?alt=sse"
        return path, {"x-goog-api-key": key} if key else {}, provider_hub._build_gemini_payload(body)
    headers = {"Authorization": "Bearer " + key} if key else {}
    if route.protocol == "responses":
        return "/v1/responses", headers, cc_responses.build_payload(route.upstream, body)
    return "/v1/chat/completions", headers, provider_hub._build_openai_chat_payload(route.upstream, body)


def _convert(route, response, send, cancelled):
    from . import cc_responses, provider_hub, telemetry

    reply = provider_hub._ModelReply(route.row["id"], send)
    if route.protocol == "responses":
        cc_responses.read_reply(response, reply, cancelled, route.upstream)
    else:
        provider_hub._read_model_reply(response, reply, route.protocol, cancelled, expected_slug=route.upstream)
    telemetry.record_gateway_round(
        host="cc_switch", model=route.row["id"], input_tokens=reply.usage.get("input_tokens"),
        output_tokens=reply.usage.get("output_tokens"), cache_read_tokens=reply.cache,
        thinking=reply.thinking, tool_count=reply.tool_count, stream_mode="live",
    )


def stream_compatible(route, body, handler):
    """Translate one verified app route without probing alternative protocols on POST."""
    from contextlib import closing
    from http.client import HTTPConnection
    from . import provider_hub, telemetry

    started = False

    def send(chunk):
        nonlocal started
        if not started:
            started = True
            handler.request.settimeout(None)
            handler.request.sendall(b"HTTP/1.1 200 OK\r\nContent-Type: text/event-stream\r\nConnection: close\r\n\r\n")
        handler.request.sendall(chunk)

    conn = route.connection
    try:
        path, headers, payload = _request(route, body)
        headers.update({"Content-Type":"application/json","Accept":"text/event-stream, application/json","Connection":"close"})
        with closing(HTTPConnection(conn.host, conn.port, timeout=10)) as client:
            client.request("POST", path, body=json.dumps(payload, ensure_ascii=False, allow_nan=False).encode(), headers=headers)
            telemetry.record_dispatch("cc_switch", route.row["id"])
            client.sock.settimeout(180.0)
            with closing(client.getresponse()) as resp:
                if resp.status != 200:
                    status = resp.status if 400 <= resp.status < 600 else 502
                    kind = "rate_limit_error" if status == 429 else "api_error"
                    handler._send_json(status, {"type":"error","error":{"type":kind,"message":f"CC Switch 返回 HTTP {status}，请检查该渠道。"}})
                    return
                _convert(route, resp, send, handler._socket_closed)
    except (ConnectionAbortedError, BrokenPipeError):
        return
    except (OSError, HTTPException, ValueError, TypeError, KeyError, AttributeError, IndexError):
        error = {"type":"error","error":{"type":"api_error","message":"CC Switch 渠道没有返回完整回复，请检查所选模型和代理连接。"}}
        if started:
            send(provider_hub._sse_bytes("error", error))
        else:
            handler._send_json(502, error)
