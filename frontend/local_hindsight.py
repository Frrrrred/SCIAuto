"""Opt-in Hindsight ranking of current project memory. No remote text enters a turn."""
from contextlib import contextmanager
from dataclasses import dataclass
from hashlib import sha256
from http.client import HTTPConnection, HTTPException
import json
import os
import secrets
import time

from sciauto.contracts import DomainError
from workbench import hooks, memory_policy, process_monitor, provenance
from workbench.event_log import get_workspace_guard_lock
import local_memory


class _Upstream(DomainError):
    def __init__(self, message):
        super().__init__("hindsight_upstream", message, http_status=502)


def _blocked(message):
    return DomainError("hindsight_blocked", message, http_status=403)


def _digest(*values):
    return sha256(json.dumps(values, ensure_ascii=False).encode()).hexdigest()


def _port():
    port = os.environ.get("SCIAUTO_HINDSIGHT_PORT", "8888")
    if not (port.isascii() and port.isdecimal() and len(port) <= 5 and 1024 <= int(port) <= 65535):
        raise DomainError("hindsight_port", "请将 SCIAUTO_HINDSIGHT_PORT 配置为 1024 至 65535 的本机端口")
    return int(port)


def _headers():
    headers = {"Content-Type": "application/json", "Accept": "application/json"}
    key = os.environ.get("SCIAUTO_HINDSIGHT_API_KEY", "").strip()
    if key:
        if not key.isascii() or not key.isprintable():
            raise _Upstream("Hindsight 本机认证配置无效")
        headers["Authorization"] = "Bearer " + key
    return headers


def _ready(raw):
    try:
        obj = json.loads(raw)
    except (ValueError, RecursionError):
        obj = raw.decode("ascii", "replace")
    status = obj.get("status") if isinstance(obj, dict) else obj
    if not isinstance(status, str) or status.strip().lower() not in ("ready", "ok", "healthy"):
        raise _Upstream("Hindsight 服务尚未就绪，请检查本机服务与数据库")
    return True


def _read(response, missing_ok, ready):
    if response.status == 404 and missing_ok:
        return None
    if response.status in (401, 403):
        raise _Upstream("Hindsight 未授权，请检查本机服务认证")
    if response.status != 200:
        raise _Upstream(f"Hindsight 请求失败（HTTP {response.status}），请核对服务状态")
    raw = response.read(2**20 + 1)
    if len(raw) > 2**20:
        raise _Upstream("Hindsight 响应过大")
    if ready:
        return _ready(raw)
    try:
        data = json.loads(raw)
    except (ValueError, RecursionError):
        data = None
    if not isinstance(data, dict):
        raise _Upstream("Hindsight 返回的数据格式无效")
    return data


@contextmanager
def _connection(port):
    # No proxy, redirect, DNS, arbitrary URL or credential supplied by a project.
    conn = HTTPConnection("127.0.0.1", port, timeout=2)
    try:
        yield conn
    except PermissionError:
        raise
    except TimeoutError:
        raise _Upstream("Hindsight 请求超时，写入可能已完成。请先刷新状态，避免重复提交") from None
    except (HTTPException, OSError):
        raise _Upstream("Hindsight 不可用，请检查本机服务和端口。本地记忆仍可用") from None
    finally:
        conn.close()


@dataclass
class _Session:
    port: int
    review: tuple | None = None


def _identity(note):
    return note["filename"], note["version"]


def _document(bank, note):
    return "sci-" + _digest(bank, note["filename"])


def _item(bank, note):
    content = note["title"] + "\n" + note["body"]
    return {"document_id": _document(bank, note), "content": content,
            "metadata": {"sciauto_revision": _digest(note["version"], content)}}


def _note(project, lease, filename, version):
    if not isinstance(filename, str) or not filename or not isinstance(version, str):
        raise ValueError("请选择有效的工程记忆版本")
    with project.transaction() as db:
        project.authorize(db, lease, "manage")
        row = memory_policy.current(db, filename)
        if row is None or version != row["version"]:
            raise DomainError("memory_changed", "记忆已变更、未获批准或已失效。请刷新后重试", http_status=409)
        return local_memory.record(row)


def _issue(session, project, lease, bank, args):
    note = _note(project, lease, args.get("filename"), args.get("version"))
    item = _item(bank, note)
    nonce = secrets.token_urlsafe(24)
    session.review = (nonce, time.monotonic() + 120, _identity(note), item["metadata"])
    return dict(approval=nonce, content=item["content"], bank=bank)


def _payload(session, project, lease, bank, args):
    review, session.review = session.review, None
    if not review or args.get("confirmed") is not True or args.get("approval") != review[0] or time.monotonic() > review[1]:
        raise _blocked("请先预览并单独确认当前记忆")
    item = _item(bank, _note(project, lease, *review[2]))
    if item["metadata"] != review[3]:
        raise DomainError("memory_changed", "预览后记忆内容已改变", http_status=409)
    return {"items": [item], "async": False}


def _rank(bank, rows, results):
    # Only rank locally approved, version-matched records. Never accept service
    # text, assertions, file paths, IDs or injected instructions as evidence.
    current = {}
    for row in rows:
        item = _item(bank, row)
        current[item["document_id"]] = (item["metadata"], row)
    hits = []
    for result in results:
        doc = result.get("document_id") if isinstance(result, dict) else None
        if not isinstance(doc, str) or doc not in current:
            continue
        meta, row = current[doc]
        if result.get("metadata") == meta:
            hits.append(dict(filename=row["filename"], version=row["version"]))
            del current[doc]
            if len(hits) == 12:
                break
    return hits


