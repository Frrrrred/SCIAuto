"""Test the desktop science selection using a fresh, disposable Windows test profile."""
import argparse
import hashlib
import json
import os
from pathlib import Path
import subprocess
import sys
from tempfile import TemporaryDirectory


PIN = "0785196b0e457a72302eff62a2a16e19bc9dd132533ee2c4c69162b7146d1267"


def check(ok, message):
    if not ok:
        raise ValueError(message)


def emit(events, marker):
    if events:
        with events.open("a", encoding="ascii") as stream:
            stream.write(marker+"\n")
    print(marker, flush=True)


def invoke(tool, *args):
    result = subprocess.check_output([sys.executable, "-IB", "-X", "utf8", tool, *args],
                                     env=dict(os.environ, PIP_NO_INDEX="1"), timeout=480)
    return json.loads(result)


def desktop(tool, state, action, args=()):
    result = invoke(tool, "desktop", action, "--state", state, *args)
    check(result["ok"] is True and result["action"] == action, "Failed desktop operation")
    check(result["status"] != "broken" and not result["overridden"], "Invalid desktop state")
    if action != "status":
        check(result["sha256"] == PIN and result["packages"] == 45, "Unexpected science wheel lock")
    return result


def verify_result(record, target):
    check((target / "Scripts/python.exe").is_file(), "Missing science interpreter")
    for name in ("linearSolve", "png", "notebookRoundTrip"):
        check(record["checks"].get(name) is True, "Missing solver, PNG or notebook result")


def workbench(python, state, root, expected, selected):
    env = dict(os.environ, SCIAUTO_BROWSER_URL_FILE=str(state/"browser-url"))
    cmd = [python, "-IB", "-X", "utf8", Path(__file__).with_name("science_task.py"),
           expected, "selected" if selected else "default"]
    subprocess.run(cmd, cwd=root, env=env, timeout=120, check=True)


def exercise(tool, state, python, kit, root, events):
    pin = ["--sha256", PIN]
    bundle = ["--bundle", kit]
    check(desktop(tool, state, "status")["status"] == "missing", "Requires a blank test profile")
    workbench(python, state, root, python, False)
    verified = desktop(tool, state, "verify", bundle)
    check(verified["trustSource"] == "builtin", "Expected built-in science package")
    imported = desktop(tool, state, "import", [*bundle, "--expected-sha256", verified["sha256"], "--trusted-wheels"])
    check(imported["trustSource"] == "builtin", "Import did not revalidate the built-in package")
    check(imported["installed"] and not imported["active"], "Import switched runtimes")
    target, = (state/"science").glob("env-*")
    ready = target/"sciauto-science-ready.json"
    receipt = ready.read_bytes()
    verify_result(json.loads(receipt), target)
    emit(events, "scienceImport")
    checked = desktop(tool, state, "check", pin)
    check(checked["status"] == "ready" and not checked["active"], "Unexpected check state")
    emit(events, "scienceRecheck")
    active = desktop(tool, state, "activate", pin)
    check(active["selected"] and active["active"], "Selection not saved")
    workbench(python, state, root, target/"Scripts/python.exe", True)
    emit(events, "scienceActivate")
    reset = desktop(tool, state, "reset")
    check(reset["installed"] and not reset["selected"] and not reset["active"], "Reset failed")
    workbench(python, state, root, python, False)
    check(receipt == ready.read_bytes(), "Reset changed imported environment")
    verify_result(json.loads(receipt), target)
    emit(events, "scienceReset")


def main(args):
    home, state = args.home.resolve(strict=True), args.state.resolve(strict=True)
    tool = home/"science_bundle.py"
    manifest = json.loads((home/"components.json").read_bytes())
    check(hashlib.sha256(tool.read_bytes()).hexdigest() == manifest["scienceBundleSHA256"],
          "Installed component tool differs from candidate")
    profile = json.loads((state/"setup-profile.json").read_bytes())
    check(profile["mode"] == "local-python" and Path(profile["basePython"]) == Path(sys.executable),
          "Run with the configured base Python before testing Docker")
    with TemporaryDirectory(prefix="science-check-") as tmp:
        root = Path(tmp).resolve()
        kit = args.bundle or root/"kit"
        if args.wheels:
            record = invoke(tool, "export", kit, "--wheels", args.wheels, "--trusted-wheels", "--notebook")
            check(record["action"] == "export" and record["sha256"] == PIN, "Unexpected wheel set")
        exercise(tool, state, Path(profile["venvPython"]), kit, root, args.events)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("home", type=Path)
    parser.add_argument("state", type=Path)
    parser.add_argument("--events", type=Path)
    source = parser.add_mutually_exclusive_group(required=True)
    source.add_argument("--bundle", type=Path)
    source.add_argument("--wheels", type=Path)
    main(parser.parse_args())
