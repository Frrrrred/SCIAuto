"""Write only allowlisted stage results. A local JSON file alone never authorizes release."""
import json
import os
from pathlib import Path
import sys

if not __package__:
    sys.path.insert(0, str(Path(__file__).resolve().parent))
    import distribution
else:
    from . import distribution


STAGES = {
    "windows": ("bothPayloads", "emptyInstall", "window", "restart", "offlinePython", "upgradeR13",
                "scienceImport", "scienceRecheck", "scienceActivate", "scienceReset",
                "deferredDocker", "loopback", "ccSwitch", "ccProbe"),
    "linux": ("memory", "fourRoles", "hostBridge", "mcp", "restart", "ccSwitch",
              "memoryStopped", "hostPairStopCommand"),
}


def check_events(stage, path):
    if tuple(path.read_text(encoding="ascii").splitlines()) != STAGES[stage]:
        raise ValueError("Incomplete or repeated stage checks")


def receipt(stage, commit, packages, run, attempt):
    return dict(schemaVersion=1, stage=stage, sourceCommit=commit, packages=packages,
                runId=run, runAttempt=attempt, checks=list(STAGES[stage]))


def save(stage, root, events):
    check_events(stage, events)
    digests = distribution.verify(root)
    commit = os.environ["GITHUB_SHA"]
    distribution.verify_revision(root, commit)
    run = int(os.environ["GITHUB_RUN_ID"])
    attempt = int(os.environ["GITHUB_RUN_ATTEMPT"])
    if stage == "linux":
        expected = receipt("windows", commit, digests, run, attempt)
        if json.loads((root/"windows.json").read_bytes()) != expected:
            raise ValueError("Tested Windows package set changed")
    with (root / (stage+".json")).open("x", encoding="ascii") as stream:
        json.dump(receipt(stage, commit, digests, run, attempt), stream, sort_keys=True)


if __name__ == "__main__":
    save(sys.argv[1], Path(sys.argv[2]), Path(sys.argv[3]))
