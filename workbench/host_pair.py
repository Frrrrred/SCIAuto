"""TLS-pinned pairing between a Docker container workbench and the host Windows CC Switch gateway (`workbench/host_pair.py`).

Includes:
- Dynamic CC Switch catalog & traffic/package quota bridge (`/v1/cc-switch-status`, `/v1/host-providers`, `/v1/models`, `/v1/messages`);
- Exact sanitized passthrough of upstream `4xx/5xx` JSON errors (e.g. `429 usage_limit_reached`) without swallowing them into generic `502`/`PermissionError`;
- Hot X.509 certificate rotation (`rotate_pair_certificate`) before 30-day certificate expiry, paired with atomic `host.pem` + `pair.json` reload on the container side.
"""
from __future__ import annotations

from contextlib import contextmanager, nullcontext
from hashlib import sha256
from http.client import HTTPException, HTTPResponse, HTTPSConnection
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import hmac
import io
import json
from pathlib import Path
import re
import secrets
import shutil
import socket
import ssl
import stat
import subprocess
import sys
import tempfile
import time

from sciauto import route_policy
from sciauto.catalog import MAX_CATALOG_BYTES, parse_catalog
from sciauto.contracts import DomainError
from sciauto.http_admission import Inbound, SlotLimited

HOST = "host.docker.internal"
MAX_BODY = 32 << 20
MAX_REPLY = 64 << 20
CERT_VALIDITY_DAYS = 30
CERT_RENEW_BEFORE_SEC = 7 * 86400


def _locate_openssl(explicit=None):
    if explicit:
        return explicit
    found = shutil.which("openssl")
    if found:
        return found
    py_dir = Path(sys.executable).resolve().parent
    candidates = [
        py_dir / "Library" / "bin" / "openssl.exe",
        py_dir / "openssl.exe",
    ]
    if sys.platform == "win32":
        candidates.extend(
            [
                Path("C:/Program Files/Git/usr/bin/openssl.exe"),
                Path("C:/Program Files/Git/mingw64/bin/openssl.exe"),
            ]
        )
    for cand in candidates:
        if cand.is_file():
            return str(cand)
    return None


# Windows PowerShell 5.1 with .NET Framework 4.7.2+. CNG creates an ephemeral
# key. No certificate store or profile is involved, including during renewal.
_WINDOWS_CERTIFICATE = r"""
using namespace System.Security.Cryptography
using namespace System.Security.Cryptography.X509Certificates
$ErrorActionPreference = 'Stop'
function Write-PairPem([string]$name, [string]$kind, [byte[]]$bytes) {
    $data = [Convert]::ToBase64String($bytes, [Base64FormattingOptions]::InsertLineBreaks)
    $pem = "-----BEGIN $kind-----`n$data`n-----END $kind-----`n"
    [IO.File]::WriteAllText($name, $pem, [Text.Encoding]::ASCII)
}
$rsa = [RSACng]::new(3072)
try {
    $req = [CertificateRequest]::new("CN=$env:PAIR_HOST", $rsa, [HashAlgorithmName]::SHA256, [RSASignaturePadding]::Pkcs1)
    $san = [SubjectAlternativeNameBuilder]::new()
    $san.AddDnsName($env:PAIR_HOST)
    $san.AddDnsName('localhost')
    $san.AddIpAddress([Net.IPAddress]::Loopback)
    $req.CertificateExtensions.Add($san.Build())
    $now = [DateTimeOffset]::UtcNow
    $cert = $req.CreateSelfSigned($now, $now.AddDays([int]$env:PAIR_DAYS))
    try {
        Write-PairPem 'host.pem' 'CERTIFICATE' $cert.RawData
        Write-PairPem 'key.pem' 'PRIVATE KEY' ($rsa.Key.Export([CngKeyBlobFormat]::Pkcs8PrivateBlob))
    } finally { $cert.Dispose() }
} finally { $rsa.Dispose() }
"""


