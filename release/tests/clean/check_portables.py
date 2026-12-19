"""Verify both downloaded EXEs against their portable ZIPs before any installation."""
import os
from pathlib import Path
import subprocess
import sys
from tempfile import TemporaryDirectory

sys.path.insert(0, str(Path(__file__).resolve().parents[3]))
from release.desktop.build_windows_release import verify_payload
from release.tests.clean import distribution


def verify(root, commit):
    packages = distribution.verify(root)
    manifest = distribution.verify_revision(root, commit)
    for variant in ("", "-offline"):
        stem = distribution.STEM + variant
        with TemporaryDirectory() as tmp:
            dest = Path(tmp) / "unpacked"
            subprocess.run([root/(stem+".exe"), "--extract-quick", dest], check=True, timeout=180)
            verify_payload(root/(stem+"-quick.zip"), dest, {manifest["wheel"]: manifest["wheelSHA256"]})
    if distribution.verify(root) != packages:
        raise ValueError("Media changed during extraction")


if __name__ == "__main__":
    verify(Path(sys.argv[1]), os.environ["GITHUB_SHA"])
