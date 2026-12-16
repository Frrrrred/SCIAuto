"""Run the shipped Windows setup controls and helpers against only synthetic inputs."""
from pathlib import Path
import hashlib
import json
import os
import shutil
import subprocess
import sys
import unittest

from release.desktop.windows_package import desktop_dependencies
from release.tests.test_local_setup_installer import _LayoutTempDir


@unittest.skipUnless(os.name == "nt", "Windows desktop")
class FreshWindowsSetup(unittest.TestCase):
    def test_fresh_and_existing_docker_setup(self):
        repo = Path(__file__).resolve().parents[2]
        compiler = Path(os.environ["WINDIR"]) / "Microsoft.NET/Framework64/v4.0.30319/csc.exe"
        with _LayoutTempDir() as temporary:
            work = Path(temporary)
            for dll in (repo / "third_party/webview2").glob("*.dll"):
                shutil.copyfile(dll, work / dll.name)
            exe = work / "Offer.exe"
            subprocess.run([compiler, "/nologo", "/codepage:65001", "/platform:x64", "/main:FreshSetup",
                            "/r:System.Drawing.dll", "/r:System.Windows.Forms.dll", "/r:System.Web.Extensions.dll",
                            *["/r:" + str(dll) for dll in work.glob("Microsoft.*.dll")],
                            "/out:" + str(exe), *desktop_dependencies(), repo / "release/desktop/Desktop.cs",
                            Path(__file__).with_suffix(".cs")], check=True, timeout=45)
            env = dict(os.environ, SCIAUTO_PYTHON="")
            result = subprocess.run([exe, sys.executable], cwd=work, env=env, capture_output=True, timeout=45)
            self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
            self.assertIn(b"PASS", result.stdout)
            if env.get("SCIAUTO_TEST_BUNDLE"):
                self.assertIn(b"READY", result.stdout)
            wheel = work / "synthetic.whl"
            wheel.write_bytes(b"not executed")
            (work / "components.json").write_text(json.dumps({
                "wheel": wheel.name, "wheelSHA256": hashlib.sha256(wheel.read_bytes()).hexdigest(),
                "version": "1.0.0", "applicationCommit": "synthetic",
            }), encoding="utf-8")
            for mode, expected in (("fresh", ["workbench", "paper", "science", "typesetter"]),
                                   ("partial", ["workbench", "paper"]), ("upgrade", ["workbench", "paper"])):
                result = subprocess.run([exe, sys.executable, mode], cwd=work, env=env, capture_output=True, timeout=30)
                self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
                profile = json.loads((work / "cli-state/setup-profile.json").read_text("utf-8-sig"))
                self.assertEqual(profile["roles"], expected)
                self.assertEqual(profile["hostPython"], sys.executable)
                self.assertFalse(profile["imagesBuilt"])
