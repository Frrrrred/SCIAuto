"""Build the signed Apple Silicon app from the public source snapshot."""
import argparse
import hashlib
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tarfile
import tempfile
import tomllib
from urllib.request import urlopen

if __name__ == "__main__" and not __package__:
    sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

from release.desktop.build_slim_runtime import DESKTOP_TOOLS, ROOT, populate_slim_runtime_dir
from release.desktop.package_unix import mac
from release.desktop.mac_signing import configuration


def fetch_tools(out):
    # pip verifies every pinned wheel before packaging, then the runtime builder checks again.
    lock = out / "desktop-requirements.txt"
    lock.write_text("".join(f"{name.split('-')[0]}=={name.split('-')[1]} --hash=sha256:{digest}\n"
                            for name, digest in DESKTOP_TOOLS.items()), encoding="ascii")
    tools = out / "tools"
    subprocess.run([sys.executable, "-I", "-B", "-m", "pip", "--isolated", "--disable-pip-version-check",
                    "download", "--no-deps", "--require-hashes", "--only-binary=:all:",
                    "--index-url", "https://pypi.org/simple", "-r", lock, "-d", tools], check=True)
    return tools


def unpack_python(archive, lock, *, destination=None):
    with archive.open("rb") as stream:
        digest = hashlib.file_digest(stream, "sha256").hexdigest()
    if digest != lock["sha256"] or archive.stat().st_size != lock["bytes"]:
        raise ValueError("ARM64 CPython SHA-256 or size differs from the pinned release")
    dest = destination or archive.parent / "standalone"
    dest.mkdir()
    with tarfile.open(archive, "r:gz") as bundle:
        bundle.extractall(dest, filter="data")
    return dest / "python"


LOCK_FILE = Path(__file__).with_name("python-macos-arm64.json")


def python_lock():
    return json.loads(LOCK_FILE.read_bytes())


def fetch_python(out):
    lock = python_lock()
    archive = out / "python.tar.gz"
    with urlopen(lock["url"], timeout=90) as source, archive.open("xb") as dest:
        shutil.copyfileobj(source, dest)
    with tempfile.TemporaryDirectory(dir=out.parent) as tmp:
        python = unpack_python(archive, lock, destination=Path(tmp) / "standalone")
        probe_python(python, lock)


def probe_python(python, lock):
    if not any(p.is_file() for p in python.rglob("LICENSE*")):
        raise ValueError("Bundled Python license missing")
    probe = "import platform, sys, sqlite3, ssl, venv; print(platform.machine(), platform.python_version())"
    result = subprocess.check_output([python / "bin/python3", "-IBc", probe], text=True).strip()
    if result != "arm64 " + lock["version"]:
        raise ValueError("Unexpected standalone runtime " + result)
    print("Verified offline interpreter", result, lock["sha256"])


def _version():
    return tomllib.loads((ROOT / "pyproject.toml").read_text(encoding="utf8"))["project"]["version"]


def _digest(path):
    with path.open("rb") as stream:
        return hashlib.file_digest(stream, "sha256").hexdigest()


def manifest(out, commit):
    prepared = out / "prepared"
    pinned = {**DESKTOP_TOOLS, "python.tar.gz": python_lock()["sha256"]}
    expected = {*pinned, f"sciauto-{_version()}-py3-none-any.whl"}
    contents = {p.name for p in prepared.iterdir()} - {"manifest.json"}
    if contents != expected:
        raise ValueError("Missing or unexpected prepared files")
    if any(p.is_symlink() or not p.is_file() for p in prepared.iterdir()):
        raise ValueError("Only regular prepared files are allowed")
    hashes = {name: _digest(prepared / name) for name in sorted(expected)}
    if not pinned.items() <= hashes.items():
        raise ValueError("Prepared dependency checksum mismatch")
    return {"commit": commit, "files": hashes}


def verify_prepared(out, commit):
    prepared = out / "prepared"
    receipt = prepared / "manifest.json"
    if prepared.is_symlink() or receipt.is_symlink() or not receipt.is_file():
        raise ValueError("Expected an isolated preparation directory")
    data = receipt.read_bytes()
    expected = os.environ.get("SCIAUTO_PREPARED_SHA256")
    if expected is not None and hashlib.sha256(data).hexdigest() != expected:
        raise ValueError("The signing job received a different preparation manifest")
    if json.loads(data) != manifest(out, commit):
        raise ValueError("Prepared files do not match the reviewed commit or recorded digests")


def prepare(out, commit):
    forbidden = ("APPLE_", "SCIAUTO_SIGNING_", "SCIAUTO_NOTARY_", "SCIAUTO_REQUIRE_NOTARIZATION")
    if any(key.startswith(forbidden) for key in os.environ):
        raise ValueError("Preparation requires an isolated job without signing credentials")
    prepared = out / "prepared"
    prepared.mkdir()
    wheel, = (out / "wheels").glob("*.whl")
    shutil.copyfile(wheel, prepared / wheel.name)
    tools = fetch_tools(out)
    for name in DESKTOP_TOOLS:
        shutil.copyfile(tools / name, prepared / name)
    fetch_python(prepared)
    (prepared / "manifest.json").write_text(json.dumps(manifest(out, commit), sort_keys=True), encoding="ascii")


def package(out, commit):
    verify_prepared(out, commit)
    sign = configuration()
    prepared = out / "prepared"
    version = _version()
    wheel = prepared / f"sciauto-{version}-py3-none-any.whl"
    runtime = out / "runtime"
    if runtime.exists():
        raise FileExistsError(runtime)
    populate_slim_runtime_dir(repo_root=ROOT, raw_wheel=wheel, out_dir=runtime, version=version,
                              application_commit=commit, distribution_commit=commit, platform="linux/arm64",
                              desktop_tools=prepared)
    python = unpack_python(prepared / "python.tar.gz", python_lock(), destination=out / "standalone")
    shutil.copyfile(LOCK_FILE, python / LOCK_FILE.name)
    dist = out / "dist"
    dist.mkdir()
    mac(runtime, dist, sign, python_dir=python)
    image, = dist.glob("*.dmg")
    digest = _digest(image)
    (dist / "SHA256SUMS").write_text(f"{digest}  {image.name}\n", encoding="ascii")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("out", type=Path)
    parser.add_argument("commit")
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--prepare-only", action="store_true")
    mode.add_argument("--verify-only", action="store_true")
    mode.add_argument("--package-only", action="store_true")
    args = parser.parse_args()
    if args.verify_only:
        verify_prepared(args.out, args.commit)
    else:
        if not args.package_only:
            prepare(args.out, args.commit)
        if not args.prepare_only:
            package(args.out, args.commit)
