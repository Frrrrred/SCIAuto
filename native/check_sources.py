"""Negative controls on a newly built, disposable P1 qualification image."""
import argparse
import hashlib
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys

sys.path.insert(0, str(Path(__file__).resolve().parent))
from build import identity


def challenge(entry, expected, *, invalid_caller=False, observer_pid=None):
    args = [str(entry), "--qualification"]
    if observer_pid is not None:
        args.append(str(observer_pid))
    options = {"capture_output": True, "check": False, "cwd": entry.parent,
               "creationflags": subprocess.CREATE_NO_WINDOW, "timeout": 30}
    # Always request offline. A broken admission check must never trigger real inference.
    if invalid_caller:
        result = subprocess.run(args, stdin=subprocess.DEVNULL, **options)
    else:
        result = subprocess.run(args, input=b'{"mode":"offline"}\n', **options)
    if result.returncode != 2 or result.stdout or ("(" + expected + ")").encode() not in result.stderr:
        raise AssertionError(f"expected admission rejection: {expected}")
    return {"expected": expected, "exit": result.returncode, "public_frames": 0}


def changed_content(exe, archive):
    stat = archive.stat()
    original = None
    try:
        with archive.open("r+b") as handle:
            original = handle.read(1)
            handle.seek(0)
            handle.write(bytes([original[0] ^ 1]))
        os.utime(archive, ns=(stat.st_atime_ns, stat.st_mtime_ns))
        return challenge(exe, "asset-hash", observer_pid=os.getpid())
    finally:
        if original is not None:
            with archive.open("r+b") as handle:
                handle.write(original)
            os.utime(archive, ns=(stat.st_atime_ns, stat.st_mtime_ns))


def check_assets(build, *paths):
    for path in paths:
        if path.resolve(strict=True) != path or identity(path) != build["assets"][str(path)]:
            raise ValueError("frozen object mismatch")


def verify(record, expected_sha, evidence):
    raw = record.read_bytes()
    if hashlib.sha256(raw).hexdigest() != expected_sha:
        raise ValueError("qualification record mismatch")
    build = json.loads(raw)
    root = record.resolve(strict=True).parent
    exe = root / "sciauto-p1.exe"
    archive = root / "sources.zip"
    library = root / "runtime" / "select.pyd"
    if str(exe) != build["entry"] or identity(exe) != build["exe"] or evidence.exists():
        raise ValueError("unexpected qualification target or existing output")
    check_assets(build, archive, library)
    # Unique new names under this disposable build. Restore the original object in finally.
    backup = root / "control-original.zip"
    replacement = root / "control-same-bytes.zip"
    moved_lib = root / "control-held-select.pyd"
    if any(p.exists() for p in (backup, replacement, moved_lib)):
        raise FileExistsError("a previous control already exists")
    results = [challenge(exe, "observer-argument"),
               challenge(exe, "observer-identity", observer_pid=1),
               challenge(exe, "observer-pipes", invalid_caller=True, observer_pid=os.getpid())]
    archive.rename(backup)
    try:
        shutil.copyfile(backup, archive)
        results.append(challenge(exe, "asset-identity", observer_pid=os.getpid()))
    finally:
        if archive.exists():
            archive.rename(replacement)
        backup.rename(archive)
    results.append(changed_content(exe, archive))
    library.rename(moved_lib)
    try:
        results.append(challenge(exe, "asset-open", observer_pid=os.getpid()))
    finally:
        moved_lib.rename(library)
    check_assets(build, archive, library)
    with evidence.open("x", encoding="utf-8") as file:
        json.dump({"build_sha256": expected_sha, "restored_originals": True, "controls": results},
                  file, indent=2)
    print(f"{len(results)} startup controls passed. Original file identities and digests restored.")


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--build", type=Path, required=True)
    parser.add_argument("--build-sha256", required=True)
    parser.add_argument("--evidence", type=Path, required=True)
    args = parser.parse_args()
    verify(args.build, args.build_sha256, args.evidence)
