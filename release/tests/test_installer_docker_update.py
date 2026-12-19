"""Offline Windows process test for the EXE-to-EXE Docker updater.

No real desktop, installer, Docker command, account, registry, or network. The
actual update coordinator, snapshot and event handoffs are compiled unchanged.
"""
import json
import os
from pathlib import Path
import subprocess
import tempfile
import time
import unittest
import uuid


SOURCE = Path(__file__).resolve().parents[1] / "desktop"
FIXTURE = Path(__file__).with_name("InstallerDockerFixture.cs")
OLD, NEW = "a"*40, "b"*40
TAG = "local/sciauto-workbench:1.0.0"


def image(commit):
    return "sha256:" + commit[0]*64


def compose(commit):
    return json.dumps(dict(commit=commit,volumes={"sciauto_projects":{},"sciauto_packages":{}}))


def manifest(commit):
    return json.dumps(dict(applicationCommit=commit, version="1.0.0", schemaVersion=2,
                           dockerDataCompatibility=1, platform="linux/amd64",
                           supportedModes=["local-python", "local-docker"]))


def wait_for(path):
    limit = time.monotonic() + 40
    while time.monotonic() < limit:
        # The directory entry can be visible just before MoveFile releases the handle.
        try:
            text = path.read_text(encoding="utf8")
            if text:
                return text
        except (FileNotFoundError, PermissionError):
            pass
        time.sleep(.04)
    raise AssertionError(f"fixture timed out waiting for {path.name}")


