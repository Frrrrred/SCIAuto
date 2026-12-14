"""Build a P1 candidate bound to this controller, qualify it offline, then run its one live grant."""
import argparse
import ctypes as ct
from ctypes import wintypes as wt
import hashlib
import json
import os
from pathlib import Path
import re
import sys

sys.path.insert(0, str(Path(__file__).resolve().parent))
import build
import check_sources
import observe


def birth_time():
    kernel = ct.WinDLL("kernel32", use_last_error=True, winmode=0x800)
    kernel.GetProcessTimes.argtypes = [wt.HANDLE] + [ct.POINTER(wt.FILETIME)] * 4
    times = [wt.FILETIME() for _ in range(4)]
    if not kernel.GetProcessTimes(wt.HANDLE(-1), *(ct.byref(t) for t in times)):
        raise ct.WinError(ct.get_last_error())
    return times[0].dwHighDateTime << 32 | times[0].dwLowDateTime


def load_grant(file, digest, source_digest):
    raw = file.read_bytes()
    if hashlib.sha256(raw).hexdigest() != digest:
        raise ValueError("user grant version mismatch")
    grant = json.loads(raw)
    if grant.get("purpose") != "SCIAuto P1 two-message echo" or grant.get("source_sha256") != source_digest:
        raise ValueError("unexpected grant scope")
    if not re.fullmatch(r"[a-z0-9][a-z0-9-]{1,63}", grant["grant_id"]):
        raise ValueError("invalid authorization identifier")
    root = Path(grant["grant_root"]).resolve(strict=True)
    if file.resolve(strict=True).parent != root:
        raise ValueError("wrong authorization directory")
    marker = root / grant["grant_id"]
    scope = {key: grant[key] for key in ("manager", "sha256", "port")}
    scope["claim"] = str(marker.with_suffix(".claimed"))
    scope["revoke"] = str(marker.with_suffix(".revoked"))
    if any(Path(scope[key]).exists() for key in ("claim", "revoke")):
        raise PermissionError("grant was already used or withdrawn")
    return {"scope": scope, "pid": os.getpid(), "birth": birth_time(), "grant_sha256": digest,
            "source_sha256": source_digest, "grant_id": grant["grant_id"]}


def qualify(args, source_digest):
    grant = load_grant(args.grant.resolve(strict=True), args.grant_sha256, source_digest)
    build.build(args, grant=grant)
    out = args.out.resolve(strict=True)
    record = out / "build.json"
    digest = build.sha(record)
    check_sources.verify(record, digest, out / "controls.json")
    if not observe.run(record, digest, {"mode": "offline"}, out / "offline.jsonl"):
        return False
    # Source checks and live supervision remain in the original process bound before compilation.
    return observe.run(record, digest, {"mode": "live"}, out / "live.jsonl")


def arguments():
    parser = argparse.ArgumentParser()
    parser.add_argument("--python", type=Path, required=True)
    parser.add_argument("--msvc", type=Path, required=True)
    parser.add_argument("--windows-sdk", type=Path, required=True)
    parser.add_argument("--sdk-version", required=True)
    parser.add_argument("--out", type=Path, required=True)
    parser.add_argument("--grant", type=Path, required=True)
    parser.add_argument("--grant-sha256", required=True)
    return parser.parse_args()


if __name__ == "__main__":
    raise SystemExit("Use native/launch.py for source-bound qualification.")
