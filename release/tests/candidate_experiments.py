"""Run the installed-format window and wheel together in a fresh offline test library."""
from datetime import datetime, timezone
from hashlib import sha256
import json
import os
from pathlib import Path, PureWindowsPath
import subprocess
import sys
from zipfile import ZipFile


HERE = Path(__file__).resolve().parent
STAGES = {
    "record": {"base_run", "variant_run", "compare", "reference", "draft"},
    "reopen": {"compare", "reference"},
    "blocked": {"blocked"},
    "restored": {"compare", "reference"},
}


def checksum(path):
    return sha256(path.read_bytes()).hexdigest()


def _member_key(name):
    parts = name.removesuffix("/").split("/")
    invalid = set('<>:"\\|?*')
    if any(not part or part.endswith((" ", ".")) or invalid.intersection(part) for part in parts):
        raise ValueError("Ambiguous distribution path")
    reserved = getattr(os.path, "isreserved", lambda part: PureWindowsPath(part).is_reserved())
    if any(reserved(part) for part in parts):
        raise ValueError("Reserved name in distribution")
    return "/".join(parts).casefold()


def _unpack(archive, dest):
    with ZipFile(archive) as bundle:
        seen = set()
        for name in bundle.namelist():
            key = _member_key(name)
            if key in seen:
                raise ValueError("Duplicate distribution entry")
            seen.add(key)
        bundle.extractall(dest)


def extract(archive, expected, dest):
    if checksum(archive) != expected:
        raise ValueError("Candidate digest mismatch")
    dest.mkdir()
    _unpack(archive, dest)
    wheel, = (dest/"SCIAuto").glob("*.whl")
    _unpack(wheel, dest.parent/"app")
    return {"wheel":checksum(wheel), "desktop":checksum(wheel.parent/"SCIAuto.exe"), "package":expected}


def profile(root, base):
    # Do not pass the caller's project, proxy, provider or account settings into a release check.
    keep = {"SYSTEMROOT", "WINDIR", "COMSPEC", "PATHEXT", "SYSTEMDRIVE", "PROGRAMFILES", "PROGRAMFILES(X86)",
            "PROGRAMW6432", "PROCESSOR_ARCHITECTURE", "NUMBER_OF_PROCESSORS", "OS", "PROGRAMDATA"}
    env = {key:value for key,value in base.items() if key.upper() in keep}
    for key in ("LOCALAPPDATA", "APPDATA", "USERPROFILE", "TEMP", "SCIAUTO_DESKTOP_STATE", "SCIAUTO_HOME",
                "SCIAUTO_CREDENTIALS_DIR", "SCIAUTO_SKILLS_DIR", "SCIAUTO_BLIND_VAULT_DIR"):
        target = root/"sandbox"/key.lower()
        target.mkdir(parents=True, exist_ok=True)
        env[key] = str(target)
    system = Path(base.get("SYSTEMROOT", base.get("SystemRoot", "C:/Windows")))
    path = os.pathsep.join(map(str, [Path(sys.executable).parent, system/"System32", system]))
    env.update(TMP=env["TEMP"], HOME=env["USERPROFILE"], PATH=path, SCIAUTO_BIND_HOST="127.0.0.1",
               SCIAUTO_PYTHON=sys.executable, PYTHONDONTWRITEBYTECODE="1", NO_PROXY="127.0.0.1,localhost",
               WEBVIEW2_ADDITIONAL_BROWSER_ARGUMENTS="--disable-background-networking --disable-component-update")
    return env


def _phase(root, stage, host):
    target = root/stage
    target.mkdir()
    proc = subprocess.run([sys.executable, "-I", "-B", "-X", "utf8", HERE/"candidate_session.py", stage, host],
                          cwd=root, env=profile(root, os.environ), timeout=260, check=False,
                          creationflags=subprocess.CREATE_NO_WINDOW)
    proc.check_returncode()
    receipt = json.loads((target/"outcome.json").read_text(encoding="utf8"))
    if receipt["stage"] != stage or not receipt["closed"]:
        raise RuntimeError("Incomplete native session")
    return receipt


def _validate_stage(phase):
    stage = phase["stage"]
    if set(phase["captures"]) != {label+".png" for label in STAGES[stage]}:
        raise AssertionError("Incomplete native screenshots")
    if phase["status"] != ("changed" if stage == "blocked" else "verified"):
        raise AssertionError("Unexpected evidence status")
    approvals = [s for s in phase["ui"]["steps"] if s.startswith("approve-")]
    if approvals != (["approve-base_run","approve-variant_run"] if stage=="record" else []):
        raise AssertionError("Unexpected number or target of script approvals")


def validate(phases):
    if [r["stage"] for r in phases] != list(STAGES):
        raise AssertionError("Missing or reordered release stages")
    for phase in phases:
        if any(phase[key] != phases[0][key] for key in ("ids", "draft", "outputs")):
            raise AssertionError("Experiment identity or output changed on restart")
        _validate_stage(phase)


def run(root, archive, expected, host):
    root = root.resolve(strict=True)
    if any(root.iterdir()):
        raise ValueError("A new, empty working directory is required")
    digests = extract(archive, expected, root/"payload")
    phases = [_phase(root, stage, host.resolve(strict=True)) for stage in STAGES]
    validate(phases)
    receipt = dict(digests=digests, stages=phases, runtime=sys.version.split()[0],
                   verified=datetime.now(timezone.utc).isoformat(), provider="none", scheduled=False)
    (root/"receipt.json").write_text(json.dumps(receipt, indent=2), encoding="utf8")
