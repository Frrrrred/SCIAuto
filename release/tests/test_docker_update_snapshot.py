"""Fault injection without access to a Docker daemon or installed application."""
import os
from pathlib import Path
import subprocess
import tempfile
import unittest

HERE = Path(__file__).resolve().parent
SOURCE = HERE.parent / "desktop" / "DockerUpdateSnapshot.cs"


@unittest.skipUnless(os.name == "nt", "Windows Framework compiler")
class DockerUpdateSnapshotTests(unittest.TestCase):
    def test_tags_settings_and_volume_guard(self):
        compiler = Path(os.environ["WINDIR"]) / "Microsoft.NET/Framework64/v4.0.30319/csc.exe"
        with tempfile.TemporaryDirectory() as folder:
            exe = Path(folder) / "Transaction.exe"
            subprocess.run([compiler, "/nologo", "/out:" + str(exe), SOURCE,
                            HERE / "DockerSnapshotTest.cs"], check=True, cwd=folder)
            result = subprocess.run([exe], check=True, cwd=folder, capture_output=True, timeout=20)
            self.assertEqual(result.stdout.strip(), b"restored;committed;changed;partial;offline")