def _windows_certificate(directory: Path, days: int) -> None:
    import ctypes

    # Locate the system executable independently of PATH and the working directory.
    buf = ctypes.create_unicode_buffer(32768)
    n = ctypes.windll.kernel32.GetSystemDirectoryW(buf, len(buf))
    if not 0 < n < len(buf):
        raise OSError("无法定位 Windows 系统目录")
    system = Path(buf.value)
    shell = system / "WindowsPowerShell/v1.0/powershell.exe"
    env = {"SystemRoot": str(system.parent), "WINDIR": str(system.parent),
           "TEMP": str(directory), "TMP": str(directory), "PAIR_HOST": HOST, "PAIR_DAYS": str(int(days))}
    try:
        subprocess.run([str(shell), "-NoLogo", "-NoProfile", "-NonInteractive", "-Command", _WINDOWS_CERTIFICATE],
                       cwd=directory, env=env, check=True, timeout=30, creationflags=subprocess.CREATE_NO_WINDOW,
                       stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    except (OSError, subprocess.SubprocessError) as exc:
        raise OSError("Windows 无法生成配对证书，请检查系统 PowerShell、.NET 或可用的 OpenSSL。") from exc


def _openssl_certificate(openssl_bin, cert, key, days):
    config = cert.with_name("openssl.cnf")
    config.write_text("[req]\ndistinguished_name=dn\n[dn]\n", encoding="ascii")
    san = f"DNS:{HOST},DNS:localhost,IP:127.0.0.1"
    subprocess.run(
        [
            openssl_bin,
            "req",
            "-config",
            str(config),
            "-x509",
            "-newkey",
            "rsa:3072",
            "-nodes",
            "-days",
            str(int(days)),
            "-sha256",
            "-subj",
            "/CN=" + HOST,
            "-addext",
            "subjectAltName=" + san,
            "-keyout",
            str(key),
            "-out",
            str(cert),
        ],
        check=True,
        capture_output=True,
        timeout=30,
    )


def _server_identity(openssl_bin, days):
    """Load the TLS key only in a private staging directory, never in the shared mount."""
    from .identity import private_directory

    with tempfile.TemporaryDirectory(prefix="sciauto-host-identity-") as tmp:
        directory = Path(tmp) / "private"
        private_directory(directory)
        cert, key = directory / "host.pem", directory / "key.pem"
        if openssl_bin:
            _openssl_certificate(openssl_bin, cert, key, days)
        elif sys.platform == "win32":
            _windows_certificate(directory, days)
        else:
            raise FileNotFoundError("生成临时证书需要已有 OpenSSL")
        context = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
        context.minimum_version = ssl.TLSVersion.TLSv1_2
        context.load_cert_chain(cert, key)
        pem = cert.read_bytes()
        fingerprint = sha256(ssl.PEM_cert_to_DER_cert(pem.decode("ascii"))).hexdigest()
        return context, pem, fingerprint


def _paired_route(item, authorization):
    route = getattr(item, "route_sha256", "")
    if not route:
        return ""
    # Scope the revision to this pairing. Never expose the host's local route
    # digest or confuse identical loopback addresses in different machines.
    return hmac.new(authorization, f"{item.id}\0{route}".encode(), sha256).hexdigest()


def _isolate_continuation(body, model, authorization):
    """A different desktop pairing must never address a previous pairing's idle client."""
    from .official_session import FIELD, ticket
    mark = ticket(body)
    body.pop(FIELD,None)
    if mark and model.id.startswith("ccs-via-official--") and model.route_sha256:
        scope,n = mark
        payload = f"official-session-v1\0{_paired_route(model,authorization)}\0{scope}".encode()
        body[FIELD] = dict(scope=hmac.new(authorization,payload,sha256).hexdigest(),order=n)


def _rows(items, allowed, descriptions: dict[str, str] | None = None, *, authorization=None):
    from sciauto.catalog import published_options
    allow_all = "*" in allowed
    desc_map = descriptions or {}
    out = []
    for i in items:
        if not (allow_all or i.id in allowed):
            continue
        if route_policy.paid(i.id, i.display_name):
            continue
        desc = desc_map.get(i.id) or (f"Paired host · Route · {i.window_label}" if i.window_label else "")
        row = {"type": "model", "id": i.id, "display_name": i.display_name, "description": desc}
        row.update(published_options(i))
        route = _paired_route(i, authorization) if authorization else getattr(i, "route_sha256", "")
        if route:
            row["sciautoRouteSha256"] = route
        out.append(row)
    return out


def paired_catalogue_view(entry: dict, allowed) -> dict:
    """Model grants do not authorize host configuration or account-wide usage."""
    if "*" in allowed:
        return entry
    view = {key: entry[key] for key in ("localProxyStatus", "running", "admitted", "installed") if key in entry}
    for field, count in (("models", "modelCount"), ("localProxyModels", "localProxyModelCount")):
        if field in entry or count in entry:
            models = [{key: model[key] for key in ("id", "label") if key in model}
                      for model in entry.get(field, ()) if model.get("id") in allowed]
            view[field], view[count] = models, len(models)
    return view


def _reply_parts(reply):
    size = 0
    while chunk := reply.read1(65536):
        size += len(chunk)
        if size > MAX_REPLY:
            raise ValueError("配对宿主响应超过上限")
        yield chunk


def _copy_reply(reply, write):
    for chunk in _reply_parts(reply):
        write(chunk)


def _observe_reply(reply, write, model, pin, expires):
    from sciauto.messages import parse_chunks
    from . import telemetry

    def forwarded():
        for chunk in _reply_parts(reply):
            write(chunk)
            yield chunk

    chunks = forwarded()
    usage, envelope = {}, {}
    try:
        parse_chunks(chunks, model, lambda *_: None, usage, strict_model=True, envelope=envelope)
    except (ValueError, TypeError, KeyError):
        for _ in chunks:
            pass
        return
    provider_id = envelope.get("id")
    token = reply.headers.get("X-SCIAuto-Round", "")
    identity = None
    if isinstance(provider_id, str) and 0 < len(provider_id) <= 256:
        identity = ("provider", provider_id)
    elif re.fullmatch("[0-9a-f]{32}", token):
        identity = ("pair", token)
    telemetry.record_gateway_round(
        host="paired_host",
        model=model,
        input_tokens=usage.get("input_tokens"),
        output_tokens=usage.get("output_tokens"),
        cache_read_tokens=usage.get("cache_read_input_tokens"),
        estimated=usage.get("estimated", False),
        stream_mode="unobserved",
        paired_identity=(pin, expires, identity) if identity else None,
    )


_SECRET_SCRUB_RE = re.compile(
    r"(?:sk-[A-Za-z0-9_-]{10,}|ccs-[A-Za-z0-9_-]{16,}|Bearer\s+[A-Za-z0-9._~+/=-]{10,}|(?<=x-api-key[\"':=\s])[A-Za-z0-9._-]{10,})",
    re.IGNORECASE,
)


def _sanitize_upstream_error_bytes(raw: bytes) -> bytes:
    if not raw:
        return b'{"error":{"message":"Upstream request failed"}}'
    text = raw.decode("utf-8", errors="replace")
    scrubbed = _SECRET_SCRUB_RE.sub("[REDACTED]", text)
    return scrubbed.encode("utf-8")


class _UpstreamHttpError(Exception):
    def __init__(self, status: int, body: bytes):
        super().__init__(f"upstream HTTP {status}")
        self.status = status
        self.body = _sanitize_upstream_error_bytes(body)


def _pair_stamp(folder):
    """A revoked grant must not survive an unreadable or replaced mount."""
    if not stat.S_ISDIR(folder.lstat().st_mode):
        raise ValueError("宿主配对挂载无效")
    files = [(folder / name).lstat() for name in ("pair.json", "host.pem")]
    if not all(stat.S_ISREG(st.st_mode) for st in files):
        raise ValueError("宿主配对文件无效")
    return tuple((st.st_ino, st.st_mtime_ns, st.st_ctime_ns, st.st_size) for st in files)


def _grant_config(path):
    config = json.loads(path.read_text("utf8"))
    if not isinstance(config, dict) or config.get("transport", "tcp") not in ("tcp", "unix"):
        raise ValueError("宿主配对配置无效")
    port, expires = config.get("port"), config.get("expires")
    if type(port) is not int or not 1 <= port <= 65535 or type(expires) is not int:
        raise ValueError("宿主配对配置无效")
    for field in ("sha256", "token"):
        value = config.get(field)
        if not isinstance(value, str) or not re.fullmatch("[0-9a-f]{64}", value):
            raise ValueError("宿主配对配置无效")
    return config


class HostPair:
    def __init__(self, folder, *, host: str | None = None):
        self._folder = Path(folder)
        self._host = str(host or "").strip()
        self._load_from_folder()

    @property
    def token(self) -> str:
        return self._token

    def _load_from_folder(self):
        folder = self._folder
        pair_file = folder / "pair.json"
        pem_file = folder / "host.pem"
        stamp = _pair_stamp(folder)
        config = _grant_config(pair_file)
        models = config.get("models")
        if not isinstance(models, list) or not models or not all(isinstance(i, str) and i for i in models):
            raise ValueError("宿主配对配置无效")
        ctx = ssl.create_default_context(cafile=str(pem_file))
        ctx.minimum_version = ssl.TLSVersion.TLSv1_2
        if stamp != _pair_stamp(folder):
            raise ValueError("宿主配对正在更新，请重试")
        self.port, self.expires = config["port"], config["expires"]
        self.pin, self._token = config["sha256"], config["token"]
        self.allowed = frozenset(models)
        self.ctx = ctx
        self._native_socket = config.get("transport") == "unix"
        self._pair_stamp = stamp

    def _reload_if_changed(self):
        folder = getattr(self, "_folder", None)
        if folder is None:
            return
        if _pair_stamp(folder) != self._pair_stamp:
            self._load_from_folder()

    def _connection(self, timeout):
        host = getattr(self, "_host", "") or HOST
        if getattr(self, "_native_socket", False):
            if sys.platform != "linux":
                raise ValueError("此平台不支持 Linux 本机配对")
            from .pair_socket import SocketHTTPSConnection
            return SocketHTTPSConnection(self._folder, host, self.port, timeout=timeout, context=self.ctx)
        return HTTPSConnection(host, self.port, timeout=timeout, context=self.ctx)

    @contextmanager
    def _response(self, path, data=None, *, dispatch_model=None, expect_json=False, allow_json_error=False,
                  expected_route="", send_scope=nullcontext, deadline=None):
        def remaining(limit):
            if deadline is None:
                return limit
            left = deadline - time.monotonic()
            if left <= 0:
                raise TimeoutError("配对请求已超时")
            return min(left, limit)
        self._reload_if_changed()
        if time.time() >= self.expires:
            raise PermissionError("本次宿主配对已过期")
        if path in ("/v1/host-providers", "/v1/host-hindsight", "/v1/host-dsh") and "*" not in self.allowed:
            raise PermissionError("当前配对仅允许使用已授权模型")
        connection = self._connection(remaining(15))
        try:
            try:
                connection.connect()
            except ssl.SSLError:
                connection.close()
                self._load_from_folder()
                connection = self._connection(remaining(15))
                connection.connect()
            if not hmac.compare_digest(self.pin, sha256(connection.sock.getpeercert(binary_form=True)).hexdigest()):
                connection.close()
                self._load_from_folder()
                connection = self._connection(remaining(15))
                connection.connect()
                if not hmac.compare_digest(self.pin, sha256(connection.sock.getpeercert(binary_form=True)).hexdigest()):
                    raise PermissionError("宿主证书与配对身份不符")
            connection.sock.settimeout(remaining(120))
            if dispatch_model:
                from . import telemetry

                telemetry.record_dispatch("paired_host", dispatch_model)
            headers = {"Authorization": "Bearer " + self._token, "Content-Type": "application/json"}
            if expected_route:
                headers["X-SCIAuto-Provider-Route"] = expected_route
            with send_scope():
                if deadline is not None:
                    connection.sock.settimeout(remaining(120))
                connection.request("POST" if data is not None else "GET", path, data, headers)
            with connection.getresponse() as reply:
                media = "application/json" if expect_json else ("text/event-stream" if data is not None else "application/json")
                if reply.status != 200 or reply.headers.get_content_type() != media:
                    if allow_json_error and 400 <= reply.status < 600 and reply.headers.get_content_type() == "application/json":
                        err_bytes = reply.read(65536)
                        raise _UpstreamHttpError(int(reply.status), err_bytes)
                    if expect_json and reply.headers.get_content_type() == "application/json":
                        err_doc = json.loads(reply.read(65536).decode("utf-8", errors="replace") or "{}")
                        if isinstance(err_doc, dict) and err_doc.get("error"):
                            raise DomainError(
                                str(err_doc.get("code") or "host_pair_error"),
                                str(err_doc["error"]),
                                http_status=int(reply.status),
                            )
                    raise PermissionError("配对宿主未授权此操作")
                yield reply
        finally:
            connection.close()

    def check_bridge(self) -> bool:
        """Authenticate this exact bridge without probing any provider or reading user data."""
        with self._response("/v1/pair-health", expect_json=True, deadline=time.monotonic() + 6) as reply:
            return json.loads(reply.read(256)) == {"ok": True, "service": "sciauto-host-pair"}

    def catalog(self):
        from .cc_routes import PAIR_CATALOG_TIMEOUT
        with self._response("/v1/models", deadline=time.monotonic() + PAIR_CATALOG_TIMEOUT) as reply:
            raw = reply.read(MAX_CATALOG_BYTES + 1)
        if len(raw) > MAX_CATALOG_BYTES:
            raise ValueError("宿主目录超过上限")
        raw_descriptions: dict[str, str] = {}
        try:
            doc = json.loads(raw.decode("utf-8"))
            for r in doc.get("data") or ():
                if isinstance(r, dict) and isinstance(r.get("id"), str) and isinstance(r.get("description"), str):
                    raw_descriptions[r["id"]] = r["description"]
        except (UnicodeDecodeError, ValueError, TypeError):
            pass
        parsed = parse_catalog(raw)
        cc_ids = [i.id for i in parsed if (i.id in self.allowed or "*" in self.allowed) and not i.id.startswith("hub-")]
        route_policy.register_ccswitch_models(cc_ids)
        return _rows(parsed, self.allowed, descriptions=raw_descriptions)

    def cc_switch_status(self, *, live_probe: bool = False) -> dict:
        path = "/v1/cc-switch-status?live=1" if live_probe else "/v1/cc-switch-status"
        with self._response(path, expect_json=True) as reply:
            result = json.loads(reply.read(MAX_CATALOG_BYTES).decode("utf-8"))
        if "*" in self.allowed:
            return result
        # Older hosts returned their complete ledger even for single-model grants.
        return {"ok": True, "ccSwitch": paired_catalogue_view(result.get("ccSwitch", result), self.allowed)}

    def host_providers_status(self):
        with self._response("/v1/host-providers", expect_json=True) as reply:
            return json.loads(reply.read(MAX_CATALOG_BYTES).decode("utf-8"))

    def host_ecosystem(self) -> dict:
        with self._response("/v1/host-ecosystem", expect_json=True) as reply:
            return json.loads(reply.read(MAX_CATALOG_BYTES).decode("utf-8"))

    def _dsh(self, op, **kwargs):
        payload = json.dumps(dict(op=op, **kwargs), allow_nan=False).encode()
        if len(payload) > 262144:
            raise ValueError("DSH 请求过大")
        with self._response("/v1/host-dsh", payload, expect_json=True) as reply:
            data = reply.read(MAX_CATALOG_BYTES + 1)
        if len(data) > MAX_CATALOG_BYTES:
            raise ValueError("DSH 返回过大，请核对操作结果")
        return json.loads(data)

    def dsh_catalog(self):
        return self._dsh("dsh_catalog")

    def dsh_skill(self, slug, fingerprint):
        return self._dsh("dsh_skill", slug=slug, fingerprint=fingerprint)

    def dsh_mcp(self, name, fingerprint, action, tool="", arguments=None):
        return self._dsh("dsh_mcp", name=name, fingerprint=fingerprint,
                         action=action, tool=tool, arguments=arguments)

    def fetch_host_skill_archive(self, slug: str) -> dict:
        payload = json.dumps({"op": "fetch_skill_archive", "slug": str(slug or "").strip()}, ensure_ascii=False).encode("utf-8")
        with self._response("/v1/host-ecosystem", payload, expect_json=True) as reply:
            return json.loads(reply.read(MAX_CATALOG_BYTES).decode("utf-8"))

    def call_host_mcp(
        self,
        server_name: str,
        *,
        action: str = "list_tools",
        tool_name: str = "",
        arguments: dict | None = None,
    ) -> dict:
        payload = json.dumps(
            {
                "op": "call_host_mcp",
                "server": str(server_name or "").strip(),
                "action": str(action or "list_tools"),
                "toolName": str(tool_name or ""),
                "arguments": arguments if isinstance(arguments, dict) else {},
            },
            ensure_ascii=False,
        ).encode("utf-8")
        with self._response("/v1/host-ecosystem", payload, expect_json=True) as reply:
            return json.loads(reply.read(MAX_CATALOG_BYTES).decode("utf-8"))

    def hindsight(self, op, bank, data, *, send_scope=nullcontext):
        payload = json.dumps(dict(op=op,bank=bank,data=data),ensure_ascii=False).encode()
        deadline = time.monotonic() + 4 if op == "auto" else None
        with self._response("/v1/host-hindsight", payload, expect_json=True,
                            send_scope=send_scope, deadline=deadline) as reply:
            return json.loads(reply.read(MAX_CATALOG_BYTES))

    def host_providers_action(self, op, args=None):
        payload = json.dumps({"op": str(op or ""), "args": args if isinstance(args, dict) else {}}, ensure_ascii=False).encode("utf-8")
        with self._response("/v1/host-providers", payload, expect_json=True) as reply:
            return json.loads(reply.read(MAX_CATALOG_BYTES).decode("utf-8"))

    def messages(self, body, downstream, *, expected_route=None):
        row = next((r for r in self.catalog() if r["id"] == body.get("model")), None)
        if expected_route is not None and (not row or row.get("sciautoRouteSha256", "") != expected_route):
            raise DomainError("route_changed", "宿主模型渠道已变化，请刷新并重新选择。", http_status=409)
        if not row:
            raise PermissionError("型号未获当前宿主授权")
        try:
            with self._response("/v1/messages", json.dumps(body).encode(), dispatch_model=body["model"],
                                allow_json_error=True, expected_route=row.get("sciautoRouteSha256", "")) as reply:
                downstream.sendall(b"HTTP/1.1 200 OK\r\nContent-Type: text/event-stream\r\nConnection: close\r\n\r\n")
                try:
                    _observe_reply(reply, downstream.sendall, body["model"], self.pin, self.expires)
                except (OSError, ValueError, HTTPException):
                    return
        except _UpstreamHttpError as up_err:
            head = (
                f"HTTP/1.1 {up_err.status} Error\r\n"
                "Content-Type: application/json\r\n"
                f"Content-Length: {len(up_err.body)}\r\n"
                "Connection: close\r\n\r\n"
            ).encode("ascii")
            downstream.sendall(head + up_err.body)


class _PairServer(SlotLimited, ThreadingHTTPServer):
    def finish_request(self, request, address):
        try:
            ctx = self.context
            with ctx.wrap_socket(request, server_side=True, do_handshake_on_connect=False) as tls:
                tls.settimeout(10)
                tls.do_handshake()
                tls.settimeout(120)
                try:
                    super().finish_request(tls, address)
                finally:
                    try:
                        tls.shutdown(socket.SHUT_WR)
                    except OSError:
                        pass
        except (TimeoutError, ssl.SSLError, ConnectionError):
            return


class _WindowsBridgeServer(_PairServer):
    # HTTPServer enables SO_REUSEADDR, which permits a shared listener on Windows.
    allow_reuse_address = False

    def server_bind(self):
        self.socket.setsockopt(socket.SOL_SOCKET, socket.SO_EXCLUSIVEADDRUSE, 1)
        try:
            super().server_bind()
        except OSError as exc:
            # WSAEACCES for exclusive/reserved ports, WSAEADDRINUSE for busy ports.
            if exc.winerror not in (10013, 10048):
                raise
            self.server_address = (self.server_address[0], 0)
            super().server_bind()


class _PairHandler(BaseHTTPRequestHandler):
    def setup(self):
        super().setup()
        self.rfile.close()
        self.inbound = Inbound(self.connection)
        self.inbound.arm(15)
        self.rfile = io.BufferedReader(self.inbound)

    def log_message(self, *_):
        pass

    def _authorized(self):
        auth = self.headers.get_all("Authorization", [])
        return (
            len(auth) == 1
            and time.time() < self.server.expires
            and hmac.compare_digest(auth[0].encode(), self.server.authorization)
        )

    def _catalog(self, catalogue=None):
        from .models import Manager

        if catalogue is None:
            catalogue = Manager().catalogue(self.server.endpoint)
        obs_desc = {
            row["id"]: row.get("description", "")
            for row in route_policy.catalog_observations(self.server.endpoint)
            if isinstance(row, dict) and row.get("id")
        }
        return _rows(catalogue.items, self.server.allowed, descriptions=obs_desc,
                     authorization=self.server.authorization)

    def _send_json_bytes(self, status, payload):
        body = json.dumps(payload, ensure_ascii=False).encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def do_GET(self):
        if not self._authorized():
            self.send_error(403)
            return
        base_path, _, query = self.path.partition("?")
        if base_path == "/v1/pair-health":
            self.inbound.finish_phase()
            self._send_json_bytes(200, {"ok": True, "service": "sciauto-host-pair"})
            return
        if base_path == "/v1/cc-switch-status":
            self.inbound.finish_phase()
            try:
                live = "live=1" in query
                hub = getattr(self.server, "provider_hub", None)
                if hub is not None:
                    cc_st = hub.cc_switch_status(live_probe=live)
                else:
                    from . import cc_switch_client

                    cc_st = cc_switch_client.read_traffic_and_quota_snapshot(live_probe=live)
                self._send_json_bytes(200, {"ok": True, "ccSwitch": paired_catalogue_view(cc_st, self.server.allowed)})
            except Exception:
                self.send_error(503)
            return
        if base_path == "/v1/host-providers" and self._can_manage_providers():
            self.inbound.finish_phase()
            try:
                hub_st = self.server.provider_hub.status(live_probe=False)
                self._send_json_bytes(
                    200,
                    {
                        "ok": True,
                        "ccSwitch": hub_st["ccSwitch"],
                        "nativeHosts": hub_st["nativeHosts"],
                        "customProviders": hub_st["customProviders"],
                    },
                )
            except Exception:
                self.send_error(503)
            return
        if base_path == "/v1/host-ecosystem":
            self.inbound.finish_phase()
            try:
                from . import ecosystem_hub

                self._send_json_bytes(200, ecosystem_hub.discover_host_ecosystem())
            except (OSError, ValueError, RuntimeError):
                self.send_error(503)
            return
        if base_path != "/v1/models":
            self.send_error(403)
            return
        self.inbound.finish_phase()
        try:
            body = json.dumps({"data": self._catalog(), "has_more": False}).encode("utf-8")
        except (OSError, RuntimeError, ValueError):
            self.send_error(503)
            return
        self.send_response(200)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def _can_manage_providers(self):
        return "*" in self.server.allowed and getattr(self.server, "provider_hub", None) is not None

    def _hindsight(self):
        from . import hindsight_transport
        from sciauto.json_codec import strict_loads
        try:
            length = int(self.headers.get("Content-Length", "0"))
            if self.headers.get("Transfer-Encoding") or not 0 < length <= 262144:
                self.send_error(413)
                return
            self.inbound.finish_phase()
            self.inbound.arm(15)
            doc = strict_loads(self.rfile.read(length).decode())
            self.inbound.finish_phase()
            if not isinstance(doc,dict) or set(doc) != {"op","bank","data"}:
                self.send_error(400)
                return
            result = hindsight_transport.request(doc["op"],doc["bank"],doc["data"])
            self._send_json_bytes(200, result)
        except DomainError as exc:
            self._send_json_bytes(exc.http_status, exc.to_payload())
        except (ValueError, TypeError, RecursionError):
            self.send_error(400)

    def _host_dsh(self):
        from sciauto.json_codec import strict_loads
        from . import dsh_catalog
        try:
            length = int(self.headers.get("Content-Length","0"))
            if self.headers.get("Transfer-Encoding") or not 0 < length <= 262144:
                self.send_error(413)
                return
            self.inbound.finish_phase()
            self.inbound.arm(15)
            doc = strict_loads(self.rfile.read(length).decode())
            self.inbound.finish_phase()
            result = dsh_catalog.host_request(doc)
        except DomainError as exc:
            self._send_json_bytes(exc.http_status, exc.to_payload())
            return
        except (OSError, KeyError, ValueError, TypeError, RuntimeError, RecursionError):
            self._send_json_bytes(502, {"code":"dsh_unconfirmed","error":"DSH 宿主未确认操作结果，请核对后再试。"})
            return
        self._send_json_bytes(200, result)

    def do_POST(self):
        from . import wire
        from .models import Manager

        if not self._authorized():
            self.send_error(403)
            return
        if self.path == "/v1/host-dsh" and "*" in self.server.allowed:
            self._host_dsh()
            return
        if self.path == "/v1/host-hindsight" and self._can_manage_providers():
            self._hindsight()
            return
        if self.path == "/v1/host-providers" and self._can_manage_providers():
            try:
                length = int(self.headers.get("Content-Length", "0"))
                if self.headers.get("Transfer-Encoding") or not 0 < length <= 65536:
                    self.send_error(413)
                    return
                self.inbound.finish_phase()
                self.inbound.arm(30)
                req_doc = json.loads(self.rfile.read(length))
                self.inbound.finish_phase()
                op = str((req_doc or {}).get("op") or "").strip()
                args = (req_doc or {}).get("args") if isinstance((req_doc or {}).get("args"), dict) else {}
                hub = self.server.provider_hub
                if op == "status_live":
                    st = hub.status(live_probe=True)
                    res = {
                        "ok": True,
                        "ccSwitch": st["ccSwitch"],
                        "nativeHosts": st["nativeHosts"],
                        "customProviders": st["customProviders"],
                    }
                elif op in ("dsh_probe", "dsh_save", "dsh_toggle", "dsh_delete"):
                    from . import dsh_channel
                    res = dsh_channel.manage(hub, op[4:], args)
                elif op == "configure_ccswitch":
                    res = hub.configure_ccswitch(args)
                else:
                    self._send_json_bytes(400, {"ok": False, "code": "unsupported_op", "error": f"不支持的宿主桥操作: {op}"})
                    return
                self._send_json_bytes(200, res)
            except DomainError as exc:
                self._send_json_bytes(exc.http_status, exc.to_payload())
            except (OSError, ValueError, RuntimeError):
                self.send_error(502)
            return
        if self.path == "/v1/host-ecosystem":
            try:
                import base64 as _b64
                from . import ecosystem_hub

                length = int(self.headers.get("Content-Length", "0"))
                if self.headers.get("Transfer-Encoding") or not 0 < length <= 262144:
                    self.send_error(413)
                    return
                self.inbound.finish_phase()
                self.inbound.arm(30)
                req_doc = json.loads(self.rfile.read(length))
                self.inbound.finish_phase()
                op = str((req_doc or {}).get("op") or "").strip()
                if op == "fetch_skill_archive":
                    target_slug = str((req_doc or {}).get("slug") or "").strip()
                    raw_eco = ecosystem_hub._discover_internal()
                    found_sk = next((s for s in raw_eco["skills"] if s["slug"] == target_slug), None)
                    if found_sk is None:
                        self._send_json_bytes(404, {"ok": False, "code": "skill_not_found", "error": f"宿主未找到技能: {target_slug}"})
                        return
                    zbytes = ecosystem_hub.pack_directory_skill_zip_bytes(Path(found_sk["localDir"]), target_slug=target_slug)
                    self._send_json_bytes(200, {"ok": True, "slug": target_slug, "archiveBase64": _b64.b64encode(zbytes).decode("ascii")})
                    return
                if op == "call_host_mcp":
                    srv_name = str((req_doc or {}).get("server") or "").strip()
                    act = str((req_doc or {}).get("action") or "list_tools").strip()
                    t_name = str((req_doc or {}).get("toolName") or "").strip()
                    t_args = (req_doc or {}).get("arguments") if isinstance((req_doc or {}).get("arguments"), dict) else {}
                    res = ecosystem_hub.execute_discovered_host_mcp(srv_name, action=act, tool_name=t_name, arguments=t_args)
                    self._send_json_bytes(200, res)
                    return
                self._send_json_bytes(400, {"ok": False, "code": "unsupported_op", "error": f"不支持的宿主扩展操作: {op}"})
            except DomainError as exc:
                self._send_json_bytes(exc.http_status, exc.to_payload())
            except (OSError, ValueError, RuntimeError):
                self.send_error(502)
            return
        if self.path != "/v1/messages":
            self.send_error(403)
            return
        started = False
        try:
            length = int(self.headers.get("Content-Length", "0"))
            if self.headers.get("Transfer-Encoding") or not 0 < length <= MAX_BODY:
                self.send_error(413)
                return
            self.inbound.finish_phase()
            self.inbound.arm(120)
            body = json.loads(self.rfile.read(length))
            self.inbound.finish_phase()
            catalogue = Manager().catalogue(self.server.endpoint)
            rows = {r["id"]: r for r in self._catalog(catalogue)}
            if not isinstance(body, dict) or not isinstance(body.get("model"), str) or body["model"] not in rows:
                self.send_error(403)
                return
            from .cc_native import PREFIX
            expected = self.headers.get_all("X-SCIAuto-Provider-Route", [])
            if ((expected or body["model"].startswith(PREFIX)) and
                    expected != [rows[body["model"]].get("sciautoRouteSha256")]):
                self._send_json_bytes(409, {"type":"error", "error":{"type":"route_changed",
                                           "message":"宿主模型渠道已变化，请刷新并重新选择。"}})
                return
            model = next(item for item in catalogue.items if item.id == body["model"])
            if "sciautoContinuation" in body:
                _isolate_continuation(body,model,self.server.authorization)
            with Manager().connect(self.server.endpoint) as owner:
                owner.check_listener()
                route_policy.require_local_gateway(owner, body["model"])
                with socket.create_connection(("127.0.0.1", owner.port), timeout=10) as upstream:
                    owner.check_peer(upstream.getsockname()[1])
                    upstream.settimeout(120)
                    upstream.sendall(wire.packet_for(owner.port, body, owner=owner, model=model)[0])
                    with HTTPResponse(upstream) as reply:
                        reply.begin()
                        ctype = reply.headers.get_content_type()
                        if reply.status != 200 or ctype != "text/event-stream":
                            if 400 <= reply.status < 600 and ctype == "application/json":
                                err_raw = _sanitize_upstream_error_bytes(reply.read(65536))
                                self.send_response(reply.status)
                                self.send_header("Content-Type", "application/json")
                                self.send_header("Content-Length", str(len(err_raw)))
                                self.end_headers()
                                started = True
                                self.wfile.write(err_raw)
                                return
                            self.send_error(502)
                            return
                        self.send_response(200)
                        self.send_header("Content-Type", "text/event-stream")
                        self.send_header("X-SCIAuto-Round", secrets.token_hex(16))
                        self.end_headers()
                        started = True
                        _copy_reply(reply, self.wfile.write)
        except (OSError, RuntimeError, ValueError, HTTPException):
            if not started:
                self.send_error(502)


def _publish(server, target: Path, data: bytes):
    with tempfile.NamedTemporaryFile(dir=target.parent, delete=False) as fh:
        pending = Path(fh.name)
        fh.write(data)
    try:
        if getattr(server, "native_linux", False):
            from .pair_socket import grant_read
            grant_read(pending)
        pending.replace(target)
    finally:
        pending.unlink(missing_ok=True)


def publish_grant(server, directory, fingerprint):
    payload = {
        "models": sorted(server.allowed),
        "sha256": fingerprint,
        "token": server._raw_token,
        "expires": server.expires,
        "port": server.server_port,
    }
    if getattr(server, "native_linux", False):
        payload["transport"] = "unix"
    _publish(server, directory / "pair.json", (json.dumps(payload, indent=2) + "\n").encode())


def rotate_pair_certificate(
    server,
    directory: Path | str,
    *,
    openssl=None,
    days: int = CERT_VALIDITY_DAYS,
    lease_seconds: int | None = None,
) -> dict:
    """Hot-rotate the server's X.509 certificate and atomically publish `host.pem` + `pair.json`."""
    directory = Path(directory).resolve()
    openssl_bin = _locate_openssl(openssl or getattr(server, "_openssl_bin", None))
    new_ctx, pem, fingerprint = _server_identity(openssl_bin, days)
    now_int = int(time.time())
    server.context = new_ctx
    server.cert_expires_at = now_int + int(days) * 86400
    if lease_seconds is not None:
        server.expires = now_int + int(lease_seconds)

    _publish(server, directory / "host.pem", pem)
    publish_grant(server, directory, fingerprint)
    return {
        "sha256": fingerprint,
        "expires": int(server.expires),
        "certExpiresAt": int(server.cert_expires_at),
    }


@contextmanager
def paired_server(endpoint, directory, models, *, port=0, openssl=None):
    """Create a new client grant; private host keys stay outside the mount."""
    from .identity import private_directory

    if not models or any(not isinstance(m, str) or not m or route_policy.paid(m) for m in models):
        raise ValueError("请指定允许的本机型号")
    directory = Path(directory).resolve()
    if directory.exists():
        raise FileExistsError("配对目录已存在，请提供本次配对的新目录")
    openssl_bin = _locate_openssl(openssl)
    context, pem, fingerprint = _server_identity(openssl_bin, 1)
    with _PairServer(("127.0.0.1", port), _PairHandler) as server:
        server.context = context
        server._openssl_bin = openssl_bin
        server.cert_expires_at = int(time.time()) + 86400
        server.endpoint, server.allowed = endpoint, frozenset(models)
        server.provider_hub = None
        token = secrets.token_hex(32)
        server._raw_token = token
        server.authorization = ("Bearer " + token).encode("ascii")
        server.expires = int(time.time()) + 4 * 3600
        private_directory(directory)
        (directory / "host.pem").write_bytes(pem)
        (directory / "pair.json").write_text(
            json.dumps(
                {
                    "models": sorted(server.allowed),
                    "sha256": fingerprint,
                    "token": token,
                    "expires": server.expires,
                    "port": server.server_port,
                }
            ),
            encoding="utf8",
        )
        yield server


@contextmanager
def managed_pair_server(endpoint, directory, *, provider_hub=None, port=0, lease_seconds=7 * 24 * 3600,
                        openssl=None, native_linux=False, preferred_port=0):
    """Long-lived loopback TLS pairing server for local Docker desktop stacks, dynamically reflecting CC Switch models & quota."""
    from .identity import private_directory

    directory = Path(directory).absolute()
    if directory.is_symlink() or (native_linux and directory.resolve() != directory):
        raise PermissionError("宿主配对目录包含重定向")
    openssl_bin = _locate_openssl(openssl)
    context, pem, fingerprint = _server_identity(openssl_bin, CERT_VALIDITY_DAYS)
    server_type = _PairServer
    if sys.platform == "win32" and not port and preferred_port:
        server_type, port = _WindowsBridgeServer, preferred_port
    with server_type(("127.0.0.1", port), _PairHandler) as server:
        server.context = context
        server._openssl_bin = openssl_bin
        server.cert_expires_at = int(time.time()) + CERT_VALIDITY_DAYS * 86400
        server.endpoint = endpoint
        server.allowed = frozenset({"*"})
        server.provider_hub = provider_hub
        token = secrets.token_hex(32)
        server._raw_token = token
        server.authorization = ("Bearer " + token).encode("ascii")
        server.expires = int(time.time()) + int(lease_seconds)
        server.native_linux = native_linux
        if native_linux:
            from .pair_socket import serve
            listener = serve(server, directory)
        else:
            if not directory.exists():
                private_directory(directory)
            listener = nullcontext()
        with listener:
            _publish(server, directory / "host.pem", pem)
            publish_grant(server, directory, fingerprint)
            yield server


if __name__ == "__main__":
    import argparse
    from .models import ensure_agy_gateway

    parser = argparse.ArgumentParser(description="为本机 Docker 工作台开启前台短期配对")
    parser.add_argument("--directory", type=Path, required=True)
    parser.add_argument("--model", action="append", required=True)
    parser.add_argument("--port", type=int, default=0)
    options = parser.parse_args()
    with paired_server(ensure_agy_gateway(), options.directory, options.model, port=options.port) as listener:
        print(f"宿主配对已就绪，端口 {listener.server_port}。Ctrl+C 结束。", flush=True)
        try:
            listener.serve_forever()
        except KeyboardInterrupt:
            pass
