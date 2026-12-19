"""Self-Contained Multi-Protocol Model Gateway, Native SQLite Traffic/Budget Ledger,
and Silent Opportunistic Local Loopback Proxy Adapter (`workbench/provider_hub.py`).

Pure MIT L1 Workbench component (zero imports from `frontend` or `release`).
Implements:
- Direct Chat Completions, Responses, Messages, Gemini and Ollama channels;
- Native SQLite daily/monthly usage rollup & budget ledger (`gateway_usage.sqlite3`: `limitDailyUsd`, `limitMonthlyUsd`, `costMultiplier`, `priority`, `inFailoverQueue`, 30-day per-model cost breakdown, and automatic budget/error failover);
- Silent opportunistic compatibility with an existing local loopback aggregator proxy if running on the host (completely invisible when absent);
- `0600` atomic private credential persistence with strict API-key masking (zero plaintext key echo);
- Zero-TOCTOU DNS-pinned IP SSRF defense + `_NoRedirectHandler` (blocks DNS rebinding & 301/302 SSRF).
"""
from __future__ import annotations

import codecs
from contextlib import ExitStack, closing
from datetime import datetime, timedelta, timezone
import hashlib
import http.client
import ipaddress
import io
import json
import math
import os
from pathlib import Path
import re
import socket
import sqlite3
import ssl
import tempfile
from threading import RLock
import time
from typing import Any, Callable
from urllib.parse import urlsplit, urlunsplit
import urllib.request
import uuid

from sciauto import route_policy
from sciauto.contracts import DomainError
from sciauto.json_codec import strict_loads
from sciauto.messages import message_usage
from .model_effort import declared_levels, wire_effort
from . import cc_profiles, cc_switch_client, dsh_channel, identity, provider_usage, telemetry

PROTOCOL_LABELS = {
    "openai_compatible": "OpenAI Chat Completions",
    "openai_responses": "OpenAI Responses",
    "anthropic_compatible": "Anthropic Messages",
    "gemini": "Gemini GenerateContent",
    "ollama": "Ollama",
    dsh_channel.PROTOCOL: "DeepSeek Harness (dsh)",
}
SUPPORTED_PROTOCOLS = tuple(PROTOCOL_LABELS)
_OPENAI_PROTOCOLS = ("openai_compatible", "openai_responses")
_API_ROUTES = {
    "openai_compatible": "/chat/completions",
    "openai_responses": "/responses",
    "anthropic_compatible": "/messages",
}

# Built-in fallback USD per 1M tokens (input, output, cache_read) when custom prices are unset
_FAMILY_PRICING_PER_1M: tuple[tuple[str, float, float, float], ...] = (
    ("opus", 15.0, 75.0, 1.5),
    ("sonnet", 3.0, 15.0, 0.3),
    ("haiku", 0.8, 4.0, 0.08),
    ("gpt-5", 2.5, 10.0, 0.25),
    ("gpt-6", 3.0, 12.0, 0.3),
    ("gpt-4o-mini", 0.15, 0.6, 0.075),
    ("gpt-4o", 2.5, 10.0, 1.25),
    ("o3", 2.0, 8.0, 0.5),
    ("o4-mini", 1.1, 4.4, 0.275),
    ("gemini-2.5-pro", 1.25, 10.0, 0.31),
    ("gemini-2.5-flash", 0.3, 2.5, 0.075),
    ("gemini", 1.25, 5.0, 0.3),
    ("deepseek-reasoner", 0.55, 2.19, 0.14),
    ("deepseek", 0.27, 1.10, 0.07),
)

_PROVIDER_ID_RE = re.compile(r"^[a-z0-9](?:[a-z0-9-]{0,46}[a-z0-9])?$")
_MODEL_SLUG_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._:\[\]/-]{0,160}$")
_OPENAI_SLUG_RE = re.compile(r"(?:[A-Za-z0-9]|@(?=[A-Za-z0-9]))[A-Za-z0-9._:\[\]/@+-]{0,160}")
_FORBIDDEN_INTERNAL_HOSTS = frozenset(
    {
        "169.254.169.254",
        "100.100.100.200",
        "metadata.google.internal",
        "metadata.goog",
        "fd00:ec2::254",
        "0.0.0.0",
        "::",
        "sciauto-science-runner",
        "sciauto-typesetter",
        "sciauto-paper-mcp",
        "sciauto-ipc-init",
    }
)
_LOOPBACK_HOSTS = frozenset({"127.0.0.1", "localhost", "::1"})


def _utc_now_iso() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def _safe_opt_float(val: Any) -> float | None:
    limit = cc_switch_client.positive_limit(val)
    return round(limit, 4) if limit is not None else None


def _safe_pos_float(val: Any, default: float = 1.0) -> float:
    try:
        num = float(val)
        return round(num, 4) if num >= 0 and num == num and abs(num) != float("inf") else default
    except (TypeError, ValueError):
        return default


def _validate_cost_fields(fields):
    for key in ("inputPricePerM", "outputPricePerM", "limitDailyUsd", "limitMonthlyUsd", "costMultiplier"):
        value = fields.get(key)
        if value is None or value == "":
            continue
        try:
            number = float(value)
        except (ValueError, TypeError, OverflowError):
            number = math.nan
        minimum = 0 if key == "costMultiplier" else 0.0001
        if isinstance(value, bool) or not math.isfinite(number) or number < minimum or round(number, 4) != number:
            raise DomainError("invalid_cost", "预算和单价应为正数，倍率可为零，最多保留四位小数。", http_status=400)


def estimate_round_cost_usd(
    *,
    protocol: str,
    slug: str,
    input_tokens: int | None,
    output_tokens: int | None,
    cache_read_tokens: int | None = 0,
    cost_multiplier: float = 1.0,
    input_price_per_m: float | None = None,
    output_price_per_m: float | None = None,
) -> float | None:
    if cost_multiplier == 0:
        return 0.0
    if protocol == "ollama" and input_price_per_m is None and output_price_per_m is None:
        return 0.0
    if input_tokens is None or output_tokens is None:
        return None
    in_t = max(0, int(input_tokens))
    out_t = max(0, int(output_tokens))
    cache_t = min(in_t, max(0, int(cache_read_tokens or 0)))
    in_rate = input_price_per_m
    out_rate = output_price_per_m
    # A custom input price has no separate cache price. Do not assume free cache hits.
    cache_rate = input_price_per_m
    if in_rate is None or out_rate is None:
        low = slug.lower()
        matched = False
        for key, r_in, r_out, r_cache in _FAMILY_PRICING_PER_1M:
            if re.match(r"(?:claude-)?" + re.escape(key) + r"(?:$|[.:-])", low.rsplit("/", 1)[-1]):
                in_rate = r_in if in_rate is None else in_rate
                out_rate = r_out if out_rate is None else out_rate
                cache_rate = r_cache if cache_rate is None else cache_rate
                matched = True
                break
        if not matched:
            if (in_rate is None and in_t) or (out_rate is None and out_t):
                return None
            in_rate, out_rate, cache_rate = in_rate or 0, out_rate or 0, cache_rate or 0
    billable_in = max(0, in_t - cache_t)
    base_cost = (billable_in * float(in_rate) + out_t * float(out_rate) + cache_t * float(cache_rate)) / 1_000_000.0
    return round(max(0.0, base_cost * max(0.0, float(cost_multiplier))), 9)


def default_credentials_dir() -> Path:
    explicit = os.environ.get("SCIAUTO_CREDENTIALS_DIR", "").strip()
    if explicit:
        return Path(explicit).resolve()
    if os.environ.get("SCIAUTO_CONTAINER_MODE") == "1":
        return Path("/home/sciauto/.config/sciauto/credentials")
    if os.name == "nt":
        base = Path(os.environ.get("LOCALAPPDATA") or (Path.home() / "AppData/Local"))
        return (base / "SCIAuto" / "credentials").resolve()
    xdg = Path(os.environ.get("XDG_CONFIG_HOME") or (Path.home() / ".config"))
    return (xdg / "sciauto" / "credentials").resolve()


def _proxy_urls(previous, fields):
    try:
        before = cc_switch_client.normalize_proxy_url(str(previous.get("baseUrl") or ""))
    except ValueError:
        before = None
    try:
        current = cc_switch_client.normalize_proxy_url(str(fields.get("baseUrl", before) or ""))
    except ValueError:
        raise DomainError("invalid_url", "请填写本机 HTTP 代理地址或端口，如 127.0.0.1:15721。", http_status=400) from None
    return before, current


def _proxy_credentials(previous, fields, *, same_endpoint):
    supplied = str(fields.get("apiKey") or "").strip()
    keep = same_endpoint and not fields.get("clearKey")
    key = supplied or (str(previous.get("apiKey") or "") if keep else "")
    if key and not re.fullmatch(r"[!-~]{4,4096}", key):
        raise DomainError("invalid_api_key", "网关认证密钥格式无效。", http_status=400)
    return key, bool(supplied)


def _proxy_settings(previous, fields, cc_home):
    before, current = _proxy_urls(previous, fields)
    key, supplied = _proxy_credentials(previous, fields, same_endpoint=current == before)
    updated = {"enabled": bool(fields.get("enabled", True)), "baseUrl": current, "apiKey": key, "updatedAt": _utc_now_iso()}
    bindings = cc_switch_client.proxy_bindings(cc_home, current)
    default = next(iter(bindings))
    if key:
        profile = (fields.get("apiKeyProfile") or default) if supplied else previous.get("apiKeyProfile", "claude" if before else "")
        if not isinstance(profile, str) or (profile and profile not in cc_profiles.LABELS):
            raise DomainError("invalid_cc_profile", "请指定代理访问密钥所属的应用。", http_status=400)
        updated["apiKeyProfile"] = profile
        updated["apiKeyBaseUrl"] = (bindings.get(profile, bindings[default]).base_url if supplied
                                    else previous.get("apiKeyBaseUrl"))
    if fields.get("manualModels") or fields.get("manualBindings"):
        raise DomainError("aggregation_required", "请在 CC Switch 聚合模式中发布模型，然后重新检测。", http_status=400)
    return updated


def mask_api_key(api_key: str | None) -> str:
    raw = str(api_key or "").strip()
    if not raw:
        return ""
    if len(raw) <= 8:
        return "••••••••"
    if len(raw) < 12:
        return f"{raw[:2]}••••{raw[-2:]}"
    return f"{raw[:3]}••••{raw[-4:]}"


def slugify_provider_id(raw_id_or_name: str, protocol: str = "local") -> str:
    cleaned = re.sub(r"[^a-z0-9]+", "-", str(raw_id_or_name or "").strip().lower()).strip("-")
    cleaned = re.sub(r"-{2,}", "-", cleaned)
    if not cleaned:
        base = protocol.replace("_compatible", "").replace("_", "-")
        cleaned = f"{base}-{uuid.uuid4().hex[:6]}"
    cleaned = cleaned[:48].strip("-")
    if not _PROVIDER_ID_RE.fullmatch(cleaned):
        cleaned = f"p-{uuid.uuid4().hex[:8]}"
    return cleaned


def _new_channel(name, protocol, providers):
    # Only an explicit id means "edit". Two accounts can share a label and a model.
    names = {p.get("name") for p in providers}
    ids = {p.get("id") for p in providers}
    stem = slugify_provider_id(name, protocol)
    pid, label, number = stem, name, 1
    while pid in ids or label in names:
        number += 1
        suffix = f"-{number}"
        pid = stem[:48-len(suffix)].rstrip("-") + suffix
        label = name[:80-len(suffix)] + " " + str(number)
    return pid, label


def _ensure_not_bare_external_paid_relay(*texts: str) -> None:
    joined = " ".join(str(t or "") for t in texts if t)
    if route_policy.paid(joined, allow_ccswitch_managed=False):
        telemetry.record_blocked_paid(joined[:120])
        raise DomainError(
            "paid_relay_blocked",
            "未经统一预算限额托管的异常付费中转端点已拦截；请使用官方/合规模型服务或在统一网关中配置。",
            http_status=403,
        )


