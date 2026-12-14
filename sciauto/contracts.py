"""Pure L0 Domain Contracts, Typed Errors, Port Protocols, and Dependency-Inversion Hooks (`sciauto/contracts.py`).

Zero imports from `workbench`, `frontend`, `release`, or `tools`.
"""
from __future__ import annotations

from dataclasses import dataclass, field
from threading import RLock
from typing import Any, Callable, Protocol

DOCKER_NOTEBOOK_IMAGE = "sha256:faf7349c41421cc06ee9d6e5122160d861c981f6e2078ed35a23e76cf67f14be"
DOCKER_WINDOWS_PIPE = "npipe:////./pipe/dockerDesktopLinuxEngine"


class DomainError(ValueError):
    """Structured domain validation / conflict / precondition error preserved across HTTP & RPC boundaries."""

    def __init__(
        self,
        code: str,
        message: str,
        *,
        http_status: int = 400,
        details: dict[str, Any] | None = None,
    ) -> None:
        super().__init__(message)
        self.code = str(code or "domain_error")
        self.message = str(message or "")
        self.http_status = int(http_status or 400)
        self.details = dict(details) if isinstance(details, dict) else {}

    def to_payload(self) -> dict[str, Any]:
        out: dict[str, Any] = {"ok": False, "error": self.message, "code": self.code}
        if self.details:
            out["details"] = self.details
        return out


class HookRollbackError(PermissionError):
    """Typed rollback signal raised when a deterministic post-tool scientific hook reverts workspace changes."""

    def __init__(self, hook_tag: str, message: str) -> None:
        clean_tag = str(hook_tag or "post_hook")
        full = message if "确定性科研钩子回滚拦截" in str(message) else f"确定性科研钩子回滚拦截（{clean_tag}）：{message}"
        super().__init__(full)
        self.hook_tag = clean_tag


@dataclass(frozen=True)
class ToolStepObservation:
    """Typed single tool-call observation extracted from a live research turn exchange."""

    call_id: str
    tool: str
    args: dict[str, Any] = field(default_factory=dict)
    result: dict[str, Any] = field(default_factory=dict)
    is_error: bool = False


class McpBridgePort(Protocol):
    """Port interface implemented by the outer MCP transport adapter (`frontend/local_mcp_agent_bridge.py`)."""

    def close_pooled_connectors(self) -> int: ...
    def active_stdio_processes(self) -> list[tuple[str, int]]: ...


_PORT_LOCK = RLock()
_MCP_BRIDGE_PROVIDER: Any = None
_ADMISSION_OBSERVER: Callable[[str, str], None] | None = None


def register_mcp_bridge_provider(provider: Any) -> None:
    global _MCP_BRIDGE_PROVIDER
    with _PORT_LOCK:
        _MCP_BRIDGE_PROVIDER = provider


def get_mcp_bridge_provider() -> Any:
    with _PORT_LOCK:
        return _MCP_BRIDGE_PROVIDER


def register_admission_observer(observer: Callable[[str, str], None] | None) -> None:
    """Register callback `(kind, model_id)` where `kind` is `'paid'` or `'unverified'`."""
    global _ADMISSION_OBSERVER
    with _PORT_LOCK:
        _ADMISSION_OBSERVER = observer


def notify_admission_block(kind: str, model_id: str = "") -> None:
    with _PORT_LOCK:
        obs = _ADMISSION_OBSERVER
    if obs is not None:
        obs(kind, str(model_id or ""))
