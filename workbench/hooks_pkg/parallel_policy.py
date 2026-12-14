"""Parallel Wave Concurrency Policy When `.sciauto/hooks.json` Exists (`workbench/hooks_pkg/parallel_policy.py`).

Fixes the R20 performance cliff where ANY `.sciauto/hooks.json` collapsed `eff_workers` to `1`:
Read-only hooks (`readOnly: true`) or empty hook lists preserve full multi-worker DAG wave parallelism.
"""
from __future__ import annotations

import json
from pathlib import Path


def has_mutating_custom_hooks(workspace_path: str | Path | None) -> bool:
    if workspace_path is None:
        return False
    cfg_file = Path(workspace_path).resolve() / ".sciauto" / "hooks.json"
    if not cfg_file.is_file() or cfg_file.is_symlink():
        return False
    try:
        cfg = json.loads(cfg_file.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return True
    hooks = cfg.get("hooks") if isinstance(cfg, dict) else None
    if not hooks:
        return False
    for spec in hooks:
        if not isinstance(spec, dict) or not str(spec.get("script") or "").strip():
            continue
        if not bool(spec.get("readOnly", False)):
            return True
    return False


def effective_wave_workers(
    workspace_path: str | Path | None,
    *,
    max_concurrency: int,
    wave_size: int,
    disjoint_scope: bool = True,
) -> int:
    cap = max(1, min(int(max_concurrency or 1), max(1, int(wave_size or 1))))
    if not disjoint_scope:
        return 1
    if has_mutating_custom_hooks(workspace_path):
        return 1
    return cap
