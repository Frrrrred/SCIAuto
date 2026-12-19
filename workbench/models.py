"""Published model choices, unified CC Switch first-class loopback gateway, and desktop preferences (`workbench/models.py`).

Lean v12 architecture:
- Primary model, failover, protocol translation & quota routing delegated directly to the user's local CC Switch proxy (`cc_switch_client`);
- Docker container mode transparently bridged via TLS-pinned `HostPair`;
- Optional lean local fallback (`ollama` / single `openai_compatible` endpoint) via `provider_hub`;
- Zero redundant per-vendor CLI subprocess wrappers (`agy_acp_client` and `codex_gateway` retired).
"""
from __future__ import annotations

from contextlib import closing, contextmanager, nullcontext
from dataclasses import dataclass
import hmac
import json
import logging
import math
from http.client import HTTPException
import os
from pathlib import Path
import re
import secrets
import select
import socket
import socketserver
import sqlite3
import sys
from threading import Condition, Lock, Thread
import uuid

from sciauto import route_policy
from sciauto.contracts import DomainError
from sciauto.catalog import EFFORT_LEVELS, PublishedModel, _headers, _line, _unique_fields, fetch_catalog
from sciauto.http_admission import Inbound, SlotLimited
from sciauto.messages import TARGET_MODEL, canonical_model
from sciauto.windows_manager import ManagerIdentityError, WindowsManager
from . import cc_pair, cc_routes, cc_switch_client, model_catalog, telemetry
from .identity import directory_key, private_directory, process_birth
from .model_effort import default_effort, options_for, wire_effort

DEFAULT_REVIEWER_MODEL_ID = "agy-gemini--gemini-4-carbon-high"
_SENTINEL = object()


def is_paid_relay_model(model_id, display_name=""):
    return route_policy.paid(model_id, display_name)


def supports_effort(model_id):
    return bool(options_for(model_id)[0])


def default_turn_options(model_id, model=None):
    return {"mode": "quick", "effort": default_effort(model_id, model)}


def effort_capabilities(model_id, model=None):
    levels, reason = options_for(model_id, model)
    return dict(supportsEffort=bool(levels), effortLevels=list(levels), effortReason=reason,
                defaults=default_turn_options(model_id, model))


PLAN_SAFE_TOOLS = frozenset(
    {
        "sciauto_project_info",
        "sciauto_read_attachment",
        "sciauto_list_files",
        "sciauto_read_file",
        "sciauto_search_workspace",
        "sciauto_literature_search",
        "sciauto_literature_read",
        "sciauto_inspect_table_precision",
        "sciauto_memory_recall",
        "sciauto_activate_toolpack",
        "sciauto_ask_question",
        "sciauto_delegate_subagent",
        "sciauto_delegate_parallel",
    }
)


def is_plan_mode_safe_tool(tool_name: str) -> bool:
    from .tool_capabilities import READ_ONLY_ANALYSIS

    name = str(tool_name or "").strip()
    if name in PLAN_SAFE_TOOLS or name in READ_ONLY_ANALYSIS:
        return True
    return name.startswith(("sciauto_read_", "sciauto_list_", "sciauto_inspect_", "sciauto_search_"))


def validate_turn_options(model_id, options, model=None, *, pending_catalogue=False):
    if not isinstance(options, dict):
        raise ChoiceError("会话选项无效")
    keys = set(options.keys())
    if not ({"effort", "mode"} <= keys <= {"effort", "mode", "responseStyle"}):
        raise ChoiceError("会话选项无效")
    if model is not None and model.id != model_id:
        raise ChoiceError("会话模型已改变，请刷新模型目录")
    levels = options_for(model_id, model)[0]
    if pending_catalogue and model is None and isinstance(model_id, str) and model_id.startswith(("hub-", "ccs-")):
        # The stored ID alone cannot identify newly declared levels. Check the live
        # catalogue before acknowledging an edit and again before dispatch.
        levels = EFFORT_LEVELS
    efforts = ("default", *levels)
    if options["mode"] not in ("quick", "solo", "research", "plan") or options["effort"] not in efforts:
        raise ChoiceError("当前模型或执行模式不支持该选项")
    if "responseStyle" in options:
        from .services import context_slots

        try:
            norm_style = context_slots.normalize_response_style(options["responseStyle"])
        except ValueError as exc:
            raise ChoiceError("当前不支持该回复表达风格") from exc
        return {**options, "responseStyle": norm_style}
    return options


def _recommendable(catalogue, *, automatic=False):
    from .cc_native import PREFIX

    return tuple(item for item in catalogue.items if not item.id.startswith(PREFIX)
                 and not route_policy.paid(item.id, getattr(item, "display_name", ""),
                                           allow_ccswitch_managed=not automatic)) if catalogue else ()


def recommend_model(catalogue, *, automatic=False):
    pool = _recommendable(catalogue, automatic=automatic)
    if not pool:
        return None
    priorities = (
        "claude-opus-5-5",
        "claude-opus",
        "gpt-6.2-sol",
        "gpt-6.1-sol",
        "claude-sonnet-5-5",
        "claude-fable",
        "gemini-4-carbon",
        "gpt-6.2",
        "gpt-6.1",
        "gpt-6",
        "deepseek-reasoner",
    )
    for token in priorities:
        for item in pool:
            if token in canonical_model(item.id):
                return item.id
    return pool[0].id


def recommend_reviewer_model(catalogue, workspace_path=None):
    """Apply the project's final-review quality policy to currently admitted models."""
    ids = [m.id for m in _recommendable(catalogue)]
    if not ids:
        return None
    try:
        return model_catalog.route_model_for_stage(
            stage="final_review",
            available_ids=ids,
            workspace_path=workspace_path,
        )["selectedModel"]
    except model_catalog.DowngradeForbiddenError:
        return None


