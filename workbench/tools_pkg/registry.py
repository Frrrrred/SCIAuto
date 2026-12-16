"""Declarative Tool Registry (`workbench/tools_pkg/registry.py`).

Provides an Open/Closed (OCP) registry for native, specialist, and fast-batch tools.
"""
from __future__ import annotations

from dataclasses import dataclass
import re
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
    aliases: tuple[str, ...] = ()
    extensions: tuple[str, ...] = ()
    requirements: str = ""

    def as_native_pack(self) -> dict:
        # Aliases route intent only. Execution always checks the canonical ID.
        terms = "|".join(re.escape(term.casefold()) for term in (self.name, *self.aliases))
        pattern = re.compile(r"(?<![a-z0-9_\\])(?:" + terms + r")(?![a-z0-9_²&]|\s*[=<>≈^])")
        return {"id": self.pack_id, "summary": self.label, "modules": (), "native": (self.name,),
                "extensions": self.extensions, "keywords": (), "pattern": pattern}


def program_options() -> dict:
    """The checkpoint contract shared by Python and R."""
    return {
        "checkpoint_id": {"type": "string", "description": "Stable run name for cooperative recovery. Prefer sci_run_batches(total, initial, step), where step(state, index) returns the next state and index starts at 1. Or call sci_load(default) once and sci_save(state, completed=n, total=N). Python uses JSON data, R uses serializable data. Keep name, code and inputs unchanged to resume."},
        "checkpoint_inputs": {"type": "array", "items": {"type": "string"}, "description": "Every project input or sourced script affecting this checkpoint. Changed inputs require a new checkpoint_id."},
        "checkpoint_retries": {"type": "integer", "description": "Optional user-approved restart budget for pure sci_run_batches jobs explicitly exiting with code 75. Default 0. Arguments alone never authorize a restart.", "enum": [0, 1, 2]},
    }


def _execute_r(ctx, args):
    # Resolve the bound implementation only after agent_tools finishes loading.
    from ..agent_tools import _tool_run_r
    return _tool_run_r(ctx, args)


NATIVE_SPECIALISTS = (
    ToolSpec(
        name=RUN_R, label="运行工程 R 统计脚本", pack_id="r_analysis", handler=_execute_r,
        aliases=("run_r", "r", "rmd", "rscript", "rstudio", "renv", "ggplot", "ggplot2",
                 "bioconductor", "tidyverse", "dplyr"),
        extensions=(".r", ".rmd"),
        requirements="工程目录及可用的科研沙箱 RPC 或 Docker R 镜像",
        schema={
            "name": RUN_R,
            "description": "Run an R statistical or ggplot2/SVG script in the project sandbox via RPC or the Docker R image.",
            "input_schema": {
                "type": "object", "additionalProperties": False, "required": ["code"],
                "properties": {
                    "code": {"type": "string", "description": "R script source code."},
                    "timeout_sec": {"type": "integer", "description": "Timeout in seconds.", "minimum": 1, "maximum": 1800},
                    **program_options(),
                },
            },
        },
    ),
)


class ToolRegistry:
    def __init__(self) -> None:
        self._lock = RLock()
        self._specs: dict[str, ToolSpec] = {}

    def register(self, spec: ToolSpec) -> None:
        if not spec.name or spec.schema.get("name") != spec.name or not callable(spec.handler):
            raise ValueError(f"Invalid ToolSpec: {spec.name!r}")
        with self._lock:
            if self._specs.setdefault(spec.name, spec) != spec:
                raise ValueError(f"工具 ID 已由其他定义注册: {spec.name}")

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
