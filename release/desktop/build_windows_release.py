"""Build both Windows x64 installers and portable ZIPs from one immutable Git snapshot.

Run with Windows Python 3.12, setuptools, wheel, Git and .NET Framework csc:
    python -IB release/desktop/build_windows_release.py --commit <full SHA> --inputs <cache> --out <new directory>

The input directory contains SCIAutoOpenSSH.zip, the Python ZIP specified by
python-windows-x64.json, and both wheels pinned in build_slim_runtime.DESKTOP_TOOLS.
No downloads. Only a verified set of four packages receives SHA256SUMS.
"""
from __future__ import annotations

import argparse
import hashlib
import io
import json
import os
from pathlib import Path
import re
import subprocess
import sys
import tomllib
from zipfile import ZipFile


ROOT = Path(__file__).resolve().parents[2]
PYTHON = [sys.executable, "-IB", "-X", "utf8"]


def sha(path: Path) -> str:
    with path.open("rb") as stream:
        return hashlib.file_digest(stream, "sha256").hexdigest()


def verify_payload(quick: Path, extracted: Path, pins: dict[str, str]) -> None:
    """Check every file, including runtime inputs shared by the two variants."""
    actual = {p.relative_to(extracted).as_posix(): sha(p) for p in extracted.rglob("*") if p.is_file()}
    with ZipFile(quick) as archive:
        names = archive.namelist()
        if len(names) != len(actual) or set(names) != {"SCIAuto/" + name for name in actual}:
            raise ValueError(f"EXE and ZIP inventories differ in {quick.name}")
        for name, expected in actual.items():
            with archive.open("SCIAuto/" + name) as stream:
                if hashlib.file_digest(stream, "sha256").hexdigest() != expected:
                    raise ValueError(f"EXE and ZIP contents differ for {name}")
    if not pins.items() <= actual.items():
        raise ValueError(f"Unexpected runtime inputs in {quick.name}")


def snapshot(commit: str, source: Path) -> str:
    data = subprocess.check_output(["git", "archive", "--format=zip", commit], cwd=ROOT)
    with ZipFile(io.BytesIO(data)) as archive:
        if archive.comment != commit.encode("ascii"):
            raise ValueError("Expected a Git commit archive")
        archive.extractall(source)
    return hashlib.sha256(data).hexdigest()


def build_env(tmp: Path) -> dict[str, str]:
    # Keep host and CI profile data out of the wheel, compiler and extraction runs.
    keep = {"SYSTEMROOT", "WINDIR", "OS", "PROCESSOR_ARCHITECTURE", "COMSPEC", "PATH", "PATHEXT",
            "SYSTEMDRIVE", "PROGRAMFILES", "PROGRAMFILES(X86)", "PROGRAMDATA"}
    env = {key: value for key, value in os.environ.items() if key in keep}
    env.update(TEMP=str(tmp), TMP=str(tmp), TMPDIR=str(tmp), USERPROFILE=str(tmp),
               APPDATA=str(tmp), LOCALAPPDATA=str(tmp), PIP_NO_INDEX="1",
               PIP_DISABLE_PIP_VERSION_CHECK="1", SOURCE_DATE_EPOCH="1767225600")
    return env


def run(directory, name, command, cwd, env):
    log = directory / (name + ".log")
    print(name, flush=True)
    with log.open("xb") as stream:
        result = subprocess.run(command, cwd=cwd, env=env, timeout=300,
                                stdout=stream, stderr=subprocess.STDOUT)
    if result.returncode:
        raise RuntimeError(f"{name} failed, see {log}")


def build_runtime(commit: str, inputs: Path, output: Path, source: Path, env) -> dict:
    # Load the same revision as setup.py, even when building from a different checkout.
    sys.path.insert(0, str(source))
    from release.desktop import build_slim_runtime as slim

    if Path(slim.__file__).resolve() != source / "release/desktop/build_slim_runtime.py":
        raise RuntimeError("Runtime builder did not load from the snapshot")
    version = tomllib.loads((source / "pyproject.toml").read_text("utf8"))["project"]["version"]
    dist = output / "wheel"
    run(output, "wheel", [*PYTHON, "setup.py", "bdist_wheel", "--dist-dir", dist], source, env)
    raw, = dist.glob("*.whl")
    return slim.populate_slim_runtime_dir(
        repo_root=source, raw_wheel=raw, out_dir=output / "runtime", version=version,
        application_commit=commit, distribution_commit=commit, platform="linux/amd64",
        desktop_tools=inputs,
    )


def bundle(offline, inputs, output, manifest, env):
    source = output / "src"
    desktop = source / "release/desktop"
    spec = json.loads((desktop / "python-windows-x64.json").read_bytes())
    python = f"python-{spec['version']}-amd64.zip"
    ssh = inputs / "SCIAutoOpenSSH.zip"
    flavor = "offline" if offline else "light"
    runtime = output / "runtime"
    packages = output / "packages"
    cmd = [*PYTHON, desktop / "windows_package.py", "--runtime", runtime, "--work", output / flavor,
           "--out", packages, "--openssh-archive", ssh]
    pins = {"components.json": sha(runtime / "components.json"), manifest["wheel"]: manifest["wheelSHA256"],
            ssh.name: sha(ssh)}
    if offline:
        cmd.extend(["--python-archive", inputs / python])
        pins[python] = spec["sha256"]
    run(output, "build-" + flavor, cmd, source, env)
    stem = f"SCIAuto-{manifest['version']}-windows-x64" + ("-offline" if offline else "")
    installer = packages / (stem + ".exe")
    quick = packages / (stem + "-quick.zip")
    extracted = output / "unpacked" / flavor
    run(output, "extract-" + flavor, [installer, "--extract-quick", extracted], output, env)
    verify_payload(quick, extracted, pins)
    if not offline and (extracted / python).exists():
        raise ValueError("Lightweight variant unexpectedly contains Python")
    return {path.name: sha(path) for path in (installer, quick)}


def build(commit: str, inputs: Path, output: Path) -> None:
    if not re.fullmatch("[a-f0-9]{40}", commit):
        raise ValueError("Supply the full 40-character Git commit ID")
    output.mkdir(parents=True, exist_ok=False)
    source = output / "src"
    archive_hash = snapshot(commit, source)
    tmp = output / "tmp"
    tmp.mkdir()
    (output / "unpacked").mkdir()
    env = build_env(tmp)
    manifest = build_runtime(commit, inputs, output, source, env)
    files = {}
    for offline in (True, False):
        files.update(bundle(offline, inputs, output, manifest, env))
    packages = output / "packages"
    if len(files) != 4 or sorted(files) != sorted(path.name for path in packages.iterdir()):
        raise ValueError("Incomplete or unexpected Windows release set")
    receipt = dict(revision=commit, gitArchiveSHA256=archive_hash, packages=files,
                   wheelSHA256=manifest["wheelSHA256"], desktopTools=manifest["desktopTools"])
    (output / "verification.json").write_text(json.dumps(receipt, indent=2), encoding="utf8")
    with (packages / "SHA256SUMS").open("x", encoding="ascii", newline="\n") as stream:
        for name, digest in sorted(files.items()):
            stream.write(f"{digest}  {name}\n")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--commit", required=True)
    parser.add_argument("--inputs", type=Path, required=True)
    parser.add_argument("--out", type=Path, required=True)
    args = parser.parse_args()
    build(args.commit, args.inputs.resolve(strict=True), args.out.resolve())
