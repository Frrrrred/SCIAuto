"""Rebuild the R13 Python upgrade fixture from Git. No historical installer is run."""
import hashlib
import io
import json
from pathlib import Path
import runpy
import subprocess
import sys
from tempfile import TemporaryDirectory
from zipfile import ZipFile


COMMIT = "a224062abe514e82703a5abd93b0b8b803fed300"
WHEEL = "sciauto-1.0.0-py3-none-any.whl"
# SHA-256 of release/desktop/local_setup.py at COMMIT, normalizing CRLF to LF.
SETUP_SHA256 = "fd251f56a41c1c1cb0fa95cb4b41ceecf74a7fd16c067adb91100565d58433b5"


def _sha(data):
    return hashlib.sha256(data).hexdigest()


def _check_identity(manifest):
    expected = dict(applicationCommit=COMMIT, distributionCommit=COMMIT, wheel=WHEEL, version="1.0.0")
    if not expected.items() <= manifest.items():
        raise ValueError("Unexpected R13 revision")


def verified_payload(runtime, expected):
    """Pass only checked bytes across the build / installed-interpreter boundary."""
    raw = (runtime / "components.json").read_bytes()
    if _sha(raw) != expected:
        raise ValueError("R13 manifest changed since build")
    manifest = json.loads(raw)
    _check_identity(manifest)
    helper = (runtime / "local_setup.py").read_bytes()
    wheel = (runtime / WHEEL).read_bytes()
    if (_sha(helper) != manifest["localSetupSHA256"] or _sha(wheel) != manifest["wheelSHA256"]
            or _sha(helper.replace(b"\r\n", b"\n")) != SETUP_SHA256):
        raise ValueError("Unexpected R13 application files")
    with ZipFile(io.BytesIO(wheel)) as archive:
        if archive.read("release/desktop/local_setup.py") != helper:
            raise ValueError("R13 wheel helper differs from the setup entry point")
    return {"components.json": raw, "local_setup.py": helper, WHEEL: wheel}


def build(inputs, output):
    # Run in a new -IB interpreter so imports used by the pinned builder come from its snapshot.
    builder = runpy.run_path(str(Path(__file__).resolve().parents[2] / "desktop/build_windows_release.py"))
    source = output / "src"
    archive_sha = builder["snapshot"](COMMIT, source)
    tmp = output / "tmp"
    tmp.mkdir()
    manifest = builder["build_runtime"](COMMIT, inputs, output, source, builder["build_env"](tmp))
    runtime = output / "runtime"
    raw = (runtime / "components.json").read_bytes()
    if json.loads(raw) != manifest:
        raise ValueError("R13 build did not publish its declared manifest")
    digest = _sha(raw)
    verified_payload(runtime, digest)
    print("R13 source build", COMMIT, archive_sha, digest, manifest["wheelSHA256"], flush=True)
    return runtime, digest


def exercise(inputs, installed_python, candidate):
    with TemporaryDirectory(prefix="r13-") as directory:
        previous, digest = build(inputs, Path(directory).resolve())
        subprocess.run([installed_python, "-ISB", "-X", "utf8", Path(__file__).with_name("upgrade.py"),
                        previous, candidate, digest], check=True, timeout=360)


if __name__ == "__main__":
    if not sys.flags.isolated or sys.flags.optimize or len(sys.argv) != 4:
        raise RuntimeError("Use python -IB baseline.py INPUTS INSTALLED_PYTHON CANDIDATE")
    exercise(*(Path(arg).resolve(strict=True) for arg in sys.argv[1:]))
