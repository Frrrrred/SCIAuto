"""First-class read-only CC Switch discovery, `x-api-key` loopback wire client,
and zero-lock / zero-secret traffic & package quota ledger (`workbench/cc_switch_client.py`).

Pure MIT L1 Workbench module (zero imports from `frontend` or `release`).
Security invariants:
- Never writes to, creates, or mutates any file in `~/.cc-switch/`;
- Connects to `cc-switch.db` exclusively via SQLite URI `mode=ro` and closes immediately;
- Physically excludes `providers.settings_config` (which stores upstream API keys) from SQL SELECTs;
- Never exposes `x-api-key`, OAuth credentials, or account emails in any public dict or log.
"""
from __future__ import annotations

from contextlib import closing
from dataclasses import dataclass, field, replace
from datetime import datetime, timedelta, timezone
from hashlib import sha256
import http.client
import json
import os
from pathlib import Path
import re
import shutil
import socket
import sqlite3
import sys
import time
from typing import Any
from urllib.parse import urlsplit

from sciauto.catalog import MAX_CATALOG_BYTES, CatalogError, PublishedModel
from . import cc_profiles

DEFAULT_CC_SWITCH_HOST = "127.0.0.1"
DEFAULT_CC_SWITCH_PORT = 15721
_MACOS_APPLICATIONS = Path("/Applications")

_QUOTA_TIER_LABELS = {
    "agy_gemini_five_hour": "Antigravity · Gemini (5h)",
    "agy_gemini_weekly": "Antigravity · Gemini (周配额)",
    "agy_third_party_five_hour": "Antigravity · Claude/第三方 (5h)",
    "agy_third_party_weekly": "Antigravity · Claude/第三方 (周配额)",
    "codex_five_hour": "Codex · 5h 窗口",
    "codex_weekly": "Codex · 周配额",
}


@dataclass(frozen=True)
class CCSwitchConnection:
    host: str
    port: int
    api_key: str = field(default="", repr=False)
    app_type: str = "claude"
    mode: str = "proxy"
    stack_enabled: bool = False
    stack_members: tuple[str, ...] = ()
    source: str = "auto"
    peers: tuple["CCSwitchConnection", ...] = field(default=(), repr=False)

    unknown_profiles: bool = False
    provider: str = field(default="", repr=False)
    explicit_key: bool = False
    official_home: Path | None = field(default=None, repr=False)
    stack_revision: str = field(default="", repr=False)
    member_revisions: tuple[tuple[str, str], ...] = field(default=(), repr=False)

    @property
    def binding(self):
        # Compute before a Docker loopback rewrite. Never store a provider credential.
        return binding_id(self.port, self.profile, self.provider)

    @property
    def profile(self) -> str:
        return self.app_type

    @property
    def base_url(self) -> str:
        return f"http://{self.host}:{self.port}"


def binding_id(port, profile, provider):
    return sha256(json.dumps([port, profile, provider]).encode()).hexdigest()


def resolve_cc_switch_home(explicit: str | Path | None = None) -> Path:
    if explicit is not None and str(explicit).strip():
        return Path(explicit).expanduser().resolve()
    env_home = os.environ.get("SCIAUTO_CC_SWITCH_HOME", "").strip()
    if env_home:
        return Path(env_home).expanduser().resolve()
    return (Path.home() / ".cc-switch").resolve()


def _read_json_safe(path: Path, max_bytes: int = 2 * 1024 * 1024) -> Any:
    try:
        if not path.is_file() or path.stat().st_size > max_bytes:
            return None
        return json.loads(path.read_text(encoding="utf-8-sig"))
    except (OSError, ValueError, UnicodeError):
        return None


def _safe_float(val: Any, default: float = 0.0) -> float:
    if val is None or val == "":
        return default
    try:
        num = float(val)
        return num if num == num and abs(num) != float("inf") else default
    except (TypeError, ValueError):
        return default


def positive_limit(val: Any) -> float | None:
    num = _safe_float(val)
    return num if num > 0 else None


def budget_state(pct: float | None) -> str:
    if pct is None:
        return "unlimited"
    if pct >= 100.0:
        return "exceeded"
    if pct >= 95.0:
        return "limit"
    if pct >= 80.0:
        return "warn"
    return "ok"


def _open_ro_sqlite(db_path: Path):
    uri = db_path.resolve().as_uri() + "?mode=ro"
    conn = sqlite3.connect(uri, uri=True, timeout=1.5)
    conn.row_factory = sqlite3.Row
    return closing(conn)


def _table_exists(db: sqlite3.Connection, name: str) -> bool:
    row = db.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name=?", (name,)).fetchone()
    return row is not None


def _table_columns(db: sqlite3.Connection, name: str) -> set[str]:
    if not re.fullmatch(r"[A-Za-z_][A-Za-z0-9_]*", name):
        return set()
    return {str(r[1]) for r in db.execute(f"PRAGMA table_info({name})").fetchall()}


def _bundle_executable(contents: Path) -> str:
    import plistlib
    from xml.parsers.expat import ExpatError

    try:
        with (contents / "Info.plist").open("rb") as source:
            info = plistlib.load(source)
        name = info.get("CFBundleExecutable") if isinstance(info, dict) else None
        if not isinstance(name, str) or not name or Path(name).name != name:
            return ""
        binary = contents / "MacOS" / name
        return str(binary) if binary.is_file() and os.access(binary, os.X_OK) else ""
    except (OSError, ValueError, ExpatError, plistlib.InvalidFileException):
        return ""


