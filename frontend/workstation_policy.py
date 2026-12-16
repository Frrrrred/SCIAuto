"""Read-only host checks for portable SSH execution on standalone workstations."""
import os
from pathlib import Path
import re
import shutil
import socket

_MANAGEMENT = re.compile(
    r"(?:^|[._-])(?:head(?:node)?|login(?:node)?|master|mgmt|management|controller)\d*(?:$|[._-])",
    re.I,
)


def require_workstation():
    host = socket.gethostname().casefold()
    # Preserve administrator-provided login node exclusions from older installs.
    excluded = {name.strip().casefold() for name in os.environ.get("SCIAUTO_SLURM_LOGIN_NODES", "").split(",") if name.strip()}
    if (
        _MANAGEMENT.search(host) or host in excluded or host.split(".")[0] in excluded
        or any(shutil.which(name) for name in ("scontrol", "sbatch", "slurmd"))
        or Path("/etc/slurm/slurm.conf").exists()
        or any(os.environ.get(key) for key in ("SLURM_CONF", "SLURM_JOB_ID", "SLURMD_NODENAME", "SLURM_CLUSTER_NAME"))
    ):
        raise ValueError("仅允许在独立工作站执行计算。此主机为管理、登录或受调度节点，可查看和取回文件。")
