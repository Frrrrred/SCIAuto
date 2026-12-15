"""One live, app-scoped CC Switch catalogue for settings, selection and dispatch."""
from dataclasses import dataclass, field, replace
from hashlib import sha256
from http.client import HTTPException
import json
import re

from sciauto.catalog import CatalogError, paged_catalog
from . import cc_profiles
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
    known: set[tuple[str, str]] = field(default_factory=set)

    @property
    def rows(self):
        return [route.row for route in self.routes.values()]


@dataclass
class _Scan:
    warnings: set[str] = field(default_factory=set)
    known: set[str] = field(default_factory=set)
    shared: bool = False


_LABELS = cc_profiles.LABELS
_PROBLEMS = {"auth_required": "请检查代理授权", "unreachable": "代理未响应", "invalid_catalog": "目录格式异常"}


def _gemini_row(row, protocols):
    name = row.get("name")
    if not isinstance(name, str) or not cc_profiles.GENAI_NAME.fullmatch(name):
        raise CatalogError("invalid generation model name")
    methods = row.get("supportedGenerationMethods")
    generates = methods is None or (isinstance(methods, list) and
                                    any(m in ("generateContent", "streamGenerateContent") for m in methods))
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
    if not isinstance(slug, str) or not slug:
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
    if profile in ("gemini", "agy"):
        return path.replace("/v1/models", f"/{profile}/v1beta/models", 1).replace("?after_id=", "?pageToken=", 1)
    if profile == "agy-chat":
        return "/agy" + path
    return path


def _normalize_row(row, kind, protocols):
    if not isinstance(row, dict):
        raise CatalogError("invalid model")
    if kind == "gemini":
        return _gemini_row(row, protocols)
    if kind in ("codex", "agy-chat"):
        model = _codex_row(row, protocols)
        if kind == "agy-chat":
            mid = model["id"]
            if not row.get("wire_api") and protocols[mid]:
                protocols[mid] = "chat"
            elif protocols[mid] != "chat":
                protocols[mid] = None
        return model
    row.pop("sciautoRouteSha256", None)
    if not isinstance(row.get("id"), str) or not row["id"]:
        raise CatalogError("missing model id")
    return row


def _normalize_page(raw, profile, protocols, scan):
    doc = json.loads(raw.decode("utf8"), object_pairs_hook=cc._unique_object)
    if not isinstance(doc, dict):
        raise CatalogError("invalid model catalogue")
    rows = doc.get("data", doc.get("models"))
    if not isinstance(rows, list):
        raise CatalogError("invalid model list")
    kind = profile
    if profile in ("gemini", "agy"):
        kind = "gemini"
    elif profile == "claude" and "models" in doc and any(isinstance(r, dict) and "slug" in r for r in rows):
        raise CatalogError("unexpected Codex list on a Messages endpoint")
    elif profile == "claude" and "data" in doc and "has_more" in doc:
        scan.shared = True
    valid = []
    for item in rows:
        try:
            valid.append(_normalize_row(item, kind, protocols))
        except CatalogError:
            scan.warnings.add("已跳过缺少有效模型 ID 的记录")
    if rows and not valid:
        raise CatalogError("no parseable rows")
    if kind == "gemini":
        return {"data": valid, "has_more": bool(doc.get("nextPageToken")), "last_id": doc.get("nextPageToken")}
    doc.pop("models", None)
    doc["data"] = valid
    return doc


def _route(conn, model, protocol, description):
    row = cc._catalogue_row(model, description, conn.api_key)
    profile = conn.profile
    # Keep existing IDs. Additional profiles must keep their own identity even
    # when an identically named model disappears from a different catalogue.
    if profile == "claude-desktop" or protocol != "messages" or model.id.startswith(("hub-", "ccs-via-")):
        via = profile if protocol == "messages" else protocol
        if profile not in ("codex", "gemini") and protocol != "messages":
            via = profile + "-" + protocol
        row["id"] = f"ccs-via-{via}--{model.id}"
        label = "Codex" if profile == "claude" and protocol in ("chat", "responses") else _LABELS.get(profile, profile)
        row["display_name"] = f"{model.display_name[:475]} · {label}"
        row["description"] = f"{label} · {row['description']}"
        if len(row["id"]) > 512:
            raise CatalogError("oversize routed identifier")
    # Bind the effective destination, not the key, label or discovery method.
    identity = ["cc-switch-v1", conn.host, conn.port, profile, protocol, model.id]
    if conn.provider:
        identity.append(conn.binding)
    row["sciautoRouteSha256"] = sha256(json.dumps(identity, separators=(",", ":")).encode()).hexdigest()
    return Route(conn, protocol, model.id, row)


def _manual_routes(conn, known):
    for mid, protocol in conn.manual:
        if mid in known:
            continue
        model = cc.PublishedModel(mid, "手动 · " + mid)
        route = _route(conn, model, protocol, "用户指定 · 调用能力未验证")
        route.row["manual"] = True
        yield route


