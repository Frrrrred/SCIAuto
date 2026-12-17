"""Pure L0 Public-Only Destinations, DNS Pinning, and TLS Transport (`sciauto/public_http.py`).

Zero imports from `workbench`, `frontend`, `release`, or `tools`.
"""
from __future__ import annotations

import base64
from contextlib import closing, contextmanager
import http.client
import ipaddress
import os
import socket
import ssl
from urllib.parse import unquote, urljoin, urlsplit
from urllib.request import getproxies, proxy_bypass


class DestinationError(ValueError):
    pass


def endpoint(url: str):
    if not isinstance(url, str) or len(url) > 8192 or any(ord(c) <= 32 or ord(c) == 127 or c == "\\" for c in url):
        raise DestinationError("无效的公网地址")
    try:
        parsed = urlsplit(url)
        port = {"https": 443, "http": 80}.get(parsed.scheme)
        if not port or not parsed.hostname or parsed.username is not None or parsed.port not in (None, port) or "%" in parsed.hostname:
            raise DestinationError("网址需使用标准端口且不能携带身份信息")
    except ValueError as exc:
        raise DestinationError("无效的公网地址") from exc
    return parsed, port


def public_addresses(host: str, port: int) -> tuple[str, ...]:
    answers = socket.getaddrinfo(host, port, type=socket.SOCK_STREAM)
    if not answers:
        raise DestinationError("来源没有可用公网地址")
    ips = []
    for family, _, _, _, addr in answers:
        if family not in (socket.AF_INET, socket.AF_INET6) or addr[1] != port or "%" in addr[0]:
            raise DestinationError("来源地址不可用")
        ip = ipaddress.ip_address(addr[0])
        if (
            not ip.is_global
            or ip.is_multicast
            or ip.is_reserved
            or getattr(ip, "ipv4_mapped", None)
            or getattr(ip, "sixtofour", None)
            or getattr(ip, "teredo", None)
        ):
            raise DestinationError("文献来源须解析为公网地址")
        ips.append(str(ip))
    return tuple(dict.fromkeys(ips))


def public_ip(host: str, port: int) -> str:
    return public_addresses(host, port)[0]


def use_system_proxy(*, default: bool) -> bool:
    """Explicit process policy for public reads. Preserve each legacy default when unset."""
    return {"0": False, "1": True}.get(os.environ.get("SCIAUTO_USE_SYSTEM_PROXY"), default)


def configured_proxy(host: str, scheme: str = "https") -> str | None:
    if not use_system_proxy(default=True):
        return None
    proxies = getproxies()
    value = proxies.get(scheme) or proxies.get("all")
    return None if not value or proxy_bypass(host) else value


def dial_ip(address: str, port: int) -> socket.socket:
    family = socket.AF_INET6 if ":" in address else socket.AF_INET
    sock = socket.socket(family, socket.SOCK_STREAM)
    try:
        sock.settimeout(25)
        sock.connect((address, port))
        return sock
    except BaseException:
        sock.close()
        raise


def proxy_socket(proxy: str, address: str, port: int, timeout: float) -> socket.socket:
    try:
        parsed = urlsplit(proxy if "://" in proxy else "http://" + proxy)
        proxy_port = 80 if parsed.port is None else parsed.port
    except ValueError as exc:
        raise DestinationError("无效的文献代理地址") from exc
    if (
        not proxy_port
        or parsed.scheme != "http"
        or not parsed.hostname
        or parsed.path not in ("", "/")
        or parsed.query
        or parsed.fragment
    ):
        raise DestinationError("文献代理需要支持按已审核 IP 建立 HTTP CONNECT 隧道")
    headers = {}
    if parsed.username is not None:
        pair = unquote(parsed.username) + ":" + unquote(parsed.password or "")
        headers["Proxy-Authorization"] = "Basic " + base64.b64encode(pair.encode()).decode("ascii")
    with closing(http.client.HTTPConnection(parsed.hostname, proxy_port, timeout=timeout)) as tunnel:
        tunnel.set_tunnel("[" + address + "]" if ":" in address else address, port, headers=headers)
        tunnel.connect()
        sock, tunnel.sock = tunnel.sock, None
        return sock


@contextmanager
def connection(host: str, addresses: tuple[str, ...], port: int, proxy: str | None):
    with closing(http.client.HTTPConnection(host, port, timeout=25)) as conn:
        if proxy:
            conn.sock = proxy_socket(proxy, addresses[0], port, 25)
        else:
            for index, address in enumerate(addresses):
                try:
                    conn.sock = dial_ip(address, port)
                    break
                except OSError:
                    if index == len(addresses) - 1:
                        raise
        conn.sock = ssl.create_default_context().wrap_socket(conn.sock, server_hostname=host)
        yield conn


def read_public(url: str, limit: int, packet):
    current = url
    for _ in range(6):
        parsed, port = endpoint(current)
        if parsed.scheme != "https":
            raise DestinationError("文献下载及跳转均需要 HTTPS")
        try:
            host = parsed.hostname.encode("idna").decode("ascii")
        except UnicodeError as exc:
            raise DestinationError("文献域名编码无效") from exc
        approved = public_addresses(host, port)
        with connection(host, approved, port, configured_proxy(host)) as conn:
            path = (parsed.path or "/") + ("?" + parsed.query if parsed.query else "")
            headers = {
                "Host": "[" + host + "]" if ":" in host else host,
                "User-Agent": "SCIAuto/1.0 public literature reader",
                "Accept-Encoding": "identity",
            }
            conn.request("GET", path, headers=headers)
            with closing(conn.getresponse()) as reply:
                if reply.status not in (301, 302, 303, 307, 308):
                    return packet(url, reply, limit, current)
                locations = reply.headers.get_all("Location", [])
                if len(locations) != 1 or not locations[0].strip():
                    raise DestinationError("文献跳转缺少唯一目标")
                try:
                    current = urljoin(current, locations[0])
                except ValueError as exc:
                    raise DestinationError("文献跳转地址无效") from exc
    raise DestinationError("文献跳转过多")