def _macos_cc_switch_binary() -> str:
    """Use the bundle's declared executable without launching or modifying CC Switch."""
    if os.environ.get("SCIAUTO_CONTAINER_MODE", "").strip() == "1":
        return ""
    app = "CC Switch.app/Contents"
    return _bundle_executable(Path.home() / "Applications" / app) or _bundle_executable(_MACOS_APPLICATIONS / app)


def detect_cc_switch_binary() -> str:
    env_exe = os.environ.get("SCIAUTO_CC_SWITCH_EXE", "").strip()
    if env_exe and Path(env_exe).is_file():
        return str(Path(env_exe).resolve())
    found = shutil.which("cc-switch")
    if found and Path(found).is_file():
        return str(Path(found).resolve())
    if sys.platform == "darwin":
        return _macos_cc_switch_binary()
    if os.name == "nt":
        try:
            from . import discovery

            imgs = sorted(str(p) for p in discovery.registered_images() if Path(p).is_file())
            if imgs:
                return imgs[0]
        except (ImportError, OSError, ValueError, RuntimeError):
            pass
        for cand in (
            Path("D:/System Management/CC Switch/cc-switch.exe"),
            Path(os.environ.get("LOCALAPPDATA") or (Path.home() / "AppData/Local")) / "Programs/CC Switch/cc-switch.exe",
            Path("C:/Program Files/CC Switch/cc-switch.exe"),
        ):
            if cand.is_file():
                return str(cand.resolve())
    return ""


def _validate_proxy_address(parsed, *, container: bool) -> None:
    allowed = {"127.0.0.1", "localhost"}
    if container:
        allowed.add("host.docker.internal")
    if parsed.scheme != "http" or parsed.hostname not in allowed:
        raise ValueError("仅支持本机 HTTP 代理")
    if parsed.username is not None or parsed.port == 0 or parsed.netloc.endswith(":"):
        raise ValueError("代理地址不得包含凭据，端口范围为 1 至 65535")


def normalize_proxy_url(value: str) -> str:
    """The catalogue and messages relay share one plain HTTP loopback endpoint."""
    value = value.strip().rstrip("/")
    if not value:
        return ""
    if value.isdecimal():
        value = DEFAULT_CC_SWITCH_HOST + ":" + value
    parsed = urlsplit(value if "://" in value else "http://" + value)
    _validate_proxy_address(parsed, container=os.environ.get("SCIAUTO_CONTAINER_MODE") == "1")
    if parsed.path not in ("", "/v1", "/v1/models") or parsed.query or parsed.fragment:
        raise ValueError("请填写本机代理地址与端口")
    host = DEFAULT_CC_SWITCH_HOST if parsed.hostname == "localhost" else parsed.hostname
    return f"http://{host}:{parsed.port or DEFAULT_CC_SWITCH_PORT}"


def _proxy_endpoints(home: Path, active: dict) -> list[tuple[str, int]] | None:
    path = home / "cc-switch.db"
    if not path.is_file():
        return None
    try:
        with _open_ro_sqlite(path) as db:
            columns = _table_columns(db, "proxy_config")
            global_flag = "proxy_enabled" if "proxy_enabled" in columns else "0"
            enabled = "enabled" if "enabled" in columns else global_flag if global_flag != "0" else "1"
            rows = db.execute(
                f"SELECT app_type,listen_port,{enabled} AS active,{global_flag} AS shared FROM proxy_config "
                "WHERE listen_address IN ('localhost','127.0.0.1','0.0.0.0') AND listen_port BETWEEN 1 AND 65535 "
                "ORDER BY (app_type='claude') DESC, app_type"
            ).fetchall()
            return _listener_ports(rows, active)
    except (OSError, sqlite3.DatabaseError, TypeError, ValueError):
        return None


def _listener_ports(rows, active):
    # CC Switch 4 reads the global listener from the Claude row. Per-app
    # enabled flags can lag live-state, and Desktop can share the port.
    global_port = next((int(r["listen_port"]) for r in rows
                        if r["app_type"] == "claude" and r["shared"] == 1), None)
    if active and global_port:
        return [(app, global_port) for app in cc_profiles.LABELS if app in active]
    ports = {r["app_type"]: int(r["listen_port"]) for r in rows if r["active"] == 1}
    represented = {r["app_type"] for r in rows}
    shared = set(ports.values())
    if len(shared) == 1:
        for app in cc_profiles.LABELS:
            if app in active and app not in represented:
                ports[app] = next(iter(shared))
    return list(ports.items())


def _app_contract(cfg: dict) -> str:
    # CC Switch v4 Contract.key is a config digest. Stack.keys maps short names to
    # provider IDs. Only legacy bridge formats carry literal proxy credentials.
    contract = cfg.get("contract")
    if isinstance(contract, dict):
        legacy = "version" not in contract or isinstance(contract.get("exclusive"), bool)
        key = contract.get("key")
        if legacy and isinstance(key, str) and not re.fullmatch(r"[a-fA-F0-9]{64}", key):
            return key.strip()
    stack = cfg.get("stack")
    keys = stack.get("keys") if isinstance(stack, dict) else None
    if isinstance(keys, list):
        return next((k.strip() for k in keys if isinstance(k, str) and k.strip()), "")
    return ""


