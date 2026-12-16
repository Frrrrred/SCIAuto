"""One live, app-scoped CC Switch catalogue for settings, selection and dispatch."""
from dataclasses import dataclass, field
from hashlib import sha256
from http.client import HTTPException
import json

from sciauto.catalog import CatalogError, paged_catalog, published_options
from . import cc_linked, cc_profiles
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
    channels: list[dict] = field(default_factory=list)

    @property
    def rows(self):
        return [route.row for route in self.routes.values()]


_LABELS = cc_profiles.LABELS
_PROBLEMS = {"auth_required": "请检查代理授权", "unreachable": "代理未响应", "invalid_catalog": "目录格式异常"}


def _page_path(profile, path):
    if profile == "claude-desktop":
        return "/claude-desktop" + path
    if profile == "agy":
        return path.replace("/v1/models", f"/{profile}/v1beta/models", 1).replace("?after_id=", "?pageToken=", 1)
    if profile == "agy-chat":
        return "/agy" + path
    return path


def _routed_id(profile, protocol, upstream):
    via = profile if protocol == "messages" else protocol
    if profile != "codex" and protocol != "messages":
        via = profile + "-" + protocol
    prefix = f"ccs-via-{via}--"
    # Only the UI identifier is bounded here. Dispatch retains the literal upstream ID.
    if len(prefix + upstream) > 512 or upstream.startswith("~sha256-"):
        return prefix + "~sha256-" + sha256(upstream.encode()).hexdigest()
    return prefix + upstream


def _route(conn, model, protocol, description):
    row = cc._catalogue_row(model, description, conn.api_key)
    row.update(published_options(model), sciautoProtocol=protocol)
    profile = conn.profile
    # Keep existing IDs. Additional profiles must keep their own identity even
    # when an identically named model disappears from a different catalogue.
    if profile == "claude-desktop" or protocol != "messages" or model.id.startswith(("hub-", "ccs-via-")):
        row["id"] = _routed_id(profile, protocol, model.id)
        label = _LABELS[profile]
        row["display_name"] = f"{model.display_name[:475]} · {label}"
        row["description"] = f"{label} · {row['description']}"
    # Bind the effective destination, not the key, label or discovery method.
    identity = ["cc-switch-v1", conn.host, conn.port, profile, protocol, model.id]
    if conn.provider:
        identity.append(conn.binding)
    if conn.stack_revision and protocol != "official":
        identity.append(cc_profiles.member_revision(conn, model.id) or conn.stack_revision)
    row["sciautoRouteSha256"] = sha256(json.dumps(identity, separators=(",", ":")).encode()).hexdigest()
    return Route(conn, protocol, model.id, row)


def _read_routes(conn, timeout, warnings, profile):
    descriptions, protocols = {}, {}
    cursor_page = False

    def fetch(path):
        nonlocal cursor_page
        if cursor_page:
            path = path.replace("?after_id=", "?cursor=", 1)
        raw = cc._http_get_models_page(conn, _page_path(profile, path), timeout=timeout)
        page = cc_linked.catalogue_page(raw, profile, protocols, warnings)
        cursor_page = page.pop("cursor_page", False)
        return cc._catalogue_page(page, descriptions)

    for model in paged_catalog(fetch):
        protocol = protocols.get(model.id, "messages")
        if protocol:
            yield _route(conn, model, protocol, descriptions.get(model.id, ""))


def _read_one(conn, timeout, warnings, profile):
    try:
        routes = list(_read_routes(conn, timeout, warnings, profile))
        if routes and not conn.stack_enabled and not cc_profiles.published_stack(conn.profile, routes):
            return "aggregation_required", []
        return ("ready" if routes else "empty"), routes
    except cc._ProxyResponseError as exc:
        if exc.status in (404, 405):
            return "unsupported", []
        return ("auth_required" if exc.status in (401,403) else "unreachable"), []
    except (OSError, HTTPException):
        return "unreachable", []
    except (ValueError, TypeError, RecursionError):
        return "invalid_catalog", []


def _channel(conn, timeout, warnings):
    if conn.profile not in _LABELS or conn.mode != "proxy":
        return "aggregation_required", []
    status, routes = _read_one(conn, timeout, warnings, conn.profile)
    if conn.profile == "agy" and status in ("empty", "unsupported", "invalid_catalog"):
        status, routes = _read_one(conn, timeout, warnings, "agy-chat")
    return ("unreachable" if status == "unsupported" else status), routes


