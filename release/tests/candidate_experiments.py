"""Run the installed-format window and wheel together in a fresh offline test library."""
from datetime import datetime, timezone
from hashlib import sha256
import json
import os
from pathlib import Path, PureWindowsPath
import re
import subprocess
import sys
from zipfile import ZipFile

from .candidate_session import INPUT
from .candidate_variant import read_variant, validate_variant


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


def _phase(root, stage, host, options):
    target = root/stage
    target.mkdir()
    cmd = [sys.executable, "-I", "-B", "-X", "utf8", HERE/"candidate_session.py", stage, host, json.dumps(options)]
    proc = subprocess.run(cmd, cwd=root, env=profile(root, os.environ), timeout=260, capture_output=True,
                          creationflags=subprocess.CREATE_NO_WINDOW)
    if proc.returncode:
        # Only propagate controlled errors from the isolated test driver, never a raw traceback.
        msg = re.search(rb"^RuntimeError: Candidate window: ([a-zA-Z0-9 _.-]{1,100})\r?$", proc.stderr, re.M)
        reason = msg[1].decode("ascii") if msg else "session process failed"
        record = dict(stage=stage, code=proc.returncode, reason=reason)
        (target/"failure.json").write_text(json.dumps(record), encoding="utf8")
        raise RuntimeError(f"{stage}: {reason}")
    receipt = json.loads((target/"outcome.json").read_text(encoding="utf8"))
    if receipt["stage"] != stage or not receipt["closed"]:
        raise RuntimeError("Incomplete native session")
    return receipt


def _validate_lineage(phase):
    # These values belong to the recorded evidence, even when cases.json now differs.
    hashes = dict(sample=sha256(b'"fixed"').hexdigest(), split=sha256(b'"test"').hexdigest(),
                  datasetSha256=sha256(INPUT).hexdigest(), sourceSha256=phase["outputs"]["variant_run"])
    blocked = phase["stage"] == "blocked"
    states = ["direct", "downstream"] if blocked else ["unchanged", "unchanged"]
    verified = dict(versionId=phase["ids"][0], status=phase["status"], states=states)
    expected = dict(verified, hashes=hashes, links="complete", afterLinks=verified)
    if phase["ui"].get("lineage") != expected:
        raise AssertionError("Incorrect historical evidence, node impact or link status")
    actions = [] if blocked else ["impact-open", "impact-close"]
    actions += ["lineage-open", "focus-evaluate", "links", "metric-open", "lineage-close"]
    if [s for s in phase["ui"]["steps"] if s in actions] != actions:
        raise AssertionError("Missing explicit lineage controls")


def _historical_cost(phase):
    proof = phase.get("reuseProof", {})
    if not proof.get("before") or proof["before"] != proof.get("after") or proof["before"]["draft"] != phase["draft"]:
        raise AssertionError("Expected an unchanged draft, execution records and evidence files")
    elapsed = proof["before"]["historicalMs"]
    duration = "耗时未记录" if elapsed is None else f"{elapsed} 毫秒"
    return f"历史计算 1 次 · Python 节点回执合计 {duration} · 墙钟耗时未知，未估算节省时间"


def _citation(phase, cost):
    hashes = phase["ui"]["lineage"]["hashes"]
    source = phase["outputs"]["variant_run"]
    return dict(draft=phase["draft"], versionId=phase["ids"][0], outputSha256=source,
                citationSha256=source, citationVersion=phase["ids"][0], datasetSha256=hashes["datasetSha256"],
                sampleSha256=hashes["sample"], splitSha256=hashes["split"], historicalCost=cost,
                sourceSha256=source, sourceWorkflowRevision=phase["reuseProof"]["before"]["revisions"][phase["ids"][0]])