def live_apps(home: Path) -> dict:
    live = _read_json_safe(home / "live-state.json")
    apps = live.get("apps") if isinstance(live, dict) else None
    if not isinstance(apps, dict):
        return {}
    # A malformed app must not trigger legacy discovery of unrelated ports.
    return {k: v if isinstance(v, dict) else {} for k, v in apps.items()}


def _stack_summary(home: Path, conn: CCSwitchConnection):
    """Only count current app memberships. Never consult private account or model caches."""
    path = home / "cc-switch.db"
    if not path.is_file():
        return None
    try:
        with _open_ro_sqlite(path) as db:
            columns = _table_columns(db, "providers")
            category = "category" if "category" in columns else "NULL"
            rows = db.execute(f"SELECT id,{category} FROM providers WHERE app_type=?", (conn.profile,))
            providers = {row[0]:row[1] for row in rows}
    except (OSError, sqlite3.DatabaseError):
        return None
    missing = len(set(conn.stack_members).difference(providers))
    official = conn.profile == "codex" and providers.get(conn.provider) == "official"
    return missing, official


def empty_catalogue_issues(home, connection, channels):
    """Explain an empty live response without admitting inferred or unbound models."""
    if not connection:
        return
    empty = {row["profile"] for row in channels if row["status"] == "empty"}
    for conn in (connection, *connection.peers):
        if not conn.stack_enabled or conn.profile not in empty:
            continue
        label = cc_profiles.LABELS[conn.profile]
        summary = _stack_summary(home, conn)
        if summary is None:
            continue
        missing, official = summary
        if missing:
            yield (f"{label} 聚合名单中有 {missing} 个成员未匹配到当前供应商。"
                   f"请在 CC Switch 的 {label} 聚合页核对名单，重新添加有效供应商并发布模型。"
                   + ("附加成员与默认官方渠道分别检测。" if official else ""))
        if official and any(row.get("official") for row in channels if row["profile"] == conn.profile):
            continue
        if official:
            yield ("Codex 默认渠道为官方账号，代理没有返回模型。官方目录可能仅对已登录的 Codex 客户端开放。"
                   "SCIAuto 不读取登录令牌，请检查是否有可独立发布模型的聚合成员。")
        elif not missing:
            yield f"{label} 聚合已开启，代理未返回可用模型。请检查成员的模型发布设置，保存后重新检测。"


def _discovered_proxy(home: Path, apps=None) -> CCSwitchConnection:
    if apps is None:
        apps = live_apps(home)
    active = cc_profiles.active_apps(apps)
    has_state = bool(apps) or (home / "live-state.json").is_file()
    disabled = CCSwitchConnection(DEFAULT_CC_SWITCH_HOST, DEFAULT_CC_SWITCH_PORT, mode="disabled")
    if has_state and not active:
        return disabled
    endpoints = _proxy_endpoints(home, active)
    if endpoints is None:
        if not has_state:
            return replace(disabled, mode="proxy", unknown_profiles=True)
        endpoints = [(name, DEFAULT_CC_SWITCH_PORT) for name in cc_profiles.LABELS if name in active]
    sources = [_connection_for_app(app, port, active.get(app, {"mode":"proxy"}), home)
               for app, port in endpoints if app in (active or cc_profiles.LABELS)]
    if not sources:
        return disabled
    return replace(sources[0], peers=tuple(sources[1:]))


def _stack_revisions(stack, members):
    # Provider aliases can be reassigned without changing either model ID or
    # default provider. Ignore legacy credential lists and unrelated fields.
    keys = stack.get("keys")
    ids = set(members)
    aliases = sorted((key, value) for key, value in keys.items()
                     if isinstance(value, str) and value in ids) if isinstance(keys, dict) else []
    if not ids:
        return "", ()
    revision = sha256(json.dumps([sorted(ids), aliases]).encode()).hexdigest()
    return revision, tuple((name, sha256(json.dumps(value).encode()).hexdigest()) for name, value in aliases)


def _connection_for_app(app: str, port: int, cfg: dict, home=None) -> CCSwitchConnection:
    stack = cfg.get("stack") if isinstance(cfg.get("stack"), dict) else {}
    members = stack.get("members")
    members = members if isinstance(members, list) else []
    ids = tuple(m for m in members if isinstance(m, str) and m)
    revision, bindings = _stack_revisions(stack, ids)
    conn = CCSwitchConnection(
        host=DEFAULT_CC_SWITCH_HOST, port=port, api_key=_app_contract(cfg),
        app_type=app, mode=str(cfg.get("mode") or "direct"),
        provider=cfg.get("proxy_route") if isinstance(cfg.get("proxy_route"), str) else "",
        stack_enabled=stack.get("enabled") is True,
        stack_members=ids, stack_revision=revision, member_revisions=bindings,
    )
    if app == "codex" and home and conn.stack_enabled and conn.provider:
        summary = _stack_summary(home, conn)
        if summary and summary[1]:
            return replace(conn, official_home=home)
    return conn


def _target_profiles(discovered, custom_url):
    sources = (replace(discovered, peers=()), *discovered.peers)
    if not custom_url or discovered.mode == "disabled":
        return sources
    matched = tuple(c for c in sources if c.base_url == custom_url and c.mode != "disabled")
    if matched:
        return matched
    parsed = urlsplit(custom_url)
    if discovered.stack_enabled:
        # A different endpoint has no right to the discovered key or stack status.
        return tuple(CCSwitchConnection(parsed.hostname, parsed.port, app_type=c.profile) for c in sources)
    return (CCSwitchConnection(parsed.hostname, parsed.port, unknown_profiles=True),)


