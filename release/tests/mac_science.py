"""Opt-in R, XeLaTeX and Typst checks on a disposable GitHub-hosted Mac."""
from hashlib import sha256
import json
import os
from pathlib import Path
import platform
import subprocess
import sys
from tempfile import TemporaryDirectory

from release.desktop.mac_dependencies import PACKAGES
from release.tests.mac_install import require, rpc, run


def recheck(url, project):
    doctor = rpc(url, "lab-resources", {"project": project, "op": "r16-doctor", "args": {"refresh": True}})
    require(doctor["platform"] == "darwin" and not doctor["containerMode"], "Expected the local Mac")
    return {row["id"]: row for row in doctor["checks"]}


def exercise_installer(home, env):
    python = home / "Applications/SCIAuto.app/Contents/Resources/python/bin/python3"
    driver = Path(__file__).with_name("mac_native_dependencies.py")
    hosted = {key: os.environ[key] for key in ("GITHUB_ACTIONS", "SCIAUTO_RUNNER", "RUNNER_TEMP")}
    subprocess.run([python, "-IB", driver], check=True, cwd=home, env={**env, **hosted}, timeout=1350)
    receipt = json.loads((home / "dependency-report.json").read_bytes())
    require(receipt == {key: spec[0] for key, spec in PACKAGES.items()}, "Installer manifest differs")
    return receipt


def test_tools(home, state, env, dist, url, project):
    require(os.environ.get("GITHUB_ACTIONS") == "true" and
            os.environ.get("SCIAUTO_RUNNER") == "github-hosted" and
            sys.platform == "darwin" and platform.machine() == "arm64", "Disposable Mac runner required")
    runner = Path(os.environ["RUNNER_TEMP"]).resolve()
    require(home.is_relative_to(runner) and state.is_relative_to(home), "Invalid science test location")
    python = Path(json.loads((state / "setup-profile.json").read_bytes())["venvPython"])
    require(python.parent.parent.resolve().is_relative_to(state), "Expected private app venv")
    before = recheck(url, project)
    typst = next(row for row in before["tex_typst"]["components"] if row["id"] == "typst")
    require(typst.get("macVenv") == python.parent.parent.name, "Incorrect or missing Mac Typst target")
    digests = exercise_installer(home, env)
    after = recheck(url, project)
    require(all(after[key]["status"] == "ok" for key in ("python", "r", "tex_typst")),
            "The running workbench did not detect the installed tools")
    # R rejects spaces in R_TempDir. Keep the app, venv and output paths
    # non-ASCII and space-containing, just like a real Application Support path.
    with TemporaryDirectory(prefix="sciauto-r-", dir=runner) as tmp:
        run(python, "-IB", Path(__file__).with_name("mac_samples.py"), cwd=home, env=dict(env, TMPDIR=tmp))
    receipt = json.loads((home / "result.json").read_bytes())
    receipt["packagedInstaller"] = True
    receipt["adminPrompt"] = "substituted on temporary runner"
    receipt["liveRefresh"] = {key: [before[key]["status"], after[key]["status"]] for key in ("r", "tex_typst")}
    receipt["dependencies"] = digests
    for name in ("typst.pdf", "xelatex.pdf"):
        pdf = (home / name).read_bytes()
        receipt[name] = sha256(pdf).hexdigest()
        (dist / name).write_bytes(pdf)
    (dist / "science-test.json").write_text(json.dumps(receipt, indent=2) + "\n")
    print(json.dumps(receipt), flush=True)