def _less_used_pool(pools):
    gemini = (pools.get("agy_gemini") or {}).get("usedTokens") or 0
    claude = (pools.get("agy_claude") or {}).get("usedTokens") or 0

    def complete(key):
        bucket = pools.get(key)
        return bucket is not None and not (bucket.get("unreportedRounds") or bucket.get("partialRounds"))

    if claude - gemini >= telemetry.BALANCE_WATERMARK and complete("agy_gemini"):
        return "agy-gemini--"
    if gemini - claude >= telemetry.BALANCE_WATERMARK and complete("agy_claude"):
        return "agy-claude--"
    return None


_less_used_native_pool = _less_used_pool


def recommend_balanced_model(catalogue, quota_snapshot=None):
    if not catalogue or not catalogue.items:
        return None
    snapshot = telemetry.quota_ledger_snapshot() if quota_snapshot is None else quota_snapshot
    target = _less_used_pool(snapshot.get("pools", {}))
    if not target:
        return recommend_model(catalogue)
    ids = [m.id for m in _recommendable(catalogue)]
    eligible = [mid for mid in ids if telemetry.balance_eligible(mid, target)]
    prefer = (
        ("gemini-4-neon", "gemini-4-carbon")
        if target == "agy-gemini--"
        else ("claude-opus-5-5", "claude-opus", "claude-sonnet-5-5", "claude-sonnet")
    )
    for token in prefer:
        for mid in eligible:
            if token in mid:
                return mid
    if eligible:
        return eligible[0]
    return recommend_model(catalogue)


def routing_recommendations(catalogue, *, workspace_path=None, quota_snapshot=None):
    """Preview stage-aware routing decisions over currently admitted models."""
    snapshot = quota_snapshot if quota_snapshot is not None else telemetry.quota_ledger_snapshot()
    ids = [m.id for m in _recommendable(catalogue)]
    less_used = _less_used_pool(snapshot.get("pools", {}))
    balanced = recommend_balanced_model(catalogue, snapshot)
    reason = "默认优先顺序"
    if not balanced:
        reason = "当前没有获准型号"
    elif less_used:
        reason = "近期用量均衡" if telemetry.balance_eligible(balanced, less_used) else "低用量池所需型号不可用，已从获准目录回退"
    result = {"balanced": {"model": balanced, "reason": reason}}
    policies = model_catalog.load_project_routing_policy(workspace_path)
    for stage, policy in policies.items():
        if not ids:
            result[stage] = {"model": None, "reason": "当前没有获准型号"}
            continue
        try:
            decision = model_catalog.route_model_for_stage(stage=stage, available_ids=ids, policies=policies)
        except model_catalog.DowngradeForbiddenError as exc:
            result[stage] = {"model": None, "reason": str(exc)}
            continue
        result[stage] = {
            "model": decision["selectedModel"],
            "reason": "阶段首选" if not decision["downgraded"] else "阶段允许回退",
        }
    return result


def check_routing_choice(catalogue, workspace, model, stage):
    if not isinstance(stage, str):
        raise ChoiceError("科研阶段标识无效")
    if stage == "locked":
        return
    decision = routing_recommendations(catalogue, workspace_path=workspace).get(stage)
    if not decision or not decision["model"]:
        raise RoutingChanged(decision["reason"] if decision else "未知科研阶段")
    if decision["model"] != model:
        raise RoutingChanged("阶段或用量推荐已更新，请刷新并确认当前型号")


class ChoiceError(ValueError):
    pass


class RoutingChanged(ChoiceError):
    """The supplied choice was rejected before a job was reserved."""


@dataclass(frozen=True)
class Endpoint:
    image: str
    digest: str
    port: int

    def __post_init__(self):
        if not Path(self.image).is_absolute() or not re.fullmatch(r"[a-f0-9]{64}", self.digest):
            raise ValueError("请选择管理端绝对路径，并填写经核对的 SHA-256")
        if type(self.port) is not int or not 1 <= self.port <= 65535:
            raise ValueError("回环端口应为 1 至 65535")


@dataclass(frozen=True)
class Catalogue:
    endpoint: Endpoint
    process: tuple
    items: tuple

    def match(self, model_id, label):
        for item in self.items:
            if (item.id, item.display_name) == (model_id, label):
                return item
        raise ChoiceError("所选发布项已移除或更名，请重新选择")


class _RegisteredOwner:
    """Attest the exact accepted loopback connection in this gateway process."""

    def __init__(self, endpoint):
        self.endpoint, self.port, self.pid = endpoint, endpoint.port, os.getpid()
        self.server = route_policy.registered_server(endpoint)
        self.check_listener()

    def check_listener(self):
        if (
            self.server is None
            or route_policy.registered_server(self.endpoint) is not self.server
            or self.server.socket.fileno() < 0
            or self.server._client_capability is None
        ):
            raise ManagerIdentityError("本进程网关未注册或已关闭")

    def gateway_headers(self):
        with self.server.connections:
            self.check_listener()
            return ["X-SCIAuto-Client: " + self.server._client_capability.decode("ascii")]

    def check_peer(self, local_port):
        self.check_listener()
        with self.server.connections:
            if not self.server.connections.wait_for(lambda: local_port in self.server.accepted, timeout=3):
                raise ManagerIdentityError("本机连接未经已注册网关确认")
        self.check_listener()


def process_key(owner):
    if isinstance(owner, _RegisteredOwner):
        from .identity import current_process

        return current_process()
    return owner.pid, process_birth(owner.handle)