@unittest.skipUnless(os.name == "nt", "Windows installer handoff")
class DockerInstaller(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.base = Path(cls.enterClassContext(tempfile.TemporaryDirectory())).resolve()
        cls.binary = cls.base/"Fixture.exe"
        marker = cls.base/"synthetic"
        marker.write_bytes(b"fixture")
        compiler = Path(os.environ["WINDIR"])/"Microsoft.NET/Framework64/v4.0.30319/csc.exe"
        sources = ["DesktopRevision.cs", "UpdateHandoff.cs", "InstallerUpdate.cs", "InstallerDockerUpdate.cs",
                   "DockerUpdate.cs", "DockerUpdateSnapshot.cs"]
        subprocess.run([compiler, "/nologo", "/langversion:5", "/platform:x64", "/target:winexe",
                        "/reference:System.Web.Extensions.dll", "/codepage:65001",
                        f"/resource:{marker},SCIAuto.maintenance", f"/resource:{marker},SCIAuto.DockerActivity.py",
                        "/out:"+str(cls.binary), FIXTURE, *(SOURCE/file for file in sources)],
                       cwd=cls.base, check=True, timeout=60)
        cls.program = cls.binary.read_bytes()

    def exercise(self, mode, expected, *, kept=False, window=True, changed=False, drift=False):
        import _winapi
        root = self.base/("合成 安装 "+mode)
        state = root/"state"
        state.mkdir(parents=True)
        (root/"instance").write_text(uuid.uuid4().hex, encoding="ascii")
        (root/"mode").write_text(mode, encoding="ascii")
        for name, commit in (("app", OLD), ("stage", NEW)):
            install = root/name
            install.mkdir()
            (install/"components.json").write_text(manifest(commit), encoding="utf8")
            (install/"SCIAuto.exe").write_bytes(self.program+commit.encode())
        (root/"fixture.exe").write_bytes(self.program)
        profile = dict(applicationCommit=OLD, mode="local-docker", version="1.0.0", port=56543,
                       projectsDir="synthetic", mirror="official", hostPairDir="", localDistDir="", hostPython="",
                       composeFile=str(state/"compose.active.json"), imageTags={"workbench": TAG}, roles=["workbench"])
        if mode.startswith("pair-"):
            pair=state/"host-pair"
            pair.mkdir()
            (pair/"pair.json").write_bytes(b"opaque")
            (pair/"host.pem").write_bytes(b"synthetic")
            profile["hostPairDir"]=str(pair)
        initial = json.dumps(profile).encode()
        (state/"setup-profile.json").write_bytes(initial)
        (state/"compose.active.json").write_text(compose(OLD), encoding="ascii")
        (state/"restored.env").write_bytes(b"fixture-bindings")
        (root/"tag").write_text(image(OLD), encoding="ascii")
        (root/"volume").write_bytes(b"fixture-volume")
        (root/"data").write_bytes(b"must stay unchanged")
        child = root/"app/SCIAuto.exe"
        subprocess.run([child,"--fixture-handoff"], cwd=root, check=True, timeout=55)
        result = wait_for(root/"done")
        trace = (root/"trace").read_text(encoding="utf8").splitlines()
        self.assertEqual("window-ready" in trace,window,trace)
        if window:
            self.assertEqual(wait_for(root/"window-accepted"), expected)
        # Let Windows release the image mappings before TemporaryDirectory cleanup.
        for marker in root.glob("pid-*"):
            try:
                handle = _winapi.OpenProcess(0x100000, False, int(marker.name.split("-")[1]))
            except OSError as exc:
                if exc.winerror != 87:
                    raise
            else:
                try:
                    self.assertEqual(_winapi.WaitForSingleObject(handle, 10000), 0)
                finally:
                    _winapi.CloseHandle(handle)
        success=mode in ("success","post-hold-health")
        self.assertEqual(result, "0" if success else "1", trace)
        self.assertEqual(child.read_bytes(),self.program+expected.encode())
        self.assertEqual(json.loads((root/"app/components.json").read_bytes())["applicationCommit"],expected)
        live = NEW if changed else expected
        settings = (state/"setup-profile.json").read_bytes()
        self.assertEqual(json.loads(settings),{**profile,"applicationCommit":live})
        if live==OLD:
            self.assertEqual(settings,initial)
        self.assertEqual((state/"compose.active.json").read_text(),"concurrent" if drift else compose(live))
        if mode not in ("busy","raced","hold-unavailable","drift","volume-drift"):
            self.assertEqual((root/"external-volumes").read_text(),"verified")
        else:
            self.assertFalse((root/"external-volumes").exists())
        self.assertEqual(list(state.glob("update-*.json")),[])
        self.assertEqual((root/"tag").read_text(), image(live))
        self.assertEqual((root/"data").read_bytes(),b"must stay unchanged")
        self.assertEqual((root/"volume").read_bytes(),b"fixture-volume")
        self.assertEqual((state/"restored.env").read_bytes(),b"fixture-bindings")
        backups = list(state.glob("docker-update-*"))
        self.assertEqual(len(backups),int(kept),trace)
        self.assertEqual((root/"pinned").exists(),kept,trace)
        self.assertEqual((root/"notice").exists(),not success)
        if mode.startswith("pair-"):
            self.assertEqual((pair/"host.pem").read_bytes(),b"synthetic")
            if mode=="pair-rebuild":
                self.assertEqual((pair/"pair.json").read_bytes(),b"regenerated")
            else:
                self.assertFalse((pair/"pair.json").exists())
        if kept:
            backup = backups[0]
            self.assertEqual((backup/"setup-profile.json").read_bytes(),initial)
            self.assertEqual((backup/"compose.active.json").read_text(),compose(OLD))
            self.assertIn(TAG+" "+image(OLD)+" ",(backup/"images.txt").read_text())
            self.assertIn(str(backup),(root/"notice").read_text(encoding="utf8"))
            self.assertEqual((root/"pinned").read_text(),image(OLD))
        self.assertEqual(trace[:3],["handoff","pin","inspect-idle"])
        expected_probes={"busy":"probe probe", "raced":"probe hold probe probe", "hold-unavailable":"probe hold",
                         "post-hold-health":"probe hold probe probe"}
        self.assertEqual((root/"admission").read_text().strip(), expected_probes.get(mode,"probe hold probe"))
        self.assertEqual("cleanup" in trace,not kept)
        if window:
            self.assertLess(trace.index("window-ready"),trace.index("cleanup"))
        return trace

    def test_success_checks_before_releasing_the_original(self):
        self.assertEqual(self.exercise("success",NEW),[
            "handoff","pin","inspect-idle","old-stop","stage","deploy","release",
            "new-check","inspect-running","new-window","window-ready","commit","cleanup"])

    def test_health_failure_restores_image_settings_and_old_window(self):
        self.assertEqual(self.exercise("health",OLD),[
            "handoff","pin","inspect-idle","old-stop","stage","deploy","release","new-check",
            "new-stop","unwind","restore","old-check","inspect-running","old-window","window-ready","cleanup"])

    def test_rollback_regenerates_missing_pair_then_rechecks_it(self):
        trace=self.exercise("pair-rebuild",OLD)
        self.assertEqual(trace[-6:],["restore","old-check","inspect-running","old-window","window-ready","cleanup"])
        trace=self.exercise("pair-still-missing",OLD,kept=True,window=False)
        self.assertEqual(trace[-2:],["restore","old-check"])

    def test_post_hold_transient_failure_rechecks_before_stopping(self):
        trace=self.exercise("post-hold-health",NEW)
        self.assertEqual(trace[2:5],["inspect-idle","inspect-idle","old-stop"])

    def test_zero_exit_without_window_signal_is_not_success(self):
        trace=self.exercise("window",OLD)
        self.assertIn("new-window",trace)
        self.assertLess(trace.index("new-stop"),trace.index("restore"))

    def test_previous_window_failure_keeps_recovery_record(self):
        trace=self.exercise("rollback-fails",OLD,kept=True,window=False)
        self.assertEqual(trace[-3:],["old-check","inspect-running","old-window"])
        self.assertNotIn("window-ready",trace)

    def test_busy_keeps_backend_running(self):
        self.assertEqual(self.exercise("busy",OLD),[
            "handoff","pin","inspect-idle","inspect-idle","inspect-running","old-window","window-ready","cleanup"])

    def test_admission_failure_or_new_activity_prevents_stop(self):
        for mode in ("raced","hold-unavailable"):
            with self.subTest(mode=mode):
                retries=["inspect-idle"] if mode=="raced" else []
                self.assertEqual(self.exercise(mode,OLD),[
                    "handoff","pin","inspect-idle",*retries,"inspect-running","old-window","window-ready","cleanup"])

    def test_failed_candidate_stop_does_not_restore_live_configuration(self):
        trace=self.exercise("stop-fails",OLD,kept=True,window=False,changed=True)
        self.assertIn("new-stop",trace)
        self.assertNotIn("restore",trace)
        self.assertNotIn("old-check",trace)

    def test_volume_identity_change_prevents_compose_and_rollback_launch(self):
        trace=self.exercise("volume-drift",OLD,kept=True,window=False,changed=True)
        self.assertIn("new-check",trace)
        self.assertIn("new-stop",trace)
        self.assertNotIn("restore",trace)
        self.assertNotIn("old-check",trace)

    def test_old_stop_failure_does_not_undo_concurrent_edits(self):
        trace=self.exercise("drift",OLD,kept=True,window=False,drift=True)
        self.assertIn("old-stop",trace)
        self.assertNotIn("deploy",trace)
        self.assertNotIn("restore",trace)
