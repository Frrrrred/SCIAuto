"""Launch the local SCIAuto workbench for the current user."""
import logging
import argparse
from contextlib import ExitStack, contextmanager
import errno
from functools import partial
import hashlib
import hmac
from http.server import ThreadingHTTPServer
import io
import importlib
import json
import os
from pathlib import Path
import re
import secrets
import select
import socket
import sqlite3
import subprocess
import sys
from threading import BoundedSemaphore, Lock, Thread
import time
import traceback
from urllib.parse import quote, urlsplit

_FRONTEND_DIR = Path(__file__).resolve().parent
_REPO_ROOT = _FRONTEND_DIR.parent
for _entry in (str(_REPO_ROOT), str(_FRONTEND_DIR)):
    if _entry not in sys.path:
        sys.path.insert(0, _entry)

import local_assets
from local_backend import Library
from local_desktop_api import bind_desktop_routes
from preview import LocalRenderer
from sciauto.contracts import DomainError
from sciauto.json_codec import strict_loads
from sciauto.privacy import issue_bootstrap, public_value, redact
from renderer import DEFAULT_HOME, inventory

WRITE_TIMEOUT = 4
MAX_COALESCED_JSON = 16 * 1024
LEGACY_IMAGE_RATIO = "1:1"
SPA_GET_PATHS = frozenset({
    "/", "/manuscript", "/settings", "/images", "/hosts", "/hosts/ssh", "/lab", "/agents", "/skills",
    "/mission-control", "/inbox", "/automations",
    "/settings/models", "/settings/environment", "/settings/rules", "/settings/connectors",
    "/settings/imports", "/settings/discover", "/settings/runtime", "/settings/tickets", "/settings/about",
    # Links from earlier shells still open the corresponding workspace.
    "/settings/providers", "/settings/instructions", "/settings/general", "/settings/skills", "/settings/agents",
})


def render_safe_mode_html(*, safe_mode_active: bool = False, message: str = "") -> str:
    """Zero-JS server-rendered emergency recovery & safe-mode control page (PDF #2 §7)."""
    import html as _html

    badge = "已开启安全模式（禁用自定义钩子与高风险自动挂载）" if safe_mode_active else "标准科研模式运行中"
    msg_block = (
        f'<div role="status" style="margin:0.9rem 0;padding:0.75rem 1rem;border-radius:8px;'
        f'background:#0f2f2a;border:1px solid #14b8a6;color:#ccfbf1">{_html.escape(message)}</div>'
        if message
        else ""
    )
    return (
        '<!doctype html><html lang="zh-CN"><head><meta charset="utf-8">'
        '<meta name="viewport" content="width=device-width,initial-scale=1">'
        "<title>SCIAuto · 底层安全模式与故障恢复</title>"
        "<style>"
        "body{margin:0;padding:2rem;background:#0b1120;color:#e2e8f0;font:15px/1.6 system-ui,-apple-system,sans-serif}"
        "main{max-width:44rem;margin:0 auto;background:#111827;border:1px solid #334155;border-radius:12px;padding:1.5rem 1.75rem}"
        "h1{margin:0 0 0.4rem;font-size:1.25rem;color:#f8fafc}"
        "p{margin:0.4rem 0;color:#94a3b8;font-size:0.92rem}"
        ".card{margin-top:1rem;padding:1rem;border:1px solid #1e293b;border-radius:8px;background:#0f172a}"
        ".actions{display:flex;flex-wrap:wrap;gap:0.6rem;margin-top:0.85rem}"
        "a.btn,button.btn{display:inline-block;padding:0.5rem 0.95rem;border-radius:7px;border:1px solid #334155;"
        "background:#1e293b;color:#f8fafc;text-decoration:none;font-size:0.88rem;cursor:pointer}"
        "a.btn.primary,button.btn.primary{background:#0d9488;border-color:#14b8a6;color:#fff;font-weight:600}"
        "</style></head><body><main>"
        "<h1>SCIAuto 底层安全模式与恢复入口 (/safe-mode)</h1>"
        f"<p>当前状态：<strong>{_html.escape(badge)}</strong>（本页面零 JavaScript 依赖，即使前端脚本异常仍可随时访问恢复）。</p>"
        f"{msg_block}"
        '<section class="card"><strong>1. 安全模式状态与受保护变更规程</strong>'
        "<p>为阻断跨站请求伪造（Anti-CSRF），<code>GET /safe-mode</code> 严格保持零副作用只读诊断；状态变更仅接受携带本机 Bearer 授权令牌与同源校验的 <code>POST /safe-mode</code> 请求（不会删除任何科研工程数据与文稿）：</p>"
        '<div class="actions">'
        '<a class="btn primary" href="/">返回 SCIAuto 主工作台</a>'
        "</div></section>"
        '<section class="card"><strong>2. 科研资产安全保障</strong>'
        "<p>所有科研项目文件、SQLite 台账、盲法封存测试集与 <code>Process.md</code> 均独立持久化于工程数据卷，不受界面重置影响。</p>"
        "</section></main></body></html>"
    )
_NO_WINDOW = getattr(subprocess, "CREATE_NO_WINDOW", 0)

_ERRORS_CACHE = None
_LIMITS_CACHE = None


def _mod(name: str):
    return importlib.import_module(name)