def proxy_bindings(home, address):
    target = address or normalize_proxy_url(os.environ.get("SCIAUTO_CC_SWITCH_URL", ""))
    sources = _target_profiles(_discovered_proxy(resolve_cc_switch_home(home)), target)
    return {c.profile: c for c in sources}


def _apply_proxy_override(discovered: CCSwitchConnection, override: dict) -> CCSwitchConnection:
    supplied_url = str(override.get("baseUrl") or "").strip()
    custom_url = normalize_proxy_url(supplied_url or os.environ.get("SCIAUTO_CC_SWITCH_URL", ""))
    sources = _target_profiles(discovered, custom_url)
    first = sources[0]
    # Old custom URLs always used Claude, even if Codex now owns this port.
    primary = override.get("apiKeyProfile") or ("claude" if override.get("apiKey") else first.profile)
    target = next((c.base_url for c in sources if c.profile == primary), first.base_url)
    supplied_key = _proxy_key(override, target, custom_url, supplied_url)
    source = "custom" if custom_url or supplied_key else "auto"
    if first.unknown_profiles:
        # The shared listener serves two different lists, selected by headers.
        extra = ["codex"]
        if supplied_key and primary in ("agy", "claude-desktop"):
            extra.append(primary)
        sources += tuple(replace(first, app_type=p, unknown_profiles=False) for p in extra)
    resolved = []
    for conn in sources:
        key = _contract_for_endpoint(conn, conn.base_url, supplied_key if primary == conn.profile else "")
        host = "host.docker.internal" if os.environ.get("SCIAUTO_CONTAINER_MODE") == "1" else conn.host
        resolved.append(replace(conn, host=host, source=source, api_key=key,
                                explicit_key=bool(supplied_key and primary == conn.profile)))
    return replace(resolved[0], peers=tuple(resolved[1:]))


def _contract_for_endpoint(discovered: CCSwitchConnection, target: str, supplied_key: str) -> str:
    key = supplied_key or (discovered.api_key if target == discovered.base_url else "")
    return key if re.fullmatch(r"[!-~]{1,4096}", key) else ""


def automatic_proxy_url(cc_home: str | Path | None) -> str:
    """Pin user credentials before rewriting loopback to the container host alias."""
    env = normalize_proxy_url(os.environ.get("SCIAUTO_CC_SWITCH_URL", ""))
    return env or _discovered_proxy(resolve_cc_switch_home(cc_home)).base_url


def _proxy_key(override: dict, target: str, custom_url: str, supplied_url: str) -> str:
    # Legacy records without an explicit endpoint cannot prove ownership of a newly found port.
    key = str(override.get("apiKey") or "").strip()
    if key:
        bound = custom_url if supplied_url else override.get("apiKeyBaseUrl")
        if not supplied_url and not override.get("apiKeyProfile"):
            return ""
        return key if target == bound else ""
    if supplied_url:
        return ""
    default = f"http://{DEFAULT_CC_SWITCH_HOST}:{DEFAULT_CC_SWITCH_PORT}"
    if custom_url or target == default:
        return os.environ.get("SCIAUTO_CC_SWITCH_KEY", "").strip()
    return ""


def resolve_cc_switch_connection(
    *,
    cc_home: str | Path | None = None,
    override: dict[str, Any] | None = None,
    apps: dict | None = None,
) -> CCSwitchConnection | None:
    """Resolve the proxy and its own contract without mutating CC Switch state."""
    override = override or {}
    if override.get("enabled", True) is False:
        return None
    home = resolve_cc_switch_home(cc_home)
    conn = _apply_proxy_override(_discovered_proxy(home, apps), override)
    if conn.mode == "disabled":
        return None
    if conn.source == "custom" or (home / "live-state.json").is_file() or (home / "cc-switch.db").is_file():
        return conn
    if cc_home is None and detect_cc_switch_binary():
        return conn
    return None


def probe_health(conn_info: CCSwitchConnection | None, *, timeout: float = 2.0) -> bool:
    if conn_info is None:
        return False
    conn = http.client.HTTPConnection(conn_info.host, conn_info.port, timeout=timeout)
    try:
        conn.request("GET", "/health", headers={"Accept": "application/json", "Connection": "close"})
        resp = conn.getresponse()
        resp.read(4096)
        if resp.status == 200:
            return True
        if resp.status != 404:
            return False
    except (OSError, http.client.HTTPException, ValueError):
        return False
    finally:
        conn.close()

    conn2 = http.client.HTTPConnection(conn_info.host, conn_info.port, timeout=timeout)
    try:
        hdrs = {"Accept": "application/json", "anthropic-version": "2023-06-01", "Connection": "close"}
        if conn_info.api_key:
            hdrs["x-api-key"] = conn_info.api_key
        conn2.request("GET", "/v1/models", headers=hdrs)
        resp2 = conn2.getresponse()
        resp2.read(4096)
        return resp2.status == 200
    except (OSError, http.client.HTTPException, ValueError):
        return False
    finally:
        conn2.close()