def _is_private_or_loopback_host(host: str) -> bool:
    h = host.lower().strip("[]")
    if h in _LOOPBACK_HOSTS or h == "host.docker.internal" or h.endswith(".local") or h.endswith(".lan"):
        return True
    try:
        ip = ipaddress.ip_address(h)
        return bool(ip.is_loopback or ip.is_private)
    except ValueError:
        return False


def _assert_safe_resolved_ips(host: str, port: int, *, allow_private: bool) -> list[str]:
    """Resolve DNS A/AAAA records at connection time and return validated IP literals (defeating TOCTOU DNS rebinding)."""
    h = host.lower().strip("[]")
    if h in _FORBIDDEN_INTERNAL_HOSTS or h.startswith("169.254."):
        raise DomainError("ssrf_blocked", "已阻断访问受保护的云元数据或容器内部沙箱端点。", http_status=403)
    if h in _LOOPBACK_HOSTS:
        return ["::1" if h == "::1" else "127.0.0.1"]
    try:
        ip_lit = ipaddress.ip_address(h)
        resolved_ips = [ip_lit]
    except ValueError:
        try:
            infos = socket.getaddrinfo(h, port, proto=socket.IPPROTO_TCP)
        except OSError as exc:
            raise DomainError("probe_unreachable", f"无法解析模型服务域名 ({h}): {exc}", http_status=502) from exc
        resolved_ips = []
        for info in infos:
            addr = info[4][0]
            try:
                resolved_ips.append(ipaddress.ip_address(addr.split("%", 1)[0]))
            except ValueError:
                continue
        if not resolved_ips:
            raise DomainError("probe_unreachable", f"域名 {h} 未返回有效 IP 记录。", http_status=502)

    for ip in resolved_ips:
        if ip.is_link_local or ip.is_multicast or ip.is_unspecified or str(ip) in _FORBIDDEN_INTERNAL_HOSTS:
            raise DomainError("ssrf_blocked", f"域名解析命中受保护的链路本地/元数据地址 ({ip})，已阻断连接。", http_status=403)
        if not allow_private and (ip.is_loopback or ip.is_private or ip.is_reserved):
            raise DomainError("ssrf_blocked", f"公网域名解析指向内网/保留地址 ({ip})，已阻断 DNS 重绑定请求。", http_status=403)
    return [str(ip) for ip in resolved_ips]


def _endpoint_suffix(path, protocol):
    for owner, suffix in _API_ROUTES.items():
        if path.endswith(suffix):
            if owner != protocol:
                raise DomainError("invalid_url", "接口路径与所选协议不符，请核对服务地址。", http_status=400)
            return suffix
    return ""


def _provider_address(clean, protocol):
    try:
        parsed = urlsplit(clean)
        if parsed.port == 0:
            raise ValueError()
    except ValueError as exc:
        raise DomainError("invalid_url", "请检查模型服务地址和端口。", http_status=400) from exc
    if parsed.scheme not in ("http", "https") or not parsed.netloc:
        raise DomainError("invalid_url", "模型服务地址必须以 https:// 或 http:// 开头。", http_status=400)
    if parsed.username or parsed.password:
        raise DomainError("invalid_url", "模型服务地址禁止内嵌账号密码，请使用独立的 API Key 字段。", http_status=400)
    if "?" in clean or "#" in clean:
        raise DomainError("invalid_url", "请填写不含查询参数和片段的接口地址，密钥请单独填写。", http_status=400)
    _endpoint_suffix(parsed.path, protocol)
    return parsed


def _provider_host(parsed):
    host = parsed.hostname or ""
    if not host or host in _FORBIDDEN_INTERNAL_HOSTS or host.startswith("169.254."):
        raise DomainError("ssrf_blocked", "已阻断访问受保护的云元数据或容器内部沙箱端点。", http_status=403)
    try:
        ip = ipaddress.ip_address(host)
    except ValueError:
        return host
    if ip.is_link_local or ip.is_multicast or ip.is_unspecified:
        raise DomainError("ssrf_blocked", "已阻断访问链路本地或保留网络地址。", http_status=403)
    return host


def validate_provider_url(base_url: str, *, protocol: str = "ollama") -> str:
    if protocol not in SUPPORTED_PROTOCOLS:
        raise DomainError("invalid_protocol", f"不支持的模型渠道协议类型: {protocol}", http_status=400)
    clean = str(base_url or "").strip().rstrip("/")
    if protocol == dsh_channel.PROTOCOL and clean != dsh_channel.URL:
        raise DomainError("invalid_url", "Harness 仅支持 DeepSeek 官方端点。", http_status=400)
    if not clean or len(clean) > 1024:
        raise DomainError("invalid_url", "请填写有效的模型服务 Base URL。", http_status=400)
    parsed = _provider_address(clean, protocol)
    _ensure_not_bare_external_paid_relay(clean)
    host = _provider_host(parsed)
    if parsed.scheme == "http" and not _is_private_or_loopback_host(host):
        raise DomainError(
            "insecure_transport",
            "公网模型服务必须使用 HTTPS 加密传输；仅本机回环或局域网推理服务允许使用 HTTP。",
            http_status=400,
        )
    return clean


def resolve_outbound_url(base_url: str, *, container_mode: bool | None = None) -> str:
    in_container = (os.environ.get("SCIAUTO_CONTAINER_MODE") == "1") if container_mode is None else bool(container_mode)
    clean = str(base_url or "").strip().rstrip("/")
    if not in_container:
        return clean
    parsed = urlsplit(clean)
    host = (parsed.hostname or "").lower().strip("[]")
    if host not in _LOOPBACK_HOSTS:
        return clean
    netloc = f"host.docker.internal:{parsed.port}" if parsed.port else "host.docker.internal"
    return urlunsplit((parsed.scheme, netloc, parsed.path, parsed.query, parsed.fragment)).rstrip("/")


