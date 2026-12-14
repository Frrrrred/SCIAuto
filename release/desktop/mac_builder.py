"""Build the signed Apple Silicon app from the public source snapshot."""
import argparse
import hashlib
import json
from pathlib import Path
import shutil
import subprocess
import sys
import tarfile
import tomllib
from urllib.request import urlopen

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


def unpack_python(archive, lock):
    with archive.open("rb") as stream:
        digest = hashlib.file_digest(stream, "sha256").hexdigest()
    if digest != lock["sha256"] or archive.stat().st_size != lock["bytes"]:
        raise ValueError("ARM64 CPython SHA-256 or size differs from the pinned release")
    dest = archive.parent / "standalone"
    dest.mkdir()
    with tarfile.open(archive, "r:gz") as bundle:
        bundle.extractall(dest, filter="data")
    return dest / "python"


def fetch_python(out):
    lock_file = Path(__file__).with_name("python-macos-arm64.json")
    lock = json.loads(lock_file.read_bytes())
    archive = out / "python.tar.gz"
    with urlopen(lock["url"], timeout=90) as source, archive.open("xb") as dest:
        shutil.copyfileobj(source, dest)
    python = unpack_python(archive, lock)
    if not any(p.is_file() for p in python.rglob("LICENSE*")):
        raise ValueError("Bundled Python license missing")
    probe = "import platform, sys, sqlite3, ssl, venv; print(platform.machine(), platform.python_version())"
    result = subprocess.check_output([python / "bin/python3", "-IBc", probe], text=True).strip()
    if result != "arm64 " + lock["version"]:
        raise ValueError("Unexpected standalone runtime " + result)
    shutil.copyfile(lock_file, python / lock_file.name)
    print("Verified offline interpreter", result, lock["sha256"])
    return python


def build(out, commit):
    sign = configuration()
    version = tomllib.loads((ROOT / "pyproject.toml").read_text(encoding="utf8"))["project"]["version"]
    wheel, = (out / "wheels").glob("*.whl")
    runtime = out / "runtime"
    if runtime.exists():
        raise FileExistsError(runtime)
    populate_slim_runtime_dir(repo_root=ROOT, raw_wheel=wheel, out_dir=runtime, version=version,
                              application_commit=commit, distribution_commit=commit, platform="linux/arm64",
                              desktop_tools=fetch_tools(out))
    dist = out / "dist"
    dist.mkdir()
    mac(runtime, dist, sign, python_dir=fetch_python(out))
    image, = dist.glob("*.dmg")
    with image.open("rb") as stream:
        digest = hashlib.file_digest(stream, "sha256").hexdigest()
    (dist / "SHA256SUMS").write_text(f"{digest}  {image.name}\n", encoding="ascii")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("out", type=Path)
    parser.add_argument("commit")
    args = parser.parse_args()
    build(args.out, args.commit)
