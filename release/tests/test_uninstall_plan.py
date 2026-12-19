"""Exercise the real maintenance transaction against disposable, synthetic files only."""
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest

from release.desktop.windows_package import HERE, bootstrap_dependencies


@unittest.skipUnless(sys.platform == "win32", "Windows maintenance application")
class TestUninstallPlan(unittest.TestCase):
    def test_isolated_uninstall(self):
        compiler = Path(os.environ["WINDIR"]) / "Microsoft.NET/Framework64/v4.0.30319/csc.exe"
        with tempfile.TemporaryDirectory() as tmp:
            exe = Path(tmp) / "PlanTests.exe"
            subprocess.run([compiler, "/nologo", "/codepage:65001", "/platform:x64", "/main:PlanTests",
                            "/reference:System.Core.dll", "/reference:System.Drawing.dll",
                            "/reference:System.Windows.Forms.dll", "/reference:System.Web.Extensions.dll",
                            "/out:" + str(exe), *bootstrap_dependencies(), HERE / "Bootstrap.cs",
                            Path(__file__).with_name("UninstallPlanTests.cs")], check=True, timeout=60)
            # .NET Framework rejects colons in paths. Prepare a real directory
            # stream here and verify it independently after the transaction.
            root = Path(tmp) / "with-stream"
            root.mkdir()
            attached = Path(str(root) + ":user")
            attached.write_bytes(b"protected")
            result = subprocess.run([exe, tmp, root], cwd=tmp, timeout=60, capture_output=True,
                                    env=dict(os.environ, TEMP=tmp, TMP=tmp))
            self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
            self.assertIn(b"all maintenance assertions passed", result.stdout)
            self.assertEqual(attached.read_bytes(), b"protected")