class _ProxyResponseError(CatalogError):
    def __init__(self, status: int):
        self.status = status
        super().__init__(f"Local proxy /v1/models returned HTTP {status}")


def _unique_object(pairs):
    obj = dict(pairs)
    if len(obj) != len(pairs):
        raise CatalogError("duplicate proxy catalogue field")
    return obj


def _catalogue_page(doc: dict, descriptions: dict[str, str]) -> bytes:
    if not isinstance(doc, dict):
        raise CatalogError("invalid local proxy catalogue")
    if "data" not in doc and isinstance(doc.get("models"), list):
        doc["data"] = doc.pop("models")
    if not isinstance(doc.get("data"), list):
        raise CatalogError("missing local proxy model list")
    _adapt_catalogue_rows(doc["data"], descriptions)
    return json.dumps(doc, ensure_ascii=False, separators=(",", ":")).encode("utf-8")


def _adapt_catalogue_rows(rows: list, descriptions: dict[str, str]) -> None:
    for row in rows:
        if not isinstance(row, dict):
            raise CatalogError("invalid local proxy model")
        mid = row.get("id")
        if not isinstance(mid, str) or mid != mid.strip():
            raise CatalogError("invalid local proxy model identifier")
        if row.get("object", "model") == "model":
            row.setdefault("type", "model")
        if "display_name" not in row and isinstance(row.get("name"), str):
            row["display_name"] = row["name"]
        if isinstance(row.get("description"), str):
            descriptions[mid] = row["description"]


def _http_get_models_page(conn_info: CCSwitchConnection, path: str, *, timeout: float = 8.0) -> bytes:
    headers = {
        "Accept": "application/json",
        "anthropic-version": "2023-06-01",
        "Connection": "close",
    }
    if conn_info.profile not in ("claude", "claude-desktop"):
        headers.pop("anthropic-version")
    if conn_info.api_key:
        if (conn_info.profile == "codex" and conn_info.explicit_key) or path.startswith("/agy/v1/"):
            headers["Authorization"] = "Bearer " + conn_info.api_key
        elif conn_info.profile == "agy":
            headers["x-goog-api-key"] = conn_info.api_key
        else:
            headers["x-api-key"] = conn_info.api_key
    conn = http.client.HTTPConnection(conn_info.host, conn_info.port, timeout=timeout)
    try:
        conn.request("GET", path, headers=headers)
        resp = conn.getresponse()
        # Codex entries may embed full instructions and tool schemas. Only the
        # compact projection crosses SCIAuto's normal 1 MiB catalogue boundary.
        limit = 32 * 1024 * 1024 if conn_info.profile == "codex" else MAX_CATALOG_BYTES
        raw = resp.read(limit + 1)
        if len(raw) > limit:
            raise CatalogError("Local proxy catalogue exceeds supported size")
        if resp.status != 200:
            raise _ProxyResponseError(resp.status)
        return raw
    finally:
        conn.close()


def _catalogue_row(item: PublishedModel, description: str, api_key: str) -> dict[str, str]:
    description = description.strip() or "本机聚合网关 · Route"
    if item.window_label and not description.endswith(item.window_label):
        description = f"{description} · {item.window_label}"
    if api_key and any(api_key in value for value in (item.id, item.display_name, description)):
        raise CatalogError("unexpected proxy credential in catalogue")
    return {
        "type": "model",
        "id": item.id,
        "display_name": item.display_name,
        "description": description.replace("CC Switch", "本机聚合网关")[:500],
    }


def fetch_raw_model_rows(conn_info: CCSwitchConnection | None, *, timeout: float = 8.0) -> list[dict[str, str]]:
    """Compatibility entry point sharing the same live catalogue as the gateway."""
    from .cc_routes import discover

    return discover(conn_info, timeout=timeout).rows


def proxy_catalogue(conn_info: CCSwitchConnection | None) -> tuple[str, list]:
    from .cc_routes import discover

    result = discover(conn_info)
    return result.status, result.rows


def open_upstream_messages_socket(
    conn_info: CCSwitchConnection,
    raw_body: bytes,
    *,
    timeout: float = 10.0,
) -> socket.socket:
    """Connect directly to CC Switch `/v1/messages` with `x-api-key` and zero internal header leakage."""
    up = socket.create_connection((conn_info.host, conn_info.port), timeout=timeout)
    try:
        lines = [
            "POST " + ("/claude-desktop" if conn_info.profile == "claude-desktop" else "") + "/v1/messages HTTP/1.1",
            f"Host: {conn_info.host}:{conn_info.port}",
            "Accept: text/event-stream",
            "Connection: close",
            "anthropic-version: 2023-06-01",
            "Content-Type: application/json",
            f"Content-Length: {len(raw_body)}",
        ]
        if conn_info.api_key:
            lines.append(f"x-api-key: {conn_info.api_key}")
        req_head = ("\r\n".join(lines) + "\r\n\r\n").encode("ascii")
        up.sendall(req_head + raw_body)
        return up
    except BaseException:
        up.close()
        raise


def _parse_log_date(raw_created_at: Any) -> str:
    if isinstance(raw_created_at, (int, float)):
        ts = float(raw_created_at)
        if ts > 1e12:
            ts /= 1000.0
        if ts > 0:
            return datetime.fromtimestamp(ts, tz=timezone.utc).strftime("%Y-%m-%d")
    s = str(raw_created_at or "").strip()
    if re.fullmatch(r"\d{10,13}", s):
        ts = float(s)
        if ts > 1e12:
            ts /= 1000.0
        return datetime.fromtimestamp(ts, tz=timezone.utc).strftime("%Y-%m-%d")
    if len(s) >= 10 and re.match(r"^\d{4}-\d{2}-\d{2}", s):
        return s[:10]
    return ""


