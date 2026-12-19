"""Real Windows shell. Substitute the installer, network and local machine probes only in this test assembly."""
import os
from pathlib import Path
import subprocess
from threading import Thread
import unittest

from release.desktop.windows_package import desktop_dependencies
from release.tests.test_health_bridge import serve_fixture
from release.tests.test_local_setup_installer import _InstallerTempDir
from release.tests.webview_probe import compile_probe


class WindowTempDir(_InstallerTempDir):
    def transient_target(self, locked):
        root = Path(self.name)
        return (locked == root / "DockerUpdateWindow.exe" or
                locked.is_relative_to(root / "test-state" / "webview2") or
                super().transient_target(locked))


@unittest.skipUnless(os.name == "nt", "Windows WebView2")
class DockerUpdateWindow(unittest.TestCase):
    def test_trusted_one_click_and_failed_handoff(self):
        folder = Path(self.enterContext(WindowTempDir()))
        src = Path(__file__).resolve().parents[1] / "desktop"
        prod = src / "DesktopUpdate.cs"
        code = prod.read_text("utf-8")
        for old, fake in (
            ("OfficialUpdate.CheckLatest()", '"v1.0.0-r999999"'),
            ("OfficialUpdate.Fetch()", "new MediaStub()"),
            ("new UpdateHandoff()", "new ReceiverStub()"),
            ("(Action)CheckDockerIdle", "(Action)Sample"),
            ("(Action)ConfirmRunningDocker", "(Action)Confirm"),
            ("UpdateIdentity.Check(root,stateDir)", 'new string(\'a\',40)'),
        ):
            self.assertIn(old, code)
            code = code.replace(old, fake)
        probe = folder / prod.name
        probe.write_text(code, encoding="utf-8")
        deps = [probe if Path(item) == prod else item for item in desktop_dependencies()]
        self.assertIn(probe, deps)
        exe = compile_probe(folder, "DockerUpdateWindow", *deps, src / "Desktop.cs", entry="DockerWindowMain")
        server, url = serve_fixture(folder, update=True)
        self.enterContext(server)
        Thread(target=server.serve_forever, kwargs={"poll_interval": .02}, daemon=True).start()
        self.addCleanup(server.shutdown)
        result = subprocess.run([exe], input=(url+"\n").encode(), cwd=folder, capture_output=True,
                                timeout=95, creationflags=subprocess.CREATE_NO_WINDOW)
        self.assertEqual(result.returncode, 0, result.stderr.replace(url.encode(), b"<session>"))
        self.assertIn(b"PASS window-ready", result.stdout)
