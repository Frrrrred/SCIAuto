"""Local desktop release gate. No saved pass tokens and no release writes by default.

Use a clean checkout at --commit, the matching fresh-desktop artifact ID and
the directory containing its four downloads and SHA256SUMS. The optional
--create-draft or --publish-draft requires an existing tag on that commit.
Both operations independently recheck hosted results and run the live probe.
"""
from __future__ import annotations

import argparse
from datetime import datetime, timedelta, timezone
import hashlib
import io
import json
import os
from pathlib import Path
import re
import secrets
import subprocess
import sys
from tempfile import TemporaryDirectory
from zipfile import ZipFile

ROOT = Path(__file__).resolve().parents[1]
if not __package__:
    sys.path.insert(0, str(ROOT))
from release.promotion import GitHubRegistry
from release.tests.clean import distribution, proof


REPO = "Frrrrred/SCIAuto"
PROBE = "release/tests/live_official.py"
SOURCES = ("release/desktop_gate.py", "release/candidate.py", "release/promotion.py",
           PROBE, "release/tests/live_turn.py", "release/tests/clean/distribution.py",
           "release/tests/clean/proof.py")
FILES = (*distribution.FILES, "SHA256SUMS")
STEPS = {
    "windows": {"Windows clean install, offline suite, restart and R13 upgrade",
                "Verify science transfer and local computation"},
    "linux": {"Linux role builds, bridge, memory, restart and CC Switch",
              "Keep exact tested desktop files for local approval"},
}
MODEL_CHECKS = ("officialLogin", "modelReply", "webSearch", "publicSource",
                "skillLoaded", "mcpCalled", "multipleSources")
MAX_AGE = timedelta(hours=72)
LIVE_WINDOW = timedelta(minutes=10)
UTC_FORMAT = "%Y-%m-%dT%H:%M:%SZ"


class Blocked(ValueError):
    """Messages are fixed operator guidance. Never include model or account data."""


def require(condition, message):
    if not condition:
        raise Blocked(message)


def utc():
    return datetime.now(timezone.utc).replace(microsecond=0)


def timestamp(value):
    require(isinstance(value, str), "Missing UTC timestamp")
    stamp = datetime.strptime(value, UTC_FORMAT).replace(tzinfo=timezone.utc)
    require(stamp.strftime(UTC_FORMAT) == value, "Expected UTC seconds")
    return stamp


def unique(pairs):
    require(len(dict(pairs)) == len(pairs), "Duplicate JSON key")
    return dict(pairs)


def canonical(value):
    return json.dumps(value, sort_keys=True, allow_nan=False)


def digest(data):
    return hashlib.sha256(data).hexdigest()


def verify_model(raw, commit, packages, challenge, start, end):
    """Only trust the challenged subprocess. Refuse raw conversations and extra fields."""
    require(len(raw) <= 4096 and len(raw.splitlines()) == 1, "Unexpected model output")
    data = json.loads(raw, object_pairs_hook=unique)
    require(isinstance(data, dict), "Invalid model receipt")
    observed = timestamp(data.get("testedAt"))
    require(start <= observed <= end <= start + LIVE_WINDOW, "Stale live probe")
    expected = dict(schemaVersion=1, sourceCommit=commit, packages=packages,
                    testedAt=data["testedAt"], challenge=challenge, provider="codex-official",
                    checks=dict.fromkeys(MODEL_CHECKS, True))
    require(canonical(data) == canonical(expected), "Incomplete or mismatched model proof")


def live(root, commit, packages):
    nonce = secrets.token_hex(16)
    start = utc()
    command = [sys.executable, "-IB", "-X", "utf8", ROOT/PROBE, "--commit", commit,
               "--packages", root, "--challenge", nonce, "--run-live"]
    env = {k: v for k, v in os.environ.items() if not k.upper().startswith(("GH_", "GITHUB_", "ACTIONS_"))}
    result = subprocess.run(command, cwd=ROOT, env=env, timeout=600, capture_output=True,
                            stdin=subprocess.DEVNULL)
    require(result.returncode == 0, "Official model test failed. No raw output logged.")
    verify_model(result.stdout, commit, packages, nonce, start, utc())
    return start + LIVE_WINDOW