class _NoRedirectHandler(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        raise DomainError(
            "ssrf_redirect_blocked",
            f"模型服务端点返回了 HTTP {code} 重定向，为防止鉴权头泄露与 SSRF 绕过已拒绝跟随，请直接填写最终接口地址。",
            http_status=403,
        )


def _ensure_private_dir(parent: Path) -> None:
    if not parent.exists():
        try:
            identity.private_directory(parent)
        except Exception:
            parent.mkdir(mode=0o700, parents=True, exist_ok=True)
    try:
        os.chmod(parent, 0o700)
    except OSError:
        pass


def _atomic_write_private_json(path: Path, payload: dict[str, Any]) -> None:
    parent = path.parent
    _ensure_private_dir(parent)
    raw = (json.dumps(payload, ensure_ascii=False, indent=2) + "\n").encode("utf-8")
    fd, tmp_name = tempfile.mkstemp(prefix=".tmp-", suffix=".json", dir=str(parent))
    tmp_path = Path(tmp_name)
    try:
        try:
            os.chmod(tmp_path, 0o600)
        except OSError:
            pass
        with os.fdopen(fd, "wb") as handle:
            handle.write(raw)
            handle.flush()
            os.fsync(handle.fileno())
        tmp_path.replace(path)
        try:
            os.chmod(path, 0o600)
        except OSError:
            pass
    finally:
        if tmp_path.exists():
            try:
                tmp_path.unlink()
            except OSError:
                pass


def _open_pinned_connection(
    scheme: str,
    host: str,
    port: int,
    *,
    allow_private: bool,
    timeout: float,
) -> http.client.HTTPConnection:
    safe_ips = _assert_safe_resolved_ips(host, port, allow_private=allow_private)
    target_ip = safe_ips[0]
    with ExitStack() as cleanup:
        sock = socket.create_connection((target_ip, port), timeout=timeout)
        cleanup.callback(sock.close)
        if scheme == "https":
            ctx = ssl.create_default_context()
            ctx.minimum_version = ssl.TLSVersion.TLSv1_2
            sock = ctx.wrap_socket(sock, server_hostname=host)
            cleanup.callback(sock.close)
            conn = http.client.HTTPSConnection(host, port, timeout=timeout, context=ctx)
        else:
            conn = http.client.HTTPConnection(host, port, timeout=timeout)
        conn.sock = sock
        cleanup.pop_all()  # The caller now owns the connected socket.
        return conn


def _http_json_get(url: str, headers: dict[str, str], *, timeout: float = 10.0) -> tuple[int, Any]:
    parsed = urlsplit(url)
    host = (parsed.hostname or "").lower().strip("[]")
    port = parsed.port or (443 if parsed.scheme == "https" else 80)
    is_local = _is_private_or_loopback_host(host)
    path = urlunsplit(("", "", parsed.path or "/", parsed.query, ""))

    conn = _open_pinned_connection(parsed.scheme, host, port, allow_private=is_local, timeout=timeout)
    try:
        req_headers = {
            "Accept": "application/json",
            "User-Agent": "SCIAuto-Workbench/1.0",
            "Connection": "close",
            **headers,
        }
        conn.request("GET", path, headers=req_headers)
        with closing(conn.getresponse()) as resp:
            if 300 <= resp.status < 400:
                raise DomainError(
                    "ssrf_redirect_blocked",
                    f"模型服务端点返回了 HTTP {resp.status} 重定向，为防止鉴权头泄露与 SSRF 绕过已拒绝跟随，请直接填写最终接口地址。",
                    http_status=403,
                )
            if resp.status != 200:
                return resp.status, None
            limit = 2 * 1024 * 1024
            raw = resp.read(limit + 1)
            if len(raw) > limit:
                raise DomainError("probe_failed", "模型列表超过 2 MiB 限制。", http_status=502)
            try:
                return resp.status, strict_loads(raw)
            except ValueError:
                return resp.status, None
    finally:
        conn.close()


def _open_streaming_post(
    url: str,
    headers: dict[str, str],
    payload: dict[str, Any],
    *,
    connect_timeout: float = 15.0,
) -> tuple[http.client.HTTPConnection, http.client.HTTPResponse]:
    parsed = urlsplit(url)
    host = parsed.hostname or ""
    port = parsed.port or (443 if parsed.scheme == "https" else 80)
    is_local = _is_private_or_loopback_host(host)

    path = parsed.path or "/"
    if parsed.query:
        path = f"{path}?{parsed.query}"
    raw_body = json.dumps(payload, ensure_ascii=False, allow_nan=False).encode("utf-8")
    conn = _open_pinned_connection(parsed.scheme, host, port, allow_private=is_local, timeout=connect_timeout)
    try:
        conn.sock.settimeout(180.0)
        req_headers = {
            "Content-Type": "application/json",
            "Content-Length": str(len(raw_body)),
            "Accept": "text/event-stream, application/json",
            "User-Agent": "SCIAuto-Workbench/1.0",
            "Connection": "close",
            **headers,
        }
        conn.request("POST", path, body=raw_body, headers=req_headers)
        resp = conn.getresponse()
        if 300 <= resp.status < 400:
            raise DomainError("ssrf_redirect_blocked", f"已阻断模型服务 HTTP {resp.status} 重定向。", http_status=403)
        return conn, resp
    except BaseException:
        conn.close()
        raise


def _sse_bytes(event_type: str, payload: dict[str, Any]) -> bytes:
    return f"event: {event_type}\r\ndata: {json.dumps(payload, ensure_ascii=False)}\r\n\r\n".encode("utf-8")


def _iter_sse_lines(resp: http.client.HTTPResponse, is_cancelled: Callable[[], bool]):
    decoder = io.IncrementalNewlineDecoder(codecs.getincrementaldecoder("utf-8")("replace"), translate=True)
    buf = ""
    while True:
        if is_cancelled():
            raise ConnectionAbortedError("downstream client disconnected")
        chunk = resp.read1(4096)
        if not chunk:
            buf += decoder.decode(b"", final=True)
            if buf:
                yield from buf.split("\n")
            break
        buf += decoder.decode(chunk, final=False)
        if len(buf) > 8 * 1024 * 1024:
            raise ValueError("模型流单行超出大小上限")
        while "\n" in buf:
            line, buf = buf.split("\n", 1)
            yield line


def _valid_slug(slug, protocol):
    pattern = _OPENAI_SLUG_RE if protocol in _OPENAI_PROTOCOLS or protocol is None else _MODEL_SLUG_RE
    return pattern.fullmatch(slug) and not any(part in ("", ".", "..") for part in slug.split("/"))


def _deployment_model(item, slug, protocol):
    response_model = _text_field(item, "responseModel")
    if protocol not in (None, *_OPENAI_PROTOCOLS) or not all(
            _valid_slug(value, protocol) for value in (slug, response_model)):
        raise DomainError("invalid_response_model", "请核对 OpenAI 兼容渠道的部署名和返回模型 ID。", http_status=400)
    _ensure_not_bare_external_paid_relay(response_model)
    return response_model


def _declared_options(row, key="supported_reasoning_levels"):
    levels = declared_levels(row)
    return {} if levels is None else {key: list(levels)}


def _model_entry(item, protocol):
    slug = _text_field(item, "slug") or _text_field(item, "id")
    label = _text_field(item, "label") or _text_field(item, "display_name") or slug
    _ensure_not_bare_external_paid_relay(slug, label)
    entry = {"slug": slug, "label": label[:160], **_declared_options(item)}
    if "responseModel" in item:
        entry["responseModel"] = _deployment_model(item, slug, protocol)
    elif not _valid_slug(slug, protocol):
        return None
    win = item.get("contextWindow")
    if isinstance(win, int) and 1024 <= win <= 20_000_000:
        entry["contextWindow"] = win
    return entry


def _normalize_model_entries(raw_models: Any, *, protocol=None) -> list[dict[str, Any]]:
    if isinstance(raw_models, str):
        raw_models = re.split(r"[,;\r\n]+", raw_models)
    if not isinstance(raw_models, (list, tuple)):
        return []
    entries = {}
    for item in raw_models:
        if isinstance(item, str):
            item = {"slug": item}
        if isinstance(item, dict):
            entry = _model_entry(item, protocol)
            if entry:
                entries.setdefault(entry["slug"], entry)
    return list(entries.values())


def _requires_key(base_url, protocol):
    # Evaluate the supplied host before Docker rewrites local URLs for its host bridge.
    if protocol in _OPENAI_PROTOCOLS:
        return urlsplit(base_url).hostname not in _LOOPBACK_HOSTS
    return protocol != "ollama"


def _provider_key(fields, existing, base_url, protocol):
    key = _text_field(fields, "apiKey")
    # A saved credential is scoped to the endpoint and protocol that received it.
    if not key and existing and (existing.get("baseUrl"), existing.get("protocol")) == (base_url, protocol):
        key = _text_field(existing, "apiKey")
    if key and not re.fullmatch(r"[!-~]{4,4096}", key):
        raise DomainError("invalid_api_key", "API Key 格式无效（不应包含空格或控制字符）。", http_status=400)
    if not key and _requires_key(base_url, protocol):
        raise DomainError("missing_api_key", "请填写该模型渠道的 API Key。", http_status=400)
    return key


def _probe_headers(protocol, key):
    if protocol == "anthropic_compatible":
        return {"x-api-key": key, "anthropic-version": "2023-06-01"}
    if protocol == "gemini":
        return {"x-goog-api-key": key}
    return {"Authorization": f"Bearer {key}"} if key else {}


def _openai_root(base, protocol):
    suffix = _endpoint_suffix(urlsplit(base).path, protocol)
    if suffix:
        return base.removesuffix(suffix)
    if protocol == "ollama":
        return base.removesuffix("/v1") + "/v1"
    if protocol == "openai_compatible" and base.lower() == "https://api.deepseek.com":
        return base
    return base if re.search(r"/v\d+$", base) else base + "/v1"


def _probe_url(base, protocol):
    if protocol == "gemini":
        return base.removesuffix("/v1beta") + "/v1beta/models"
    return _openai_root(base, protocol) + "/models"


def _inference_request(base, protocol, slug, body):
    wire_effort(body, protocol)
    if protocol == "gemini":
        root = base.removesuffix("/v1beta") + "/v1beta"
        url = f"{root}/models/{slug.removeprefix('models/')}:streamGenerateContent?alt=sse"
        return url, _build_gemini_payload(body)
    root = _openai_root(base, protocol)
    if protocol == "ollama":
        return root + _API_ROUTES["openai_compatible"], _build_openai_chat_payload(slug, body)
    url = root + _API_ROUTES[protocol]
    if protocol == "openai_responses":
        from .cc_responses import build_payload
        return url, build_payload(slug, body)
    if protocol == "anthropic_compatible":
        return url, {**body, "model": slug, "stream": True}
    return url, _cloud_chat_payload(root, slug, body)


def _catalogue_rows(protocol, doc):
    if not isinstance(doc, dict) or doc.get("error"):
        return None
    if protocol in ("gemini", "tags"):
        return doc.get("models")
    if protocol in ("anthropic_compatible", "openai_responses") and not doc.get("data"):
        return doc.get("models", doc.get("data"))
    return doc.get("data")


def _probe_listing(base, protocol, key, allow_manual):
    headers = _probe_headers(protocol, key)
    if protocol == "ollama":
        code, doc = _http_json_get(base.removesuffix("/v1") + "/api/tags", headers)
        tags = _catalogue_rows("tags", doc)
        if code == 200 and isinstance(tags, list):
            return "tags", tags
    code, doc = _http_json_get(_probe_url(base, protocol), headers)
    # Single-purpose endpoints may omit a model list. Never mask authentication errors.
    if protocol in ("anthropic_compatible", "openai_responses", "openai_compatible") and allow_manual and code in (404, 405):
        return protocol, None
    rows = _catalogue_rows(protocol, doc) if code == 200 else None
    if not isinstance(rows, list):
        raise DomainError("probe_failed", f"模型服务返回 HTTP {code}，未获得有效的模型列表。", http_status=502)
    return protocol, rows


def _text_field(row, key):
    value = row.get(key)
    return value.strip() if isinstance(value, str) else ""


def _ollama_tag(row):
    mid = _text_field(row, "name") or _text_field(row, "model")
    details = row.get("details")
    size = _text_field(details, "parameter_size") if isinstance(details, dict) else ""
    return mid, f"{mid} ({size})" if size and size not in mid else mid, None


def _applicable_model(source, row, mid, label):
    if source == "openai_responses" and (row.get("supported_in_api") is False or
            row.get("visibility") in ("hide", "hidden") or row.get("wire_api", "responses") != "responses"):
        return False
    if source == "gemini":
        methods = row.get("supportedGenerationMethods")
        if isinstance(methods, list) and methods and "generateContent" not in methods:
            return False
    return not route_policy.paid(mid, label, allow_ccswitch_managed=False)


def _gemini_fields(row):
    mid = _text_field(row, "name").removeprefix("models/")
    return mid, _text_field(row, "displayName") or mid, row.get("inputTokenLimit")


def _model_fields(source, row):
    if source == "tags":
        return _ollama_tag(row)
    if source == "gemini":
        return _gemini_fields(row)
    mid = _text_field(row, "id")
    if source == "openai_responses":
        mid = _text_field(row, "slug") or mid
    if source == "ollama":
        return mid, mid, None
    label = _text_field(row, "display_name") or _text_field(row, "name") or mid
    alternate = "max_input_tokens" if source == "anthropic_compatible" else "context_length"
    return mid, label, row.get("context_window") or row.get(alternate)


def _probe_models(source, rows, manual_ids=()):
    recognized = False
    for row in rows:
        if not isinstance(row, dict):
            continue
        mid, label, window = _model_fields(source, row)
        if not _valid_slug(mid, source):
            continue
        recognized = True
        if not _applicable_model(source, row, mid, label):
            if mid in manual_ids:
                raise DomainError("model_excluded", "目录明确排除了指定模型，请核对协议和模型 ID。", http_status=400)
            continue
        entry = {"slug": mid, "label": label, **_declared_options(row)}
        if type(window) is int and window > 0:
            entry["contextWindow"] = window
        yield entry
    if rows and not recognized:
        raise DomainError("probe_failed", "模型列表未包含有效的模型标识。", http_status=502)


def _extract_system_text(body: dict[str, Any]) -> str:
    sys_val = body.get("system")
    if isinstance(sys_val, str):
        return sys_val.strip()
    if isinstance(sys_val, list):
        return "\n".join(str(b.get("text") or "") for b in sys_val if isinstance(b, dict) and b.get("text")).strip()
    return ""


def _build_openai_chat_payload(slug: str, body: dict[str, Any], *, for_responses=False) -> dict[str, Any]:
    messages_out: list[dict[str, Any]] = []
    sys_txt = _extract_system_text(body)
    if sys_txt:
        messages_out.append({"role": "system", "content": sys_txt})

    for msg in body.get("messages") or ():
        if not isinstance(msg, dict):
            continue
        role = str(msg.get("role") or "user")
        content = msg.get("content", "")
        if isinstance(content, str):
            messages_out.append({"role": role, "content": content})
            continue
        if not isinstance(content, list):
            continue

        if role == "assistant":
            text_parts: list[str] = []
            tool_calls: list[dict[str, Any]] = []
            for blk in content:
                if not isinstance(blk, dict):
                    continue
                btype = blk.get("type")
                if btype == "text" and blk.get("text"):
                    text_parts.append(str(blk["text"]))
                elif btype == "tool_use" and blk.get("name"):
                    tool_calls.append(
                        {
                            "id": str(blk.get("id") or f"call_{uuid.uuid4().hex[:16]}"),
                            "type": "function",
                            "function": {
                                "name": str(blk["name"]),
                                "arguments": json.dumps(blk.get("input") or {}, ensure_ascii=False),
                            },
                        }
                    )
            assistant_msg: dict[str, Any] = {"role": "assistant", "content": "\n".join(text_parts) if text_parts else ""}
            if tool_calls:
                assistant_msg["tool_calls"] = tool_calls
            messages_out.append(assistant_msg)
        else:
            user_parts: list[dict[str, Any]] = []
            tool_results: list[dict[str, Any]] = []
            for blk in content:
                if not isinstance(blk, dict):
                    continue
                btype = blk.get("type")
                if btype == "text" and blk.get("text"):
                    user_parts.append({"type": "text", "text": str(blk["text"])})
                elif btype == "image":
                    src = blk.get("source") if isinstance(blk.get("source"), dict) else {}
                    mtype = str(src.get("media_type") or "image/png")
                    b64 = str(src.get("data") or "")
                    if b64:
                        user_parts.append({"type": "image_url", "image_url": {"url": f"data:{mtype};base64,{b64}"}})
                elif btype == "tool_result":
                    raw_res = blk.get("content", "")
                    res_str = raw_res if isinstance(raw_res, str) else json.dumps(raw_res, ensure_ascii=False)
                    tool_results.append(
                        {
                            "role": "tool",
                            "tool_call_id": str(blk.get("tool_use_id") or ""),
                            "content": res_str,
                        }
                    )
            if tool_results:
                messages_out.extend(tool_results)
            if user_parts:
                if len(user_parts) == 1 and user_parts[0].get("type") == "text":
                    messages_out.append({"role": "user", "content": user_parts[0]["text"]})
                else:
                    messages_out.append({"role": "user", "content": user_parts})

    oa_body: dict[str, Any] = {
        "model": slug,
        "messages": messages_out,
        "stream": True,
        "max_tokens": int(body.get("max_tokens") or 4096),
    }
    raw_tools = body.get("tools") or ()
    oa_tools = [
        {
            "type": "function",
            "function": {
                "name": str(t["name"]),
                "description": str(t.get("description") or ""),
                "parameters": t.get("input_schema") or {"type": "object", "properties": {}},
            },
        }
        for t in raw_tools
        if isinstance(t, dict) and t.get("name")
    ]
    if oa_tools:
        oa_body["tools"] = oa_tools
    if not for_responses:
        effort = wire_effort(body, "chat")
        if effort:
            oa_body["reasoning_effort"] = effort
    return oa_body


_DASHSCOPE_HOSTS = {
    "dashscope.aliyuncs.com", "dashscope-intl.aliyuncs.com",
    "dashscope-us.aliyuncs.com", "cn-hongkong.dashscope.aliyuncs.com",
}


def _has_tool_turn(payload):
    return bool(payload.get("tools")) or any(msg.get("tool_calls") for msg in payload["messages"])


def _native_openai_chat(host, base):
    return host == "api.openai.com" or (host.endswith(".openai.azure.com") and base.endswith("/openai/v1"))


def _cloud_chat_payload(base, slug, body):
    payload = _build_openai_chat_payload(slug, body)
    host = urlsplit(base).hostname or ""
    openai = _native_openai_chat(host, base)
    if openai or host == "api.deepseek.com" or host in _DASHSCOPE_HOSTS:
        payload["stream_options"] = {"include_usage": True}
    if host == "api.deepseek.com":
        # DeepSeek requires replaying private reasoning for thinking-mode tool calls.
        # Keep tool turns and their continuations stateless instead.
        if _has_tool_turn(payload):
            if "reasoning_effort" in payload:
                raise ValueError("此渠道在工具回合中无法指定推理强度，请选择默认档位。")
            payload["thinking"] = {"type": "disabled"}
    elif openai:
        payload["max_completion_tokens"] = payload.pop("max_tokens")
    return payload


def _build_gemini_payload(body: dict[str, Any]) -> dict[str, Any]:
    contents: list[dict[str, Any]] = []
    tool_id_to_name: dict[str, str] = {}
    for msg in body.get("messages") or ():
        if not isinstance(msg, dict):
            continue
        role = "model" if msg.get("role") == "assistant" else "user"
        raw_c = msg.get("content", "")
        parts: list[dict[str, Any]] = []
        if isinstance(raw_c, str):
            if raw_c:
                parts.append({"text": raw_c})
        elif isinstance(raw_c, list):
            for blk in raw_c:
                if not isinstance(blk, dict):
                    continue
                btype = blk.get("type")
                if btype == "text" and blk.get("text"):
                    parts.append({"text": str(blk["text"])})
                elif btype == "image":
                    src = blk.get("source") if isinstance(blk.get("source"), dict) else {}
                    if src.get("data"):
                        parts.append(
                            {
                                "inlineData": {
                                    "mimeType": str(src.get("media_type") or "image/png"),
                                    "data": str(src["data"]),
                                }
                            }
                        )
                elif btype == "tool_use" and blk.get("name"):
                    tid = str(blk.get("id") or "")
                    tname = str(blk["name"])
                    if tid:
                        tool_id_to_name[tid] = tname
                    parts.append({"functionCall": {"name": tname, "args": blk.get("input") or {}}})
                elif btype == "tool_result":
                    tid = str(blk.get("tool_use_id") or "")
                    tname = tool_id_to_name.get(tid, "tool_result")
                    rc = blk.get("content", "")
                    parts.append(
                        {
                            "functionResponse": {
                                "name": tname,
                                "response": {"result": rc if isinstance(rc, str) else json.dumps(rc, ensure_ascii=False)},
                            }
                        }
                    )
        if parts:
            contents.append({"role": role, "parts": parts})

    payload: dict[str, Any] = {
        "contents": contents or [{"role": "user", "parts": [{"text": " "}]}],
        "generationConfig": {"maxOutputTokens": int(body.get("max_tokens") or 4096)},
    }
    sys_txt = _extract_system_text(body)
    if sys_txt:
        payload["systemInstruction"] = {"parts": [{"text": sys_txt}]}
    raw_tools = body.get("tools") or ()
    fn_decls = [
        {
            "name": str(t["name"]),
            "description": str(t.get("description") or ""),
            "parameters": t.get("input_schema") or {"type": "object", "properties": {}},
        }
        for t in raw_tools
        if isinstance(t, dict) and t.get("name")
    ]
    if fn_decls:
        payload["tools"] = [{"functionDeclarations": fn_decls}]
    return payload


class _UpstreamBudgetOrStatusError(RuntimeError):
    def __init__(self, status: int, message: str):
        super().__init__(message)
        self.status = status


class _ModelReply:
    """Normalize provider frames, keeping exactly one text or thinking block open."""

    def __init__(self, model, send, *, expose_thinking=True):
        self.model = model
        self.send = send
        self.expose_thinking = expose_thinking
        self.usage = {}
        self.tools = {}
        self.tool_count = 0
        self.native_start = {}
        self.message_id = None
        self.reason = ""
        self.thinking = ""
        self.kind = None
        self.index = 0
        self.started = False

    def emit(self, event, **data):
        self.send(_sse_bytes(event, {"type": event, **data}))

    def close_block(self):
        if self.kind:
            self.emit("content_block_stop", index=self.index)
            self.index += 1
            self.kind = None

    def start(self, kind, **fields):
        if not self.started:
            usage = self._messages_usage()
            usage.pop("output_tokens", None)
            self.emit("message_start", message={
                "id": self.message_id or "msg_" + uuid.uuid4().hex[:24], "role": "assistant", "model": self.model,
                "stream_mode": "live", "content": [], "usage": usage,
            })
            self.started = True
        self.close_block()
        self.kind = kind
        self.emit("content_block_start", index=self.index, content_block={"type": kind, **fields})

    def append(self, kind, value):
        if not isinstance(value, str) or not value:
            return
        if self.kind != kind:
            self.start(kind, **{kind: ""})
        if kind == "thinking" and len(self.thinking) < 1200:
            self.thinking += value[:1200 - len(self.thinking)]
        self.emit("content_block_delta", index=self.index, delta={"type": kind + "_delta", kind: value})

    @property
    def cache(self):
        return self.usage.get("cache_read_input_tokens")

    def _messages_usage(self):
        # The workbench uses total prompt tokens. The Messages wire format partitions them.
        usage = self.usage.copy()
        if "input_tokens" in usage:
            usage["input_tokens"] -= usage.get("cache_read_input_tokens", 0) + usage.get("cache_creation_input_tokens", 0)
        return usage

    def tokens(self, incoming, outgoing, *, cached=None, estimated=False):
        for key, value in (("input_tokens", incoming), ("output_tokens", outgoing),
                           ("cache_read_input_tokens", cached)):
            if type(value) is int and value >= 0:
                self.usage[key] = value
        if self.cache is not None and self.cache > self.usage.get("input_tokens", self.cache):
            self.usage.pop("cache_read_input_tokens")
        if estimated is not False:
            self.usage["estimated"] = True

    def gemini(self, frame):
        usage = frame.get("usageMetadata") or {}
        output = usage.get("candidatesTokenCount")
        thoughts = usage.get("thoughtsTokenCount")
        if type(output) is int and output >= 0 and type(thoughts) is int and thoughts >= 0:
            output += thoughts
        self.tokens(usage.get("promptTokenCount"), output, cached=usage.get("cachedContentTokenCount"),
                    estimated=usage.get("estimated", False))
        candidates = frame.get("candidates")
        if not candidates:
            return
        item = candidates[0]
        self.reason = item.get("finishReason") or self.reason
        for part in (item.get("content") or {}).get("parts") or ():
            self.append("thinking" if part.get("thought") is True else "text", part.get("text"))
            call = part.get("functionCall")
            if call:
                self.tools[len(self.tools)] = {"name": call.get("name"), "arguments": call.get("args", {})}

    def openai(self, frame):
        usage = frame.get("usage") or {}
        details = usage.get("prompt_tokens_details")
        cached = details.get("cached_tokens") if isinstance(details, dict) else None
        self.tokens(usage.get("prompt_tokens"), usage.get("completion_tokens"),
                    cached=usage.get("prompt_cache_hit_tokens") if cached is None else cached,
                    estimated=usage.get("estimated", False))
        choices = frame.get("choices")
        if not choices:
            return
        item = choices[0]
        if item.get("finish_reason") == "content_filter":
            raise ValueError("上游模型已中止内容生成")
        self.reason = item.get("finish_reason") or self.reason
        delta = item.get("delta") or item.get("message") or {}
        if self.expose_thinking:
            self.append("thinking", delta.get("reasoning_content"))
        self.append("text", delta.get("content"))
        for pos, call in enumerate(delta.get("tool_calls") or ()):
            index = call.get("index", pos)
            if type(index) is not int or index < 0:
                raise ValueError("模型工具调用序号无效")
            slot = self.tools.setdefault(index, {"name": "", "fragments": []})
            if call.get("id"):
                slot["id"] = call["id"]
            fn = call.get("function") or {}
            slot["name"] += fn.get("name") or ""
            if fn.get("arguments") is not None:
                if not isinstance(fn["arguments"], str):
                    raise ValueError("模型工具参数片段无效")
                slot["fragments"].append(fn["arguments"])

    def tool(self, name, args, identifier=None):
        if not isinstance(name, str) or not name.strip() or not isinstance(args, dict):
            raise ValueError("模型工具调用参数无效")
        self.start("tool_use", id=identifier or "toolu_" + uuid.uuid4().hex[:20], name=name, input={})
        self.emit("content_block_delta", index=self.index,
                  delta={"type": "input_json_delta", "partial_json": json.dumps(args, ensure_ascii=False)})
        self.close_block()
        self.tool_count += 1

    def finish(self, complete):
        if not (complete or self.reason) or not (self.started or self.tools):
            raise ValueError("模型响应不完整，请检查渠道连接后重试")
        self.close_block()
        for index in sorted(self.tools):
            tool = self.tools[index]
            args = tool.get("arguments")
            if "fragments" in tool:
                args = strict_loads("".join(tool["fragments"]).strip() or "{}")
            self.tool(tool["name"], args, tool.get("id"))
        reason = "max_tokens" if self.reason in ("MAX_TOKENS", "length", "max_tokens") else "end_turn"
        self.emit("message_delta", delta={"stop_reason": "tool_use" if self.tool_count else reason},
                  usage=self._messages_usage())
        self.emit("message_stop")

    def anthropic_document(self, doc):
        self.message_id = doc.get("id")
        self.usage = message_usage(doc)
        self.reason = doc.get("stop_reason")
        for block in doc.get("content") or ():
            kind = block.get("type")
            if kind in ("text", "thinking"):
                self.append(kind, block.get(kind))
                self.close_block()
            elif kind == "tool_use":
                self.tool(block.get("name"), block.get("input", {}), block.get("id"))

    def anthropic_event(self, frame, event):
        kind = frame.get("type") or event
        if not isinstance(kind, str) or not re.fullmatch(r"[a-zA-Z0-9_-]+", kind) or kind == "error":
            raise ValueError("模型返回无效事件")
        if kind == "message_start":
            message = frame["message"]
            message["model"] = self.model
            self.native_start = message
            self.started = True
        elif not self.started and kind != "ping":
            raise ValueError("模型响应缺少起始事件")
        elif kind == "content_block_start" and frame["content_block"].get("type") == "tool_use":
            self.tool_count += 1
        elif kind == "content_block_delta" and len(self.thinking) < 1200:
            self.thinking += str(frame["delta"].get("thinking") or "")[:1200 - len(self.thinking)]
        elif kind == "message_delta":
            self.usage = message_usage(self.native_start, frame)
        self.send(_sse_bytes(kind, frame))
        return kind == "message_stop"


def _model_frame(data):
    frame = strict_loads(data)
    if not isinstance(frame, dict) or "error" in frame:
        raise ValueError("上游模型返回错误或未知数据")
    return frame


def _read_model_document(resp, is_cancelled):
    if is_cancelled():
        raise ConnectionAbortedError("downstream client disconnected")
    limit = 8 * 1024 * 1024
    bulk = resp.read(limit + 1)
    if len(bulk) > limit:
        raise ValueError("模型响应超出大小上限")
    return _model_frame(bulk)


class _ResponseModelMismatch(ValueError):
    pass


def _filter_annotation(frame):
    # Azure can interleave metadata-only frames with a blank model, including
    # after content. Never skip a content, tool, error or terminal event.
    if frame.get("model") != "":
        return False
    choices = frame.get("choices")
    if choices == []:
        return "prompt_filter_results" in frame or "prompt_annotations" in frame
    fields = {"index", "finish_reason", "content_filter_results", "content_filter_offsets"}
    return bool(choices) and all("content_filter_results" in item and not item.get("finish_reason")
                                 and set(item) <= fields for item in choices)


def _verify_reply_model(frame, protocol, expected_slug):
    from .cc_responses import _verify_model

    try:
        _verify_model(frame, expected_slug)
    except ValueError as exc:
        if protocol != "openai_compatible":
            raise
        raise _ResponseModelMismatch(
            "上游返回的模型与所选模型不匹配，请核对云平台部署详情，必要时填写「部署名=返回模型 ID」。"
        ) from exc
    if protocol == "anthropic_compatible" and isinstance(frame.get("message"), dict):
        _verify_model(frame["message"], expected_slug)
    if protocol == "gemini" and "modelVersion" in frame:
        slug = "models/" + expected_slug.removeprefix("models/")
        _verify_model({"model": frame["modelVersion"]}, slug)


def _read_model_reply(resp, reply, protocol, is_cancelled, *, expected_slug=None):
    if protocol == "openai_responses":
        from .cc_responses import read_reply
        return read_reply(resp, reply, is_cancelled, expected_slug)
    native = protocol == "anthropic_compatible"
    forward = reply.gemini if protocol == "gemini" else reply.openai

    def consume(frame, event=None):
        if protocol == "openai_compatible" and _filter_annotation(frame):
            return
        if expected_slug:
            _verify_reply_model(frame, protocol, expected_slug)
        if native:
            if event is None:
                return reply.anthropic_document(frame)
            return reply.anthropic_event(frame, event)
        forward(frame)

    ctype = (resp.getheader("Content-Type") or "").lower()
    if "application/json" in ctype and "text/event-stream" not in ctype:
        doc = _read_model_document(resp, is_cancelled)
        consume(doc)
        reply.finish(True)
        return

    _read_stream_events(resp, reply, is_cancelled, native, consume)


def _read_stream_events(resp, reply, is_cancelled, native, consume):
    event = ""
    for raw_line in _iter_sse_lines(resp, is_cancelled):
        line = raw_line.strip()
        if line.startswith("event:"):
            event = line[6:].strip()
            continue
        if not line.startswith("data:"):
            continue
        data = line[5:].strip()
        if not data:
            continue
        if data == "[DONE]":
            if native:
                break
            reply.finish(True)
            return
        frame = _model_frame(data)
        if consume(frame, event):
            return
        event = ""
    if native:
        raise ValueError("模型响应缺少结束事件")
    reply.finish(False)


def _response_model(provider, slug, model=None):
    if provider.get("protocol") not in _OPENAI_PROTOCOLS:
        return slug
    if model is None:
        model = next((m for m in provider.get("models") or ()
                      if isinstance(m, dict) and m.get("slug") == slug), {})
    return _text_field(model, "responseModel") or slug


def _route_digest(provider, slug, model=None):
    # Bind the destination, never credentials, budget counters or display preferences.
    endpoint = str(provider.get("baseUrl") or "").strip().rstrip("/")
    identity = [provider["id"], slug, provider.get("protocol") or "ollama", endpoint]
    expected = _response_model(provider, slug, model)
    if expected != slug:
        identity.append(expected)
    return hashlib.sha256(json.dumps(identity, separators=(",", ":")).encode()).hexdigest()


class ProviderHub:
    """Self-contained multi-protocol model gateway, native SQLite budget ledger, and optional local proxy adapter."""

    def __init__(
        self,
        *,
        credentials_dir: Path | str | None = None,
        cc_home: Path | str | None = None,
    ):
        self._lock = RLock()
        self.credentials_dir = Path(credentials_dir).resolve() if credentials_dir else default_credentials_dir()
        self._cc_home = Path(cc_home).resolve() if cc_home else None

    @property
    def providers_file(self) -> Path:
        return self.credentials_dir / "providers.json"

    @property
    def usage_db_file(self) -> Path:
        return self.credentials_dir / "gateway_usage.sqlite3"

    def _open_usage_db(self, *, write: bool = False):
        _ensure_private_dir(self.credentials_dir)
        db_path = self.usage_db_file
        if not write and not db_path.is_file():
            return None
        conn = sqlite3.connect(str(db_path), timeout=3.0)
        conn.row_factory = sqlite3.Row
        if write:
            conn.execute("PRAGMA journal_mode=WAL")
            conn.execute(
                """
                CREATE TABLE IF NOT EXISTS gateway_usage_daily_rollups (
                    date TEXT NOT NULL,
                    provider_id TEXT NOT NULL,
                    model TEXT NOT NULL,
                    request_count INTEGER NOT NULL DEFAULT 0,
                    input_tokens INTEGER NOT NULL DEFAULT 0,
                    output_tokens INTEGER NOT NULL DEFAULT 0,
                    cache_read_tokens INTEGER NOT NULL DEFAULT 0,
                    total_cost_usd REAL NOT NULL DEFAULT 0.0,
                    PRIMARY KEY (date, provider_id, model)
                )
                """
            )
            provider_usage.ensure_schema(conn)
            try:
                os.chmod(db_path, 0o600)
            except OSError:
                pass
        return closing(conn)

    @staticmethod
    def _price(provider, slug, **tokens):
        return estimate_round_cost_usd(
            protocol=str(provider.get("protocol") or "openai_compatible"),
            slug=_response_model(provider, slug),
            cost_multiplier=_safe_pos_float(provider.get("costMultiplier"), 1.0),
            input_price_per_m=_safe_opt_float(provider.get("inputPricePerM")),
            output_price_per_m=_safe_opt_float(provider.get("outputPricePerM")), **tokens,
        )

    def _reserve_attempt(self, provider, slug, payload):
        request_id = uuid.uuid4().hex
        daily = _safe_opt_float(provider.get("limitDailyUsd"))
        monthly = _safe_opt_float(provider.get("limitMonthlyUsd"))
        hold = 0.0
        if daily or monthly:
            hold = provider_usage.quote(payload, lambda **counts: self._price(provider, slug, **counts))
        try:
            with self._open_usage_db(write=True) as db:
                provider_usage.reserve(db, request_id, provider["id"], slug, daily, monthly, hold)
        except (sqlite3.Error, OSError) as exc:
            raise provider_usage.BudgetBlocked("用量账本暂时不可用，已暂停发送，请稍后重试。") from exc
        return request_id

    def record_provider_usage(
        self, *, provider, slug, input_tokens, output_tokens, cache_read_tokens=0,
        estimated=False, request_id=None,
    ) -> float | None:
        cost = self._price(provider, slug, input_tokens=input_tokens, output_tokens=output_tokens,
                           cache_read_tokens=cache_read_tokens)
        counts = (input_tokens, output_tokens, cache_read_tokens)
        measured = tuple(0 if estimated else max(0, int(v or 0)) for v in counts)
        pricing = "unknown" if cost is None else "estimated" if cost else "free"
        with self._open_usage_db(write=True) as db:
            return provider_usage.settle(db, request_id or uuid.uuid4().hex, provider.get("id") or "direct",
                                         slug, measured, cost, pricing)

    def _query_native_rollups(self) -> dict[str, Any]:
        now_utc = datetime.now(timezone.utc)
        today_str = now_utc.strftime("%Y-%m-%d")
        month_prefix = today_str[:7]
        cutoff_30d = min((now_utc - timedelta(days=30)).strftime("%Y-%m-%d"), f"{month_prefix}-01")
        today_totals = {"requests": 0, "inputTokens": 0, "outputTokens": 0, "cacheReadTokens": 0, "totalTokens": 0, "costUsd": 0.0}
        month_totals = {"requests": 0, "inputTokens": 0, "outputTokens": 0, "cacheReadTokens": 0, "totalTokens": 0, "costUsd": 0.0}
        by_provider: dict[str, dict[str, Any]] = {}
        by_model: dict[str, dict[str, Any]] = {}

        with self._lock:
            ctx = self._open_usage_db(write=False)
            if ctx is None:
                return {"today": today_totals, "month": month_totals, "byProvider": by_provider, "byModel": by_model}
            try:
                with ctx as db:
                    rows = provider_usage.summary_rows(db, cutoff_30d)
            except sqlite3.DatabaseError:
                rows = []

        for r in rows:
            d_str = str(r["date"] or "")
            pid = str(r["provider_id"] or "")
            m_name = str(r["model"] or "unknown")
            reqs = max(0, int(r["request_count"] or 0))
            in_t = max(0, int(r["input_tokens"] or 0))
            out_t = max(0, int(r["output_tokens"] or 0))
            cache_t = max(0, int(r["cache_read_tokens"] or 0))
            tot_t = in_t + out_t
            cost = max(0.0, float(r["total_cost_usd"] or 0.0))
            is_today = d_str == today_str
            is_month = d_str.startswith(month_prefix)

            if is_today:
                today_totals["requests"] += reqs
                today_totals["inputTokens"] += in_t
                today_totals["outputTokens"] += out_t
                today_totals["cacheReadTokens"] += cache_t
                today_totals["totalTokens"] += tot_t
                today_totals["costUsd"] += cost
            if is_month:
                month_totals["requests"] += reqs
                month_totals["inputTokens"] += in_t
                month_totals["outputTokens"] += out_t
                month_totals["cacheReadTokens"] += cache_t
                month_totals["totalTokens"] += tot_t
                month_totals["costUsd"] += cost

            p_agg = by_provider.setdefault(
                pid,
                {"todayRequests": 0, "todayTokens": 0, "todayCostUsd": 0.0, "monthRequests": 0, "monthTokens": 0, "monthCostUsd": 0.0},
            )
            if is_today:
                p_agg["todayRequests"] += reqs
                p_agg["todayTokens"] += tot_t
                p_agg["todayCostUsd"] += cost
            if is_month:
                p_agg["monthRequests"] += reqs
                p_agg["monthTokens"] += tot_t
                p_agg["monthCostUsd"] += cost

            if is_month:
                m_slot = by_model.setdefault(
                    f"{pid}::{m_name}",
                    {
                        "model": m_name,
                        "appType": "direct",
                        "providerId": pid,
                        "todayRequests": 0,
                        "todayTokens": 0,
                        "todayCostUsd": 0.0,
                        "monthRequests": 0,
                        "monthTokens": 0,
                        "monthCostUsd": 0.0,
                    },
                )
                if is_today:
                    m_slot["todayRequests"] += reqs
                    m_slot["todayTokens"] += tot_t
                    m_slot["todayCostUsd"] += cost
                m_slot["monthRequests"] += reqs
                m_slot["monthTokens"] += tot_t
                m_slot["monthCostUsd"] += cost
                provider_usage.add_cost_details(r, month_totals, p_agg, m_slot, "month")
                if is_today:
                    provider_usage.add_cost_details(r, today_totals, p_agg, m_slot, "today")

        return {"today": today_totals, "month": month_totals, "byProvider": by_provider, "byModel": by_model}

    def _load_store(self, *, for_update=False) -> dict[str, Any]:
        p = self.providers_file
        empty = {"version": 3, "localProxy": {}, "providers": []}
        try:
            try:
                p.lstat()
            except FileNotFoundError:
                return empty
            if not p.is_file() or (for_update and p.is_symlink()):
                raise ValueError()
            doc = strict_loads(p.read_text(encoding="utf-8"))
            if isinstance(doc, dict):
                raw_provs = doc.get("providers") if isinstance(doc.get("providers"), list) else []
                clean_provs = [
                    item
                    for item in raw_provs
                    if isinstance(item, dict) and str(item.get("protocol") or "") in SUPPORTED_PROTOCOLS
                ]
                proxy_cfg = doc.get("localProxy") if isinstance(doc.get("localProxy"), dict) else (
                    doc.get("ccSwitch") if isinstance(doc.get("ccSwitch"), dict) else {}
                )
                if for_update:
                    if (not isinstance(doc.get("providers", []), list) or len(raw_provs) != len(clean_provs)
                            or any(doc.get(k, proxy_cfg) != proxy_cfg for k in ("localProxy", "ccSwitch"))):
                        raise ValueError()
                    return {**doc, "localProxy": dict(proxy_cfg), "providers": clean_provs}
                return {"version": 3, "localProxy": dict(proxy_cfg), "providers": clean_provs}
        except (OSError, ValueError):
            pass
        if for_update:
            raise DomainError("provider_store_invalid", "现有模型配置无法完整读取，已停止保存。请检查文件格式和访问权限。", http_status=409)
        return empty

    def _save_store(self, providers: list[dict[str, Any]], local_proxy_cfg: dict[str, Any] | None = None) -> None:
        cur = self._load_store(for_update=True)
        proxy_val = dict(local_proxy_cfg if local_proxy_cfg is not None else cur.get("localProxy") or {})
        _atomic_write_private_json(
            self.providers_file,
            {
                **cur,
                "version": 3,
                "updatedAt": _utc_now_iso(),
                "localProxy": proxy_val,
                "ccSwitch": proxy_val,
                "providers": providers,
            },
        )

    def cc_switch_override(self) -> dict[str, Any]:
        with self._lock:
            return dict(self._load_store().get("localProxy") or {})

    def configure_local_proxy(self, fields: dict[str, Any]) -> dict[str, Any]:
        """Save or reset optional local loopback aggregator proxy URL/port/contract key (stored 0600, masked on read)."""
        if not isinstance(fields, dict):
            raise DomainError("invalid_payload", "本机聚合网关配置参数无效。", http_status=400)
        with self._lock:
            store = self._load_store(for_update=True)
            previous = store["localProxy"]
            if "nativeCodex" in fields:
                if len(fields) != 1 or not isinstance(fields["nativeCodex"], bool):
                    raise DomainError("invalid_payload", "请单独设置本机 Codex 开关。", http_status=400)
                if fields["nativeCodex"] and os.environ.get("SCIAUTO_CONTAINER_MODE") == "1":
                    raise DomainError("host_required", "请先配对宿主机，在宿主机 Codex 登录 ChatGPT。", http_status=409)
                updated = {**previous, "nativeCodex": fields["nativeCodex"]}
            else:
                updated = {} if fields.get("reset") is True else _proxy_settings(previous, fields, self._cc_home)
                if "nativeCodex" in previous:
                    updated["nativeCodex"] = previous["nativeCodex"]
            self._save_store(store["providers"], updated)
        gw = self.gateway_status(live_probe=True)
        return {"ok": True, "gateway": gw, "ccSwitch": gw}

    # Backward-compatible method alias
    configure_ccswitch = configure_local_proxy

    def _proxy_status(self, override, *, live_probe=False):
        from . import cc_routes

        # The picker and dispatch use the same live aggregation catalogue.
        channels = []
        enabled = override.get("enabled", True) is not False
        issues = []
        home = cc_switch_client.resolve_cc_switch_home(self._cc_home)
        apps = cc_switch_client.live_apps(home) if enabled else {}
        try:
            url = cc_switch_client.normalize_proxy_url(str(override.get("baseUrl") or ""))
            conn = cc_switch_client.resolve_cc_switch_connection(cc_home=self._cc_home, override=override, apps=apps)
            catalogue = cc_routes.discover(conn, refresh=live_probe)
            status, rows = catalogue.status if enabled else "disabled", catalogue.rows
            issues = catalogue.issues
            channels = catalogue.channels
            issues.extend(cc_switch_client.empty_catalogue_issues(home, conn, channels))
        except ValueError:
            url, status, rows, conn = "", "invalid_url", [], None
        snapshot = cc_switch_client.traffic_snapshot(home, conn, apps=apps)
        if status == "not_found" and conn is None and snapshot["configured"]:
            status = "inactive" if cc_profiles.active_apps(apps) else "aggregation_required"
        if status == "ready":
            snapshot["stackEnabled"] = True
        models = [{"id": r["id"], "label": r["display_name"]} for r in rows]
        custom_key = str(override.get("apiKey") or "").strip()
        sources = (conn, *conn.peers) if conn else ()
        profile = override.get("apiKeyProfile")
        bound = any(c.api_key == custom_key and (not profile or c.profile == profile) for c in sources)
        if enabled and custom_key and not bound:
            issues.append("代理密钥未绑定当前渠道或地址，请核对后重新填写。")
        snapshot.update(
            running=status in {"ready", "empty"}, customBaseUrl=url,
            customKeyMasked=mask_api_key(custom_key) if not enabled or bound else "",
            apiKeyProfile=profile or "", localProxyChannels=channels,
            localProxyDefaultPort=cc_switch_client.DEFAULT_CC_SWITCH_PORT,
            localProxyProfiles=[{"id": k, "label": v.label} for k, v in cc_profiles.PROFILES.items()],
            localProxyStatus=status, localProxyEnabled=enabled,
            localProxySource=snapshot["source"], localProxyUrl=url if not enabled else snapshot["baseUrl"],
            localProxyModelCount=len(models), localProxyModels=models, localProxyIssues=issues,
        )
        return snapshot, [dict(model, description=row["description"]) for model, row in zip(models, rows)]

    def gateway_status(self, *, live_probe: bool = False, include_proxy: bool = True) -> dict[str, Any]:
        from . import cc_native

        native = {}
        if include_proxy:
            proxy_snap, proxy_models = self._proxy_status(self.cc_switch_override(), live_probe=live_probe)
            native, _ = cc_native.discover(self)
            proxy_snap["nativeCodex"] = native
        else:
            # A paired desktop can still have independent providers inside the container.
            proxy_snap, proxy_models = {"localProxySource": "none", "listenPort": 0}, []

        with self._lock:
            direct_provs = [dict(p) for p in self._load_store()["providers"] if isinstance(p, dict)]
        native_roll = self._query_native_rollups()
        prov_usage = native_roll["byProvider"]

        merged_providers: list[dict[str, Any]] = list(proxy_snap.get("providers") or [])
        direct_models_out: list[dict[str, str]] = []
        direct_daily_lim = 0.0
        has_direct_daily = False
        direct_monthly_lim = 0.0
        has_direct_monthly = False

        for dp in sorted(direct_provs, key=lambda x: (int(x.get("priority") or 100), str(x.get("name") or ""))):
            pid = str(dp.get("id") or "")
            pname = str(dp.get("name") or pid)
            enabled = bool(dp.get("enabled", True))
            in_fo = bool(dp.get("inFailoverQueue", True))
            d_lim = _safe_opt_float(dp.get("limitDailyUsd"))
            m_lim = _safe_opt_float(dp.get("limitMonthlyUsd"))
            u_row = prov_usage.get(pid) or {}
            t_cost = round(float(u_row.get("todayCostUsd") or 0.0), 9)
            m_cost = round(float(u_row.get("monthCostUsd") or 0.0), 9)
            d_pct = round(min(999.9, t_cost * 100.0 / d_lim), 1) if d_lim else None
            m_pct = round(min(999.9, m_cost * 100.0 / m_lim), 1) if m_lim else None
            worst_pct = max([x for x in (d_pct, m_pct) if x is not None], default=None)
            merged_providers.append(
                {
                    "id": pid,
                    "appType": str(dp.get("protocol") or "direct"),
                    "name": pname,
                    "isCurrent": enabled,
                    "inFailoverQueue": in_fo,
                    "inActiveStack": enabled,
                    "costMultiplier": _safe_pos_float(dp.get("costMultiplier"), 1.0),
                    "limitDailyUsd": d_lim,
                    "limitMonthlyUsd": m_lim,
                    "providerType": str(dp.get("protocol") or "direct"),
                    **provider_usage.cost_details(u_row),
                    "todayRequests": int(u_row.get("todayRequests") or 0),
                    "todayTokens": int(u_row.get("todayTokens") or 0),
                    "todayCostUsd": t_cost,
                    "monthRequests": int(u_row.get("monthRequests") or 0),
                    "monthTokens": int(u_row.get("monthTokens") or 0),
                    "monthCostUsd": m_cost,
                    "dailyUtilizationPct": d_pct,
                    "monthlyUtilizationPct": m_pct,
                    "budgetState": cc_switch_client.budget_state(worst_pct),
                }
            )
            if enabled:
                if d_lim:
                    direct_daily_lim += d_lim
                    has_direct_daily = True
                if m_lim:
                    direct_monthly_lim += m_lim
                    has_direct_monthly = True
                for m in _normalize_model_entries(dp.get("models") or []):
                    direct_models_out.append(
                        {"id": f"hub-{pid}--{m['slug']}", "label": m["label"], "description": pname}
                    )

        p_today = dict(proxy_snap.get("today") or {})
        p_month = dict(proxy_snap.get("month") or {})
        n_today = native_roll["today"]
        n_month = native_roll["month"]

        comb_today_cost = round(float(p_today.get("costUsd") or 0.0) + float(n_today["costUsd"]), 9)
        comb_month_cost = round(float(p_month.get("costUsd") or 0.0) + float(n_month["costUsd"]), 9)

        comb_daily_lim = (
            round(float(p_today.get("limitUsd") or 0.0) + direct_daily_lim, 4)
            if (p_today.get("limitUsd") is not None or has_direct_daily)
            else None
        )
        comb_monthly_lim = (
            round(float(p_month.get("limitUsd") or 0.0) + direct_monthly_lim, 4)
            if (p_month.get("limitUsd") is not None or has_direct_monthly)
            else None
        )

        today_merged = {
            **provider_usage.merged_details(p_today, n_today),
            "requests": int(p_today.get("requests") or 0) + int(n_today["requests"]),
            "inputTokens": int(p_today.get("inputTokens") or 0) + int(n_today["inputTokens"]),
            "outputTokens": int(p_today.get("outputTokens") or 0) + int(n_today["outputTokens"]),
            "cacheReadTokens": int(p_today.get("cacheReadTokens") or 0) + int(n_today["cacheReadTokens"]),
            "totalTokens": int(p_today.get("totalTokens") or 0) + int(n_today["totalTokens"]),
            "costUsd": comb_today_cost,
            "limitUsd": comb_daily_lim,
            "utilizationPct": round(min(999.9, comb_today_cost * 100.0 / comb_daily_lim), 1)
            if (comb_daily_lim and comb_daily_lim > 0)
            else None,
        }
        month_merged = {
            **provider_usage.merged_details(p_month, n_month),
            "requests": int(p_month.get("requests") or 0) + int(n_month["requests"]),
            "inputTokens": int(p_month.get("inputTokens") or 0) + int(n_month["inputTokens"]),
            "outputTokens": int(p_month.get("outputTokens") or 0) + int(n_month["outputTokens"]),
            "cacheReadTokens": int(p_month.get("cacheReadTokens") or 0) + int(n_month["cacheReadTokens"]),
            "totalTokens": int(p_month.get("totalTokens") or 0) + int(n_month["totalTokens"]),
            "costUsd": comb_month_cost,
            "limitUsd": comb_monthly_lim,
            "utilizationPct": round(min(999.9, comb_month_cost * 100.0 / comb_monthly_lim), 1)
            if (comb_monthly_lim and comb_monthly_lim > 0)
            else None,
        }

        prov_name_map = {str(dp.get("id") or ""): str(dp.get("name") or dp.get("id") or "") for dp in direct_provs}
        native_top = [
            {
                **m,
                "providerName": prov_name_map.get(m["providerId"], m["providerId"]),
                "todayCostUsd": round(m["todayCostUsd"], 9),
                "monthCostUsd": round(m["monthCostUsd"], 9),
            }
            for m in native_roll["byModel"].values()
        ]
        top_models = sorted(
            [*(proxy_snap.get("topModels") or []), *native_top],
            key=lambda x: (-float(x.get("todayCostUsd") or 0.0), -float(x.get("monthCostUsd") or 0.0), -int(x.get("monthTokens") or 0)),
        )[:24]

        proxy_configured = bool(proxy_snap.get("configured") or proxy_snap["localProxySource"] != "none")
        proxy_running = bool(proxy_snap.get("running"))
        has_enabled_direct = any(bool(dp.get("enabled", True)) for dp in direct_provs)
        all_models = [*proxy_models, *direct_models_out, *native.get("models", ())]
        if proxy_running and (has_enabled_direct or native.get("models")):
            gw_mode = "hybrid"
        elif proxy_running:
            gw_mode = str(proxy_snap.get("mode") or "proxy")
        elif has_enabled_direct or native_top or native.get("models"):
            gw_mode = "standalone"
        elif proxy_configured or native.get("enabled"):
            gw_mode = str(proxy_snap.get("mode") or "offline")
        else:
            gw_mode = "unconfigured"

        return {
            **proxy_snap,
            "configured": bool(proxy_configured or has_enabled_direct or native_top or native.get("enabled")),
            "installed": True,
            "executable": "sciauto-gateway",
            "localProxyDetected": proxy_configured,
            "localProxyRunning": proxy_running,
            "running": bool(proxy_running or has_enabled_direct or native.get("models")),
            "mode": gw_mode,
            "today": today_merged,
            "month": month_merged,
            "providers": merged_providers,
            "topModels": top_models,
            "modelCount": len(all_models),
            "models": all_models,
            "observedAtMs": int(time.time() * 1000),
        }

    # Backward-compatible alias
    cc_switch_status = gateway_status

    def _public_provider_view(self, record: dict[str, Any], usage_row: dict[str, Any] | None = None) -> dict[str, Any]:
        api_key = str(record.get("apiKey") or "")
        models = _normalize_model_entries(record.get("models") or [])
        proto = str(record.get("protocol") or "ollama")
        d_lim = _safe_opt_float(record.get("limitDailyUsd"))
        m_lim = _safe_opt_float(record.get("limitMonthlyUsd"))
        u = usage_row or {}
        t_cost = round(float(u.get("todayCostUsd") or 0.0), 9)
        m_cost = round(float(u.get("monthCostUsd") or 0.0), 9)
        d_pct = round(min(999.9, t_cost * 100.0 / d_lim), 1) if d_lim else None
        m_pct = round(min(999.9, m_cost * 100.0 / m_lim), 1) if m_lim else None
        worst_pct = max([x for x in (d_pct, m_pct) if x is not None], default=None)
        return {
            "id": str(record.get("id") or ""),
            "name": str(record.get("name") or ""),
            "protocol": proto,
            "protocolLabel": PROTOCOL_LABELS.get(proto, proto),
            "baseUrl": str(record.get("baseUrl") or ""),
            "hasApiKey": bool(api_key),
            "apiKeyMasked": mask_api_key(api_key),
            "maskedKey": mask_api_key(api_key),
            "enabled": bool(record.get("enabled", True)),
            "limitDailyUsd": d_lim,
            "limitMonthlyUsd": m_lim,
            "costMultiplier": _safe_pos_float(record.get("costMultiplier"), 1.0),
            **provider_usage.cost_details(u),
            "inputPricePerM": _safe_opt_float(record.get("inputPricePerM")),
            "outputPricePerM": _safe_opt_float(record.get("outputPricePerM")),
            "priority": int(record.get("priority") if record.get("priority") is not None else 100),
            "inFailoverQueue": bool(record.get("inFailoverQueue", True)),
            "todayCostUsd": t_cost,
            "monthCostUsd": m_cost,
            "dailyUtilizationPct": d_pct,
            "monthlyUtilizationPct": m_pct,
            "budgetState": cc_switch_client.budget_state(worst_pct),
            "models": models,
            "modelCount": len(models),
            "verifiedAt": str(record.get("verifiedAt") or ""),
        }

    def _probe_key(self, fields, base_url, protocol):
        pid = _text_field(fields, "id")
        existing = None
        if pid and not _text_field(fields, "apiKey"):
            existing = next((p for p in self._load_store()["providers"] if p.get("id") == pid), None)
        return _provider_key(fields, existing, base_url, protocol)

    def probe_provider(self, fields: dict[str, Any]) -> dict[str, Any]:
        if not isinstance(fields, dict):
            raise DomainError("invalid_payload", "探测请求格式无效。", http_status=400)
        protocol = str(fields.get("protocol") or "ollama").strip().lower()
        base_url = validate_provider_url(str(fields.get("baseUrl") or ""), protocol=protocol)
        _ensure_not_bare_external_paid_relay(str(fields.get("name") or ""), str(fields.get("id") or ""))
        if protocol == dsh_channel.PROTOCOL:
            dsh_channel.require()
        key = self._probe_key(fields, base_url, protocol)
        manual = _normalize_model_entries(fields.get("models"), protocol=protocol)
        try:
            source, rows = _probe_listing(resolve_outbound_url(base_url), protocol, key, bool(manual))
        except (OSError, http.client.HTTPException) as exc:
            raise DomainError("probe_unreachable", "无法连接到模型服务端点，请检查网络和服务状态。", http_status=502) from exc
        manual_ids = {m["slug"] for m in manual}
        merged_by_slug = {m["slug"]: m for m in _probe_models(source, rows or [], manual_ids)}
        for m in manual:
            entry = merged_by_slug.setdefault(m["slug"], m)
            if m.get("responseModel"):
                entry.update(m)
        final_models = list(merged_by_slug.values())
        if not final_models:
            raise DomainError("empty_models", "端点连通但未返回可用模型，请手动补充至少一个模型标识。", http_status=400)
        return {
            "ok": True,
            "protocol": protocol,
            "baseUrl": base_url,
            "modelCount": len(final_models),
            "models": final_models,
            **({"manualOnly": True} if not rows else {}),
        }

    def save_provider(self, fields: dict[str, Any]) -> dict[str, Any]:
        if not isinstance(fields, dict):
            raise DomainError("invalid_payload", "模型服务配置格式无效。", http_status=400)
        _validate_cost_fields(fields)
        protocol = str(fields.get("protocol") or "ollama").strip().lower()
        name = str(fields.get("name") or PROTOCOL_LABELS.get(protocol, "自定义模型渠道")).strip()[:80]
        raw_id = str(fields.get("id") or "").strip()
        _ensure_not_bare_external_paid_relay(name, raw_id)
        base_url = validate_provider_url(str(fields.get("baseUrl") or ""), protocol=protocol)
        models_norm = _normalize_model_entries(fields.get("models"), protocol=protocol)
        if protocol == dsh_channel.PROTOCOL:
            dsh_channel.require()
            dsh_channel.check_models(models_norm)

        with self._lock:
            store = self._load_store()
            providers: list[dict[str, Any]] = list(store["providers"])
            if raw_id:
                pid = slugify_provider_id(raw_id, protocol=protocol)
            else:
                pid, name = _new_channel(name, protocol, providers)
            existing = next((p for p in providers if p.get("id") == pid), None)
            if (dsh_channel.owns_id(pid) != (protocol == dsh_channel.PROTOCOL)
                    or existing and (existing.get("protocol") == dsh_channel.PROTOCOL) != (protocol == dsh_channel.PROTOCOL)):
                raise DomainError("invalid_protocol", "请为 Harness 新建独立渠道。", http_status=400)

            api_key = _provider_key(fields, existing, base_url, protocol)

            # A manually supplied selection does not attest to the endpoint or key.
            verified_at = ""
            if not models_norm:
                probed = self.probe_provider(
                    {
                        "id": pid,
                        "name": name,
                        "protocol": protocol,
                        "baseUrl": base_url,
                        "apiKey": api_key,
                    }
                )
                models_norm = probed["models"]
                verified_at = _utc_now_iso()
                if protocol == dsh_channel.PROTOCOL:
                    dsh_channel.check_models(models_norm)

            prev = existing or {}
            d_lim = _safe_opt_float(fields["limitDailyUsd"]) if "limitDailyUsd" in fields else _safe_opt_float(prev.get("limitDailyUsd"))
            m_lim = _safe_opt_float(fields["limitMonthlyUsd"]) if "limitMonthlyUsd" in fields else _safe_opt_float(prev.get("limitMonthlyUsd"))
            c_mult = _safe_pos_float(fields.get("costMultiplier", prev.get("costMultiplier", 1.0)), 1.0)
            in_p = _safe_opt_float(fields["inputPricePerM"]) if "inputPricePerM" in fields else _safe_opt_float(prev.get("inputPricePerM"))
            out_p = _safe_opt_float(fields["outputPricePerM"]) if "outputPricePerM" in fields else _safe_opt_float(prev.get("outputPricePerM"))
            prio_raw = fields.get("priority", prev.get("priority", 100))
            try:
                prio = max(1, min(9999, int(prio_raw)))
            except (TypeError, ValueError):
                prio = 100
            in_fo = protocol != dsh_channel.PROTOCOL and bool(fields.get("inFailoverQueue", prev.get("inFailoverQueue", True)))

            record = {
                "id": pid,
                "name": name,
                "protocol": protocol,
                "baseUrl": base_url,
                "apiKey": api_key,
                "enabled": bool(fields.get("enabled", True)),
                "limitDailyUsd": d_lim,
                "limitMonthlyUsd": m_lim,
                "costMultiplier": c_mult,
                "inputPricePerM": in_p,
                "outputPricePerM": out_p,
                "priority": prio,
                "inFailoverQueue": in_fo,
                "models": models_norm,
                "verifiedAt": verified_at,
            }
            replaced = False
            for idx, item in enumerate(providers):
                if item.get("id") == pid:
                    providers[idx] = record
                    replaced = True
                    break
            if not replaced:
                providers.append(record)
            self._save_store(providers)
            u_row = self._query_native_rollups()["byProvider"].get(pid)
            return {"ok": True, "provider": self._public_provider_view(record, u_row)}

    def toggle_provider(self, provider_id: str, enabled: bool) -> dict[str, Any]:
        pid = str(provider_id or "").strip()
        with self._lock:
            store = self._load_store()
            providers = list(store["providers"])
            target = next((p for p in providers if p.get("id") == pid), None)
            if target is None:
                raise DomainError("not_found", "未找到指定的模型渠道配置。", http_status=404)
            target["enabled"] = bool(enabled)
            self._save_store(providers)
            u_row = self._query_native_rollups()["byProvider"].get(pid)
            return {"ok": True, "provider": self._public_provider_view(target, u_row)}

    def delete_provider(self, provider_id: str) -> dict[str, Any]:
        pid = str(provider_id or "").strip()
        with self._lock:
            store = self._load_store()
            before = len(store["providers"])
            providers = [p for p in store["providers"] if p.get("id") != pid]
            if len(providers) == before:
                raise DomainError("not_found", "未找到指定的模型渠道配置。", http_status=404)
            self._save_store(providers)
            return {"ok": True, "deleted": pid}

    def status(self, *, live_probe: bool = False, include_proxy: bool = True) -> dict[str, Any]:
        native_roll = self._query_native_rollups()["byProvider"]
        with self._lock:
            store = self._load_store()
            custom_views = [
                self._public_provider_view(p, native_roll.get(str(p.get("id") or "")))
                for p in store["providers"]
                if isinstance(p, dict)
            ]
        gw_st = self.gateway_status(live_probe=live_probe, include_proxy=include_proxy)
        native_entry = {
            "host": "unified-gateway",
            "label": "本机代理网关" if gw_st.get("localProxyRunning") else "内置统一模型网关",
            "installed": True,
            "executable": gw_st["executable"],
            "admitted": gw_st["running"],
            "running": gw_st["running"],
            "listenPort": gw_st["listenPort"],
            "modelCount": gw_st["modelCount"],
            "models": gw_st["models"],
        }
        return {
            "ok": True,
            "containerMode": os.environ.get("SCIAUTO_CONTAINER_MODE") == "1",
            "hostPairActive": False,
            "gateway": gw_st,
            "ccSwitch": gw_st,
            "nativeHosts": [native_entry],
            "customProviders": custom_views,
            "supportedProtocols": [{"id": k, "label": v} for k, v in PROTOCOL_LABELS.items()
                                   if k != dsh_channel.PROTOCOL],
        }

    def catalog_rows(self) -> list[dict[str, Any]]:
        with self._lock:
            store = self._load_store()
            providers = sorted(
                (p for p in store["providers"] if isinstance(p, dict)),
                key=lambda x: (int(x.get("priority") or 100), str(x.get("name") or "")),
            )
        rows: list[dict[str, Any]] = []
        seen: set[str] = set()
        for p in providers:
            if not p.get("enabled", True):
                continue
            pid = str(p.get("id") or "").strip()
            pname = str(p.get("name") or pid).strip()
            proto = str(p.get("protocol") or "ollama")
            base_url = str(p.get("baseUrl") or "")
            if not pid or route_policy.paid(pid, pname, allow_ccswitch_managed=False) or route_policy.paid(base_url, allow_ccswitch_managed=False):
                continue
            mult = _safe_pos_float(p.get("costMultiplier"), 1.0)
            for m in p.get("models") or ():
                if not isinstance(m, dict):
                    continue
                slug = str(m.get("slug") or "").strip()
                label = str(m.get("label") or slug).strip()
                if not slug or route_policy.paid(slug, f"{label} {_response_model(p, slug, m)}", allow_ccswitch_managed=False):
                    continue
                full_id = f"hub-{pid}--{slug}"
                if full_id in seen:
                    continue
                seen.add(full_id)
                display = f"{label}（{pname}）" if pname and pname not in label else label
                desc = f"{pname} · {PROTOCOL_LABELS.get(proto, proto)}"
                if mult != 1.0:
                    desc += f" · {mult:g}x"
                win = m.get("contextWindow")
                if isinstance(win, int) and win > 0:
                    desc += f" · {win:,} token"
                rows.append(
                    {
                        "type": "model",
                        "id": full_id,
                        "sciautoRouteSha256": _route_digest(p, slug, m),
                        "sciautoProtocol": proto,
                        **_declared_options(m, "sciautoEffortLevels"),
                        "display_name": display[:500],
                        "description": desc[:500],
                    }
                )
        return rows

    def _resolve_provider_candidates(self, model_id: str) -> list[tuple[dict[str, Any], str]]:
        raw = str(model_id or "").strip()
        if not raw.startswith("hub-") or "--" not in raw:
            return []
        prefix, _, slug = raw.partition("--")
        pid = prefix.removeprefix("hub-")
        if not pid or not slug:
            return []
        with self._lock:
            store = self._load_store()
            all_enabled = [dict(p) for p in store["providers"] if isinstance(p, dict) and p.get("enabled", True)]

        primary: tuple[dict[str, Any], str] | None = None
        failovers: list[tuple[dict[str, Any], str]] = []
        for p in sorted(all_enabled, key=lambda x: (int(x.get("priority") or 100), str(x.get("id") or ""))):
            known_slugs = {str(m.get("slug") or "") for m in (p.get("models") or ()) if isinstance(m, dict)}
            if slug not in known_slugs:
                continue
            if p.get("id") == pid:
                if p.get("protocol") == dsh_channel.PROTOCOL:
                    return [(p, slug)]
                primary = (p, slug)
            elif p.get("protocol") != dsh_channel.PROTOCOL and bool(p.get("inFailoverQueue", True)):
                failovers.append((p, slug))
        if primary is None:
            return []
        expected = _response_model(*primary)
        return [primary] + [candidate for candidate in failovers if _response_model(*candidate) == expected]

    def _resolve_provider_and_slug(self, model_id: str) -> tuple[dict[str, Any], str] | None:
        cands = self._resolve_provider_candidates(model_id)
        return cands[0] if cands and cands[0][0].get("id") == model_id.partition("--")[0].removeprefix("hub-") else None

    def owns_model(self, model_id: str) -> bool:
        return self._resolve_provider_and_slug(model_id) is not None

    def _check_provider_budget(self, provider: dict[str, Any], usage_by_prov: dict[str, Any]) -> str | None:
        pid = str(provider.get("id") or "")
        pname = str(provider.get("name") or pid)
        u = usage_by_prov.get(pid) or {}
        d_lim = _safe_opt_float(provider.get("limitDailyUsd"))
        if d_lim and float(u.get("todayCostUsd") or 0.0) >= d_lim:
            return f"模型渠道「{pname}」今日消费已达预算上限（${float(u.get('todayCostUsd') or 0.0):.4f} / ${d_lim:.2f}）"
        m_lim = _safe_opt_float(provider.get("limitMonthlyUsd"))
        if m_lim and float(u.get("monthCostUsd") or 0.0) >= m_lim:
            return f"模型渠道「{pname}」本月消费已达预算上限（${float(u.get('monthCostUsd') or 0.0):.4f} / ${m_lim:.2f}）"
        return None

    def stream_messages(
        self,
        body: dict[str, Any],
        downstream_sock: Any,
        *,
        is_cancelled: Callable[[], bool] = lambda: False,
        allow_failover: bool = True,
        expected_route: str = "",
    ) -> None:
        model_id = str(body.get("model") or "").strip()
        _ensure_not_bare_external_paid_relay(model_id)
        candidates = self._resolve_provider_candidates(model_id)
        if not candidates or candidates[0][0].get("id") != model_id.partition("--")[0].removeprefix("hub-"):
            raise DomainError("model_unavailable", "该模型渠道未启用或已移除，请刷新模型目录。", http_status=404)

        # Compare with the same copied provider record used to build the outbound request.
        if expected_route and _route_digest(*candidates[0]) != expected_route:
            raise DomainError("route_changed", "模型渠道已变化，请刷新并重新选择。", http_status=409)
        # Bind the route before checking budgets. A locked, exhausted primary must stop here.
        if not allow_failover:
            candidates = candidates[:1]
        # The SQLite reservation is authoritative. Unlimited calls need no monthly dashboard scan.
        has_limits = any(p.get("limitDailyUsd") or p.get("limitMonthlyUsd") for p, _ in candidates)
        usage_by_prov = self._query_native_rollups()["byProvider"] if has_limits else {}
        eligible: list[tuple[dict[str, Any], str]] = []
        budget_reasons: list[str] = []
        for prov, sl in candidates:
            reason = self._check_provider_budget(prov, usage_by_prov)
            if reason is not None:
                budget_reasons.append(reason)
            else:
                eligible.append((prov, sl))

        def deny_budget():
            payload = json.dumps({"type": "error", "error": {"type": "rate_limit_error",
                                  "message": "；".join(budget_reasons)}}, ensure_ascii=False).encode("utf-8")
            head = ("HTTP/1.1 429 Too Many Requests\r\nContent-Type: application/json\r\n"
                    f"Content-Length: {len(payload)}\r\nConnection: close\r\n\r\n").encode("ascii")
            downstream_sock.sendall(head + payload)

        if not eligible:
            return deny_budget()

        downstream_sock.settimeout(None)
        headers_sent = False

        def send_downstream(chunk: bytes) -> None:
            nonlocal headers_sent
            if not headers_sent:
                downstream_sock.sendall(b"HTTP/1.1 200 OK\r\nContent-Type: text/event-stream\r\nConnection: close\r\n\r\n")
                headers_sent = True
            downstream_sock.sendall(chunk)

        for idx, (provider, slug) in enumerate(eligible):
            protocol = str(provider.get("protocol") or "ollama")
            base_url = validate_provider_url(str(provider.get("baseUrl") or ""), protocol=protocol)
            _ensure_not_bare_external_paid_relay(base_url, str(provider.get("name") or ""), slug,
                                                _response_model(provider, slug))
            outbound_base = resolve_outbound_url(base_url)
            api_key = _provider_key(provider, None, base_url, protocol)
            host_tag = f"hub:{provider['id']}"
            try:
                self._stream_provider(protocol=protocol, provider=provider, outbound_base=outbound_base, api_key=api_key,
                                      slug=slug, returned_model=model_id, host_tag=host_tag, body=body,
                                      send=send_downstream, is_cancelled=is_cancelled)
                return
            except provider_usage.BudgetBlocked as exc:
                budget_reasons.append(str(exc))
                if idx + 1 < len(eligible):
                    continue
                return deny_budget()
            except (ConnectionAbortedError, BrokenPipeError, ConnectionResetError):
                return
            except Exception as exc:
                # A timeout or invalid 200 may already have cost a turn. Never replay it.
                retryable = isinstance(exc, ConnectionRefusedError) or (
                    isinstance(exc, _UpstreamBudgetOrStatusError) and exc.status in (429, 502, 503, 504, 529)
                )
                if retryable and not headers_sent and idx + 1 < len(eligible):
                    continue
                status = exc.status if isinstance(exc, _UpstreamBudgetOrStatusError) else None
                if type(status) is int and 400 <= status <= 599:
                    error = dict(type="api_error", http_status=status, message=f"上游模型服务返回 HTTP {status}")
                    if status in (429, 529):
                        error["code"] = "capacity"
                else:
                    error = dict(type="api_error", message=(str(exc).replace(api_key, mask_api_key(api_key)) if api_key else str(exc))[:400])
                send_downstream(_sse_bytes("error", {"type": "error", "error": error}))
                return

    def _stream_provider(self, *, protocol, provider, outbound_base, api_key, slug,
                         returned_model, host_tag, body, send, is_cancelled):
        model = next((m for m in provider.get("models", ()) if m.get("slug") == slug), {})
        wire_effort(body, protocol, declared_levels(model))
        if protocol == dsh_channel.PROTOCOL:
            url, payload = None, {}
        else:
            url, payload = _inference_request(outbound_base, protocol, slug, body)
        deepseek = protocol == "openai_compatible" and urlsplit(outbound_base).hostname == "api.deepseek.com"
        reply = _ModelReply(returned_model, send, expose_thinking=not deepseek)
        if is_cancelled():
            raise ConnectionAbortedError()
        request_id = self._reserve_attempt(provider, slug, payload)
        actual_model = f"hub-{provider['id']}--{slug}"
        try:
            telemetry.record_dispatch(host_tag, actual_model)
            if protocol == dsh_channel.PROTOCOL:
                dsh_channel.infer(slug, api_key, body, reply, is_cancelled)
            else:
                _stream_http_reply(url, protocol, api_key, payload, reply, is_cancelled, _response_model(provider, slug))
        except Exception as exc:
            refused = isinstance(exc, (ConnectionRefusedError, _UpstreamBudgetOrStatusError))
            with self._open_usage_db(write=True) as db:
                provider_usage.failed(db, request_id, refused=refused)
            raise
        tokens = {key: reply.usage.get(key) for key in ("input_tokens", "output_tokens")}
        tokens["cache_read_tokens"] = reply.cache
        tokens["estimated"] = reply.usage.get("estimated", False)
        self.record_provider_usage(provider=provider, slug=slug, request_id=request_id, **tokens)
        telemetry.record_gateway_round(host=host_tag, model=actual_model, requested_model=returned_model,
                                       **tokens, thinking=reply.thinking, tool_count=reply.tool_count, stream_mode="live")


def _stream_http_reply(url, protocol, api_key, payload, reply, is_cancelled, expected_slug):
    conn, resp = _open_streaming_post(url, _probe_headers(protocol, api_key), payload)
    with closing(conn):
        if resp.status != 200:
            raise _UpstreamBudgetOrStatusError(resp.status, f"上游模型服务返回 HTTP {resp.status}")
        try:
            _read_model_reply(resp, reply, protocol, is_cancelled, expected_slug=expected_slug)
        except _ResponseModelMismatch:
            raise
        except (TypeError, ValueError, AttributeError, IndexError, KeyError) as exc:
            raise ValueError("上游模型响应无效或未完整结束，请检查模型渠道") from exc


_DEFAULT_HUB_LOCK = RLock()
_DEFAULT_HUB: ProviderHub | None = None


def default_hub() -> ProviderHub:
    global _DEFAULT_HUB
    with _DEFAULT_HUB_LOCK:
        if _DEFAULT_HUB is None:
            _DEFAULT_HUB = ProviderHub()
        return _DEFAULT_HUB
