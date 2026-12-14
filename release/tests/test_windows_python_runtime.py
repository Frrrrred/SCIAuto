"""The light build is offline until the user chooses to download Python."""
from pathlib import Path
import os
import shutil
import subprocess
import tempfile
import unittest

from release.desktop import windows_package as package
from release.tests.test_local_setup_installer import _LayoutTempDir


class PythonBundle(unittest.TestCase):
    def test_lightweight_build_requires_no_archive(self):
        self.assertEqual([], package.python_payload(None))

    def test_rejects_an_altered_runtime_before_building_the_msi(self):
        with tempfile.TemporaryDirectory() as folder:
            fake = Path(folder) / "python-3.13.17-amd64.zip"
            fake.write_bytes(b"not the official distribution")
            with self.assertRaisesRegex(ValueError, "SHA256"):
                package.python_payload(fake)

    @unittest.skipUnless(os.name == "nt", "Native Windows wizard")
    def test_python_offer_and_bad_local_bundle(self):
        repo = Path(__file__).resolve().parents[2]
        csc = Path(os.environ["WINDIR"]) / "Microsoft.NET/Framework64/v4.0.30319/csc.exe"
        with _LayoutTempDir() as folder:
            work = Path(folder)
            for dll in (repo / "third_party/webview2").glob("*.dll"):
                shutil.copyfile(dll, work / dll.name)
            exe = work / "Offer.exe"
            subtree = repo / "release/desktop"
            subprocess.run([csc, "/nologo", "/codepage:65001", "/platform:x64", "/main:OfferTest",
                            "/r:System.Drawing.dll", "/r:System.Windows.Forms.dll", "/r:System.Web.Extensions.dll",
                            *["/r:" + str(dll) for dll in work.glob("Microsoft.*.dll")],
                            "/out:" + str(exe), *package.desktop_dependencies(),
                            subtree / "Desktop.cs", Path(__file__).with_name("PythonOffer.cs")], check=True)
            result = subprocess.run([exe], capture_output=True, timeout=35)
            self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
            self.assertIn(b"PASS", result.stdout)