class Manager:
    def __init__(self, preferences=None):
        self.preferences = preferences

    def admit(self, endpoint):
        return self.preferences.hold_endpoint(endpoint) if self.preferences else nullcontext()

    def resolve(self, endpoint):
        if endpoint is not None:
            return endpoint
        if self.preferences:
            configured = self.preferences.endpoint()
            if configured is None:
                raise ChoiceError("请先选择本机模型服务")
            return configured
        from .discovery import installed_endpoint

        return installed_endpoint()

    @contextmanager
    def connect(self, endpoint):
        endpoint = self.resolve(endpoint)
        with self.admit(endpoint):
            pass
        if os.name != "nt":
            yield _RegisteredOwner(endpoint)
            return
        srv = route_policy.registered_server(endpoint)
        if srv is not None:
            try:
                local = (
                    Path(endpoint.image).resolve(strict=True) == Path(sys.executable).resolve(strict=True)
                    and route_policy.verified_binary_sha256(endpoint.image) == endpoint.digest.lower()
                )
            except OSError:
                local = False
            # Errors from the caller must not trigger a second context entry.
            if local:
                yield _RegisteredOwner(endpoint)
                return
        with WindowsManager(endpoint.image, endpoint.digest, endpoint.port) as owner:
            yield owner

    def catalogue(self, endpoint):
        try:
            endpoint = self.resolve(endpoint)
            if not route_policy.is_registered_endpoint(endpoint):
                raise ChoiceError("Model catalogue lacks a registered route authority")
            with self.connect(endpoint) as owner:
                if isinstance(owner, _RegisteredOwner):
                    paired = getattr(owner.server, "host_pair_configured", False) is True
                    timeout = cc_routes.CONTAINER_CATALOG_TIMEOUT if paired else cc_routes.HOST_CATALOG_TIMEOUT
                    return Catalogue(endpoint, process_key(owner), fetch_catalog(owner, timeout=timeout))
                return Catalogue(endpoint, process_key(owner), fetch_catalog(owner))
        except OSError as exc:
            raise ManagerIdentityError("读取本机模型目录失败，请检查模型网关渠道配置或服务监听状态") from exc


class Preferences:
    def __init__(self, path):
        self.path = Path(path).absolute()
        if not self.path.exists():
            try:
                private_directory(self.path)
            except FileExistsError:
                pass
        directory_key(self.path)
        self.file = self.path / "settings.sqlite3"
        with closing(self.connection()) as db, db:
            db.executescript(
                """
              CREATE TABLE IF NOT EXISTS endpoint(k INTEGER PRIMARY KEY CHECK(k=1),image TEXT,digest TEXT,port INTEGER);
              CREATE TABLE IF NOT EXISTS preferred(k INTEGER PRIMARY KEY CHECK(k=1),id TEXT,label TEXT);
              CREATE TABLE IF NOT EXISTS recent(path TEXT PRIMARY KEY);
            """
            )

    def connection(self):
        return sqlite3.connect(self.file, timeout=8)

    def configure(self, endpoint):
        with closing(self.connection()) as db, db:
            before = db.execute("SELECT image,digest,port FROM endpoint").fetchone()
            after = (endpoint.image, endpoint.digest, endpoint.port)
            if before != after:
                db.execute("DELETE FROM preferred")
            db.execute("INSERT OR REPLACE INTO endpoint VALUES(1,?,?,?)", after)

    def endpoint(self):
        with closing(self.connection()) as db:
            row = db.execute("SELECT image,digest,port FROM endpoint").fetchone()
        return Endpoint(*row) if row else None

    @contextmanager
    def hold_endpoint(self, expected):
        with closing(self.connection()) as db, db:
            db.execute("BEGIN IMMEDIATE")
            row = db.execute("SELECT image,digest,port FROM endpoint").fetchone()
            if not row or Endpoint(*row) != expected:
                raise ChoiceError("服务设置已改变，请刷新模型目录")
            yield

    def set_default(self, model, catalogue):
        catalogue.match(model.id, model.display_name)
        with closing(self.connection()) as db, db:
            db.execute("BEGIN IMMEDIATE")
            link = db.execute("SELECT image,digest,port FROM endpoint").fetchone()
            if not link or Endpoint(*link) != catalogue.endpoint:
                raise ChoiceError("管理端配置已变更，请刷新目录")
            db.execute("INSERT OR REPLACE INTO preferred VALUES(1,?,?)", (model.id, model.display_name))

    def default(self, catalogue):
        with closing(self.connection()) as db:
            saved = db.execute("SELECT id,label FROM preferred").fetchone()
        if saved:
            return catalogue.match(*saved)
        return next((m for m in catalogue.items if m.id == TARGET_MODEL), None)

    def remember(self, path):
        with closing(self.connection()) as db, db:
            db.execute("INSERT OR REPLACE INTO recent VALUES(?)", (str(path),))

    def recent(self):
        with closing(self.connection()) as db:
            return [Path(r[0]) for r in db.execute("SELECT path FROM recent ORDER BY rowid DESC")]


def upstream(model):
    if model.id.startswith(("ccs-", "agy-", "codex-", "hub-")) and "--" in model.id:
        return model.id.partition("--")[2]
    return model.id


def message_body(model, history, system=""):
    body = {"model": model.id, "stream": True, "max_tokens": 8192, "messages": list(history)}
    if system:
        body["system"] = system
    effort = default_effort(model.id, model)
    if effort != "default":
        body.update(thinking={"type": "adaptive"}, output_config={"effort": effort})
    return body


