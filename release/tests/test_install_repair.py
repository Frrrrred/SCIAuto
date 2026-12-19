"""Compile the production repair engine against synthetic installer resources and registration."""
import os
from pathlib import Path
import subprocess
import tempfile
import unittest


@unittest.skipUnless(os.name == "nt", "Windows installer")
class InstallRepairTests(unittest.TestCase):
    def test_same_build_missing_only_repair(self):
        src = Path(__file__).resolve().parents[1] / "desktop"
        compiler = Path(os.environ["WINDIR"]) / "Microsoft.NET/Framework64/v4.0.30319/csc.exe"
        with tempfile.TemporaryDirectory() as tmp:
            lab = Path(tmp).resolve()
            exe = lab / "repair-test.exe"
            subprocess.run([compiler, "/nologo", "/langversion:5", "/codepage:65001", "/platform:x64",
                            "/out:" + str(exe), src/"UninstallInventory.cs", src/"InstallRepair.cs",
                            Path(__file__).with_name("InstallRepairTests.cs")], cwd=lab, check=True, timeout=60)
            root = lab / "临时 安装" / "SCIAuto"
            root.mkdir(parents=True)
            (root / "changed.txt").write_bytes(b"user edits")
            (root / "desktop.env").write_bytes(b"user-settings")
            (root / "unknown.txt").write_bytes(b"unrelated")
            protected = lab / "shared"
            protected.write_bytes(b"owned elsewhere")
            os.link(protected, root / "shared")
            stream = root / "stream"
            stream.write_bytes(b"stream")
            other = Path(str(stream) + ":record")
            other.write_bytes(b"record")
            result = subprocess.run([exe, root], cwd=lab, timeout=60, capture_output=True,
                                    env=dict(os.environ, TEMP=tmp, TMP=tmp))
            self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
            self.assertIn(b"repair assertions passed", result.stdout)
            self.assertEqual(protected.read_bytes(), b"owned elsewhere")
            self.assertEqual(other.read_bytes(), b"record")
            for name, data in (("changed.txt", b"user edits"), ("desktop.env", b"user-settings"),
                               ("unknown.txt", b"unrelated")):
                self.assertEqual((root / name).read_bytes(), data)
            guarded = lab / "link-example"
            outside = lab / "outside"
            guarded.mkdir()
            outside.mkdir()
            try:
                os.symlink(outside, guarded/"nested", target_is_directory=True)
            except OSError as error:
                with self.subTest("directory symlinks"):
                    self.skipTest("Windows denied synthetic directory links: "+str(error))
                return
            result = subprocess.run([exe, guarded, outside], cwd=lab, timeout=60, capture_output=True)
            self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
            self.assertIn(b"link assertions passed", result.stdout)
            self.assertEqual(list(outside.iterdir()), [])
