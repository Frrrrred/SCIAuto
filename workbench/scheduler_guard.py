"""Deny direct scheduler access, even on machines with scheduler clients installed."""
import re

RESTRICTED_COMMANDS = ("scancel", "sbatch", "srun", "salloc", "scontrol", "squeue", "sinfo", "sacct",
                       "sacctmgr", "sprio", "sstat", "sreport", "sshare", "sattach", "sbcast")
DIRECT_COMMAND = re.compile(r"\b(?:" + "|".join(RESTRICTED_COMMANDS) + r")\b", re.I)
CLIENT_NAMES = frozenset(name + suffix for name in RESTRICTED_COMMANDS
                         for suffix in ("", ".exe", ".cmd", ".bat"))