def checked_tool_input(name, args, spec):
    """Validate JSON-schema forms emitted by built-in tools and the MCP bridge."""
    types = {
        "object": dict,
        "array": list,
        "string": str,
        "integer": int,
        "number": (int, float),
        "boolean": bool,
        "null": type(None),
    }

    def matches(kind):
        return kind in types and isinstance(args, types[kind]) and not (
            kind in ("integer", "number") and isinstance(args, bool)
        )

    allowed = spec.get("type")
    if allowed and not any(matches(kind) for kind in (allowed if isinstance(allowed, list) else [allowed])):
        raise ValueError(f"{name} 的参数类型不匹配")
    for group in ("anyOf", "oneOf", "allOf"):
        if group in spec:
            hits = 0
            for choice in spec[group]:
                try:
                    checked_tool_input(name, args, choice)
                except ValueError:
                    continue
                hits += 1
            if not hits or (group == "oneOf" and hits != 1) or (group == "allOf" and hits != len(spec[group])):
                raise ValueError(f"{name} 的参数不满足 {group}")
    if "enum" in spec and args not in spec["enum"]:
        raise ValueError(f"{name} 的参数超出选项")
    if isinstance(args, dict):
        props = spec.get("properties", {})
        if not set(spec.get("required", ())) <= set(args):
            raise ValueError(f"{name} 缺少必需参数")
        for key, val in args.items():
            rule = props.get(key, spec.get("additionalProperties", True))
            if rule is False:
                raise ValueError(f"{name} 收到未知参数")
            if isinstance(rule, dict):
                checked_tool_input(name, val, rule)
    elif isinstance(args, list):
        if not spec.get("minItems", 0) <= len(args) <= spec.get("maxItems", math.inf):
            raise ValueError(f"{name} 的数组长度越界")
        for val in args:
            checked_tool_input(name, val, spec.get("items", {}))
    elif isinstance(args, str):
        if not spec.get("minLength", 0) <= len(args) <= spec.get("maxLength", math.inf):
            raise ValueError(f"{name} 的字符串长度越界")
    elif isinstance(args, (int, float)) and not isinstance(args, bool):
        if not math.isfinite(args) or not spec.get("minimum", -math.inf) <= args <= spec.get("maximum", math.inf):
            raise ValueError(f"{name} 的数值越界")


def _sse_bytes(event_type, payload):
    return f"event: {event_type}\r\ndata: {json.dumps(payload, ensure_ascii=False)}\r\n\r\n".encode("utf-8")


def build_agy_sse_frames(returned_model, text, tool_calls=(), input_tokens=None, output_tokens=None, thinking="", stream_mode="batched"):
    frames = [
        _sse_bytes(
            "message_start",
            {
                "type": "message_start",
                "message": {
                    "role": "assistant",
                    "model": returned_model,
                    "stream_mode": "live" if stream_mode == "live" else "batched",
                    "content": [],
                    "usage": {"input_tokens": int(input_tokens)} if input_tokens is not None else {},
                },
            },
        )
    ]
    idx = 0
    thinking_str = str(thinking or "").strip()
    if thinking_str:
        frames.append(_sse_bytes("content_block_start", {"type": "content_block_start", "index": idx, "content_block": {"type": "thinking", "thinking": ""}}))
        frames.append(_sse_bytes("content_block_delta", {"type": "content_block_delta", "index": idx, "delta": {"type": "thinking_delta", "thinking": thinking_str}}))
        frames.append(_sse_bytes("content_block_stop", {"type": "content_block_stop", "index": idx}))
        idx += 1
    if text or not tool_calls:
        frames.append(_sse_bytes("content_block_start", {"type": "content_block_start", "index": idx, "content_block": {"type": "text", "text": ""}}))
        if text:
            frames.append(_sse_bytes("content_block_delta", {"type": "content_block_delta", "index": idx, "delta": {"type": "text_delta", "text": text}}))
        frames.append(_sse_bytes("content_block_stop", {"type": "content_block_stop", "index": idx}))
        idx += 1
    for call in tool_calls:
        call_id = call.get("id") or ("toolu_" + uuid.uuid4().hex[:24])
        raw_input = call.get("input") if isinstance(call.get("input"), dict) else {}
        frames.append(_sse_bytes("content_block_start", {"type": "content_block_start", "index": idx, "content_block": {"type": "tool_use", "id": call_id, "name": call["name"], "input": {}}}))
        frames.append(_sse_bytes("content_block_delta", {"type": "content_block_delta", "index": idx, "delta": {"type": "input_json_delta", "partial_json": json.dumps(raw_input, ensure_ascii=False)}}))
        frames.append(_sse_bytes("content_block_stop", {"type": "content_block_stop", "index": idx}))
        idx += 1
    frames.append(_sse_bytes("message_delta", {"type": "message_delta", "delta": {"stop_reason": "tool_use" if tool_calls else "end_turn"}, "usage": {"output_tokens": int(output_tokens)} if output_tokens is not None else {}}))
    frames.append(_sse_bytes("message_stop", {"type": "message_stop"}))
    return frames


_GATEWAY_MAX_BODY = 32 << 20


class _BodyTooLargeError(ValueError):
    pass


def _mounted_pair(folder):
    return cc_pair.read_mount(folder)[0]


def resolve_host_pair(server, override=None):
    """Return one client snapshot and its failure code, if the mount is unavailable."""
    if override is None and isinstance(server, _ThreadingTCPServer):
        return server.pair_snapshot()
    pair = override if override is not None else getattr(server, "host_pair", None)
    pending = pair is None and getattr(server, "host_pair_configured", False) is True
    return pair, "pair_pending" if pending else None


class _ThreadingTCPServer(SlotLimited, socketserver.ThreadingMixIn, socketserver.TCPServer):
    daemon_threads = True
    allow_reuse_address = False

    def __init__(self, *args, host_pair=None, host_pair_dir=None, **kwargs):
        self.accepted = {}
        self._pair_lock = Lock()
        self._pair_folder = Path(host_pair_dir) if host_pair_dir else None
        self._host_pair = host_pair
        if self._pair_folder is not None and host_pair is None:
            self._host_pair = _mounted_pair(self._pair_folder)
        from .official_session import Pool
        self.official_sessions = Pool()
        self.connections = Condition()
        super().__init__(*args, **kwargs)

    @property
    def host_pair_configured(self):
        return self._pair_folder is not None or self._host_pair is not None

    @property
    def host_pair(self):
        return self.pair_snapshot()[0]

    def pair_snapshot(self):
        # Retry only the original mount, only until first load. HostPair retains
        # responsibility for the established client's TLS pin and lease.
        with self._pair_lock:
            if self._host_pair is None and self.host_pair_configured:
                self._host_pair, problem = cc_pair.read_mount(self._pair_folder)
                return self._host_pair, problem
            return self._host_pair, None

    def get_request(self):
        sock, peer = super().get_request()
        if peer[0] == "127.0.0.1":
            with self.connections:
                self.accepted[peer[1]] = sock
                self.connections.notify_all()
        return sock, peer

    def close_request(self, request):
        with self.connections:
            for port, sock in list(self.accepted.items()):
                if sock is request:
                    del self.accepted[port]
                    break
        super().close_request(request)

    def admits_client(self, values):
        with self.connections:
            return (
                self._client_capability is not None
                and len(values) == 1
                and hmac.compare_digest(values[0], self._client_capability)
            )

    def shutdown(self):
        with self.connections:
            self._client_capability = None
        super().shutdown()

    def server_close(self):
        with self.connections:
            self._client_capability = None
        self.official_sessions.close()
        route_policy.unregister_gateway(self)
        super().server_close()

    def server_bind(self):
        if hasattr(socket, "SO_EXCLUSIVEADDRUSE"):
            self.socket.setsockopt(socket.SOL_SOCKET, socket.SO_EXCLUSIVEADDRUSE, 1)
        super().server_bind()


