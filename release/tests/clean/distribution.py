"""Check all four Windows downloads before starting a clean installation."""
from __future__ import annotations

from contextlib import contextmanager
import hashlib
import json
from pathlib import Path
import re
import sys
import zipfile


STEM = "SCIAuto-1.0.0-windows-x64"
FILES = tuple(STEM + suffix for suffix in (".exe", "-quick.zip", "-offline.exe", "-offline-quick.zip"))
# Change this release pin together after publication. It supplies no application code.
RUNTIME_TAG = "v1.0.0-r19"
RUNTIME_SHA256 = "169e98475a7d50313346dc261fc14a7a8d1e933ba4b9d33dbe23a97647b27d73"


def runtime_url():
    return f"https://github.com/Frrrrred/SCIAuto/releases/download/{RUNTIME_TAG}/{STEM}-offline-quick.zip"


def verify(root: Path) -> dict[str, str]:
    found = {}
    for line in (root / "SHA256SUMS").read_text(encoding="ascii").splitlines():
        digest, _, name = line.partition("  ")
        if name not in FILES or name in found or not re.fullmatch(r"[a-f0-9]{64}", digest):
            raise ValueError("Unexpected release manifest entry")
        with (root / name).open("rb") as stream:
            if hashlib.file_digest(stream, "sha256").hexdigest() != digest:
                raise ValueError("Incorrect SHA-256 for " + name)
        found[name] = digest
    if found.keys() != set(FILES):
        raise ValueError("Incomplete release")
    return found


def _manifest(path: Path, offline: bool) -> dict:
    with zipfile.ZipFile(path) as archive:
        names = archive.namelist()
        if len(names) != len({n.casefold() for n in names}):
            raise ValueError("Duplicate portable member")
        if ("SCIAuto/python-3.13.17-amd64.zip" in names) != offline:
            raise ValueError("Wrong Python payload for portable variant")
        data = json.loads(archive.read("SCIAuto/components.json"))
        wheel = archive.read("SCIAuto/" + data["wheel"])
        if hashlib.sha256(wheel).hexdigest() != data["wheelSHA256"]:
            raise ValueError("Application wheel digest mismatch")
        return data


def verify_revision(root: Path, commit: str) -> dict:
    """Bind both portable payloads to the same full revision and application wheel."""
    if not re.fullmatch(r"[0-9a-f]{40}", commit):
        raise ValueError("Expected a full Git commit")
    data = _manifest(root / (STEM + "-quick.zip"), False)
    if data != _manifest(root / (STEM + "-offline-quick.zip"), True):
        raise ValueError("Portable manifests differ")
    if data["applicationCommit"] != commit or data["distributionCommit"] != commit:
        raise ValueError("Release does not match commit")
    return data


@contextmanager
def runtime_seed(archive: Path):
    with archive.open("rb") as stream:
        if hashlib.file_digest(stream, "sha256").hexdigest() != RUNTIME_SHA256:
            raise ValueError("Unexpected bootstrap archive")
        stream.seek(0)
        with zipfile.ZipFile(stream) as source:
            yield source


def extract_inputs(archive: Path, dest: Path) -> None:
    # The upgrade test independently builds the old application from a pinned Git commit.
    with runtime_seed(archive) as source:
        dest.mkdir()
        for name in ("python-3.13.17-amd64.zip", "SCIAutoOpenSSH.zip"):
            (dest / name).write_bytes(source.read("SCIAuto/" + name))


if __name__ == "__main__":
    if sys.argv[1:] == ["--runtime-url"]:
        print(runtime_url())
    elif len(sys.argv) == 3:
        extract_inputs(Path(sys.argv[1]), Path(sys.argv[2]))
    else:
        for filename, sha in verify(Path(sys.argv[1])).items():
            print(sha, filename)