def _read_routes(conn, timeout, scan, profile):
    descriptions, protocols = {}, {}

    def fetch(path):
        raw = cc._http_get_models_page(conn, _page_path(profile, path), timeout=timeout)
        return cc._catalogue_page(_normalize_page(raw, profile, protocols, scan), descriptions)

    # Grok Build only exposes a Responses endpoint, never the shared Codex list.
    items = () if profile == "grokbuild" else paged_catalog(fetch)
    for model in items:
        scan.known.add(model.id)
        protocol = protocols.get(model.id, "messages")
        if protocol:
            yield _route(conn, model, protocol, descriptions.get(model.id, ""))


def _read_one(conn, timeout, scan, profile):
    try:
        routes = list(_read_routes(conn, timeout, scan, profile))
        return ("ready" if routes else "empty"), routes
    except cc._ProxyResponseError as exc:
        if exc.status in (404, 405):
            return "unsupported", []
        return ("auth_required" if exc.status in (401,403) else "unreachable"), []
    except (OSError, HTTPException):
        return "unreachable", []
    except (ValueError, TypeError, RecursionError):
        return "invalid_catalog", []


def _channel(conn, timeout, scan):
    status, routes = _read_one(conn, timeout, scan, conn.profile)
    if conn.profile == "agy" and status in ("empty", "unsupported", "invalid_catalog"):
        status, routes = _read_one(conn, timeout, scan, "agy-chat")
    if status in ("ready", "empty", "unsupported"):
        scan.shared |= status == "empty"
        routes.extend(_manual_routes(conn, scan.known))
        if status != "ready" and routes:
            status = "manual"
    return ("unreachable" if status == "unsupported" else status), routes


def _selected_profile(model_id):
    if not model_id.startswith("ccs-via-"):
        return "claude"
    name = model_id.removeprefix("ccs-via-").partition("--")[0]
    if name in ("chat", "responses"):
        return "codex"
    return name.removesuffix("-responses").removesuffix("-chat").removesuffix("-gemini")


def _collect(result, conn, timeout):
    scan = _Scan()
    status, routes = _channel(conn, timeout, scan)
    result.known.update((conn.profile, mid) for mid in scan.known)
    label = _LABELS.get(conn.profile, conn.profile)
    result.channels.append(dict(profile=conn.profile, label=label, status=status, count=len(routes)))
    if status in _PROBLEMS:
        result.issues.append(f"{label} · {_PROBLEMS[status]}")
    result.issues.extend(f"{label} · {w}" for w in sorted(scan.warnings))
    if result.status in ("not_found", "empty"):
        result.status = status
    _merge(result, routes)
    return scan.shared and status in ("ready", "manual", "empty")


def discover(connection, *, timeout=3.0, selected=None):
    result = Catalogue()
    if connection is None:
        return result
    sources = (connection, *connection.peers)
    wanted = _selected_profile(selected) if selected else None
    # No live-state available: the same listener can return an empty Anthropic
    # catalogue and a populated Codex one. Never lend it a Claude credential.
    fallback = connection.unknown_profiles and not any(c.profile == "codex" for c in sources)
    for conn in sources:
        if wanted is not None and conn.profile != wanted:
            continue
        shared = _collect(result, conn, timeout)
        if conn is connection and not shared:
            fallback = False
    if fallback and wanted in (None, "codex"):
        other = replace(connection, app_type="codex", api_key="", peers=(), manual=())
        _collect(result, other, timeout)
    if result.routes:
        result.status = "manual" if all(r.row.get("manual") for r in result.routes.values()) else "ready"
    return result


def suggestions(home, conn, catalogue):
    """A request log is a hint, never publication or an admission grant."""
    if not conn:
        return []
    eligible = {row["profile"] for row in catalogue.channels if row["status"] in ("ready", "empty", "manual")}
    sources = {(c.profile, c.provider): c for c in (conn, *conn.peers)
               if c.profile in eligible and c.provider and not c.stack_enabled}
    seen = catalogue.known | {(r.connection.profile, r.upstream) for r in catalogue.routes.values()}
    results = []
    for row in cc.recent_requests(home, sources):
        source = sources.get((row["app_type"], row["provider_id"]))
        if not source:
            continue
        entry = _suggested_entry(source, row["mid"])
        if not entry or (source.profile, entry["id"]) in seen:
            continue
        seen.add((source.profile, entry["id"]))
        results.append(dict(entry, binding=source.binding))
        if len(results) == 12:
            break
    return results


def _suggested_entry(source, mid):
    if not isinstance(mid, str) or not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9_.:@/\[\]-]{0,255}", mid):
        return None
    if mid.lower().startswith(("sk-", "ccs-", "unknown", "default", "http:", "https:")):
        return None
    protocol = cc_profiles.PROTOCOLS[source.profile][0]
    try:
        return cc_profiles.manual_entries([dict(profile=source.profile, protocol=protocol, id=mid)], source.api_key)[0]
    except ValueError:
        return None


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
        prefix = "/grokbuild" if route.connection.profile == "grokbuild" else ""
        return prefix + "/v1/responses", headers, cc_responses.build_payload(route.upstream, body)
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
