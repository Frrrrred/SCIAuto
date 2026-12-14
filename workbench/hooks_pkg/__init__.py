"""Modular Scientific & Software Engineering Lifecycle Guards (`workbench/hooks_pkg/`)."""
from .guards import (
    PROTECTED_QUALITY_CONFIGS,
    analyze_python_surgical_diff,
    check_quality_config_tamper,
    check_read_before_write,
    record_workspace_read,
)
from .parallel_policy import effective_wave_workers

__all__ = [
    "PROTECTED_QUALITY_CONFIGS",
    "analyze_python_surgical_diff",
    "check_quality_config_tamper",
    "check_read_before_write",
    "effective_wave_workers",
    "record_workspace_read",
]