def api(path):
    return subprocess.check_output(["gh", "api", "--hostname", "github.com",
                                    f"repos/{REPO}/actions/{path}"], timeout=180)


def metadata(path):
    return json.loads(api(path))


def successful(item, commit):
    return (item["head_sha"] == commit and item["status"] == "completed"
            and item["conclusion"] == "success")


def verify_jobs(jobs, commit, attempt):
    require(jobs["total_count"] == len(jobs["jobs"]) == len(STEPS), "Missing or extra jobs")
    seen = set()
    for job in jobs["jobs"]:
        name = job["name"]
        require(name in STEPS and successful(job, commit), "Wrong job or job did not pass")
        require(job["run_attempt"] == attempt, "Job from previous attempt")
        done = {s["name"] for s in job["steps"] if s["conclusion"] == "success"}
        require(STEPS[name] <= done, "Acceptance step failed or skipped")
        seen.add(name)
    require(seen == set(STEPS), "Missing platform")


def check_run(run, commit, run_id):
    require(run["id"] == run_id and successful(run, commit), "Unsuccessful desktop workflow")
    require(run["path"] == ".github/workflows/fresh-desktop.yml", "Wrong workflow")
    require(run["head_repository"]["full_name"] == run["repository"]["full_name"] == REPO,
            "Unexpected source repository")
    require(run["head_branch"] == "main" and run["event"] in ("push", "workflow_dispatch"),
            "Expected a pre-publication build on main")
    return run["run_attempt"]


def hosted_metadata(artifact_id, commit):
    artifact = metadata(f"artifacts/{artifact_id}")
    require(artifact["id"] == artifact_id and artifact["expired"] is False, "Expired or wrong artifact")
    origin = artifact["workflow_run"]
    require(origin["head_sha"] == commit, "Artifact revision mismatch")
    run_id = origin["id"]
    run = metadata(f"runs/{run_id}")
    attempt = check_run(run, commit, run_id)
    require(artifact["name"] == f"desktop-accepted-{attempt}", "Wrong artifact or attempt")
    jobs = metadata(f"runs/{run_id}/attempts/{attempt}/jobs")
    verify_jobs(jobs, commit, attempt)
    created = timestamp(artifact["created_at"])
    expires = min(timestamp(artifact["expires_at"]), created + MAX_AGE)
    require(timestamp(run["run_started_at"]) <= created <= utc() < expires, "Stale acceptance")
    require(0 < artifact["size_in_bytes"] <= 110_000_000, "Unexpected artifact size")
    return artifact["digest"], run_id, attempt, expires


def hosted(artifact_id, commit):
    meta = hosted_metadata(artifact_id, commit)
    raw = api(f"artifacts/{artifact_id}/zip")
    require(meta[0] == "sha256:" + digest(raw), "Artifact digest mismatch")
    return raw, meta


def extract(raw, stage, commit, run_id, attempt):
    """Only stage the allowlisted asset names. Do not publish CI or model receipts."""
    with ZipFile(io.BytesIO(raw)) as archive:
        expected = set(FILES) | {"windows.json", "linux.json"}
        require(sorted(archive.namelist()) == sorted(expected), "Unexpected artifact members")
        for name in FILES:
            require(0 < archive.getinfo(name).file_size <= 42_000_000, "Invalid asset size")
            (stage/name).write_bytes(archive.read(name))
        packages = distribution.verify(stage)
        distribution.verify_revision(stage, commit)
        for key in proof.STAGES:
            name = key + ".json"
            require(archive.getinfo(name).file_size <= 4096, "Unexpected CI receipt size")
            record = json.loads(archive.read(name), object_pairs_hook=unique)
            require(canonical(record) == canonical(proof.receipt(key, commit, packages, run_id, attempt)),
                    "Invalid hosted acceptance record")
    return packages


