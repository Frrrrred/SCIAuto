"""Real desktop configure protocol, with a disposable old profile and local wheel."""
import json
import os
from pathlib import Path
import subprocess
import sys
from unittest import mock, skipUnless

from release.tests.test_upgrade_preflight import SyntheticEnvironment, inventory, setup


@skipUnless(os.name == "nt", "Windows desktop upgrade")
class Recovery(SyntheticEnvironment):
    def setUp(self):
        super().setUp()
        self.apply()
        (self.lib / "frontend/custom.py").write_bytes(b"preserve me")
        self.old_files = inventory(self.folder)
        self.saved = dict(json.loads(self.profile.read_bytes()), port=55533,
                          basePython=sys.executable, managedVenv=True)
        self.profile.write_text(json.dumps(self.saved))

    def configure(self, expected, *options):
        result = subprocess.run([sys.executable, "-IB", "-X", "utf8", self.new / "local_setup.py",
                                 "configure", "--runtime", self.new, "--state", self.state,
                                 "--mode", "local-python", "--python", sys.executable, *options],
                                capture_output=True, timeout=60, encoding="utf8")
        self.assertEqual(inventory(self.folder), self.old_files)
        self.assertEqual(result.returncode, expected, result.stderr[-500:])
        self.assertNotIn("Traceback", result.stderr)
        if expected == 1:
            self.assertFalse(result.stdout)
            return result.stderr
        self.assertFalse(result.stderr)
        return json.loads(result.stdout)

    def offer(self):
        result = self.configure(23)
        self.assertEqual(set(result), {"error", "message", "recoveryId"})
        self.assertEqual(result["error"], "environment_conflict")
        self.assertRegex(result["recoveryId"], "^[a-f0-9]{64}$")
        self.assertEqual(self.saved, json.loads(self.profile.read_bytes()))
        self.assertFalse(list(self.state.glob("python-recovered-*")))
        return result

    def test_consent_only_switches_to_verified_new_environment_and_survives_restart(self):
        before = inventory(self.projects)
        prompt = self.offer()
        self.assertIn("组件", prompt["message"])
        confirmed = ("--recover-environment", prompt["recoveryId"])
        result = self.configure(0, *confirmed)
        root = Path(result["venvDir"])
        self.assertEqual(root.parent.parent, self.state)
        self.assertTrue((root / "Scripts/python.exe").is_file())
        self.assertEqual((root / "Lib/site-packages/frontend/main.py").read_bytes(), b"v2")
        self.assertFalse((root / "Lib/site-packages/frontend/custom.py").exists())
        self.assertEqual(result["previousVenvDir"], str(self.folder))
        self.assertEqual(result["port"], 55533)
        self.assertEqual(result["projectsDir"], str(self.projects))
        self.assertEqual(result, setup._python_profile(self.new, self.state, None))
        self.configure(1, *confirmed)
        self.assertEqual(result, json.loads(self.profile.read_bytes()))
        self.assertEqual(inventory(self.projects), before)

    def test_docker_round_trip_does_not_fall_back_to_the_old_default(self):
        recovered = self.configure(0, "--recover-environment", self.offer()["recoveryId"])
        other = setup._configured_profile(recovered, "local-docker", self.next, 55533, self.projects)
        self.profile.write_text(json.dumps(other))
        result = self.configure(0, "--port", "55533", "--projects-dir", self.projects)
        self.assertEqual(result["venvDir"], recovered["venvDir"])

    def test_approval_is_bound_to_the_profile_and_cannot_skip_other_blocks(self):
        token = self.offer()["recoveryId"]
        self.configure(1, "--recover-environment", "e" * 64)
        self.profile.write_text(json.dumps(dict(self.saved, port=57654)))
        self.configure(1, "--recover-environment", token)
        token = self.configure(23)["recoveryId"]
        self.sql("INSERT INTO jobs VALUES('running')")
        self.assertIn("active_tasks", self.configure(1, "--recover-environment", token))
        self.assertFalse(list(self.state.glob("python-recovered-*")))

    def test_missing_old_launcher_gets_specific_explanation(self):
        self.python.unlink()
        self.old_files = inventory(self.folder)
        self.assertIn("解释器", self.offer()["message"])

    def test_no_space_for_new_venv(self):
        with mock.patch.object(setup, "__file__", str(self.new / "local_setup.py")), \
             mock.patch("shutil.disk_usage", return_value=mock.Mock(free=0)), \
             self.assertRaisesRegex(RuntimeError, "disk_space"):
            setup.provision_local_python_env(runtime_dir=self.new, state_dir=self.state)

    def test_post_install_corruption_prevents_switch(self):
        self.assert_rejected_after_install(lambda dest: (dest / "frontend/main.py").write_bytes(b"changed"))

    def test_incomplete_launchers_prevent_switch(self):
        self.assert_rejected_after_install(lambda dest: (dest.parents[1] / "Scripts/sciauto-cli.cmd").unlink())

    def test_new_task_at_switch_prevents_switch(self):
        self.assert_rejected_after_install(lambda dest: self.sql("INSERT INTO jobs VALUES('queued')"))

    def assert_rejected_after_install(self, change):
        token = self.offer()["recoveryId"]
        install = setup._install_verified_pure_wheel_into_venv
        def modified(*args, **kwargs):
            result = install(*args, **kwargs)
            change(args[2])
            return result
        with mock.patch.object(setup, "__file__", str(self.new / "local_setup.py")), \
             mock.patch.object(setup, "_install_verified_pure_wheel_into_venv", modified), \
             self.assertRaises((ValueError, RuntimeError)):
            setup.provision_local_python_env(runtime_dir=self.new, state_dir=self.state,
                                             base_python=Path(sys.executable), recovery_id=token)
        self.assertEqual(inventory(self.folder), self.old_files)
        self.assertEqual(json.loads(self.profile.read_bytes()), self.saved)