def _selected_profile(model_id):
    if not model_id.startswith("ccs-via-"):
        return "claude"
    name = model_id.removeprefix("ccs-via-").partition("--")[0]
    if name in ("chat", "responses", "official"):
        return "codex"
    return name.removesuffix("-responses").removesuffix("-chat").removesuffix("-gemini")


def _collect(result, conn, timeout, refresh):
    warnings = set()
    status, routes = _channel(conn, timeout, warnings)
    label = _LABELS.get(conn.profile, conn.profile)
    channel = dict(profile=conn.profile, label=label)
    if conn.official_home and conn.stack_enabled and conn.profile == "codex" and not conn.explicit_key:
        status, routes = _with_official(conn, status, routes, channel, refresh)
    result.channels.append(dict(channel, status=status, count=len(routes)))
    if status in _PROBLEMS:
        result.issues.append(f"{label} · {_PROBLEMS[status]}")
    result.issues.extend(f"{label} · {w}" for w in sorted(warnings))
    if result.status in ("not_found", "empty"):
        result.status = status
    _merge(result, routes)


def _with_official(conn, status, routes, channel, refresh):
    from . import cc_official
    state, choices = "unavailable", ()
    if status in ("ready", "empty"):
        state, choices = cc_official.discover(conn, refresh=refresh)
    channel["official"] = {"status":state, "count":len(choices)}
    # Plain default models require Codex login. An explicit live member binding
    # also admits new short-name formats without broadening detached discovery.
    admitted = [r for r in routes if cc_profiles.published_stack("codex", [r])
                or cc_profiles.member_revision(conn, r.upstream)]
    admitted.extend(_route(conn, model, "official", "ChatGPT Official · Codex") for model in choices)
    return ("ready" if admitted else "empty" if status == "ready" else status), admitted


def discover(connection, *, timeout=3.0, selected=None, refresh=False):
    result = Catalogue()
    if connection is None:
        return result
    wanted = _selected_profile(selected) if selected else None
    for conn in (connection, *connection.peers):
        if wanted is None or conn.profile == wanted:
            _collect(result, conn, timeout, refresh)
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
        path = "/" + route.connection.profile + "/v1beta/" + route.upstream + ":streamGenerateContent?alt=sse"
        return path, {"x-goog-api-key": key} if key else {}, provider_hub._build_gemini_payload(body)
    headers = {"Authorization": "Bearer " + key} if key else {}
    if route.protocol == "responses":
        return "/v1/responses", headers, cc_responses.build_payload(route.upstream, body)
    prefix = "/agy" if route.connection.profile == "agy" else ""
    return prefix + "/v1/chat/completions", headers, provider_hub._build_openai_chat_payload(route.upstream, body)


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
        estimated=reply.usage.get("estimated", False),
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
        if route.protocol == "official":
            from . import cc_official
            reply = provider_hub._ModelReply(route.row["id"], send)
            pool = getattr(getattr(handler,"server",None),"official_sessions",None)
            cc_official.stream(route, body, reply, handler._socket_closed, pool=pool)
            telemetry.record_gateway_round(host="cc_switch", model=route.row["id"],
                input_tokens=reply.usage.get("input_tokens"), output_tokens=reply.usage.get("output_tokens"),
                cache_read_tokens=reply.cache, estimated=reply.usage.get("estimated", False),
                thinking="", tool_count=reply.tool_count, stream_mode="live")
            return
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
    except (OSError, HTTPException, ValueError, TypeError, KeyError, AttributeError, IndexError, RecursionError) as exc:
        message = "CC Switch 渠道没有返回完整回复，请检查所选模型和代理连接。"
        if route.protocol == "official":
            message = {
                "invalid_image":"图片格式或大小不符合要求，请检查 PNG、JPEG 或 WebP 图片。",
                "image_unavailable":"当前官方模型未声明图片能力，请刷新目录或改选支持图片的模型。",
                "invalid_tool":"官方模型返回的工具请求未通过检查，未执行该工具。",
                "route_mismatch":"Codex 路由或隔离设置已变化，请重新检测 ChatGPT Official。",
                "login_required":"请先在宿主机 Codex 中登录 ChatGPT。",
            }.get(getattr(exc, "status", None), message)
        error = {"type":"error","error":{"type":"api_error","message":message}}
        if started:
            send(provider_hub._sse_bytes("error", error))
        else:
            handler._send_json(502, error)
