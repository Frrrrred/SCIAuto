"""Canonical L0 Slurm Cluster Target Policy (`sciauto/slurm_policy.py`).

Single source of truth shared across `sciauto`, `workbench`, and `frontend`.
"""
from __future__ import annotations

import os
from pathlib import Path, PurePosixPath
import re
import shutil
import socket

_MANAGEMENT = re.compile(
    r"(?:^|[._-])(?:head(?:node)?|login(?:node)?|master|mgmt|management|controller)\d*(?:$|[._-])",
    re.I,
)


def token(value: str) -> str:
    if not isinstance(value, str) or not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9_.-]{0,62}", value):
        raise ValueError("Slurm 节点或分区名称无效")
    return value


def management(name: str) -> bool:
    clean = str(name or "").casefold()
    explicit = {x.strip().casefold() for x in os.environ.get("SCIAUTO_SLURM_LOGIN_NODES", "").split(",") if x.strip()}
    return bool(_MANAGEMENT.search(clean)) or clean in explicit or clean.split(".")[0] in explicit


def compute_node(name: str) -> str:
    token(name)
    if management(name):
        raise ValueError("严禁在管理或登录节点运行 GPU 任务：" + name)
    return name


def within(path: str, prefix: str) -> bool:
    return path == prefix or path.startswith(prefix.rstrip("/") + "/")


def remote_path(value: str) -> str:
    if (
        not isinstance(value, str)
        or not re.fullmatch(r"/[A-Za-z0-9_./-]+", value)
        or value.startswith("//")
        or ".." in value.split("/")
    ):
        raise ValueError("Slurm 需要有效的绝对工作路径")
    return str(PurePosixPath(value))


def migrated_root(home: Path, intent: str, configured: str | Path | None = None) -> Path:
    if not re.fullmatch(r"[a-f0-9]{32}", intent):
        raise ValueError("无效的迁移工程")
    root = home / ("sciauto-r3-" + intent)
    if root.is_symlink() or root.resolve().parent != home.resolve():
        raise ValueError("Slurm 工程目录不在授权位置")
    for limit in (configured, os.environ.get("SCIAUTO_SLURM_WORKSPACE")):
        if limit:
            prefix = Path(limit)
            if not prefix.is_absolute() or not within(root.resolve().as_posix(), prefix.resolve().as_posix()):
                raise ValueError("Slurm 工程目录超出宿主授权前缀")
    return root


def require_workstation() -> None:
    """An SSH compute command on a managed cluster must use the job-scoped route."""
    host = socket.gethostname()
    scheduler = any(shutil.which(name) for name in ("scontrol", "sbatch", "slurmd")) or Path("/etc/slurm/slurm.conf").exists()
    if (
        management(host)
        or scheduler
        or any(os.environ.get(key) for key in ("SLURM_CONF", "SLURM_JOB_ID", "SLURMD_NODENAME", "SLURM_CLUSTER_NAME"))
    ):
        raise ValueError("集群计算请使用带节点、资源和会话作业登记的调度入口")