def _load_error_table():
    global _ERRORS_CACHE
    if _ERRORS_CACHE is not None:
        return _ERRORS_CACHE
    from local_edit_conflict import ChangedFile
    from local_home import DraftTooLarge
    from local_host_worker import MediumOffline, WorkerFailure
    from local_image_attempts import AttemptError
    from local_image_batches import InvalidQuantity
    from local_image_geometry import UnsupportedRatio
    from local_mcp_stream import McpFailure
    from local_members import ChangedPath
    import local_office
    import local_skill_package
    from local_ssh_transport import RemoteProjectDenied
    from local_subagents import InvalidProfile
    import local_tickets
    from sciauto.catalog import CatalogError, ServiceResponseError
    from sciauto.windows_manager import ManagerIdentityError
    from workbench.file_diff import TextSizeLimit
    from workbench.models import ChoiceError, RoutingChanged
    from workbench.plot_data import DataError
    from workbench.project import Busy, SkillUnavailable
    from workbench.tool_permissions import PolicyRevisionConflict

    errors = (
        (local_tickets.DeliveryUnavailable, 503, lambda error: {"error": str(error)}),
        (SkillUnavailable, 403, lambda error: {"error": str(error)}),
        (McpFailure, 422, lambda error: {"error": str(error)}),
        ((DraftTooLarge, TextSizeLimit), 413, lambda error: {"error": str(error)}),
        (RemoteProjectDenied, 403, lambda error: {"error": str(error)}),
        ((DataError, InvalidQuantity, UnsupportedRatio, AttemptError), 400, lambda error: {"error": str(error)}),
        (ChangedFile, 409, lambda error: {"error": str(error), "code": "file_changed"}),
        (ChangedPath, 403, lambda error: {"error": str(error)}),
        (PolicyRevisionConflict, 409, lambda error: {"error": str(error), "code": "tool_policy_changed"}),
        (DomainError, 400, lambda error: error.to_payload()),
        (PermissionError, 403, lambda error: {"error": "当前系统用户没有此项工程权限"}),
        ((local_skill_package.PackageError, local_office.PreviewError, InvalidProfile), 400, lambda error: {"error": str(error)}),
        (MediumOffline, 503, lambda error: {"error": "冻结 Worker 介质尚未挂载"}),
        (WorkerFailure, 503, lambda error: {"error": "冻结来源或受限 Worker 核验失败，请检查本机介质与安装清单"}),
        (KeyError, 404, lambda error: {"error": "该项目未登记或不可访问"}),
        (FileExistsError, 409, lambda error: {"error": "该名称已存在"}),
        (RoutingChanged, 409, lambda error: {"error": str(error), "code": "route_changed"}),
        ((ChoiceError, Busy), 409, lambda error: {"error": str(error)}),
        (ServiceResponseError, 502, lambda error: {"error": f"上游模型网关服务返回 HTTP {error.status}，请核对渠道配置与 API 授权"}),
        (CatalogError, 502, lambda error: {"error": "模型网关返回的目录或响应格式无效，请核对端点协议"}),
        (ManagerIdentityError, 503, lambda error: {"error": "本机模型网关暂不可用，请在设置中配置模型渠道或检查本机网关监听端口"}),
        ((TypeError, ValueError, UnicodeError), 400, lambda error: {"error": "本地请求或项目名称无效"}),
        ((OSError, sqlite3.DatabaseError), 503, lambda error: {"error": "工程存储暂不可用"}),
    )
    handled = tuple(kind for kinds, _, _ in errors for kind in (kinds if isinstance(kinds, tuple) else (kinds,)))
    _ERRORS_CACHE = (errors, handled)
    return _ERRORS_CACHE


def error_reply(error):
    if isinstance(error, DomainError):
        return error.http_status, error.to_payload()
    errors, _ = _load_error_table()
    for kinds, status, body in errors:
        if isinstance(error, kinds):
            return status, body(error)
    raise error