def read_traffic_and_quota_snapshot(
    *,
    cc_home: str | Path | None = None,
    override: dict[str, Any] | None = None,
    live_probe: bool = False,
) -> dict[str, Any]:
    """Build a strictly read-only, secret-free CC Switch traffic, package limit & quota ledger."""
    home = resolve_cc_switch_home(cc_home)
    try:
        conn_info = resolve_cc_switch_connection(cc_home=cc_home, override=override)
    except ValueError:
        conn_info = None
    return traffic_snapshot(home, conn_info, live_probe=live_probe)


def traffic_snapshot(home: Path, conn_info: CCSwitchConnection | None, *, live_probe: bool = False, apps=None) -> dict:
    """Read a ledger for the same endpoint used by the caller's catalogue probe."""
    exe_path = detect_cc_switch_binary()
    db_path = home / "cc-switch.db"

    now_utc = datetime.now(timezone.utc)
    today_str = now_utc.strftime("%Y-%m-%d")
    month_prefix = today_str[:7]
    cutoff_30d = (now_utc - timedelta(days=30)).strftime("%Y-%m-%d")
    month_start_epoch = int(datetime(now_utc.year, now_utc.month, 1, tzinfo=timezone.utc).timestamp())

    running = probe_health(conn_info, timeout=1.8) if live_probe else False

    providers_list: list[dict[str, Any]] = []
    sources = (conn_info, *conn_info.peers) if conn_info else ()
    members = {(c.profile, mid) for c in sources if c.stack_enabled for mid in c.stack_members}
    prov_index: dict[str, dict[str, Any]] = {}
    proxy_apps: list[dict[str, Any]] = []

    today_totals = {"requests": 0, "inputTokens": 0, "outputTokens": 0, "cacheReadTokens": 0, "totalTokens": 0, "costUsd": 0.0}
    month_totals = {"requests": 0, "inputTokens": 0, "outputTokens": 0, "cacheReadTokens": 0, "totalTokens": 0, "costUsd": 0.0}
    model_usage: dict[str, dict[str, Any]] = {}

    if db_path.is_file():
        try:
            with _open_ro_sqlite(db_path) as db:
                if _table_exists(db, "proxy_config"):
                    pcols = _table_columns(db, "proxy_config")
                    pe_expr = "proxy_enabled" if "proxy_enabled" in pcols else "1"
                    en_expr = "enabled" if "enabled" in pcols else pe_expr
                    fo_expr = "auto_failover_enabled" if "auto_failover_enabled" in pcols else "0"
                    mr_expr = "max_retries" if "max_retries" in pcols else "0"
                    for r in db.execute(
                        f"SELECT app_type, {pe_expr} AS proxy_enabled, listen_address, listen_port, "
                        f"{en_expr} AS enabled, {fo_expr} AS auto_failover_enabled, {mr_expr} AS max_retries "
                        "FROM proxy_config ORDER BY app_type"
                    ).fetchall():
                        proxy_apps.append(
                            {
                                "appType": str(r["app_type"] or ""),
                                "proxyEnabled": bool(r["proxy_enabled"]),
                                "listenAddress": str(r["listen_address"] or "127.0.0.1"),
                                "listenPort": int(r["listen_port"] or DEFAULT_CC_SWITCH_PORT),
                                "enabled": bool(r["enabled"]),
                                "autoFailover": bool(r["auto_failover_enabled"]),
                                "maxRetries": int(r["max_retries"] or 0),
                            }
                        )

                if _table_exists(db, "providers"):
                    # Ledger fields only. No provider settings or model hints.
                    for r in db.execute(
                        "SELECT id, app_type, name, is_current, in_failover_queue, cost_multiplier, "
                        "limit_daily_usd, limit_monthly_usd, provider_type FROM providers"
                    ).fetchall():
                        pid = str(r["id"] or "")
                        pname = str(r["name"] or pid)
                        app_t = str(r["app_type"] or "")
                        if pid == "default" and pname == "default" and not r["is_current"]:
                            continue
                        in_stack = (app_t, pid) in members
                        entry = {
                            "id": pid,
                            "appType": app_t,
                            "name": pname,
                            "isCurrent": bool(r["is_current"]),
                            "inFailoverQueue": bool(r["in_failover_queue"]),
                            "inActiveStack": in_stack,
                            "costMultiplier": _safe_float(r["cost_multiplier"], 1.0),
                            "limitDailyUsd": positive_limit(r["limit_daily_usd"]),
                            "limitMonthlyUsd": positive_limit(r["limit_monthly_usd"]),
                            "providerType": str(r["provider_type"] or ""),
                            "todayRequests": 0,
                            "todayTokens": 0,
                            "todayCostUsd": 0.0,
                            "monthRequests": 0,
                            "monthTokens": 0,
                            "monthCostUsd": 0.0,
                            "dailyUtilizationPct": None,
                            "monthlyUtilizationPct": None,
                            "budgetState": "unlimited",
                        }
                        providers_list.append(entry)
                        prov_index[pid] = entry

                rolled_dates_seen: set[tuple[str, str, str]] = set()
                if _table_exists(db, "usage_daily_rollups"):
                    ucols = _table_columns(db, "usage_daily_rollups")
                    rm_expr = "request_model" if "request_model" in ucols else "model"
                    cr_expr = "cache_read_tokens" if "cache_read_tokens" in ucols else "0"
                    for r in db.execute(
                        f"SELECT date, app_type, provider_id, model, {rm_expr} AS request_model, request_count, "
                        f"input_tokens, output_tokens, {cr_expr} AS cache_read_tokens, total_cost_usd "
                        "FROM usage_daily_rollups WHERE date >= ? ORDER BY date DESC",
                        (min(cutoff_30d, f"{month_prefix}-01"),),
                    ).fetchall():
                        d_str = str(r["date"] or "")
                        pid = str(r["provider_id"] or "")
                        app_t = str(r["app_type"] or "")
                        m_name = str(r["request_model"] or r["model"] or "unknown")
                        rolled_dates_seen.add((d_str, pid, str(r["model"] or m_name)))
                        reqs = max(0, int(r["request_count"] or 0))
                        in_t = max(0, int(r["input_tokens"] or 0))
                        out_t = max(0, int(r["output_tokens"] or 0))
                        cache_t = max(0, int(r["cache_read_tokens"] or 0))
                        tot_t = in_t + out_t
                        cost = max(0.0, _safe_float(r["total_cost_usd"], 0.0))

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

                        p_entry = prov_index.get(pid)
                        if p_entry is not None:
                            if is_today:
                                p_entry["todayRequests"] += reqs
                                p_entry["todayTokens"] += tot_t
                                p_entry["todayCostUsd"] += cost
                            if is_month:
                                p_entry["monthRequests"] += reqs
                                p_entry["monthTokens"] += tot_t
                                p_entry["monthCostUsd"] += cost

                        if is_month:
                            m_slot = model_usage.setdefault(
                                m_name,
                                {
                                    "model": m_name,
                                    "appType": app_t,
                                    "providerId": pid,
                                    "providerName": p_entry["name"] if p_entry else (pid or app_t),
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

                # Supplement unrolled live requests from proxy_request_logs for current month/today
                if _table_exists(db, "proxy_request_logs"):
                    for r in db.execute(
                        "SELECT provider_id, app_type, model, status_code, input_tokens, output_tokens, "
                        "cache_read_tokens, total_cost_usd, created_at FROM proxy_request_logs "
                        "WHERE created_at >= ? OR created_at >= ? ORDER BY rowid DESC LIMIT 5000",
                        (month_start_epoch, f"{month_prefix}-01"),
                    ).fetchall():
                        d_str = _parse_log_date(r["created_at"])
                        if not d_str or not d_str.startswith(month_prefix):
                            continue
                        pid = str(r["provider_id"] or "")
                        m_name = str(r["model"] or "unknown")
                        if (d_str, pid, m_name) in rolled_dates_seen:
                            continue
                        app_t = str(r["app_type"] or "")
                        in_t = max(0, int(r["input_tokens"] or 0))
                        out_t = max(0, int(r["output_tokens"] or 0))
                        cache_t = max(0, int(r["cache_read_tokens"] or 0))
                        tot_t = in_t + out_t
                        cost = max(0.0, _safe_float(r["total_cost_usd"], 0.0))
                        is_today = d_str == today_str

                        if is_today:
                            today_totals["requests"] += 1
                            today_totals["inputTokens"] += in_t
                            today_totals["outputTokens"] += out_t
                            today_totals["cacheReadTokens"] += cache_t
                            today_totals["totalTokens"] += tot_t
                            today_totals["costUsd"] += cost
                        month_totals["requests"] += 1
                        month_totals["inputTokens"] += in_t
                        month_totals["outputTokens"] += out_t
                        month_totals["cacheReadTokens"] += cache_t
                        month_totals["totalTokens"] += tot_t
                        month_totals["costUsd"] += cost

                        p_entry = prov_index.get(pid)
                        if p_entry is not None:
                            if is_today:
                                p_entry["todayRequests"] += 1
                                p_entry["todayTokens"] += tot_t
                                p_entry["todayCostUsd"] += cost
                            p_entry["monthRequests"] += 1
                            p_entry["monthTokens"] += tot_t
                            p_entry["monthCostUsd"] += cost

                        m_slot = model_usage.setdefault(
                            m_name,
                            {
                                "model": m_name,
                                "appType": app_t,
                                "providerId": pid,
                                "providerName": p_entry["name"] if p_entry else (pid or app_t),
                                "todayRequests": 0,
                                "todayTokens": 0,
                                "todayCostUsd": 0.0,
                                "monthRequests": 0,
                                "monthTokens": 0,
                                "monthCostUsd": 0.0,
                            },
                        )
                        if is_today:
                            m_slot["todayRequests"] += 1
                            m_slot["todayTokens"] += tot_t
                            m_slot["todayCostUsd"] += cost
                        m_slot["monthRequests"] += 1
                        m_slot["monthTokens"] += tot_t
                        m_slot["monthCostUsd"] += cost
        except (OSError, sqlite3.DatabaseError, ValueError):
            pass

    total_daily_limit = 0.0
    has_daily_limit = False
    total_monthly_limit = 0.0
    has_monthly_limit = False

    for p in providers_list:
        p["todayCostUsd"] = round(p["todayCostUsd"], 4)
        p["monthCostUsd"] = round(p["monthCostUsd"], 4)
        d_lim = p["limitDailyUsd"]
        m_lim = p["limitMonthlyUsd"]
        d_pct = round(min(999.9, p["todayCostUsd"] * 100.0 / d_lim), 1) if d_lim else None
        m_pct = round(min(999.9, p["monthCostUsd"] * 100.0 / m_lim), 1) if m_lim else None
        p["dailyUtilizationPct"] = d_pct
        p["monthlyUtilizationPct"] = m_pct
        worst_pct = max([x for x in (d_pct, m_pct) if x is not None], default=None)
        p["budgetState"] = budget_state(worst_pct)
        if (p["isCurrent"] or p["inActiveStack"] or p["inFailoverQueue"]) and d_lim:
            total_daily_limit += d_lim
            has_daily_limit = True
        if (p["isCurrent"] or p["inActiveStack"] or p["inFailoverQueue"]) and m_lim:
            total_monthly_limit += m_lim
            has_monthly_limit = True

    providers_list.sort(
        key=lambda item: (
            not item["inActiveStack"],
            not item["isCurrent"],
            not item["inFailoverQueue"],
            -item["monthCostUsd"],
            item["name"],
        )
    )

    today_totals["costUsd"] = round(today_totals["costUsd"], 4)
    today_totals["limitUsd"] = round(total_daily_limit, 2) if has_daily_limit else None
    today_totals["utilizationPct"] = (
        round(min(999.9, today_totals["costUsd"] * 100.0 / total_daily_limit), 1)
        if has_daily_limit and total_daily_limit > 0
        else None
    )

    month_totals["costUsd"] = round(month_totals["costUsd"], 4)
    month_totals["limitUsd"] = round(total_monthly_limit, 2) if has_monthly_limit else None
    month_totals["utilizationPct"] = (
        round(min(999.9, month_totals["costUsd"] * 100.0 / total_monthly_limit), 1)
        if has_monthly_limit and total_monthly_limit > 0
        else None
    )

    quota_tiers: list[dict[str, Any]] = []
    agy_doc = _read_json_safe(home / "agy_accounts.json")
    if isinstance(agy_doc, dict):
        raw_accs = agy_doc.get("accounts")
        acc_iter = raw_accs.values() if isinstance(raw_accs, dict) else (raw_accs if isinstance(raw_accs, list) else ())
        seen_tiers: set[str] = set()
        for acc in acc_iter:
            if not isinstance(acc, dict):
                continue
            lq = acc.get("last_quota")
            if not isinstance(lq, dict):
                continue
            for t in lq.get("tiers") or ():
                if not isinstance(t, dict):
                    continue
                tname = str(t.get("name") or "").strip()
                if not tname or tname in seen_tiers:
                    continue
                seen_tiers.add(tname)
                util = round(max(0.0, min(100.0, _safe_float(t.get("utilization"), 0.0))), 1)
                quota_tiers.append(
                    {
                        "name": tname,
                        "label": _QUOTA_TIER_LABELS.get(tname, tname),
                        "utilizationPct": util,
                        "remainingPct": round(max(0.0, 100.0 - util), 1),
                        "resetsAt": str(t["resetsAt"]) if t.get("resetsAt") else None,
                        "state": budget_state(util),
                    }
                )

    settings_doc = _read_json_safe(home / "settings.json")
    codex_prot_raw = (settings_doc.get("codexQuotaProtection") if isinstance(settings_doc, dict) else None) or {}
    codex_protection = {
        "enabled": bool(codex_prot_raw.get("enabled")),
        "fiveHourThreshold": int(codex_prot_raw.get("fiveHourThreshold") or 95),
        "weeklyThreshold": int(codex_prot_raw.get("weeklyThreshold") or 98),
    }

    top_models = sorted(
        (
            {
                **m,
                "todayCostUsd": round(m["todayCostUsd"], 4),
                "monthCostUsd": round(m["monthCostUsd"], 4),
            }
            for m in model_usage.values()
        ),
        key=lambda x: (-x["todayCostUsd"], -x["monthCostUsd"], -x["monthTokens"]),
    )[:24]

    configured = bool(db_path.is_file() or (home / "live-state.json").is_file() or (conn_info and conn_info.source == "custom"))
    return {
        "configured": configured,
        "installed": bool(exe_path or configured),
        "executable": Path(exe_path).name if exe_path else ("local-proxy" if configured else ""),
        "running": bool(running),
        "host": conn_info.host if conn_info else "",
        "listenPort": conn_info.port if conn_info else 0,
        "baseUrl": conn_info.base_url if conn_info else "",
        "mode": conn_info.mode if conn_info else "offline",
        "appType": conn_info.app_type if conn_info else "",
        "hasContractKey": bool(conn_info and conn_info.api_key),
        "stackEnabled": any(c.stack_enabled for c in sources),
        "stackMemberCount": len(members),
        "source": conn_info.source if conn_info else "none",
        "today": today_totals,
        "month": month_totals,
        "providers": providers_list,
        "proxyApps": proxy_apps,
        "quotaTiers": quota_tiers,
        "codexQuotaProtection": codex_protection,
        "topModels": top_models,
        "observedAtMs": int(time.time() * 1000),
    }
