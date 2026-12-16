"""Declarative Tool Registry (`workbench/tools_pkg/registry.py`).

Provides an Open/Closed (OCP) registry for native, specialist, and fast-batch tools.
"""
from __future__ import annotations

from dataclasses import dataclass
from threading import RLock
from typing import Any, Callable

RUN_R = "sciauto_run_r"


@dataclass(frozen=True)
class ToolSpec:
    name: str
    label: str
    schema: dict[str, Any]
    handler: Callable[[Any, dict[str, Any]], Any]
    read_only: bool = False
    core: bool = False
    pack_id: str = "core"


class ToolRegistry:
    def __init__(self) -> None:
        self._lock = RLock()
        self._specs: dict[str, ToolSpec] = {}

    def register(self, spec: ToolSpec) -> None:
        if not spec.name or not callable(spec.handler):
            raise ValueError(f"Invalid ToolSpec: {spec!r}")
        with self._lock:
            self._specs[spec.name] = spec

    def get(self, name: str) -> ToolSpec | None:
        with self._lock:
            return self._specs.get(str(name or ""))

    def handler_for(self, name: str) -> Callable[[Any, dict[str, Any]], Any] | None:
        spec = self.get(name)
        return spec.handler if spec is not None else None

    def is_registered(self, name: str) -> bool:
        return self.get(name) is not None

    def list_specs(self, *, pack_id: str | None = None) -> list[ToolSpec]:
        with self._lock:
            vals = list(self._specs.values())
        if pack_id is not None:
            vals = [s for s in vals if s.pack_id == pack_id]
        return sorted(vals, key=lambda s: s.name)


GLOBAL_TOOL_REGISTRY = ToolRegistry()
