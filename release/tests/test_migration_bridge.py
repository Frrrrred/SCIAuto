"""Offline recovery through the actual C# bridge. SCIAUTO_TEST_BUNDLE points to the pinned Python ZIP."""
from contextlib import closing
import hashlib
import json
import os
from pathlib import Path
import shutil
import sqlite3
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

    def test_transfer_requires_distinct_local_paths_receipt_and_offline_runtime(self):
        self.project.mkdir()
        self.wheel.write_bytes(b"test")
        self.assertIn("新目标", self.invoke("export", self.project, self.library, self.receipt))
        self.assertIn("回执", self.invoke("export", self.project, self.snapshot, self.snapshot.parent / "proof"))
        self.assertIn("回执", self.invoke("check-transfer", self.project))
        self.assertIn("回执", self.invoke("check-transfer", self.project, "", self.receipt))
        self.assertIn("本机", self.invoke("import", self.project, r"\\blocked\share", self.receipt))
        self.assertIn("离线", self.invoke("export", self.project, self.snapshot, self.receipt))
        self.receipt.write_bytes(b"exists")
        self.assertIn("新", self.invoke("export", self.project, self.snapshot, self.receipt))
        self.assertIn("离线", self.invoke("check-transfer", self.project, self.target, self.receipt))
        self.assertIn("离线", self.invoke("import", self.project, self.target, self.receipt))
        self.assertIn("变化", self.invoke("import", self.project, self.target, self.receipt, mode="changed"))
        self.assertFalse(self.target.exists())

    def prepare(self, *, deny_publication=False):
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
                    if deny_publication and local.as_posix() == "workbench/project_transfer.py":
                        # Fault injection only in the disposable wheel. The independent
                        # receipt is already published when the final directory move fails.
                        fault = (b"dest.mkdir(); raise ValueError('\\u5df2\\u5b58\\u5728')"
                                 if deny_publication == "occupied" else b"raise PermissionError('fixture')")
                        z.writestr(local.as_posix(), file.read_bytes() + b"""
original_publish = files._publish
def fail_folder(stage, dest, parent):
    if stage.is_dir():
        """ + fault + b"""
    original_publish(stage, dest, parent)
files._publish = fail_folder
""")
                    elif "tests" not in local.parts:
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
        self.assertIn("交接包", self.invoke("check-transfer", self.snapshot, "", self.receipt))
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
    def test_transfer_roundtrip_and_format_separation(self):
        self.prepare()
        database = self.project / ".sciauto/project.sqlite3"
        chat, turn = "c" * 32, "d" * 32
        with closing(sqlite3.connect(database)) as db:
            original_id, owner = db.execute("SELECT id, owner FROM project").fetchone()
            db.execute("INSERT INTO chats VALUES(?,?,NULL,NULL)", (chat, owner))
            db.execute("INSERT INTO jobs(id,chat,actor,generation,model,label,status) "
                       "VALUES(?,?,?,1,'synthetic','演示','done')", (turn, chat, owner))
            db.executemany("INSERT INTO messages(job,role,text) VALUES(?,?,?)",
                           [(turn, "user", "秘密值"), (turn, "assistant", "仅供测试")])
            db.commit()
        original = database.read_bytes()
        package = self.work.parent / "受控 交接"

        def check(op, source, target):
            result = self.invoke(op, source, target, self.receipt, ok=True)
            for label in ("1 个用户文件", "1 个会话", "2 条消息"):
                self.assertIn(label, result)
            self.assertNotIn(original_id, result)

        check("export", self.project, package)
        check("check-transfer", package, "")
        self.assertIn("未通过", self.invoke("verify", package, "", self.receipt))
        self.assertIn("新目标", self.invoke("import", package, self.project, self.receipt))
        check("import", package, self.target)
        self.assertEqual((self.target / "record.txt").read_text(), "data")
        with closing(sqlite3.connect(self.target / ".sciauto/project.sqlite3")) as db:
            imported_id, new_owner = db.execute("SELECT id,owner FROM project").fetchone()
            self.assertNotEqual(imported_id, original_id)
            self.assertEqual(new_owner, owner)  # Same Windows user in this disposable test.
            self.assertEqual(db.execute("SELECT role,text FROM messages ORDER BY n").fetchall(),
                             [("user", "秘密值"), ("assistant", "仅供测试")])
        self.receipt.write_text("秘密值", encoding="utf8")
        refused = self.library / "不应生成"
        self.assertIn("交接包", self.invoke("import", package, refused, self.receipt))
        self.assertFalse(refused.exists())
        self.assertEqual(database.read_bytes(), original)
        (self.project / "record.txt").unlink()
        chat_only = self.invoke("export", self.project, self.snapshot,
                                self.receipt.parent / "会话.json", ok=True)
        self.assertIn("0 个用户文件、1 个会话、2 条消息", chat_only)

    @unittest.skipUnless(os.environ.get("SCIAUTO_TEST_BUNDLE"), "requires verified offline Python ZIP")
    def test_export_reports_receipt_when_target_is_taken(self):
        self.prepare(deny_publication="occupied")
        status = self.invoke("export", self.project, self.snapshot, self.receipt)
        self.assertTrue(self.receipt.is_file())
        self.assertTrue(self.snapshot.is_dir())
        self.assertEqual(list(self.snapshot.iterdir()), [])
        self.assertIn("回执可能已写入", status)

    @unittest.skipUnless(os.environ.get("SCIAUTO_TEST_BUNDLE"), "requires verified offline Python ZIP")
    def test_export_reports_receipt_when_final_directory_move_fails(self):
        self.prepare(deny_publication=True)
        status = self.invoke("export", self.project, self.snapshot, self.receipt)
        self.assertFalse(self.snapshot.exists())
        self.assertTrue(self.receipt.is_file())
        self.assertEqual((self.project / "record.txt").read_bytes(), b"data")
        for advice in ("回执可能已写入", "核对", "新路径", "核验", "勿单独使用回执"):
            self.assertIn(advice, status)

    @unittest.skipUnless(os.environ.get("SCIAUTO_TEST_BUNDLE"), "requires verified offline Python ZIP")
    def test_unsupported_transfer_inputs_never_publish_or_expose_details(self):
        self.prepare()
        for name, data, reason in (("binary.bin", b"\x00\xff", "UTF-8"),
                                   ("AGENTS.md", b"test only", "指令"),
                                   ("note.txt", b"password=synthetic-test-only", "凭据")):
            with self.subTest(name=name):
                file = self.project / name
                file.write_bytes(data)
                message = self.invoke("export", self.project, self.snapshot, self.receipt)
                self.assertIn(reason, message)
                self.assertNotIn("synthetic-test-only", message)
                self.assertFalse(self.snapshot.exists())
                self.assertFalse(self.receipt.exists())
                file.unlink()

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
