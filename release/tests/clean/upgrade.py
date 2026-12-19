"""Upgrade a disposable R13 Python workspace using the actual candidate's startup path."""
import json
import os
from pathlib import Path
import runpy
import subprocess
import sys
from tempfile import TemporaryDirectory


def upgrade(baseline, runtime, root, digest):
    fixture = runpy.run_path(str(Path(__file__).with_name("baseline.py")))
    files = fixture["verified_payload"](baseline, digest)
    previous = root / "SCIAuto"
    previous.mkdir()
    for name, data in files.items():
        with (previous / name).open("xb") as stream:
            stream.write(data)
    state = root / "profile" / "state"
    library = root / "测试 项目"
    library.mkdir()
    original = library / "未提交.txt"
    original.write_bytes(b"preserve this file\r\n")
    python = Path(sys.executable)
    subprocess.run([python, "-ISB", "-X", "utf8", previous / "local_setup.py", "configure",
                    "--runtime", previous, "--mode", "local-python", "--state", state,
                    "--python", python, "--port", "49271", "--projects-dir", library],
                   cwd=root, check=True, timeout=120)
    profile = state / "setup-profile.json"
    before = json.loads(profile.read_bytes())
    assert before["applicationCommit"] == fixture["COMMIT"] and before["mode"] == "local-python"
    assert before["port"] == 49271 and Path(before["projectsDir"]) == library
    assert before["wheelSHA256"] == json.loads((previous / "components.json").read_bytes())["wheelSHA256"]
    # Select the installed helper by path. An unrelated checkout must not supply it.
    sys.path.insert(0, str(runtime))
    import local_setup
    assert Path(local_setup.__file__).resolve() == runtime / "local_setup.py"
    after = local_setup._python_profile(runtime, state, None)
    assert after == json.loads(profile.read_bytes())
    release = json.loads((runtime / "components.json").read_bytes())
    assert after["applicationCommit"] == release["applicationCommit"] != fixture["COMMIT"]
    assert after["wheelSHA256"] == release["wheelSHA256"]
    for key in ("basePython", "venvPython", "venvDir", "port", "projectsDir"):
        assert before[key] == after[key], key
    assert after["wheelSHA256"] != before["wheelSHA256"]
    assert original.read_bytes() == b"preserve this file\r\n"
    receipt = profile.read_bytes()
    local_setup._python_profile(runtime, state, None)
    assert profile.read_bytes() == receipt
    return before, after


def exercise(baseline, runtime, root, digest):
    before, after = upgrade(baseline, runtime, root, digest)
    subprocess.run([after["venvPython"], "-IB", "-X", "utf8", Path(__file__).with_name("offline_suite.py"),
                    runtime], check=True, timeout=90, cwd=root)
    print("upgrade accepted", before["wheelSHA256"], after["wheelSHA256"])


if __name__ == "__main__":
    if not sys.flags.isolated or sys.flags.optimize:
        raise RuntimeError("Use isolated Python with assertions enabled")
    with TemporaryDirectory(prefix="SCIAuto-upgrade-") as temp:
        root = Path(temp).resolve()
        for key in tuple(os.environ):
            if key.upper().startswith(("SCIAUTO_", "CODEX_", "OPENAI_")):
                del os.environ[key]
        for key in ("USERPROFILE", "APPDATA", "LOCALAPPDATA", "HOME"):
            os.environ[key] = str(root)
        exercise(Path(sys.argv[1]).resolve(strict=True), Path(sys.argv[2]).resolve(strict=True), root, sys.argv[3])