def _extract_cc_group(description: str) -> str:
    if not isinstance(description, str) or not description.strip():
        return "本机聚合网关"
    clean = description.replace("CC Switch", "本机聚合网关")
    parts = [p.strip() for p in clean.rsplit(" · ", 2) if p.strip()]
    if parts and parts[0] not in ("本机聚合网关", "Paired host", "Route"):
        return f"聚合网关 · {parts[0]}"
    return "本机聚合网关"


def _use_local_provider(hub, pair, model_id, route):
    # CC Switch escapes upstream IDs using this reserved prefix. A revision
    # alone no longer identifies a Hub channel.
    if not model_id.startswith("hub-"):
        return False
    if route:
        if not pair:
            return True
        return hub is not None and any(
            row["id"] == model_id and row.get("sciautoRouteSha256") == route
            for row in hub.catalog_rows()
        )
    if hub is None or not hub.owns_model(model_id):
        return False
    # An unversioned request could refer either to a legacy host or to local fallback.
    if pair:
        raise DomainError("route_changed", "无法核验模型渠道，请刷新目录并重新选择。", http_status=409)
    return True


class _GatewayHandler(socketserver.BaseRequestHandler):
    @staticmethod
    def _first_header(hdrs, key):
        vals = hdrs.get(key)
        return vals[0].decode("latin1").strip() if vals else ""

    @staticmethod
    def _read_request_body(reader, hdrs, limit=_GATEWAY_MAX_BODY):
        lengths = hdrs.get(b"content-length", [])
        if not lengths:
            return b""
        total = int(lengths[0])
        if total < 0:
            raise ValueError("negative content-length")
        if total > limit:
            raise _BodyTooLargeError("request body exceeds gateway limit")
        chunks = []
        remaining = total
        while remaining > 0:
            part = reader.read(min(remaining, 16384))
            if not part:
                raise ValueError("unexpected EOF in request body")
            chunks.append(part)
            remaining -= len(part)
        return b"".join(chunks)

    def _check_loopback_request(self, method, hdrs):
        expected_host = f"127.0.0.1:{self.server.server_address[1]}"
        if self._first_header(hdrs, b"host") != expected_host:
            self._send_json(403, {"type": "error", "error": {"type": "permission_error", "message": "invalid Host header"}})
            return False
        if b"origin" in hdrs or any(k.startswith(b"sec-fetch-") for k in hdrs):
            self._send_json(403, {"type": "error", "error": {"type": "permission_error", "message": "browser requests forbidden"}})
            return False
        if method == "POST":
            ctype = self._first_header(hdrs, b"content-type").partition(";")[0].strip().casefold()
            if ctype != "application/json":
                self._send_json(415, {"type": "error", "error": {"type": "invalid_request_error", "message": "Content-Type must be application/json"}})
                return False
        return True

    def handle(self):
        try:
            self.request.settimeout(15)
            reader = Inbound(self.request)
            reader.arm(15)
            req_line = _line(reader).decode("ascii")
            parts = req_line.split(" ")
            if len(parts) < 2:
                return
            method, path = parts[0], parts[1]
            hdrs = _headers(reader)
            values = hdrs.get(b"x-sciauto-client", ())
            if not self.server.admits_client(values):
                self._send_json(
                    403,
                    {"type": "error", "error": {"type": "permission_error", "message": "client authorization required"}},
                    drain=False,
                )
                return
            if not self._check_loopback_request(method, hdrs):
                return
            reader.finish_phase()
            reader.arm(120)
            try:
                raw_body = self._read_request_body(reader, hdrs) if method == "POST" else b""
            except _BodyTooLargeError:
                self._send_json(413, {"type": "error", "error": {"type": "request_too_large", "message": "request body exceeds 32 MiB"}})
                return
            reader.finish_phase()
            if method == "GET" and path.split("?", 1)[0] == "/v1/models":
                self._handle_models()
            elif method == "POST" and path == "/v1/messages":
                self.scope_key = self._first_header(hdrs, b"x-sciauto-scope")
                self.provider_failover = tuple(hdrs.get(b"x-sciauto-provider-failover", ())) == (b"balanced",)
                revisions = hdrs.get(b"x-sciauto-provider-route", ())
                if revisions and (len(revisions) != 1 or not re.fullmatch(rb"[a-f0-9]{64}", revisions[0])):
                    self._reject_provider_route()
                    return
                self.provider_route = revisions[0].decode("ascii") if revisions else ""
                self._handle_messages(raw_body)
            else:
                self._send_json(404, {"type": "error", "error": {"type": "not_found_error", "message": "not found"}})
        except (OSError, ValueError):
            pass

    def _send_json(self, status, obj, *, drain=True):
        payload = json.dumps(obj, ensure_ascii=False).encode("utf-8")
        head = (
            f"HTTP/1.1 {status} {'OK' if status == 200 else 'Error'}\r\n"
            "Content-Type: application/json\r\n"
            "X-Content-Type-Options: nosniff\r\n"
            f"Content-Length: {len(payload)}\r\n"
            "Connection: close\r\n\r\n"
        ).encode("ascii")
        self.request.sendall(head + payload)
        if status >= 400 and drain:
            try:
                self.request.shutdown(socket.SHUT_WR)
                self.request.settimeout(0.05)
                for _ in range(4):
                    if not self.request.recv(16384):
                        break
            except OSError:
                pass

    def _socket_closed(self):
        try:
            r, _, _ = select.select([self.request], [], [], 0)
            if not r:
                return False
            return self.request.recv(1, socket.MSG_PEEK) == b""
        except OSError:
            return True

    def _resolve_cc_switch_conn(self):
        hub = getattr(self.server, "provider_hub", None)
        override = hub.cc_switch_override() if hub is not None else None
        cc_home = getattr(hub, "_cc_home", None) if hub is not None else None
        return cc_switch_client.resolve_cc_switch_connection(cc_home=cc_home, override=override or None)

    def _handle_models(self):
        from . import cc_native

        hub = getattr(self.server, "provider_hub", None)
        hub_rows = hub.catalog_rows() if hub is not None else []

        pair, problem = resolve_host_pair(self.server)
        if pair is not None or problem:
            try:
                rows = list(pair.catalog()) if pair is not None else None
            except (OSError, ValueError, HTTPException, KeyError, TypeError) as exc:
                problem = cc_pair.bridge_problem(exc, pair)
                rows = None
            if rows is None and not hub_rows:
                self._send_json(503, {"error": {"code": problem, "message": cc_pair.MESSAGES[problem]}})
                return
            rows = rows or []
            cc_ids = [r["id"] for r in rows if isinstance(r.get("id"), str) and not r["id"].startswith("hub-")]
            route_policy.register_ccswitch_models(cc_ids)
            seen_paired = {r["id"] for r in rows}
            obs = [
                {
                    "id": r["id"],
                    "label": r["display_name"],
                    "description": r.get("description", ""),
                    "group": _extract_cc_group(r.get("description", "")),
                    "catalogState": "verified",
                    "source": "已配对宿主的激活模型目录",
                    "status": "admitted",
                }
                for r in rows
            ]
            for hrow in hub_rows:
                if hrow["id"] not in seen_paired:
                    seen_paired.add(hrow["id"])
                    rows.append(hrow)
                    obs.append(
                        {
                            "id": hrow["id"],
                            "label": hrow["display_name"],
                            "description": hrow.get("description", ""),
                            "group": "Local Fallback",
                            "catalogState": "verified",
                            "source": "本地兜底推理端点",
                            "status": "admitted",
                        }
                    )
            route_policy.record_observations(self.server, obs)
            self._send_json(200, {"object": "list", "data": rows, "has_more": False})
            return

        rows: list[dict[str, str]] = []
        seen: set[str] = set()
        observations: list[dict[str, str]] = []
        unavailable: list[dict[str, str]] = []

        if not getattr(self.server, "_use_cc_switch_client", False):
            # Explicit Endpoint-based cc_resolver or offline SimpleNamespace test fixture
            fresh_paid: set[str] = set()
            cc_fetched = False
            try:
                cc_ep = self.server.cc_resolver() if callable(getattr(self.server, "cc_resolver", None)) else None
                if cc_ep is not None:
                    with WindowsManager(cc_ep.image, cc_ep.digest, cc_ep.port) as owner:
                        items = fetch_catalog(owner)
                        cc_fetched = True
                        for item in items:
                            if item.id in seen:
                                continue
                            seen.add(item.id)
                            if is_paid_relay_model(item.id, item.display_name):
                                fresh_paid.add(item.id.strip())
                                continue
                            if item.id.startswith(("agy-", "codex-oauth--")):
                                observations.append(
                                    {
                                        "id": item.id,
                                        "label": item.display_name,
                                        "description": "",
                                        "group": "本机聚合网关",
                                        "catalogState": "unavailable",
                                        "source": "标识与保留前缀冲突",
                                        "status": "unverified",
                                    }
                                )
                                continue
                            if not route_policy.admit_catalogue_item(cc_ep, owner, item, getattr(self.server, "route_authority", None)):
                                unavailable.append({"id": item.id, "label": item.display_name, "group": "本机聚合网关", "status": "unverified"})
                                continue
                            desc = f"本机聚合网关 · Route · {item.window_label}" if item.window_label else ""
                            rows.append({"type": "model", "id": item.id, "display_name": item.display_name, "description": desc})
                            observations.append(
                                {
                                    "id": item.id,
                                    "label": item.display_name,
                                    "description": desc,
                                    "group": "本机聚合网关",
                                    "catalogState": "verified",
                                    "source": "本机聚合网关目录与路由核验",
                                    "status": "admitted",
                                }
                            )
            except Exception as _exc:
                logging.getLogger(__name__).debug("explicit cc_resolver probe skipped: %s", _exc)
            if cc_fetched or getattr(self.server, "known_paid_ids", None) is None:
                self.server.known_paid_ids = fresh_paid
        else:
            try:
                conn_info = self._resolve_cc_switch_conn()
                cc_rows = cc_routes.discover(conn_info).rows
                route_policy.register_ccswitch_models([r["id"] for r in cc_rows])
                for r in cc_rows:
                    mid = r["id"]
                    if mid in seen:
                        continue
                    seen.add(mid)
                    rows.append(r)
                    observations.append(
                        {
                            "id": mid,
                            "label": r["display_name"],
                            "description": r.get("description", ""),
                            "group": _extract_cc_group(r.get("description", "")),
                            "catalogState": "verified",
                            "source": "CC Switch 聚合目录",
                            "status": "admitted",
                        }
                    )
            except Exception as _exc:
                logging.getLogger(__name__).debug("CC Switch live catalog probe skipped: %s", _exc)
            _, native = cc_native.discover(hub)
            for mid, route in native.items():
                if mid not in seen:
                    seen.add(mid)
                    rows.append(route.row)
                    observations.append({"id": mid, "label": route.row["display_name"],
                                         "description": route.row["description"], "group": "本机 Codex",
                                         "catalogState": "verified", "source": "Codex · ChatGPT",
                                         "status": "admitted"})

        for entry in unavailable:
            observations.append(
                {
                    "id": entry["id"],
                    "label": entry["label"],
                    "description": "",
                    "group": "本机聚合网关",
                    "catalogState": "discovered",
                    "source": "管理器已发布，缺少渠道准入",
                    "status": "unverified",
                }
            )

        for hrow in hub_rows:
            if hrow["id"] not in seen:
                seen.add(hrow["id"])
                rows.append(hrow)
                observations.append(
                    {
                        "id": hrow["id"],
                        "label": hrow["display_name"],
                        "description": hrow.get("description", ""),
                        "group": "Local Fallback",
                        "catalogState": "verified",
                        "source": "本地兜底推理端点",
                        "status": "admitted",
                    }
                )

        route_policy.record_observations(self.server, observations)
        self.server.unverified_routes = tuple(unavailable)
        self._send_json(200, {"object": "list", "data": rows, "has_more": False})

    def _handle_messages(self, raw_body):
        try:
            body = json.loads(
                raw_body.decode("utf-8"),
                object_pairs_hook=_unique_fields,
                parse_constant=lambda _: (_ for _ in ()).throw(ValueError("invalid number")),
            )
        except (UnicodeDecodeError, ValueError):
            self._send_json(400, {"type": "error", "error": {"type": "invalid_request_error", "message": "invalid JSON body"}})
            return
        if not isinstance(body, dict):
            self._send_json(400, {"type": "error", "error": {"type": "invalid_request_error", "message": "JSON body must be an object"}})
            return
        raw_model = body.get("model")
        model_id = raw_model.strip() if isinstance(raw_model, str) else ""
        if not model_id:
            self._send_json(400, {"type": "error", "error": {"type": "invalid_request_error", "message": "model field is required"}})
            return
        body["model"] = model_id
        if "sciautoContinuation" in body and not model_id.startswith("ccs-via-official--"):
            self._send_json(400, {"type":"error","error":{"type":"invalid_request_error",
                             "message":"当前渠道不接受官方会话续接参数"}})
            return

        if is_paid_relay_model(model_id) or model_id in (getattr(self.server, "known_paid_ids", None) or ()):
            telemetry.record_blocked_paid(model_id)
            self._send_json(
                403,
                {
                    "type": "error",
                    "error": {
                        "type": "permission_error",
                        "message": f"已拦截未经统一预算托管的付费中转请求 ({model_id})，请在统一模型网关中登记合规渠道。",
                    },
                },
            )
            return

        hub = getattr(self.server, "provider_hub", None)
        route = getattr(self, "provider_route", "")
        pair, problem = resolve_host_pair(self.server)
        if problem and not (route and model_id.startswith("hub-")):
            self._send_json(503, {"type":"error", "error":{"type":"api_error",
                "code":problem, "message":cc_pair.MESSAGES[problem]}})
            return
        try:
            if _use_local_provider(hub, pair, model_id, route):
                if hub is None:
                    raise DomainError("route_changed", "模型渠道已变化，请刷新并重新选择。", http_status=409)
                hub.stream_messages(body, self.request, is_cancelled=self._socket_closed,
                                    allow_failover=getattr(self, "provider_failover", False), expected_route=route)
                return
            if pair:
                try:
                    pair.messages(body, self.request, expected_route=route)
                except DomainError:
                    raise
                except (OSError, ValueError, HTTPException, KeyError, TypeError) as exc:
                    problem = cc_pair.bridge_problem(exc, pair)
                    self._send_json(403 if isinstance(exc, PermissionError) else 503,
                                    {"type":"error", "error":{"type":"api_error",
                                     "code":problem, "message":cc_pair.MESSAGES[problem]}})
                return
        except DomainError as exc:
            self._send_json(exc.http_status, {"type":"error", "error":{"type":exc.code,"message":exc.message}})
            return

        self._proxy_cc_messages(json.dumps(body, ensure_ascii=False, allow_nan=False).encode("utf-8"), model_id=model_id)

    def _reject_provider_route(self):
        self._send_json(409, {"type":"error", "error":{
            "type":"route_changed", "message":"模型渠道已变化，请刷新并重新选择。"}})

    def _current_cc_route(self, model_id, expected):
        from . import cc_native

        if model_id.startswith(cc_native.PREFIX):
            _, native = cc_native.discover(getattr(self.server, "provider_hub", None))
            route = native.get(model_id)
            if route is None or expected != route.row["sciautoRouteSha256"]:
                self._reject_provider_route()
                return
            return route
        conn_info = self._resolve_cc_switch_conn()
        if conn_info is None:
            self._send_json(503, {"type": "error", "error": {"type": "api_error", "message": "未检测到 CC Switch 聚合模型，请确认聚合模式已生效并重新检测"}})
            return
        catalogue = cc_routes.discover(conn_info, selected=model_id)
        route = catalogue.routes.get(model_id)
        if route is None:
            telemetry.record_unverified_block()
            if catalogue.issues:
                status = {"auth_required": 401, "invalid_catalog": 502}.get(catalogue.status, 503)
                kind = "authentication_error" if status == 401 else "api_error"
                self._send_json(status, {"type": "error", "error": {
                    "type": kind, "message": catalogue.issues[0] + "，请在模型设置中重新检测。",
                }})
                return
            self._send_json(
                403,
                {
                    "type": "error",
                    "error": {"type": "permission_error", "message": f"型号 ({model_id}) 未在当前 CC Switch 激活栈中发布，请刷新模型列表"},
                },
            )
            return
        # Forward using this exact immutable connection, never a second resolution.
        if expected and expected != route.row["sciautoRouteSha256"]:
            self._reject_provider_route()
            return
        return route

    def _proxy_cc_messages(self, raw_body, *, model_id=""):
        from . import cc_usage

        stream = None
        expected = getattr(self, "provider_route", "")
        try:
            if not getattr(self.server, "_use_cc_switch_client", False):
                if expected:
                    self._reject_provider_route()
                    return
                cc_ep = self.server.cc_resolver() if callable(getattr(self.server, "cc_resolver", None)) else None
                if cc_ep is None:
                    if getattr(self.server, "_explicit_cc_resolver", False):
                        self._send_json(503, {"type": "error", "error": {"type": "api_error", "message": "本机 CC Switch 模型服务未运行"}})
                    else:
                        telemetry.record_unverified_block()
                        self._send_json(403, {"type": "error", "error": {"type": "permission_error", "message": "当前渠道或型号未经路由核验"}})
                    return
                with WindowsManager(cc_ep.image, cc_ep.digest, cc_ep.port) as owner:
                    owner.check_listener()
                    items = fetch_catalog(owner)
                    selected = next((item for item in items if item.id == model_id), None)
                    if not route_policy.admit_catalogue_item(cc_ep, owner, selected, getattr(self.server, "route_authority", None)):
                        if selected and is_paid_relay_model(selected.id, selected.display_name):
                            telemetry.record_blocked_paid(model_id)
                        else:
                            telemetry.record_unverified_block()
                        self._send_json(403, {"type": "error", "error": {"type": "permission_error", "message": "当前渠道或型号未经路由核验"}})
                        return
                    with socket.create_connection(("127.0.0.1", owner.port), timeout=10) as up:
                        owner.check_peer(up.getsockname()[1])
                        req_head = (
                            f"POST /v1/messages HTTP/1.1\r\nHost: 127.0.0.1:{owner.port}\r\n"
                            "Accept: text/event-stream\r\nConnection: close\r\nanthropic-version: 2023-06-01\r\n"
                            f"Content-Type: application/json\r\nContent-Length: {len(raw_body)}\r\n\r\n"
                        ).encode("ascii")
                        telemetry.record_dispatch("cc_switch", model_id)
                        up.sendall(req_head + raw_body)
                        self.request.settimeout(None)
                        up.settimeout(None)
                        stream = cc_usage.ForwardedReply(up, self.request)
                        cc_usage.relay(stream, model_id)
                return
            route = self._current_cc_route(model_id, expected)
            if route is None:
                return
            request = json.loads(raw_body)
            try:
                wire_effort(request, route.protocol, route.row.get("sciautoEffortLevels"))
            except ValueError as exc:
                self._send_json(400, {"type":"error","error":{"type":"invalid_request_error","message":str(exc)}})
                return
            if route.protocol != "messages":
                cc_routes.stream_compatible(route, request, self)
                return
            if model_id != route.upstream:
                raw_body = json.dumps({**request, "model": route.upstream}, ensure_ascii=False).encode("utf-8")
            with cc_switch_client.open_upstream_messages_socket(route.connection, raw_body, timeout=10.0) as up:
                telemetry.record_dispatch("cc_switch", model_id)
                self.request.settimeout(None)
                up.settimeout(None)
                stream = cc_usage.ForwardedReply(up, self.request)
                cc_usage.relay(stream, model_id)
        except (ChoiceError, ManagerIdentityError, OSError, ValueError):
            if stream is None or not stream.forwarded:
                try:
                    self._send_json(503, {"type":"error", "error":{
                        "type":"api_error", "message":"CC Switch 上游服务不可用，请检查模型和代理连接。"}})
                except OSError:
                    pass


