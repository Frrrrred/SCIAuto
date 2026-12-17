"""Authenticated snapshot attached to one server. Never connect to a caller-supplied endpoint."""
import re
import threading
import time

from local_build_identity import Identity
from local_health_project import inspect_project


def _validate(value, pattern):
    if value is not None and not (isinstance(value, str) and re.fullmatch(pattern, value, re.ASCII)):
        raise ValueError("诊断请求中的工程或构建标识无效。")


def _layer(key, label, status, detail, checked, impact="", action=""):
    return dict(id=key, label=label, status=status, detail=detail, attempted=checked,
                impact=impact, action=action)


def _ready(server):
    checked = "检查服务生命周期及最近一次存储预检，未重新试写。"
    if server.closing.is_set():
        return _layer("ready", "核心就绪", "error", "服务正在退出。", checked,
                      "任务可能无法提交。", "保存草稿后重新打开工作台。")
    snapshot = getattr(server.library, "storage_preflight", None)
    status = snapshot.get("status") if isinstance(snapshot, dict) else None
    if status == "ok":
        return _layer("ready", "核心就绪", "ok", "本地服务可用，最近一次存储预检通过。", checked)
    return _layer("ready", "核心就绪", "error" if status == "error" else "unknown",
                  "最近一次存储预检未通过。" if status == "error" else "未取得存储预检结果。", checked,
                  "设置与任务可能无法保存。", "在运行环境中核对存储权限和可用空间。")


def _transport(server):
    # The normal HTTP handler has already checked the requested origin, session and payload.
    return [
        _layer("process", "服务进程", "ok", "当前进程已处理请求。", "确认本次请求。"),
        _layer("listener", "服务监听", "ok", "当前服务端口已接收连接。", "读取已绑定的服务端口。"),
        _layer("protocol", "协议连接", "ok", "本次 HTTP 连接可达。", "使用当前窗口连接，未探测其他地址。"),
        _layer("api", "接口响应", "ok", "诊断接口已解析请求。", "核对请求结构。"),
        _layer("auth", "窗口认证", "ok", "当前窗口认证有效。", "校验来源与会话，不代表工程授权。"),
        _ready(server),
    ]


def _read_layers(result):
    checked = "只读检查当前工程的授权与会话。"
    if result.state in {"busy", "unknown", "error"}:
        state = "unknown" if result.state == "unknown" else "error"
        return [_layer("business", "工程读取", state, result.detail, checked, "未确认当前工程可读。", result.next_step),
                _layer("consistency", "任务一致性", "unknown", "未核对任务。", "工程读取未完成。")]
    status = {"ok":"ok", "inconsistent":"error", "uncertain":"warning"}[result.state]
    return [_layer("business", "工程读取", "ok", "已完成当前工程的会话查询。", checked),
            _layer("consistency", "任务一致性", status, result.detail, "检查任务归属和未确认状态。",
                   "需核验任务结果。" if status != "ok" else "", result.next_step)]


def _status(layers, components):
    if any(row["status"] == "error" for row in layers+components):
        return "error"
    if any(row["status"] != "ok" for row in layers):
        return "warning"
    if any(row["status"] == "warning" for row in components):
        return "warning"
    return "ok"


class Health:
    def __init__(self, server):
        self.server = server
        self.identity = Identity(server)
        self.lock = threading.Lock()
        self.latest = {}

    def _success(self, key, result, status, now):
        if not key:
            return None
        with self.lock:
            scope, when = self.latest.get(key, ((), None))
            if status == "ok" and result.scope:
                if len(self.latest) >= 128 and key not in self.latest:
                    self.latest.pop(next(iter(self.latest)))
                self.latest[key] = (result.scope, now)
                return now
            previous = scope[:-1] if result.state == "busy" else scope
            if previous and result.scope == previous:
                return when
            self.latest.pop(key, None)
            return None

    def __call__(self, project=None, build=None, desktop_version=None, desktop_build=None):
        _validate(project, r"(?:[a-f0-9]{32}|default)")
        _validate(build, r"[a-f0-9]{64}")
        _validate(desktop_version, r"\d{1,6}(?:\.\d{1,6}){1,3}")
        _validate(desktop_build, r"[a-fA-F0-9]{7,64}")
        components = self.identity.report(build, desktop_version, desktop_build)
        result = inspect_project(self.server.library, project)
        layers = _transport(self.server) + _read_layers(result)
        status = _status(layers, components)
        now = time.time()
        return dict(schemaVersion=1, status=status, checkedAt=now, port=self.server.server_port,
                    lastSuccessAt=self._success(project, result, status, now), layers=layers, components=components)
