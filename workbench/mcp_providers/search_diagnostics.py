"""Safe search errors and per-service Retry-After handling, never response bodies."""
from __future__ import annotations

from contextlib import contextmanager
from email.utils import parsedate_to_datetime
from math import ceil
import re
import socket
import ssl
from threading import Lock
from time import monotonic, time
from urllib.error import HTTPError, URLError
from urllib.parse import urlsplit
from xml.etree.ElementTree import ParseError

_LABELS = {
    "access_gate": "站点拒绝访问或要求人工验证，请在浏览器中核对",
    "auth_required": "站点要求授权，请检查凭据 (credentials)",
    "rate_limited": "站点限流，请稍后重试",
    "timeout": "请求超时，请稍后重试",
    "dns_error": "域名解析失败，请检查网络",
    "tls_error": "安全连接失败，请检查证书和网络",
    "network_error": "连接失败，请检查网络和代理",
    "http_error": "站点请求失败",
    "malformed_response": "站点未返回预期的学术数据",
    "provider_error": "来源处理失败",
}
_COOLDOWNS = {}
_LOCK = Lock()


class ResponseError(ValueError):
    def __init__(self, status, code="malformed_response", seconds=None):
        super().__init__(code)
        self.status, self.code, self.seconds = status, code, seconds


def _retry_seconds(headers):
    value = str((headers or {}).get("Retry-After", "")).strip()
    if not value or len(value) > 64:
        return None
    if re.fullmatch(r"[0-9]{1,9}", value):
        return int(value)
    try:
        date = parsedate_to_datetime(value)
        if date.tzinfo is not None:
            return max(0, ceil(date.timestamp() - time()))
    except (OSError, ValueError, TypeError, OverflowError):
        return None


_NETWORK_ERRORS = (
    (socket.gaierror, "dns_error"),
    (ssl.SSLError, "tls_error"),
    (TimeoutError, "timeout"),
    (PermissionError, "access_gate"),
    (OSError, "network_error"),
    ((TypeError, ValueError, LookupError, ParseError), "malformed_response"),
)


def _describe(exc):
    if isinstance(exc, ResponseError):
        return exc.code, exc.status, exc.seconds
    if isinstance(exc, HTTPError):
        codes = {429:"rate_limited", 401:"auth_required", 403:"access_gate"}
        return codes.get(exc.code, "http_error"), exc.code, _retry_seconds(exc.headers)
    if isinstance(exc, PermissionError) and isinstance(exc.__cause__, HTTPError):
        return "auth_required", exc.__cause__.code, None
    if isinstance(exc, URLError) and isinstance(exc.reason, OSError):
        exc = exc.reason
    code = next((name for cls, name in _NETWORK_ERRORS if isinstance(exc, cls)), "provider_error")
    return code, None, None


def source_error(exc):
    """Only return allowlisted descriptions and numeric server metadata."""
    code, status, seconds = _describe(exc)
    if isinstance(exc, ResponseError) and seconds is not None:
        return dict(errorCode=code, error=f"站点正在限流等待期，请在 {seconds} 秒后重试",
                    skippedDuringBackoff=True, httpStatus=None,
                    retryAfterSeconds=seconds, retryAfter=str(seconds))
    prefix = f"HTTP {status} · " if status else ""
    retry = f"（{seconds} 秒后）" if seconds else ""
    return dict(errorCode=code, error=prefix + _LABELS[code] + retry, httpStatus=status,
                retryAfterSeconds=seconds, retryAfter=str(seconds) if seconds is not None else None)


def _remember(host, exc):
    if exc.code not in (429, 503):
        return
    seconds = _retry_seconds(exc.headers)
    if seconds is None:
        seconds = 30 if exc.code == 429 else 0
    if not seconds:
        return
    with _LOCK:
        expiry = monotonic() + seconds
        if expiry > _COOLDOWNS.get(host, (0,))[0]:
            _COOLDOWNS[host] = (expiry, exc.code)


@contextmanager
def respect_backoff(url):
    """No retries or blocking sleeps. Other providers remain available."""
    host = urlsplit(url).hostname
    with _LOCK:
        until, status = _COOLDOWNS.get(host, (0, None))
        remaining = ceil(until - monotonic())
        if remaining > 0:
            code = "rate_limited" if status == 429 else "http_error"
            raise ResponseError(status, code, remaining)
        _COOLDOWNS.pop(host, None)
    try:
        yield
    except HTTPError as exc:
        _remember(host, exc)
        raise


def check_markup(data, status):
    """Recognize challenges even when the service returns 2xx."""
    prefix = data[:8192].lstrip().lower()
    if re.match(br"<(?:!doctype\s+html|html|head|body)\b", prefix):
        gated = any(marker in prefix for marker in
                    (b"anubis", b"captcha", b"turnstile", b"password", b"sign in", b"verify you are human"))
        raise ResponseError(status, "access_gate" if gated else "malformed_response")