_GATEWAY_LOCK = Lock()
_SHARED_GATEWAY = None


def _default_cc_route_authority(_endpoint, _owner, item) -> bool:
    return item is not None


def start_gateway(
    *,
    cc_resolver=_SENTINEL,
    route_authority=None,
    host_pair=None,
    host_pair_dir=None,
    provider_hub=None,
    **_unused_legacy_kwargs,
):
    explicit_cc = cc_resolver is not _SENTINEL
    if not explicit_cc:
        from .discovery import installed_endpoint

        cc_resolver_fn = installed_endpoint
    else:
        cc_resolver_fn = cc_resolver

    exe_path = Path(sys.executable).resolve(strict=True)
    digest = route_policy.verified_binary_sha256(exe_path)
    srv = _ThreadingTCPServer(("127.0.0.1", 0), _GatewayHandler, host_pair=host_pair, host_pair_dir=host_pair_dir)
    srv._client_capability = secrets.token_urlsafe(32).encode("ascii")
    srv._explicit_cc_resolver = explicit_cc
    srv._use_cc_switch_client = not explicit_cc
    srv.cc_resolver = cc_resolver_fn
    srv.unverified_routes = ()
    srv.route_authority = _default_cc_route_authority if (route_authority is None and not explicit_cc) else route_authority
    srv.endpoint = Endpoint(str(exe_path), digest, srv.server_address[1])
    srv.provider_hub = provider_hub
    route_policy.register_gateway(srv)
    thread = Thread(target=srv.serve_forever, name="sciauto-ccswitch-gateway", daemon=True)
    thread.start()
    return srv, srv.endpoint


def shared_gateway_server():
    with _GATEWAY_LOCK:
        return _SHARED_GATEWAY[0] if _SHARED_GATEWAY is not None else None


def ensure_agy_gateway():
    global _SHARED_GATEWAY
    with _GATEWAY_LOCK:
        if _SHARED_GATEWAY is None:
            from .provider_hub import default_hub

            pair_dir = os.environ.get("SCIAUTO_HOST_PAIR") if os.environ.get("SCIAUTO_CONTAINER_MODE") == "1" else None
            _SHARED_GATEWAY = start_gateway(
                host_pair_dir=pair_dir,
                provider_hub=default_hub(),
            )
        return _SHARED_GATEWAY[1]
