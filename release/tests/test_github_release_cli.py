"""Windows host transport, including timeouts and response bounds. No account required."""
import os
from pathlib import Path
import subprocess
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[1]


@unittest.skipUnless(os.name == "nt", "Windows host")
class HostRelease(unittest.TestCase):
    def test_cli_transport(self):
        csc = Path(os.environ["WINDIR"]) / "Microsoft.NET/Framework64/v4.0.30319/csc.exe"
        with tempfile.TemporaryDirectory() as directory:
            probe = Path(directory) / "Check.exe"
            src = ROOT / "desktop"
            subprocess.run([csc, "/nologo", "/langversion:5", "/platform:x64", "/codepage:65001",
                            "/out:" + str(probe), src / "SignedProgram.cs", src / "GitHubReleaseCli.cs",
                            ROOT / "tests/GitHubCliProbe.cs"], cwd=directory, check=True, timeout=30)
            result = subprocess.run([probe], cwd=directory, check=True, timeout=30, capture_output=True)
            self.assertEqual(result.stdout.strip(), b"host transport OK")
            self.assertEqual(result.stderr, b"")

    def test_read_only_checker_accepts_no_repository_or_executable_argument(self):
        csc = Path(os.environ["WINDIR"]) / "Microsoft.NET/Framework64/v4.0.30319/csc.exe"
        with tempfile.TemporaryDirectory() as directory:
            checker = Path(directory) / "CheckRelease.exe"
            files = ("DesktopRevision", "SignedProgram", "GitHubReleaseCli", "OfficialUpdate", "ReleaseCheck")
            subprocess.run([csc, "/nologo", "/langversion:5", "/target:winexe", "/platform:x64", "/codepage:65001",
                            "/r:System.Web.Extensions.dll", "/r:System.Windows.Forms.dll", "/out:" + str(checker),
                            *(ROOT / "desktop" / (name + ".cs") for name in files)], check=True, timeout=30)
            for args in (["--cli-only", "another-repo"], ["--install"], ["--command"]):
                result = subprocess.run([checker, *args], cwd=directory, capture_output=True, timeout=10)
                self.assertEqual(result.returncode, 2)
                self.assertEqual(result.stdout + result.stderr, b"")