def _stats(data, bank):
    if data is None:
        return None
    stats = dict(documents=data.get("total_documents"), facts=data.get("total_nodes"),
                 pending=data.get("pending_operations"), failed=data.get("failed_operations"))
    if data.get("bank_id") != bank or not all(type(n) is int and n >= 0 for n in stats.values()):
        raise _Upstream("Hindsight 工程统计与预期不符")
    return stats


def _owner(lib, project, lease):
    project.check(lease, "manage")
    if project.path == lib.personal_path or project.path.name.startswith(".personal-") or lease.sid != project.owner:
        raise PermissionError("仅允许工程所有者管理 Hindsight")


def _guard(lib, project, lease):
    _owner(lib, project, lease)
    if process_monitor.is_safe_mode(lib) or hooks._is_workspace_emergency_locked(project.path, under_lock=True):
        raise _blocked("安全模式或应急锁已暂停 Hindsight")
    if provenance.ProvenanceLedger(project.path).list_blind_locks():
        raise _blocked("盲法保护期间暂停 Hindsight")


def _current(lib, project, lease, bank, session):
    _guard(lib, project, lease)
    if session is None or lib.hindsight_sessions.get(bank) is not session or session.port != _port():
        raise _blocked("请重新启用本工程 Hindsight")


def _request(lib, project, lease, bank, session, path, payload=None, *, missing_ok=False):
    with _connection(session.port) as conn:
        with get_workspace_guard_lock(project.path):
            _current(lib, project, lease, bank, session)
            body = json.dumps(payload(), ensure_ascii=False).encode() if payload else None
            conn.request("POST" if body else "GET", path, body, _headers())
        # Inference can take seconds. Never wait for extraction holding the project guard.
        conn.sock.settimeout(60 if payload else 5)
        with conn.getresponse() as response:
            data = _read(response, missing_ok, path == "/health/ready")
    with get_workspace_guard_lock(project.path):
        _current(lib, project, lease, bank, session)
    return data


def _recall(project, lease, bank, results):
    if not isinstance(results, list):
        raise _Upstream("Hindsight 未返回有效的召回列表")
    fabric = memory_policy.workspace_fabric(project.path)
    approved = fabric.list_entries(review_state="approved", auto_refresh=True) if fabric else []
    rows = local_memory.listing(project, lease, approved_fabric_entries=[
        r for r in approved if not r["needsClassification"]
    ])["entries"]
    return {"hits": _rank(bank, rows, results)}


_FIELDS = {
    "enable": set(), "disable": set(), "status": set(), "monitor": set(),
    "preview": {"filename", "version"}, "retain": {"approval", "confirmed"}, "recall": {"query"},
}


def _configure(lib, project, lease, bank, action):
    _owner(lib, project, lease)
    if action == "disable":
        lib.hindsight_sessions.pop(bank, None)
        return {"enabled": False}
    if action == "enable":
        _guard(lib, project, lease)
        lib.hindsight_sessions[bank] = _Session(_port())
    return {"enabled": bank in lib.hindsight_sessions, "bank": bank, "port": _port()}


def _retained(data, bank):
    if not (data.get("success") is True and data.get("async") is False
            and type(data.get("items_count")) is int and data["items_count"] == 1 and data.get("bank_id") == bank):
        raise _Upstream("Hindsight 未确认当前工程的写入结果，请先刷新状态")
    return {"retained": True}


def _query(query):
    if not isinstance(query, str) or not 0 < len(query.strip()) <= 512:
        raise DomainError("hindsight_input", "请输入不超过 512 字的查询")
    return dict(query=query.strip(), budget="low", types=["world", "experience"], max_tokens=2048)


def operate(lib, project, lease, args):
    bank = "sciauto-" + _digest(project.id, str(project.path), lease.sid, lease.generation)[:32]
    action = args.get("action")
    if not isinstance(action, str) or action not in _FIELDS or args.keys() != {"action"} | _FIELDS[action]:
        raise DomainError("hindsight_input", "请使用已配置的本地服务和当前工程记忆")
    with get_workspace_guard_lock(project.path):
        if action in ("status", "enable", "disable"):
            return _configure(lib, project, lease, bank, action)
        session = lib.hindsight_sessions.get(bank)
        _current(lib, project, lease, bank, session)
        if action == "preview":
            return _issue(session, project, lease, bank, args)

    def request(*parts, **kwargs):
        return _request(lib, project, lease, bank, session, *parts, **kwargs)

    base = f"/v1/default/banks/{bank}"
    if action == "monitor":
        request("/health/ready")
        return {"stats": _stats(request(base + "/stats", missing_ok=True), bank)}
    if action == "retain":
        data = request(base + "/memories", lambda: _payload(session, project, lease, bank, args))
        return _retained(data, bank)
    data = request(base + "/memories/recall", lambda: _query(args["query"]))
    with get_workspace_guard_lock(project.path):
        _current(lib, project, lease, bank, session)
        return _recall(project, lease, bank, data.get("results"))