def verify_sources(commit):
    """Check the index and actual bytes, including edits hidden from a normal git diff."""
    tracked = subprocess.check_output(["git", "ls-files", "-z", "--", *SOURCES], cwd=ROOT)
    require(sorted(tracked.decode("ascii").split("\0")[:-1]) == sorted(SOURCES),
            "Missing or untracked release helper")
    raw = subprocess.check_output(["git", "archive", "--format=zip", commit, "--", *SOURCES], cwd=ROOT)
    with ZipFile(io.BytesIO(raw)) as archive:
        for name in SOURCES:
            path = ROOT/name
            require(name in archive.namelist() and path.is_file() and path.resolve() == path,
                    "Missing or redirected release helper")
            require(path.read_bytes().replace(b"\r\n", b"\n") == archive.read(name).replace(b"\r\n", b"\n"),
                    "Release helper differs from chosen commit")


def checkout(commit):
    require(re.fullmatch("[0-9a-f]{40}", commit), "Full Git revision required")
    require(not os.getenv("GITHUB_ACTIONS"), "Only use the real account on the local release host")
    require(os.getenv("GH_HOST", "github.com") == "github.com", "Unexpected GitHub host")
    head = subprocess.check_output(["git", "rev-parse", "HEAD"], cwd=ROOT, text=True).strip()
    require(head == commit, "Local release tools must match commit")
    verify_sources(commit)
    subprocess.run(["git", "diff", "--quiet", commit, "--", "release"], cwd=ROOT, check=True)


def preflight(remote, assets, publish):
    state, files = remote.inspect_release()
    if publish:
        require(state == "draft" and files == assets, "No matching unpublished draft")
    else:
        require(state in (None, "draft"), "Already published")
        require(files.items() <= assets.items(), "Conflicting draft assets")
    return state, files


def transfer(remote, stage, assets, publish, deadline):
    state, files = preflight(remote, assets, publish)
    require(utc() < deadline, "Acceptance expired before release")
    if publish:
        remote.publish()
        require(remote.inspect_release() == ("published", assets), "Published read-back mismatch")
        return "published"
    if not state:
        remote.create()
    for name in FILES:
        if name not in files:
            remote.upload(stage/name)
    preflight(remote, assets, True)
    return "draft"


def accept(args, stage):
    checkout(args.commit)
    raw, origin = hosted(args.artifact_id, args.commit)
    _, run_id, attempt, expires = origin
    packages = extract(raw, stage, args.commit, run_id, attempt)
    require(distribution.verify(args.packages) == packages, "Local packages differ from tested artifact")
    assets = {**packages, "SHA256SUMS": digest((stage/"SHA256SUMS").read_bytes())}
    tag = args.create_draft or args.publish_draft
    if tag:
        require(re.fullmatch(r"v1\.0\.0-r[1-9][0-9]*", tag), "Unexpected desktop tag")
        remote = GitHubRegistry(REPO, {"version": tag[1:], "sourceCommit": args.commit})
        preflight(remote, assets, bool(args.publish_draft))
    require(utc() < expires, "Hosted checks expired before live test")
    checkout(args.commit)
    deadline = min(expires, live(stage, args.commit, packages))
    checkout(args.commit)
    require(hosted_metadata(args.artifact_id, args.commit) == origin, "CI results changed during probe")
    require(utc() < deadline, "Acceptance expired during live test")
    require({name: digest((stage/name).read_bytes()) for name in FILES} == assets, "Changed after probe")
    if not tag:
        return "verified"
    return transfer(remote, stage, assets, bool(args.publish_draft), deadline)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--commit", required=True)
    parser.add_argument("--artifact-id", type=int, required=True)
    parser.add_argument("--packages", type=Path, required=True)
    parser.add_argument("--run-live", action="store_true", required=True)
    actions = parser.add_mutually_exclusive_group()
    actions.add_argument("--create-draft", metavar="TAG")
    actions.add_argument("--publish-draft", metavar="TAG")
    with TemporaryDirectory(prefix="sciauto-gate-") as tmp:
        print(accept(parser.parse_args(), Path(tmp)))


if __name__ == "__main__":
    try:
        main()
    except Blocked as exc:
        print("Desktop release blocked. " + str(exc), file=sys.stderr)
        raise SystemExit(1) from None
    except Exception as exc:
        # Never forward model output, API response bodies or account-specific errors.
        print("Desktop release blocked (" + type(exc).__name__ + ").", file=sys.stderr)
        raise SystemExit(1) from None
