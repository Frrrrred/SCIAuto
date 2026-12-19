"""Exercise real WinForms controls against an in-memory removal plan only."""
import os
from pathlib import Path
import subprocess
import unittest

from release.desktop.windows_package import bootstrap_dependencies
from release.tests.test_local_setup_installer import _LayoutTempDir


@unittest.skipUnless(os.name == "nt", "Windows maintenance dialog")
class UninstallDialogTests(unittest.TestCase):
    def test_native_choices_and_review(self):
        desktop = Path(__file__).resolve().parents[1] / "desktop"
        source = Path(__file__).with_name("UninstallDialogTest.cs")
        with _LayoutTempDir() as temp:
            folder = Path(temp)
            exe = folder / "UninstallDialogTest.exe"
            subprocess.run([
                Path(os.environ["WINDIR"]) / "Microsoft.NET/Framework64/v4.0.30319/csc.exe",
                "/nologo", "/platform:x64", "/codepage:65001", "/main:UninstallDialogTest",
                "/r:System.Core.dll", "/r:System.Drawing.dll", "/r:System.Windows.Forms.dll",
                "/r:System.Web.Extensions.dll", "/out:" + str(exe), *bootstrap_dependencies(),
                desktop / "Bootstrap.cs", source,
            ], check=True, timeout=45)
            run = subprocess.run([exe, folder], capture_output=True, cwd=folder.parent,
                                 creationflags=subprocess.CREATE_NO_WINDOW, timeout=60)
            self.assertEqual(run.returncode, 0, run.stderr.decode("utf-8", "replace"))
            self.assertIn(b"PASS", run.stdout)
            for page in ("app", "custom", "review", "narrow", "warning", "protected", "deep", "saved", "wrapped"):
                self.assertTrue((folder / (page + ".png")).read_bytes().startswith(b"\x89PNG"))
