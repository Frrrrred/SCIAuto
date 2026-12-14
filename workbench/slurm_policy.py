"""Compatibility facade re-exporting canonical `sciauto.slurm_policy`."""
from sciauto.slurm_policy import (  # noqa: F401
    compute_node,
    management,
    migrated_root,
    remote_path,
    require_workstation,
    token,
    within,
)
