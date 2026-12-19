"""Read-only local migration details, compiled against actual Windows maintenance types."""
import os
from pathlib import Path
import subprocess
import tempfile
import time
import unittest

from release.desktop.windows_package import HERE, bootstrap_dependencies


def fixture(path, data=b"private test data"):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(data)
    return path


@unittest.skipUnless(os.name == "nt", "Windows maintenance host")
class LegacyInventory(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        tmp = Path(cls.enterClassContext(tempfile.TemporaryDirectory())).resolve()
        compiler = Path(os.environ["WINDIR"])/"Microsoft.NET/Framework64/v4.0.30319/csc.exe"
        cls.exe = tmp/"LegacyTests.exe"
        cls.addClassCleanup(cls.release_executable)
        sources = bootstrap_dependencies()
        subprocess.run([compiler, "/nologo", "/platform:x64", "/codepage:65001", "/langversion:5",
                        "/main:LegacyInventoryTests", "/reference:System.Core.dll",
                        "/reference:System.Drawing.dll", "/reference:System.Windows.Forms.dll",
                        "/reference:System.Web.Extensions.dll", "/out:"+str(cls.exe), *sources,
                        HERE/"Bootstrap.cs", Path(__file__).with_name("LegacyInventoryTests.cs")],
                       check=True, cwd=tmp, timeout=60)

    @classmethod
    def release_executable(cls):
        # Windows may briefly hold the executable after the child has exited.
        for attempt in range(20):
            try:
                cls.exe.unlink(missing_ok=True)
                return
            except PermissionError as exc:
                if exc.winerror != 32 or attempt == 19:
                    raise
                time.sleep(.1)

    def setUp(self):
        self.base = Path(self.enterContext(tempfile.TemporaryDirectory())).resolve()/"临时 空间"
        self.app, self.storage = self.base/"Programs/SCIAuto", self.base/"SCIAuto"
        self.state = self.storage/"state"
        self.state.mkdir(parents=True)
        fixture(self.app/"sciauto-1.0.0-py3-none-any.whl")
        fixture(self.state/"setup-profile.json", b'{"private":"never echo me"}')

    def summary(self, scenario="normal"):
        env = {k: os.environ[k] for k in ("SYSTEMROOT", "WINDIR", "TEMP", "TMP") if k in os.environ}
        output = subprocess.run([self.exe, self.base, scenario], cwd=self.base, text=True, encoding="utf8",
                                env=env, capture_output=True, timeout=20, check=True).stdout
        self.assertNotIn("never echo me", output)
        self.assertNotIn("private test data", output)
        self.assertNotIn("sciauto-1.0.0-py3-none-any.whl", output)
        return output

    def test_specific_history_and_no_plan_or_file_changes(self):
        old = fixture(self.app/"sciauto-0.9.2-py3-none-any.whl")
        setup = fixture(self.state/"setup-profile.json.bak")
        compose = fixture(self.state/("compose.active.json."+"b"*32+".bak"))
        backup = fixture(self.storage/"backups/pre-r10-20261217/memory-pg0.tar")
        fixture(self.state/"rollback/previous/sciauto-1.0.1.tar.zst")
        fixture(self.storage/"venv/pyvenv.cfg")
        stale = fixture(self.storage/"venv-abcdef0123456789/pyvenv.cfg")
        fixture(self.storage/"venv-abcdef0123456789/Scripts/python.exe")
        fixture(self.storage/"tools/TinyTeX/bin/windows/xelatex.exe")
        for name in ("desktop.env", "private-project.txt", "secret.zip", "sciauto-personal.whl"):
            fixture(self.app/name)
        fixture(self.storage/"backups/personal-session/data.sql")
        fixture(self.state/"credentials/token.json")
        before = {p: p.read_bytes() for p in self.base.rglob("*") if p.is_file()}
        summary = self.summary()
        for path in (old, setup, compose, backup, stale.parent, self.storage/"venv", self.state/"rollback"):
            self.assertIn(str(path), summary)
        for unknown in ("private-project", "secret.zip", "sciauto-personal", "credentials", "personal-session"):
            self.assertNotIn(unknown, summary)
        for text in ("当前配置", "已知", "归属不明", "保留", "核对"):
            self.assertIn(text, summary)
        self.assertEqual(before, {p: p.read_bytes() for p in self.base.rglob("*") if p.is_file()})

    def test_existing_candidates_are_not_counted_or_presented_as_unknown(self):
        fixture(self.state/"rollback/v1/sciauto-1.0.1.tar.zst")
        for name in ("abcdefgh", "bbbbbbbb"):
            fixture(self.state/f"python-recovered-{name}/venv-0123456789abcdef/pyvenv.cfg")
        output = self.summary("existing")
        self.assertNotIn("python-recovered-abcdefgh", output)
        self.assertIn("python-recovered-bbbbbbbb", output)
        self.assertEqual(output.count(str(self.state/"rollback")), 1)
        self.assertNotIn("300 B", output)

    def test_external_or_custom_locations_are_never_followed(self):
        fixture(self.storage/"backups/pre-r12-20261101/memory-pg0.tar")
        fixture(self.base/"unrelated/venv/private-env-marker")
        custom = self.summary("custom")
        self.assertIn("自定义", custom)
        self.assertNotIn("pre-r12", custom)
        self.assertNotIn("pre-r12", self.summary("project"))
        self.assertNotIn("private-env-marker", self.summary("external"))
        self.assertNotIn("false-positive", self.summary("invalid"))

    def test_missing_index_and_project_using_forward_slashes(self):
        fixture(self.app/"sciauto-0.7.0-py3-none-any.whl")
        fixture(self.storage/"backups/pre-r16-20261218/memory-pg0.tar")
        untrusted = self.summary("no-index")
        self.assertIn("清单不可用", untrusted)
        self.assertNotIn("sciauto-0.7.0", untrusted)
        self.assertNotIn("pre-r16", self.summary("slashes"))

    def test_junction_and_abnormal_environment_are_unverified(self):
        import _winapi
        external = self.base/"outside"
        fixture(external/"pre-r19-20261219/memory-pg0.tar")
        _winapi.CreateJunction(str(external), str(self.storage/"backups"))
        fixture(self.storage/"venv-deadbeefdeadbeef/readme.txt")
        summary = self.summary()
        self.assertIn("未核实", summary)
        self.assertNotIn("pre-r19", summary)
        self.assertNotIn("outside", summary)
        self.assertNotIn("readme.txt", summary)

    def test_hardlink_and_named_stream_are_not_counted(self):
        archive = fixture(self.app/"python-3.12.9-amd64.zip", b"x"*511)
        os.link(archive, self.base/"same-file")
        side = fixture(self.state/"setup-profile.json.old", b"x"*497)
        Path(str(side)+":notes").write_bytes(b"private")
        text = self.summary()
        for path in (archive, side):
            with self.subTest(artifact=path.name):
                line = next(line for line in text.splitlines() if str(path) in line)
                self.assertIn("未核实", line)
                self.assertNotIn(" B", line)

    def test_bounded_preview_marks_partial_result(self):
        for i in range(90):
            fixture(self.app/f"sciauto-0.1.{i}-py3-none-any.whl")
        text = self.summary()
        self.assertIn("未全部", text)
        self.assertLess(len(text.splitlines()), 36)
