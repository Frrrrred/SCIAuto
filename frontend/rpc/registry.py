"""Declarative RPC Action Registry (`frontend/rpc/registry.py`).

Replaces procedural 40+ branch `if/elif` switchboards in `frontend/local_lab_rpc.py`
with an O(1), Open/Closed (OCP) domain action registry.
"""
from __future__ import annotations

from dataclasses import dataclass
from threading import RLock
from typing import Any, Callable

from sciauto.contracts import DomainError


@dataclass(frozen=True)
class RpcActionSpec:
    action: str
    handler: Callable[[Any, Any, dict[str, Any]], dict[str, Any]]
    requires_project: bool = True
    access_mode: str = "read"  # "none" | "read" | "write"
    domain: str = "general"


class RpcActionRegistry:
    def __init__(self) -> None:
        self._lock = RLock()
        self._actions: dict[str, RpcActionSpec] = {}

    def register(self, spec: RpcActionSpec) -> None:
        if not spec.action or not callable(spec.handler):
            raise ValueError(f"Invalid RpcActionSpec: {spec!r}")
        with self._lock:
            self._actions[spec.action] = spec

    def list_actions(self) -> list[str]:
        with self._lock:
            return sorted(self._actions.keys())

    def get(self, action: str) -> RpcActionSpec | None:
        with self._lock:
            return self._actions.get(str(action or "").strip())

    def dispatch(self, lib: Any, key: Any, args: dict[str, Any]) -> dict[str, Any]:
        payload = args if isinstance(args, dict) else {}
        act = str(payload.get("action") or "").strip()
        spec = self.get(act)
        if spec is None:
            raise DomainError("unknown_rpc_action", f"未知的科研工作台资源操作: {act}", http_status=400)
        return spec.handler(lib, key, payload)


R18_RPC_REGISTRY = RpcActionRegistry()

# Eagerly register all domain sub-routers
from . import evolution_rpc as _ev, supervision_rpc as _sup, workflows_rpc as _wf  # noqa: E402,F401
_wf.register_actions(R18_RPC_REGISTRY)
_sup.register_actions(R18_RPC_REGISTRY)
_ev.register_actions(R18_RPC_REGISTRY)
