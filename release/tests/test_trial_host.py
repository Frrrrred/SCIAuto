"""The Windows trial accepts only a local interpreter and a private loopback session."""
import hashlib
import json
import os
from pathlib import Path
import subprocess
import sys
import time
import unittest

from release.desktop.windows_package import desktop_dependencies
from release.tests.test_local_setup_installer import _InstallerTempDir
from release.tests.webview_probe import compile_probe


@unittest.skipUnless(os.name == "nt", "Windows desktop")
class TrialHost(unittest.TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(_InstallerTempDir()))
        self.desktop = Path(__file__).resolve().parents[1] / "desktop/Desktop.cs"

    def compile(self, entry):
        return compile_probe(self.root, "TrialPolicy", *desktop_dependencies(), self.desktop, entry=entry)

    def test_policy(self):
        output = subprocess.check_output([self.compile("TrialPolicyTest"), sys.executable], cwd=self.root,
                                         creationflags=subprocess.CREATE_NO_WINDOW, timeout=20)
        self.assertIn(b"PASS isolated trial arguments and origin", output)

    def test_trial_mode_flag_can_never_select_setup_or_an_ordinary_tray(self):
        exe = self.compile("Desktop")
        for args in (["--trial-check"], ["--trial", "--python=python.exe", "--configure"],
                     ["--trial-check", "--stop", "--python="+sys.executable], ["--trial", "--trial"]):
            with self.subTest(args=args):
                process = subprocess.run([exe,*args], cwd=self.root, capture_output=True,
                                         creationflags=subprocess.CREATE_NO_WINDOW, timeout=10)
                self.assertNotEqual(process.returncode, 0)
                self.assertEqual(json.loads(process.stdout)["phase"], "arguments")

    def child_command(self, script):
        exe = self.compile("Desktop")
        server = self.root / "trial_server.py"
        server.write_text("import sys\nfrom pathlib import Path\n" + script, encoding="utf8")
        digest = hashlib.sha256(server.read_bytes()).hexdigest()
        (self.root / "components.json").write_text(json.dumps(dict(trialServerSHA256=digest)))
        return dict(args=[exe, "--trial-check", "--python="+sys.executable], cwd=self.root,
                    env=dict(os.environ, TMP=str(self.root), TEMP=str(self.root)),
                    creationflags=subprocess.CREATE_NO_WINDOW)

    def wait_for_marker(self, name):
        until = time.monotonic() + 15
        while time.monotonic() < until:
            if (self.root/name).is_file():
                return
            time.sleep(0.05)
        self.fail("Trial marker never appeared: " + name)

    def test_redirected_interpreter_temp_and_package_are_rejected(self):
        import _winapi
        command = self.child_command("raise SystemExit(1)")
        directory = self.root / "local"
        directory.mkdir()
        (directory / "python.exe").write_bytes(b"fixture only")
        junction = self.root / "redirected"
        _winapi.CreateJunction(str(directory), str(junction))
        try:
            interpreter = [*command["args"][:2], "--python=" + str(junction / "python.exe")]
            for expected, extra in (
                ("arguments", {"args": interpreter}),
                ("isolation", {"env": dict(command["env"], TMP=str(junction), TEMP=str(junction))}),
            ):
                with self.subTest(phase=expected):
                    result = subprocess.run(**(command | extra), capture_output=True, timeout=20)
                    self.assertNotEqual(result.returncode, 0)
                    self.assertEqual(json.loads(result.stdout)["phase"], expected)
            self.assertEqual(list(directory.iterdir()), [directory / "python.exe"])
            manifest = self.root / "components.json"
            meta = json.loads(manifest.read_text())
            manifest.write_text(json.dumps(dict(meta, wheel=junction.name)))
            result = subprocess.run(**command, capture_output=True, timeout=20)
            self.assertNotEqual(result.returncode, 0)
            self.assertEqual(json.loads(result.stdout)["phase"], "package")
            self.assertTrue(json.loads(result.stdout)["temporaryRemoved"])
        finally:
            junction.rmdir()

    def test_abrupt_loss_of_parent_releases_the_private_pipe(self):
        command = self.child_command("""
Path(__file__).with_name('waiting').touch()
if sys.stdin.buffer.read(1) == b'':
    Path(__file__).with_name('eof').touch()
""")
        with subprocess.Popen(**command, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL) as owner:
            try:
                self.wait_for_marker("waiting")
            finally:
                # Terminate only the fixture process created above, never a running desktop.
                if owner.poll() is None:
                    owner.terminate()
                owner.wait(timeout=10)
        self.wait_for_marker("eof")

    def test_cleanup_refuses_a_session_whose_ownership_marker_changed(self):
        command = self.child_command("""
root=Path(sys.argv[1])
(root/'.owner').write_text('other')
(root/'guard.txt').write_text('test fixture')
print('invalid bootstrap',flush=True)
sys.stdin.buffer.read(1)
""")
        result = subprocess.run(**command, capture_output=True, timeout=35)
        self.assertNotEqual(result.returncode,0)
        self.assertFalse(json.loads(result.stdout)["temporaryRemoved"])
        session, = self.root.glob("SCIAuto-trial-*")
        self.assertEqual((session/"guard.txt").read_text(),"test fixture")

    def test_invalid_bootstrap_is_private_and_shuts_down_only_its_child(self):
        exe = self.compile("Desktop")
        server = self.root / "trial_server.py"
        server.write_text("""
import os,sys
from pathlib import Path
root=Path(sys.argv[1])
assert sys.flags.isolated and sys.flags.dont_write_bytecode and sys.flags.no_site and sys.flags.utf8_mode
assert all(not os.environ.get(k) for k in ('ALL_PROXY','HTTP_PROXY','HTTPS_PROXY','FAKE_ACCOUNT_KEY'))
assert Path(os.environ['SCIAUTO_DESKTOP_STATE']) == root/'state'
assert root.parent == Path(__file__).parent and Path.cwd()==root
assert Path(os.environ['USERPROFILE']).is_relative_to(root)
print('http://127.0.0.1:3000/#bad_session_marker',flush=True)
sys.stdin.read()
Path(__file__).with_suffix('.done').write_text('stdin closed')
""", encoding="utf8")
        receipt = self.root / "components.json"
        env = dict(os.environ, SCIAUTO_DESKTOP_STATE=str(self.root / "untouched"),
                   HTTP_PROXY="http://example.invalid", FAKE_ACCOUNT_KEY="not-a-credential",
                   TEMP=str(self.root), TMP=str(self.root))
        for valid_hash in (False, True):
            with self.subTest(valid_hash=valid_hash):
                digest = hashlib.sha256(server.read_bytes()).hexdigest() if valid_hash else "0"*64
                receipt.write_text(json.dumps(dict(trialServerSHA256=digest)), encoding="utf8")
                result = subprocess.run([exe, "--trial-check", "--python="+sys.executable],
                                        env=env, cwd=self.root, capture_output=True,
                                        creationflags=subprocess.CREATE_NO_WINDOW, timeout=35)
                self.assertNotEqual(result.returncode, 0)
                self.assertNotIn(b"bad_session_marker", result.stdout + result.stderr)
                self.assertFalse(json.loads(result.stdout)["checked"])
                self.assertTrue(json.loads(result.stdout)["temporaryRemoved"])
                self.assertEqual(json.loads(result.stdout)["serverStopped"],valid_hash)
                self.assertEqual(server.with_suffix(".done").is_file(),valid_hash)
                self.assertFalse((self.root / "untouched").exists())
                self.assertFalse(list(self.root.glob("SCIAuto-trial-*")))