def _validate_reuse(phase):
    ui = phase["ui"]
    cost = _historical_cost(phase)
    blocked = phase["stage"]=="blocked"
    denied = dict(draft=phase["draft"], versionId=phase["ids"][0], status="changed")
    expected = denied if blocked else _citation(phase, cost)
    if ui.get("reuse") != expected:
        raise AssertionError("Citation or assessment does not match the recorded experiment")
    steps = [s for s in ui["steps"] if s.startswith(("reuse-", "run-", "approve-"))]
    actions = ["reuse-assess"] if blocked else ["reuse-assess", "reuse-output", "reuse-scope", "reuse-cite"]
    if steps != actions:
        raise AssertionError("Unexpected assessment or execution steps")


def _validate_captures(phase, inspect_digests, inspect_lineage, inspect_reuse):
    stage = phase["stage"]
    expected = {label+".png" for label in STAGES[stage]}
    if inspect_reuse:
        expected.update(("denied.png",) if stage=="blocked" else ("candidates.png","assessment.png","citation.png"))
    if inspect_lineage:
        expected.add("lineage.png")
        if "compare.png" in expected:
            expected.add("impact.png")
    if inspect_digests and "compare.png" in expected:
        expected.add("digests.png")
        if not phase["ui"].get("digests"):
            raise AssertionError("Missing expanded comparison evidence")
    if set(phase["captures"]) != expected:
        raise AssertionError("Incomplete native screenshots")


def _validate_stage(phase, inspect_digests, inspect_lineage, inspect_reuse):
    stage = phase["stage"]
    _validate_captures(phase, inspect_digests, inspect_lineage, inspect_reuse)
    if inspect_lineage:
        _validate_lineage(phase)
    if inspect_reuse:
        _validate_reuse(phase)
    if phase["status"] != ("changed" if stage == "blocked" else "verified"):
        raise AssertionError("Unexpected evidence status")
    approvals = [s for s in phase["ui"]["steps"] if s.startswith("approve-")]
    if approvals != (["approve-base_run","approve-variant_run"] if stage=="record" else []):
        raise AssertionError("Unexpected number or target of script approvals")


def _stages(inspect_variant):
    return [*STAGES,"variant"] if inspect_variant else list(STAGES)


def validate(phases, *, inspect_digests=False, inspect_lineage=False, inspect_reuse=False, inspect_variant=False):
    if [r["stage"] for r in phases] != _stages(inspect_variant):
        raise AssertionError("Missing or reordered release stages")
    for phase in phases:
        if any(phase[key] != phases[0][key] for key in ("ids", "draft", "outputs")):
            raise AssertionError("Experiment identity or output changed on restart")
        if phase["stage"]=="variant":
            validate_variant(phase)
        else:
            _validate_stage(phase, inspect_digests, inspect_lineage, inspect_reuse and phase["stage"] in ("blocked","restored"))


def run(root, archive, expected, host, *, viewport=None, inspect_digests=False, inspect_lineage=False,
        inspect_reuse=False, inspect_variant=False, inspect_snapshot=False):
    root = root.resolve(strict=True)
    if any(root.iterdir()):
        raise ValueError("A new, empty working directory is required")
    digests = extract(archive, expected, root/"payload")
    inspect_variant = inspect_variant or inspect_snapshot
    inspect_reuse = inspect_reuse or inspect_variant
    inspect_lineage = inspect_lineage or inspect_reuse
    inspect_digests = inspect_digests or inspect_reuse
    options = dict(viewport=viewport, inspectDigests=inspect_digests, inspectLineage=inspect_lineage,
                   inspectReuse=inspect_reuse, inspectSnapshot=inspect_snapshot)
    phases = [_phase(root, stage, host.resolve(strict=True), options) for stage in _stages(inspect_variant)]
    if inspect_variant:
        phases[-1]["variantProof"] = read_variant(root, phases[-1], inspect_snapshot=inspect_snapshot)
    validate(phases, inspect_digests=inspect_digests, inspect_lineage=inspect_lineage, inspect_reuse=inspect_reuse,
             inspect_variant=inspect_variant)
    receipt = dict(digests=digests, stages=phases, runtime=sys.version.split()[0],
                   verified=datetime.now(timezone.utc).isoformat(), provider="none", scheduled=False)
    (root/"receipt.json").write_text(json.dumps(receipt, indent=2), encoding="utf8")
    return receipt