def _load_limits():
    global _LIMITS_CACHE
    if _LIMITS_CACHE is not None:
        return _LIMITS_CACHE
    from local_image_references import HTTP_LIMIT as ref_limit
    import local_manuscript_package
    import local_skill_package
    import local_tickets

    exact = {
        frozenset(fields.split()): limit
        for fields, limit in (
            *(
                (fields, 6 * (16 << 20) + 65536)
                for fields in (
                    "project chat item base content intent",
                    "project item base content intent",
                    "project chat path origin content",
                    "project path origin content",
                )
            ),
            ("project intent draft", local_tickets.HTTP_LIMIT),
            ("project receipt intent content attachments", local_tickets.HTTP_LIMIT),
            ("project name encoded", 4 * ((128 * 1024 * 1024 + 2) // 3) + 65536),
            ("project folder name encoded", 4 * ((128 * 1024 * 1024 + 2) // 3) + 65536),
            ("project chat kind op args", 6 * (16 << 20) + 65536),
            ("project chat kind content", 6 * local_manuscript_package.MAX_TEXT_ELASTIC + 65536),
            ("project chat kind base content", local_manuscript_package.MAX_SAVE_ENVELOPE),
            ("project chat kind rev content", 64 << 20),
            ("project chat version content", 16 << 20),
            ("project version content", 16 << 20),
            ("version content", 16 << 20),
            ("project image version svg", 32 << 20),
            ("project intent prompt", 4 << 20),
            ("project version model intent prompt folder files options stage reviewer trackReceipt", 64 << 20),
            ("project version model intent prompt folder files", 64 << 20),
            ("project chat version model intent prompt options files reviewer", 64 << 20),
            ("project chat version model intent prompt options files reviewer decision", 64 << 20),
            ("project chat version model intent prompt", 16 << 20),
            ("project chat version model intent prompt files reviewer", 64 << 20),
            ("project chat text intent", 56 * 1024),
            ("project chat source version code intent", 16 << 20),
            ("project op args", 32 << 20),
            ("project chat op args", 32 << 20),
            ("project op args alias version", 4 << 20),
            ("project chat base source", 32 << 20),
            ("project folder name kind text", 64 << 20),
            ("project chat base text", 32 << 20),
            ("project chat key doi n token claim note", 16 << 20),
            ("project chat intent profile version objective", 16 << 20),
            ("project chat job intent text", 16 << 20),
            ("project chat index source anchor", 16 << 20),
            ("project chat query scope", 4 << 20),
            ("project chat paper decision note", 4 << 20),
            ("project chat source version rule", 16 << 20),
            ("project chat question model", 256 * 1024),
            ("project title", 65536),
            ("project chat goal node action", 65536),
        )
    }
    _LIMITS_CACHE = (exact, ref_limit, local_skill_package.HTTP_LIMIT)
    return _LIMITS_CACHE


def request_limit(keys):
    exact, ref_limit, skill_limit = _load_limits()
    fields = frozenset(keys)
    if fields in exact:
        return exact[fields]
    if "references" in keys:
        return ref_limit
    if "encoded" in keys:
        return 4 * ((16 * 1024 * 1024 + 2) // 3) + 8192
    if "files" in keys:
        return 64 * 1024 * 1024
    if "input" in keys:
        return 65536
    if {"project", "url"}.issubset(keys):
        return 16384
    for names, limit in (
        ({"archive"}, skill_limit),
        ({"content", "prompt", "svg"}, 400000),
        ({"fields", "entry"}, 16 * 1024 * 1024),
        ({"args"}, 16 * 1024 * 1024),
        ({"source", "text", "objective", "claim"}, 16 * 1024 * 1024),
        ({"item", "items", "path"}, 8192),
        ({"quote"}, 65536),
    ):
        if names.intersection(keys):
            return limit
    return 2048


_LAZY_EXPORTS = {
    "DataError": ("workbench.plot_data", "DataError"),
    "MediumOffline": ("local_host_worker", "MediumOffline"),
    "WorkerFailure": ("local_host_worker", "WorkerFailure"),
    "ChangedFile": ("local_edit_conflict", "ChangedFile"),
    "ChangedPath": ("local_members", "ChangedPath"),
}


def __getattr__(name: str):
    if name in ("ERRORS", "HANDLED"):
        errors, handled = _load_error_table()
        return errors if name == "ERRORS" else handled
    if name == "EXACT_LIMITS":
        return _load_limits()[0]
    if name == "REFERENCE_LIMIT":
        return _load_limits()[1]
    if name in _LAZY_EXPORTS:
        mod_name, attr = _LAZY_EXPORTS[name]
        return getattr(_mod(mod_name), attr)
    raise AttributeError(f"module {__name__!r} has no attribute {name!r}")


HEADER_SECONDS = 10
MAX_HANDLERS = 32
MAX_STREAMS = 8


def body_seconds(size):
    return min(900, 30 + (size + 262143) // 262144)


from sciauto.http_admission import Inbound


class WorkbenchHandler(LocalRenderer):
    protocol_version = "HTTP/1.1"
    KEEP_ALIVE_IDLE_SEC = 4.0
    policy = (
        LocalRenderer.policy
        .replace("frame-src 'none'", "frame-src 'self' blob: data:")
        .replace("object-src 'none'", "object-src 'self' blob: data:")
        + "; media-src blob:"
    )

    def setup(self):
        super().setup()
        self.rfile.close()
        self.inbound = Inbound(self.connection)
        self.rfile = io.BufferedReader(self.inbound)

    def handle_one_request(self):
        self.inbound.arm(HEADER_SECONDS)
        try:
            super().handle_one_request()
        except ConnectionError:
            self.close_connection = True

    def parse_request(self):
        if not super().parse_request():
            return False
        self.inbound.finish_phase()
        values = self.headers.get_all("Content-Length", [])
        single = ("Content-Length", "Host", "Origin", "Authorization", "Content-Type")
        if (self.headers.get("Transfer-Encoding") is not None or any(len(self.headers.get_all(h, [])) > 1 for h in single)
                or values and not re.fullmatch(r"[0-9]{1,19}", values[0])
                or self.command != "POST" and values and int(values[0]) != 0):
            self.close_connection = True
            self.send_error(400)
            return False
        if self.command == "POST":
            self.inbound.arm(body_seconds(int(values[0]) if values else 0))
        return True

    def body_finished(self):
        inbound = getattr(self, "inbound", None)
        if inbound:
            inbound.finish_phase()

    def _server_closing(self):
        srv = getattr(self, "server", None)
        if srv is None:
            return False
        ev = getattr(srv, "closing", None)
        return bool((ev is not None and ev.is_set()) or getattr(srv, "_shutting_down", False))

    def _wait_readable(self, max_idle: float) -> bool:
        deadline = time.monotonic() + max_idle
        while not self._server_closing():
            remaining = min(0.05, deadline - time.monotonic())
            if remaining <= 0:
                return False
            try:
                ready, _, _ = select.select([self.connection], [], [], remaining)
            except (OSError, ValueError):
                return False
            if ready:
                return True
        return False

    def handle(self):
        self.close_connection = True
        if not self._wait_readable(self.KEEP_ALIVE_IDLE_SEC):
            return
        self.handle_one_request()
        while not self.close_connection and not self._server_closing():
            if (not self.server.keepalive(self.connection, True)
                    or not self._wait_readable(self.KEEP_ALIVE_IDLE_SEC)
                    or not self.server.keepalive(self.connection, False)):
                self.close_connection = True
                break
            self.handle_one_request()

    @contextmanager
    def writing(self):
        timeout = self.connection.gettimeout()
        self.connection.settimeout(WRITE_TIMEOUT)
        try:
            yield
        except (ConnectionError, TimeoutError):
            self.close_connection = True
        finally:
            self.connection.settimeout(timeout)

    def do_GET(self):
        if not self._host_allowed(allow_localhost_read=True):
            self.reply(403, {"error": "拒绝非本机白名单 Host 请求"})
            return
        if self.path == "/local/instance":
            self.reply(200, {"instance": self.server.instance})
            return
        parsed_url = urlsplit(self.path)
        path = parsed_url.path
        if path == "/safe-mode":
            from urllib.parse import parse_qs

            qs = parse_qs(parsed_url.query or "", keep_blank_values=True)
            if "op" in qs:
                self.close_connection = True
                body = json.dumps({"error": "安全模式状态变更禁止使用 GET 请求，请发送已鉴权的 POST /safe-mode"}).encode("utf-8")
                self.send_response(405)
                self.send_header("Allow", "GET, POST")
                self.send_header("Content-Type", "application/json; charset=utf-8")
                self.send_header("Cache-Control", "no-store")
                self.send_header("X-Content-Type-Options", "nosniff")
                self.send_header("Content-Length", str(len(body)))
                with self.writing():
                    self.end_headers()
                    self.wfile.write(body)
                return
            lib = getattr(self.server, "library", None)
            from workbench import process_monitor

            active_sm = process_monitor.is_safe_mode(lib)
            raw_html = render_safe_mode_html(safe_mode_active=active_sm, message="").encode("utf-8")
            self.send_response(200)
            self.send_header("Content-Type", "text/html; charset=utf-8")
            self.send_header("Cache-Control", "no-store")
            self.send_header("X-Content-Type-Options", "nosniff")
            self.send_header("Content-Length", str(len(raw_html)))
            with self.writing():
                self.end_headers()
                self.wfile.write(raw_html)
            return
        if path == "/local/events" and hasattr(self.server, "library") and hasattr(self.server.library, "stream_events"):
            return self.server.library.stream_events(self)
        if (
            path not in SPA_GET_PATHS
            and path.lstrip("/") not in self.files
            and not re.fullmatch(r"/project/[a-f0-9]{32}(/chat/[a-f0-9]{32})?", path)
        ):
            with self.writing():
                self.send_error(404)
            return
        with self.writing():
            super().do_GET()

    def send_response(self, code, message=None):
        self._reply_started = True
        super().send_response(code, message)

    def reply(self, status, value):
        if status >= 400:
            inbound = getattr(self, "inbound", None)
            if inbound is not None and inbound.deadline is not None:
                self.close_connection = True
                if status != 408:
                    self._drain_ready_post_bytes()
            value = public_value(value, secret=self.server.diagnostic_secret())
        data = json.dumps(value, ensure_ascii=False, separators=(",", ":")).encode("utf8", errors="backslashreplace")
        self.send_response(status)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Cache-Control", "no-store")
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("Content-Length", str(len(data)))
        if self.close_connection or self._server_closing():
            self.send_header("Connection", "close")
            self.close_connection = True
        with self.writing():
            if len(data) <= MAX_COALESCED_JSON and self.request_version != "HTTP/0.9":
                # flush_headers joins and clears the standard library's header buffer.
                self._headers_buffer.extend((b"\r\n", data))
                self.flush_headers()
            else:
                self.end_headers()
                self.wfile.write(data)

    def _allowed_hosts(self) -> set[str]:
        port = self.server.server_port
        bind_host = getattr(self.server, "bind_host", "127.0.0.1")
        allowed = {f"127.0.0.1:{port}", "127.0.0.1"}
        if bind_host != "127.0.0.1" or os.environ.get("SCIAUTO_CONTAINER_MODE") == "1":
            allowed.update({f"localhost:{port}", "localhost", f"{bind_host}:{port}", bind_host})
        return allowed

    def _host_allowed(self, *, allow_localhost_read: bool = False) -> bool:
        port = self.server.server_port
        allowed = set(self._allowed_hosts())
        if allow_localhost_read:
            allowed.update({f"localhost:{port}", "localhost", f"[::1]:{port}", "[::1]"})
        req_host = (self.headers.get("Host") or "").strip()
        return bool(req_host) and req_host in allowed

    def _same_origin(self):
        req_host = (self.headers.get("Host") or "").strip()
        return self._host_allowed() and self.headers.get("Origin") == "http://" + req_host

    def authorized(self):
        return self._same_origin() and hmac.compare_digest(
            self.headers.get("Authorization", "").encode(), self.server.authorization)

    def _drain_ready_post_bytes(self):
        # Closing a socket with unread bytes can reset the response on Windows.
        # Include bytes buffered with the headers and never wait a full body timeout.
        try:
            rem = int(self.headers.get("Content-Length", "0"))
            if 0 < rem <= 65536:
                self.inbound.arm(.025)
                self.rfile.read(rem)
        except (ValueError, OSError):
            pass

    def _handle_post_safe_mode(self):
        if not self._host_allowed():
            self.reply(403, {"error": "拒绝非本机白名单 Host 请求"})
            return
        req_host = (self.headers.get("Host") or "").strip()
        auth_hdr = self.headers.get("Authorization", "")
        if not hmac.compare_digest(auth_hdr.encode(), self.server.authorization):
            self.reply(401, {"error": "安全模式状态变更需要有效 Bearer 授权令牌"})
            return
        origin_hdr = self.headers.get("Origin")
        if origin_hdr is not None and origin_hdr != "http://" + req_host:
            self.reply(403, {"error": "拒绝跨站 Origin 安全模式变更请求"})
            return
        try:
            payload = self._json_object(2048)
            if payload.keys() != {"op"}:
                raise ValueError("无效的安全模式字段")
        except ValueError:
            self.reply(400, {"error": "安全模式请求参数格式无效"})
            return
        op = str(payload["op"]).strip().lower()
        if op not in ("enable", "disable"):
            self.reply(400, {"error": "op 必须为 enable 或 disable"})
            return
        lib = getattr(self.server, "library", None)
        if lib is not None:
            lib.safe_mode = op == "enable"
        from workbench import process_monitor

        active_sm = process_monitor.is_safe_mode(lib)
        self.reply(
            200,
            {
                "ok": True,
                "safeMode": active_sm,
                "message": "已切换至安全模式并隔离非核心扩展。" if active_sm else "已恢复标准科研模式。",
            },
        )

    def do_POST(self):
        trial = getattr(self.server, "trial", False)
        if not trial and urlsplit(self.path).path == "/safe-mode":
            self._handle_post_safe_mode()
            return
        if not self.authorized():
            payload = {"error": "请从本机 SCIAuto 启动窗口打开"}
            if self._same_origin():
                payload["code"] = "window_session_expired"
            self.reply(403, payload)
            return
        route = self.server.routes.get(self.path)
        if route is None:
            if trial:
                self.reply(403, _mod("local_trial").restriction().to_payload())
                return
            self.reply(404, {"error": "无此本地接口"})
            return
        self.dispatch(route)

    def dispatch(self, route):
        self._reply_started = False
        try:
            function, keys = route
            if self.path == "/local/save-download":
                return self.reply(200, function(self))
            args = self.arguments(keys)
            if self.path in ("/local/host-download", "/local/host-index", "/local/host-office-pdf"):
                return self.serve_file_request(function, args)
            if self.path == "/local/copy-member":
                result = function(*args, connected=self.connected)
            else:
                result = function(*args)
        except Exception as error:
            inbound = getattr(self, "inbound", None)
            if isinstance(error, TimeoutError) and inbound is not None and inbound.deadline is not None:
                self.close_connection = True
                self.reply(408, {"error": "本地请求读取超时"})
                return
            _, handled = _load_error_table()
            if isinstance(error, handled):
                if self._reply_started:
                    self.close_connection = True
                    return
                self.reply(*error_reply(error))
                return
            self.server.handle_error(self.request, self.client_address)
            if self._reply_started:
                self.close_connection = True
                return
            self.reply(500, {"error": "工作台处理请求时发生内部错误"})
        else:
            self.reply(200, result)

    def connected(self):
        if self._server_closing():
            raise ConnectionAbortedError("服务正在关闭")
        if select.select([self.connection], [], [], 0)[0] and not self.connection.recv(1, socket.MSG_PEEK):
            raise ConnectionAbortedError("浏览器已取消")

    def serve_file_request(self, function, args):
        result = function(*args, connected=self.connected)
        if self.path == "/local/host-index":
            return self.reply(200, result)
        with result as transfer, self.writing():
            self.download(transfer)

    def download(self, transfer):
        self.send_response(200)
        self.send_header("Content-Type", "application/pdf" if self.path == "/local/host-office-pdf" else "application/octet-stream")
        self.send_header("Content-Disposition", "attachment; filename*=UTF-8''" + quote(transfer.name, safe=""))
        self.send_header("Content-Length", str(transfer.size))
        self.send_header("Cache-Control", "no-store")
        self.send_header("X-Content-Type-Options", "nosniff")
        try:
            self.end_headers()
            for chunk in transfer.chunks():
                self.wfile.write(chunk)
        except (OSError, sqlite3.DatabaseError):
            self.close_connection = True

    def _json_object(self, limit):
        size = int(self.headers.get("Content-Length", "0"))
        if not 2 <= size <= limit or self.headers.get_content_type() != "application/json":
            raise ValueError("本地请求格式无效")
        raw = self.rfile.read(size)
        if len(raw) != size:
            raise ValueError("本地请求内容不完整")
        self.body_finished()
        data = strict_loads(raw)
        if not isinstance(data, dict):
            raise ValueError("需要 JSON 对象")
        return data

    def arguments(self, keys):
        data = self._json_object(request_limit(keys))
        for key, default in _OPTIONAL_FIELDS.get(self.path, {}).items():
            data.setdefault(key, default)
        _mod("local_backend").normalize_extension_rpc_payload(self.path, data)
        if data.keys() != set(keys):
            raise ValueError("本地请求字段无效")
        return [data[key] for key in keys]


_OPTIONAL_FIELDS = {
    "/local/health": {"project": None, "build": None, "desktopVersion": None, "desktopBuild": None},
    "/local/move-sidebar": {"project": None, "beforeProject": None},
    "/local/tray-wait": {"ack": None},
    "/local/delete-project": {"confirmName": None},
    "/local/ssh-project": {"target": None},
    "/local/generate-image-batch": {"aspectRatio": LEGACY_IMAGE_RATIO},
    "/local/draft-models": {"project": None},
    "/local/home-status": {"chat": None},
    "/local/start-home-turn": {"reviewer": None, "stage": "locked", "trackReceipt": False},
    "/local/send-turn": {"reviewer": None, "decision": None, "trackReceipt": False},
    "/local/start-goal": {"reviewer": None},
}


class DesktopServer(ThreadingHTTPServer):
    request_queue_size = socket.SOMAXCONN
    daemon_threads = False
    allow_reuse_address = False
    _docker_gate = None

    def server_bind(self):
        self._close_lock = Lock()
        self._shutdown_thread = None
        self._closed = False
        self._shutting_down = False
        self.handlers = BoundedSemaphore(MAX_HANDLERS)
        self.streams = BoundedSemaphore(MAX_STREAMS)
        self.active_requests = set()
        self.idle_connections = set()
        self.event_waiters = set()
        self.active_lock = Lock()
        if hasattr(socket, "SO_EXCLUSIVEADDRUSE"):
            self.socket.setsockopt(socket.SOL_SOCKET, socket.SO_EXCLUSIVEADDRUSE, 1)
        elif sys.platform == "darwin" and self.server_address[0] == "127.0.0.1":
            # WebKit closes active connections on quit. Rebind through TIME_WAIT
            # without allowing a second listener to share the running service.
            self.allow_reuse_address = True
        super().server_bind()
        if sys.platform == "linux" and os.getpid() == 1 and os.environ.get("SCIAUTO_CONTAINER_MODE") == "1":
            self._docker_gate = _mod("local_update_idle").docker_listener()

    def service_actions(self):
        # Cooperate with the existing serve_forever loop. Do not start a worker.
        if self._docker_gate is not None:
            with self.active_lock:
                if self._docker_gate is not None:
                    self._docker_gate.poll(self)

    def _admission_closed(self):
        return self._shutting_down or (self._docker_gate is not None and self._docker_gate.lease is not None)

    def process_request(self, request, client_address):
        with self.active_lock:
            admitted = not self._admission_closed() and self.handlers.acquire(blocking=False)
            if admitted:
                self.active_requests.add(request)
        if not admitted:
            self.shutdown_request(request)
            return
        try:
            super().process_request(request, client_address)
        except BaseException:
            self._release_request(request)
            raise

    def _release_request(self, request):
        with self.active_lock:
            self.active_requests.discard(request)
            self.idle_connections.discard(request)
            self.event_waiters.discard(request)
            self.handlers.release()

    def keepalive(self, request, idle):
        with self.active_lock:
            if self._admission_closed() or request not in self.active_requests:
                return False
            if idle:
                self.idle_connections.add(request)
            else:
                self.idle_connections.discard(request)
            return True

    @contextmanager
    def waiting_for_events(self, request):
        # Only the authenticated, read-only event subscription while blocked on
        # the bus. Sending frames, terminal output, HTTP bodies etc. stay active.
        with self.active_lock:
            if request in self.active_requests:
                self.event_waiters.add(request)
        try:
            yield
        finally:
            with self.active_lock:
                self.event_waiters.discard(request)

    def _only_update_connection(self, expected=1):
        if len(self.active_requests - self.idle_connections - self.event_waiters) != expected:
            return False
        idle = list(self.idle_connections)
        return not idle or not any(select.select(idle, [], idle, 0))

    def process_request_thread(self, request, address):
        try:
            super().process_request_thread(request, address)
        finally:
            self._release_request(request)

    def _signal_closing(self):
        with self.active_lock:
            self._shutting_down = True
            active = tuple(self.active_requests - self.event_waiters)
            if hasattr(self, "closing"):
                self.closing.set()
            if self._docker_gate is not None:
                self._docker_gate.close()
                self._docker_gate = None
        bus = getattr(getattr(self, "library", None), "event_bus", None)
        if bus is not None:
            bus.wake()
        for request in active:
            try:
                request.shutdown(socket.SHUT_RD)
            except OSError:
                pass

    def diagnostic_secret(self):
        return getattr(self, "authorization", b"").removeprefix(b"Bearer ").decode("ascii")

    def handle_error(self, request, client_address):
        print(redact(traceback.format_exc(), secret=self.diagnostic_secret()), file=sys.stderr, end="")

    def shutdown(self):
        self._signal_closing()
        super().shutdown()

    def request_quit(self):
        with self.active_lock:
            if not self._shutting_down:
                self._begin_quit_locked()
        return {"closing": True}

    def _begin_quit_locked(self):
        thread = Thread(target=self.shutdown, name="SCIAuto shutdown", daemon=True)
        thread.start()  # The worker first takes active_lock, so start failure leaves us running.
        self._shutdown_thread = thread
        self._shutting_down = True
        self.closing.set()

    def request_update_stop(self, pid, stop):
        refused = dict(pid=os.getpid(), idle=False, closing=False, reason="unknown")
        # Windows venv python.exe waits for the actual interpreter. The setup
        # process pins that direct launcher's PID and creation time throughout.
        launcher = sys.platform == "win32" and sys.prefix != sys.base_prefix and pid == os.getppid()
        if (type(pid) is not int or pid <= 0 or (pid != os.getpid() and not launcher) or type(stop) is not bool
                or self.bind_host != "127.0.0.1" or getattr(self, "trial", False)
                or os.environ.get("SCIAUTO_CONTAINER_MODE") == "1"
                or not os.environ.get("SCIAUTO_BROWSER_URL_FILE")):
            return refused
        refused["pid"] = pid
        deadline = time.monotonic() + 4
        try:
            gate = _mod("local_update_idle")
            # Serialize admission with shutdown, including requests on reused sockets.
            with self.active_lock:
                if self._closed or self._shutting_down or self.closing.is_set():
                    return refused
                if not self._only_update_connection():
                    return dict(refused, reason="connections")
                with gate.idle(self, deadline):
                    if time.monotonic() >= deadline:
                        return refused
                    if not self._only_update_connection():
                        return dict(refused, reason="connections")
                    if stop:
                        self._begin_quit_locked()
                    return dict(pid=pid, idle=True, closing=stop)
        except Exception as exc:
            if "gate" in locals() and isinstance(exc, gate.Active):
                refused["reason"] = exc.reason
            return refused

    def server_close(self):
        # Unwind in reverse order. Even a failing device must leave no listener or workers behind.
        with self._close_lock, ExitStack() as close:
            if self._closed:
                return
            self._closed = True
            if hasattr(self, "notebooks"):
                close.callback(self.notebooks.close_all)
            close.callback(super().server_close)
            if hasattr(self, "library"):
                close.callback(_close_optional_pools)
            if hasattr(self, "document_devices"):
                close.callback(self.document_devices.close)
            scheduler = getattr(self, "_automation_scheduler", None)
            if scheduler is not None:
                close.callback(scheduler.stop, timeout=3)
            for name in ("gui_views", "remote_terminals", "terminals"):
                device = getattr(self, name, None)
                if device is not None:
                    close.callback(device.close_all)
            self._signal_closing()
            # A quit response can reach the client before serve_forever leaves select().
            if self._shutdown_thread is not None:
                self._shutdown_thread.join(timeout=3)
            if hasattr(self, "notebooks"):
                self.notebooks.closing.set()


def _close_optional_pools():
    for name, method in (("workbench.process_monitor", "cleanup_mcp_stdio_pool"),
                         ("workbench.science_precision", "shutdown_persistent_kernels")):
        module = sys.modules.get(name)
        if module is not None:
            try:
                getattr(module, method)()
            except Exception:
                logging.getLogger(__name__).debug("Could not close %s", name, exc_info=True)


def _lazy_lib_route(mod_name: str, fn_name: str, library):
    def _route(*args, **kwargs):
        return getattr(_mod(mod_name), fn_name)(library, *args, **kwargs)

    return _route


def desktop_socket(root, library, port):
    bind_host = os.environ.get("SCIAUTO_BIND_HOST", "127.0.0.1").strip() or "127.0.0.1"
    cached_files = getattr(local_assets, "cached_manifest_for", lambda _r: None)(root)
    handler = partial(WorkbenchHandler, root=root, files=cached_files if cached_files is not None else inventory(root))
    if port is not None:
        srv = DesktopServer((bind_host, port), handler)
        srv.bind_host = bind_host
        return srv
    origin = hashlib.sha256(str(library.personal_path).casefold().encode()).digest()
    preferred = 49152 + int.from_bytes(origin[:2], "big") % 16384
    try:
        srv = DesktopServer((bind_host, preferred), handler)
        srv.bind_host = bind_host
        return srv
    except OSError as error:
        if error.errno not in (errno.EADDRINUSE, errno.EACCES, 10048, 10013):
            raise
        srv = DesktopServer((bind_host, 0), handler)
        srv.bind_host = bind_host
        return srv


def server_for(root, library, port=0, *, trial=False):
    server = desktop_socket(root, library, port)
    server.trial = trial
    try:
        return _configure_server(server, library)
    except BaseException:
        server.server_close()
        raise


def _configure_server(server, library):
    from local_storage_check import preflight

    library.storage_preflight = preflight(library)
    key = issue_bootstrap()
    server.library = library
    server.closing = library.live.closing
    server.notebooks = library.notebooks
    server.terminals = library.terminals
    server.remote_terminals = library.remote_terminals
    server.gui_views = library.gui_views
    server.document_devices = library.document_devices
    server.authorization = ("Bearer " + key).encode()
    server.instance = hashlib.sha256(key.encode("ascii")).hexdigest()
    from local_health import Health
    server.routes = {
        "/local/health": (Health(server), ("project", "build", "desktopVersion", "desktopBuild")),
        "/local/storage-preflight": (lambda: library.storage_preflight, ()),
        "/local/projects": (getattr(library, "visible_projects", library.projects), ()), "/local/create": (library.create, ("name",)),
        "/local/ensure-project": (library.ensure_default_project, ()),
        "/local/stage-attachment": (library.stage_attachment, ("project", "name", "encoded")),
        "/local/lab-resources": (library.lab_resources, ("project", "op", "args")),
        "/local/science-inspect": (
            lambda project, item, options=None: library.lab_resources(
                project, "science-inspect", {"item": item, "options": options}
            ),
            ("project", "item", "options"),
        ),
        "/local/process-monitor": (lambda project: library.lab_resources(project, "r16-process-monitor", {"action": "snapshot"}), ("project",)),
        "/local/automations": (library.automations_rpc, ("project", "op", "args")),
        "/local/mission-control": (library.mission_control_rpc, ("project", "op", "args")),
        "/local/model-providers": (library.model_providers_rpc, ("project", "op", "args")),
        "/local/ecosystem": (library.ecosystem_rpc, ("project", "op", "args")),
        "/local/release-info": (library.release_info_rpc, ("project", "op", "args")),
        "/local/inline-edit": (library.inline_edit_rpc, ("project", "args")),
        "/local/doctor": (lambda project: library.lab_resources(project, "r16-doctor", {}), ("project",)), "/local/side-chat": (
            lambda project, chat, question, model: library.lab_resources(
                project, "r16-side-chat", {"chat": chat, "question": question, "model": model}
            ),
            ("project", "chat", "question", "model"),
        ),
        "/local/mentions": (lambda project, chat, scope, query: library.lab_resources(project, "r16-mentions", {"chat": chat, "scope": scope, "query": query}), ("project", "chat", "scope", "query")),
        "/local/clone-project": (library.clone_project, ("project", "title")), "/local/delete-project": (library.delete_project, ("project","confirmName")),
        "/local/delete-task": (library.delete_task, ("project", "chat")),
        "/local/tray-status": (lambda: {"available": False, "enabled": False}, ()),
        "/local/ticket-options": (_lazy_lib_route("local_tickets", "options", library), ("project",)),
        "/local/ticket-prepare": (_lazy_lib_route("local_tickets", "prepare", library), ("project", "intent", "draft")),
        "/local/ticket-send": (_lazy_lib_route("local_tickets", "send", library), ("project", "intent")),
        "/local/ticket-list": (_lazy_lib_route("local_ticket_threads", "rows", library), ("project",)),
        "/local/ticket-thread": (_lazy_lib_route("local_ticket_threads", "detail", library), ("project", "receipt")),
        "/local/ticket-reply": (_lazy_lib_route("local_ticket_threads", "respond", library), ("project", "receipt", "intent", "content", "attachments")),
        "/local/ticket-seen": (_lazy_lib_route("local_ticket_threads", "mark", library), ("project", "receipt", "last")),
        "/local/ticket-reply-file": (_lazy_lib_route("local_ticket_threads", "file", library), ("project", "receipt", "reply", "index")),
        "/local/ticket-file": (_lazy_lib_route("local_tickets", "file", library), ("project", "receipt", "index")),
        "/local/download-folder": (_lazy_lib_route("local_downloads", "settings", library), ("op", "version")),
        "/local/save-download": (_lazy_lib_route("local_downloads", "receive", library), ()),
        "/local/quit": (server.request_quit, ()),
        "/local/stop-for-update": (lambda pid, stop: server.request_update_stop(pid, stop), ("pid", "stop")),
        "/local/tool-events": (library.tool_events, ("project", "chat", "after")),
        "/local/stop-turn": (library.stop_turn, ("project", "chat", "job")),
        "/local/fork-chat": (library.fork_chat, ("project", "chat", "intent")),
        "/local/compact-chat": (library.compact_chat, ("project", "chat")),
        "/local/fork-turn": (library.fork_turn, ("project", "chat", "intent", "turn")), "/local/open": (library.open, ("project",)),
        "/local/new-chat": (library.new_chat, ("project",)),
        "/local/host-file": (library.host_file, ("project", "item")),
        "/local/host-office-pdf": (library.host_office_pdf, ("project", "item")),
        "/local/host-download": (library.host_download, ("project", "item")), "/local/host-index": (library.host_index, ("project",)),
        "/local/history": (library.history, ("project", "chat")), "/local/navigation": (library.navigation, ("query",)),
        "/local/link-preview": (lambda url: _mod("local_link_card").preview(url), ("url",)),
        "/local/archives": (library.archives, ()),
        "/local/personal-chat": (library.new_personal_chat, ()),
        "/local/agent-file": (library.agent_file, ()),
        "/local/completions": (library.completions, ("cursor",)),
        "/local/terminal-workspace": (library.terminals.workspace, ("cols", "rows")),
        "/local/terminal-create": (library.terminals.create, ("intent", "cols", "rows")),
        "/local/terminal-reorder": (library.terminals.reorder, ("session", "after")),
        "/local/terminal-attach": (library.terminals.attach, ("session",)),
        "/local/terminal-detach": (library.terminals.detach, ("connection",)),
        "/local/terminal-read": (library.terminals.read, ("session", "cursor")),
        "/local/terminal-write": (library.terminals.write, ("session", "sequence", "input")),
        "/local/terminal-resize": (library.terminals.resize, ("session", "cols", "rows")),
        "/local/terminal-close": (library.terminals.close, ("session",)),
        "/local/draft-models": (library.draft_models, ("project",)),
        "/local/uninstall-project-skill": (library.uninstall_project_skill, ("project","slug","version")),
        "/local/home-status": (library.home_status, ("project", "intent", "chat")),
        "/local/ack-home-turn": (library.ack_home_turn, ("project", "chat", "intent")),
        "/local/start-home-turn": (library.start_home_turn, ("project", "version", "model", "intent", "prompt", "folder", "files", "options", "stage", "reviewer", "trackReceipt")),
        "/local/start-task": (library.start_task, ("project", "version", "model", "intent", "prompt", "folder", "files")),
        "/local/document-device": (library.document_device, ("project", "chat", "kind", "op", "args")),
        "/local/host-edit-source": (library.host_edit_source, ("project", "item")),
        "/local/editor-draft": (_lazy_lib_route("local_editor_drafts", "handle", library), ("project", "chat", "op", "args")),
        "/local/host-edit-compare": (library.host_edit_compare, ("project", "path", "origin", "content")),
        "/local/host-edit-save": (library.host_edit_save, ("project", "item", "base", "content", "intent")),
        "/local/clean-start": (library.clean_start, ("project", "chat", "item", "checksum")),
        "/local/data-dictionary": (library.data_dictionary, ("project", "chat", "item", "checksum")),
        "/local/data-fields": (library.data_fields, ("project", "chat", "item")),
        "/local/replay-figure": (library.replay_figure, ("project", "chat", "image")),
        "/local/panel-redraw": (library.panel_redraw, ("project", "chat", "image", "version", "target", "box", "note", "intent")),
        "/local/data-figure": (library.data_figure, ("project", "chat", "item", "checksum", "intent", "settings")),
        "/local/conversation": (library.conversation, ("project", "chat")),
        "/local/conversation-progress": (library.conversation_progress, ("project", "chat", "revision")),
        "/local/turn-preview": (library.turn_preview, ("project", "chat")),
        "/local/models": (library.models, ("project", "chat")),
        "/local/choose-stage": (library.choose_stage, ("project", "chat", "version", "model", "stage", "previous")),
        "/local/choose": (library.choose, ("project", "chat", "version", "model")),
        "/local/send-turn": (library.send_turn, ("project", "chat", "version", "model", "intent", "prompt", "options", "files", "reviewer", "decision", "trackReceipt")),
        "/local/send": (library.send, ("project", "chat", "version", "model", "intent", "prompt")),
    }
    from local_login_startup import Startup, routes as startup_routes
    from workbench import automations

    bind_desktop_routes(server.routes, library)
    if getattr(server, "trial", False):
        server.routes = _mod("local_trial").preview_routes(server.routes)
    else:
        server.routes.update(startup_routes(getattr(library, "login_startup", None) or Startup()))
        server._automation_scheduler = automations.start_scheduler(library)
    return server, f"http://127.0.0.1:{server.server_port}/#{key}"


@contextmanager
def _source_desktop_integrations(server, url, library, args):
    if args.no_browser:
        yield None
        return
    bridge = None
    scope = contextmanager(lambda: (yield None))()
    desktop_root = library.root / ".desktop-state"
    try:
        if (_FRONTEND_DIR / "local_notification_desktop.py").is_file():
            from local_notification_desktop import for_install

            bridge = for_install(desktop_root, _REPO_ROOT, library, library.root)
            if bridge:
                library.native_notices = bridge
                server.routes["/local/system-notification"] = (bridge.publish, ("project", "chat", "job", "status"))
                if bridge.acquire():
                    bridge.start(url)
        open_desktop = None
        if (_REPO_ROOT / "release" / "SCIAutoTray.exe").is_file() and (_FRONTEND_DIR / "local_login_instance.py").is_file():
            from local_login_instance import DesktopInstance, watch_desktop
            from types import SimpleNamespace

            inst_args = SimpleNamespace(root=desktop_root, login_startup=False)
            scope = DesktopInstance(desktop_root)
            instance = scope.__enter__()
            if instance.owner:
                open_desktop = watch_desktop(instance, inst_args, server, url, _REPO_ROOT)
        yield open_desktop
    except Exception:
        yield None
    finally:
        try:
            scope.__exit__(None, None, None)
        except Exception as _exc:
            logging.getLogger(__name__).debug("request scope exit cleanup error: %s", _exc)
        if bridge:
            bridge.close()


def _serve(server):
    import signal
    from threading import current_thread, main_thread

    container = os.name == "posix" and os.environ.get("SCIAUTO_CONTAINER_MODE") == "1"
    previous = None
    if container and current_thread() is main_thread():
        # Leave the blocking server loop before doing any file I/O.
        previous = signal.signal(signal.SIGTERM, signal.default_int_handler)
    try:
        try:
            server.serve_forever()
        except KeyboardInterrupt:
            pass
        if container:
            from workbench.program_recovery import revoke_container_resumes
            revoke_container_resumes()
    finally:
        if previous is not None:
            signal.signal(signal.SIGTERM, previous)


def main():
    from workbench.models import ensure_agy_gateway

    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--workspace", type=Path, help="已还原的 SCIAuto 渲染目录")
    default_library = DEFAULT_HOME.parent / "sciauto-projects"
    if not default_library.is_dir():
        default_library = (
            Path(os.environ.get("LOCALAPPDATA") or os.environ.get("XDG_DATA_HOME") or Path.home() / ".local/share") / "SCIAuto" / "projects"
        )
    parser.add_argument("--library", type=Path, default=default_library)
    parser.add_argument("--project", action="append", type=Path, default=[])
    parser.add_argument("--port", type=int)
    parser.add_argument("--worker-release", type=Path, help="冻结 Worker 介质和安装清单目录")
    parser.add_argument("--no-browser", action="store_true")
    parser.add_argument("--safe-mode", action="store_true", help="启动安全恢复模式（跳过可选第三方连接器自动预热）")
    parser.add_argument("--bootstrap-pipe", type=int, help=argparse.SUPPRESS)
    args = parser.parse_args()
    if args.safe_mode:
        os.environ["SCIAUTO_SAFE_MODE"] = "1"
    library = Library(args.library, args.project, ensure_agy_gateway(), worker_release=args.worker_release)
    server, url = server_for(local_assets.build(args.workspace), library, args.port)
    from sciauto.launch_output import container_bootstrap, local_state_bootstrap

    with server, ExitStack() as lifetime, _source_desktop_integrations(server, url, library, args) as open_desktop:
        browser_url_file = (os.environ.get("SCIAUTO_BROWSER_URL_FILE") or "").strip()
        if args.no_browser and browser_url_file:
            lifetime.enter_context(local_state_bootstrap(url, Path(browser_url_file)))
        elif args.no_browser and args.bootstrap_pipe is None and os.environ.get("SCIAUTO_CONTAINER_MODE") == "1":
            lifetime.enter_context(container_bootstrap(url))
        if args.no_browser:
            from sciauto.launch_output import announce

            announce(url, args.bootstrap_pipe)
        else:
            if open_desktop:
                Thread(target=open_desktop, name="SCIAuto workbench", daemon=True).start()
            else:
                open_ego(url)
            print("正在使用 ego 打开 SCIAuto。按 Ctrl+C 退出。")
        sys.stdout.flush()
        _serve(server)
    library.wait_for_exit()


def open_ego(url, receipt=False, name=None):
    if name is None:
        name = "SCIAuto " + str(urlsplit(url).port)
    if receipt and " · " not in name:
        name += " · " + secrets.token_hex(8)
    script = (
        "const t = await taskSpace("
        + json.dumps(name)
        + ");const p = t.page('p1'); await p.goto("
        + json.dumps(url)
        + ");"
        + ("console.log('SCIAUTO_SPACE='+t.spaceId);" if receipt else "")
        + "await t.finish({keep:['p1']});"
    )
    if receipt:
        result = subprocess.run(
            ["ego-browser", "nodejs"],
            input=script.encode("ascii"),
            stdout=subprocess.PIPE,
            stderr=subprocess.STDOUT,
            timeout=65,
            check=True,
            creationflags=_NO_WINDOW,
        )
        marker = re.search(rb"(?m)^SCIAUTO_SPACE=(\d+)\s*$", result.stdout)
        if not marker:
            raise RuntimeError("ego 未确认目标窗口")
        return int(marker[1])
    if not receipt:
        import shutil as _shutil
        if _shutil.which("ego-browser") is None:
            import webbrowser as _webbrowser
            _webbrowser.open(url)
            return None
    child = subprocess.Popen(["ego-browser", "nodejs"], stdin=subprocess.PIPE, stdout=subprocess.DEVNULL)
    with child.stdin:
        child.stdin.write(script.encode("ascii"))
    return child


def close_ego_desktop(space, name, authority):
    script = (
        "const id="
        + json.dumps(space)
        + ",name="
        + json.dumps(name)
        + ",origin="
        + json.dumps("http://" + authority)
        + ";const row=(await listTaskSpaces()).find(s=>s.id===id&&s.name===name&&s.ownership==='user');"
        "if(row){const t=await claimTaskSpace(id);const tabs=await t.tabs();"
        "const pages=[];for(const tab of tabs)pages.push(await t.adopt(tab.page));"
        "const own=tabs.length===1&&new URL(tabs[0].url).origin===origin;"
        "await t.finish({keep:own?[]:pages.map(p=>p.label)});}"
    )
    try:
        subprocess.run(
            ["ego-browser", "nodejs"],
            input=script.encode("ascii"),
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            timeout=12,
            creationflags=_NO_WINDOW,
        )
    except (OSError, subprocess.TimeoutExpired):
        pass


if __name__ == "__main__":
    main()
