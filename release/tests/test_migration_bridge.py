"""Offline recovery through the actual C# bridge. SCIAUTO_TEST_BUNDLE points to the pinned Python ZIP."""
import hashlib
import json
import os
from pathlib import Path
import shutil
import subprocess
import tempfile
import unittest
from zipfile import ZipFile, ZIP_DEFLATED

from release.desktop.windows_package import HERE, bootstrap_dependencies


@unittest.skipUnless(os.name == "nt", "Windows maintenance application")
class MigrationBridge(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        compiler = Path(os.environ["WINDIR"]) / "Microsoft.NET/Framework64/v4.0.30319/csc.exe"
        temp = tempfile.TemporaryDirectory()
        cls.addClassCleanup(temp.cleanup)
        cls.exe = Path(temp.name) / "BridgeTests.exe"
        subprocess.run([compiler, "/nologo", "/codepage:65001", "/platform:x64", "/main:MigrationBridgeTests",
                        "/r:System.Core.dll", "/r:System.Drawing.dll", "/r:System.Windows.Forms.dll",
                        "/r:System.Web.Extensions.dll", "/out:" + str(cls.exe), *bootstrap_dependencies(),
                        HERE / "Bootstrap.cs", Path(__file__).with_name("MigrationBridgeTests.cs")],
                       check=True, timeout=90)

    def setUp(self):
        self.work = Path(self.enterContext(tempfile.TemporaryDirectory())) / "临时 安装 & λ"
        self.work.mkdir()
        self.state = self.work / "本地 state"
        self.state.mkdir()
        self.wheel = self.work / "sciauto-1.0.0-py3-none-any.whl"
        self.library = self.work.parent / "工程库"
        self.library.mkdir()
        self.project = self.library / "私人样本 01"
        self.snapshot = self.work.parent / "快照 01"
        self.receipt = self.work.parent / "独立回执" / "校验记录.json"
        self.receipt.parent.mkdir()
        self.target = self.library / "新工程"
        self.env = dict(os.environ, TEMP=str(self.work), TMP=str(self.work), PYTHONPATH=str(self.work),
                        PYTHONHOME=str(self.work), SCIAUTO_PYTHON=str(self.work / "do-not-use.exe"))
        self.trap = self.work / "unexpected"
        (self.work / "sitecustomize.py").write_text(
            f"open({str(self.trap)!r},'w').close();raise SystemExit(2)", encoding="utf8")

    def invoke(self, op, src, dst="", receipt="", *, mode="", ok=False):
        proc = subprocess.run([self.exe, mode, op, src, dst, receipt], env=self.env, cwd=self.work,
                              capture_output=True, encoding="utf8", timeout=120)
        self.assertEqual(proc.returncode, 0 if ok else 2, (proc.stdout, proc.stderr))
        self.assertTrue(proc.stdout.startswith("OK " if ok else "BLOCKED "), proc.stdout)
        self.assertFalse(proc.stderr)
        self.assertFalse(self.trap.exists())
        for private in ("Traceback", str(self.work.parent), "私人样本", "秘密值"):
            self.assertNotIn(private, proc.stdout)
        return proc.stdout

    def test_requires_local_paths_unique_installed_wheel_and_managed_runtime(self):
        self.project.mkdir()
        self.assertIn("唯一", self.invoke("inspect", self.project))
        self.wheel.write_bytes(b"test")
        for mode in ("foreign", "duplicate"):
            self.assertIn("唯一", self.invoke("inspect", self.project, mode=mode))
        self.assertIn("变化", self.invoke("inspect", self.project, mode="changed"))
        self.assertIn("离线", self.invoke("inspect", self.project))
        self.invoke("other", self.project)
        self.invoke("inspect", "relative")
        self.invoke("inspect", r"\\unavailable\blocked")

    def prepare(self):
        pin = json.loads((HERE / "python-windows-x64.json").read_bytes())
        archive = Path(os.environ["SCIAUTO_TEST_BUNDLE"])
        self.assertEqual(hashlib.sha256(archive.read_bytes()).hexdigest(), pin["sha256"])
        self.archive = self.work / ("python-" + pin["version"] + "-amd64.zip")
        shutil.copyfile(archive, self.archive)
        self.runtime = self.state / "runtimes" / ("python-" + pin["version"])
        with ZipFile(self.archive) as z:
            z.extractall(self.runtime)
        with ZipFile(self.wheel, "w", ZIP_DEFLATED) as z:
            for name in ("sciauto", "workbench", "frontend"):
                for file in (HERE.parents[1] / name).rglob("*.py"):
                    local = file.relative_to(HERE.parents[1])
                    if "tests" not in local.parts:
                        z.write(file, local.as_posix())
        python = self.runtime / "python.exe"
        script = ("import sys,pathlib;sys.path.insert(0,sys.argv[1]);from workbench.project import Project;"
                  "p=pathlib.Path(sys.argv[2]);Project.create(p).close();(p/'record.txt').write_text('data')")
        subprocess.run([python, "-IS", "-X", "utf8", "-c", script, self.wheel, self.project],
                       check=True, cwd=self.work, timeout=45)

    @unittest.skipUnless(os.environ.get("SCIAUTO_TEST_BUNDLE"), "requires verified offline Python ZIP")
    def test_roundtrip_and_refusal(self):
        self.prepare()
        db = self.project / ".sciauto/project.sqlite3"
        original = db.read_bytes()
        self.assertIn("2 个文件", self.invoke("inspect", str(self.project) + "\\", ok=True))
        self.invoke("backup", self.project, self.snapshot, self.snapshot.parent / "shared.json")
        self.assertFalse(self.snapshot.exists())
        self.assertIn("已复核", self.invoke("backup", self.project, self.snapshot, self.receipt, ok=True))
        self.invoke("verify", self.snapshot, "", self.receipt, ok=True)
        self.invoke("restore", self.snapshot, self.project, self.receipt)
        self.assertIn("新工程", self.invoke("restore", self.snapshot, self.target, self.receipt, ok=True))
        self.assertEqual((self.target / "record.txt").read_text(), "data")
        self.assertNotEqual((self.target / ".sciauto/project.sqlite3").read_bytes(), original)
        self.assertEqual(db.read_bytes(), original)
        self.invoke("inspect", self.target, ok=True)
        saved = self.receipt.read_bytes()
        self.receipt.write_text("秘密值", encoding="utf8")
        self.assertIn("未通过校验", self.invoke("verify", self.snapshot, "", self.receipt))
        self.receipt.write_bytes(saved)
        (self.snapshot / "payload/record.txt").write_text("changed")
        self.invoke("restore", self.snapshot, self.library / "tampered", self.receipt)
        self.assertFalse((self.library / "tampered").exists())
        self.invoke("inspect", self.project, mode="changed")

    @unittest.skipUnless(os.environ.get("SCIAUTO_TEST_BUNDLE"), "requires verified offline Python ZIP")
    def test_runtime_and_code_integrity(self):
        self.prepare()
        for name in ("python.exe", "python313.dll", "Lib/json/__init__.py", "python313._pth", "Lib/fake.py"):
            path = self.runtime / name
            before = path.read_bytes() if path.exists() else None
            path.write_bytes((before or b"") + b"\n# changed\n")
            self.invoke("inspect", self.project)
            if before is None:
                path.unlink()
            else:
                path.write_bytes(before)
        self.archive.write_bytes(b"not a trusted runtime")
        self.invoke("inspect", self.project)
