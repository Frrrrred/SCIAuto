"""Exercise uninstall requests against disposable, same-build desktop profiles."""
from contextlib import redirect_stderr, redirect_stdout
import io
import json
import os
from pathlib import Path
import sys
from unittest import mock, skipUnless

from release.tests import test_environment_recovery as recovery
from release.tests.test_upgrade_preflight import SyntheticEnvironment, inventory, setup


@skipUnless(os.name == "nt", "Windows uninstall requests")
class Reinstall(SyntheticEnvironment):
    configure = recovery.Recovery.configure
    offer = recovery.Recovery.offer

    def setUp(self):
        super().setUp()
        self.apply(new=True)
        self.saved = dict(json.loads(self.profile.read_bytes()), **self.next)
        self.saved.update(port=55533, basePython=sys.executable, managedVenv=True, customSetting="keep")
        self.profile.write_text(json.dumps(self.saved), encoding="utf8")
        self.marker = self.state / "reinstall-python.json"
        self.request = dict(schemaVersion=1, profileSHA256=setup.sha256_file(self.profile))
        self.marker.write_text(json.dumps(self.request), encoding="utf8")
        self.old_files = inventory(self.folder)
        self.enterContext(mock.patch.object(setup, "__file__", str(self.new / "local_setup.py")))

    def test_same_build_requires_confirmation_and_consumes_once(self):
        before = inventory(self.projects)
        marker = self.marker.read_bytes()
        first = self.offer()
        self.assertIn("卸载", first["message"])
        self.assertEqual(self.marker.read_bytes(), marker)
        self.assertEqual(self.offer(), first)
        args = ("--recover-environment", first["recoveryId"])
        result = self.configure(0, *args, "--port", "57777", "--projects-dir", self.home / "ignored")
        self.assertFalse(self.marker.exists())
        self.assertFalse((self.home / "ignored").exists())
        self.assertEqual(result["previousVenvDir"], str(self.folder))
        self.assertEqual(result["port"], 55533)
        self.assertEqual(result["projectsDir"], str(self.projects))
        self.assertEqual(result["customSetting"], "keep")
        self.assertEqual(Path(result["venvDir"]).parent.parent, self.state)
        self.assertTrue(Path(result["venvPython"]).is_file())
        self.assertEqual(setup._python_profile(self.new, self.state, None), result)
        self.configure(1, *args)
        self.assertEqual(json.loads(self.profile.read_bytes()), result)
        self.assertEqual(inventory(self.projects), before)

    def test_start_and_reconnect_do_not_launch_or_consume(self):
        args = ["local_setup.py", "start-python", "--runtime", str(self.new), "--state", str(self.state)]
        output, errors = io.StringIO(), io.StringIO()
        with mock.patch.object(setup, "_launch_local_python_workbench", side_effect=AssertionError("launch")), \
                mock.patch.object(sys, "argv", args), redirect_stdout(output), redirect_stderr(errors):
            self.assertEqual(setup._cli(), 1)
            self.assertIn("重新配置环境", errors.getvalue())
            self.assertNotIn("Traceback", errors.getvalue())
            self.assertFalse(output.getvalue())
            with self.assertRaisesRegex(setup.EnvironmentConflict, "重新配置环境"):
                setup.start_local_python_workbench(self.new, self.state)
            record = self.state / "local-server.json"
            record.write_bytes(b"{}")
            with mock.patch.object(setup, "_recovery_record_matches", return_value=True), \
                    mock.patch.object(setup, "_is_port_reachable", return_value=False), \
                    self.assertRaisesRegex(RuntimeError, "重新配置环境"):
                setup.recover_local_python_workbench(self.new, self.state, setup.sha256_file(self.profile),
                                                    setup.sha256_file(record))
        self.assertTrue(self.marker.exists())
        self.assertEqual(inventory(self.folder), self.old_files)

    def test_recovery_space_is_checked_for_a_healthy_previous_environment(self):
        with mock.patch("shutil.disk_usage", return_value=mock.Mock(free=8 << 20)), \
                mock.patch.object(setup, "_prepare_venv", side_effect=AssertionError("changed environment")), \
                self.assertRaisesRegex(RuntimeError, "disk_space"):
            setup.provision_local_python_env(runtime_dir=self.new, state_dir=self.state)
        self.assertTrue(self.marker.exists())
        self.assertEqual(json.loads(self.profile.read_bytes()), self.saved)

    def test_tasks_and_package_failure_block_even_with_consent(self):
        args = ("--recover-environment", self.offer()["recoveryId"])
        self.sql("INSERT INTO jobs VALUES('running')")
        self.assertIn("active_tasks", self.configure(1, *args))
        self.sql("UPDATE jobs SET status='complete'")
        (self.new / self.next["wheel"]).write_bytes(b"changed")
        self.assertIn("candidate_integrity", self.configure(1, *args))
        self.assertFalse(list(self.state.glob("python-recovered-*")))
        self.assertTrue(self.marker.exists())

    def test_conflict_is_allowed_but_a_replaced_request_needs_fresh_consent(self):
        (self.lib / "frontend/custom.py").write_bytes(b"keep original changes")
        self.old_files = inventory(self.folder)
        offered = self.offer()
        other = self.state / "other"
        other.write_bytes(self.marker.read_bytes())
        other.replace(self.marker)
        self.configure(1, "--recover-environment", offered["recoveryId"])
        updated = self.offer()
        self.assertNotEqual(updated["recoveryId"], offered["recoveryId"])
        result = self.configure(0, "--recover-environment", updated["recoveryId"])
        self.assertEqual(result["previousVenvDir"], str(self.folder))
        self.assertFalse(self.marker.exists())

    def test_invalid_requests_and_raw_profile_edits_do_not_touch_any_environment(self):
        ok = self.marker.read_bytes()
        self.marker.write_bytes(ok.ljust(2048))
        self.assertIsNotNone(setup._reinstall_request(self.state, self.saved))
        for data in (b"{", b"{}", b"[]", ok.ljust(2049), b"\xef\xbb\xbf" + ok,
                     ok.replace(b'"schemaVersion": 1', b'"schemaVersion": 2'),
                     ok.replace(b'"schemaVersion": 1', b'"schemaVersion": true'),
                     ok[:-1] + b', "schemaVersion": 1}', ok[:-1] + b', "target": "elsewhere"}'):
            with self.subTest(length=len(data)):
                self.marker.write_bytes(data)
                with mock.patch.object(setup, "_prepare_venv", side_effect=AssertionError("prepared")), \
                        self.assertRaisesRegex(RuntimeError, "reinstall-python.json"):
                    setup.provision_local_python_env(runtime_dir=self.new, state_dir=self.state)
                self.assertEqual(self.marker.read_bytes(), data)
        self.marker.write_bytes(ok)
        token = self.offer()["recoveryId"]
        original = self.profile.read_bytes()
        self.profile.write_bytes(original + b"\n")
        self.assertIn("reinstall-python.json", self.configure(1, "--recover-environment", token))
        self.assertEqual(self.marker.read_bytes(), ok)
        self.profile.write_bytes(original)
        os.link(self.marker, self.state / "linked")
        self.assertIn("reinstall-python.json", self.configure(1, "--recover-environment", token))

    def test_request_cannot_apply_to_other_modes_or_an_absent_profile(self):
        self.profile.write_bytes(b'{"mode":"local-docker"}')
        self.request["profileSHA256"] = setup.sha256_file(self.profile)
        self.marker.write_text(json.dumps(self.request), encoding="utf8")
        with self.assertRaisesRegex(RuntimeError, "reinstall-python.json"):
            setup._reinstall_request(self.state, {"mode": "local-docker"})
        self.profile.rename(self.state / "moved")
        self.assertIn("reinstall-python.json", self.configure(1))
        self.assertFalse(self.profile.exists())
        self.assertTrue(self.marker.exists())

    def test_missing_preflight_and_withdrawn_request_cannot_bypass_checks(self):
        token = self.offer()["recoveryId"]
        helper = self.new / "upgrade_preflight.py"
        helper.rename(self.new / "withheld")
        self.assertIn("preflight_integrity", self.configure(1, "--recover-environment", token))
        self.marker.rename(self.state / "withdrawn")
        self.assertIn("升级条件", self.configure(1, "--recover-environment", token))
        self.assertFalse(list(self.state.glob("python-recovered-*")))

    def test_docker_cannot_overwrite_a_pending_python_reinstall(self):
        profile = self.profile.read_bytes()
        with mock.patch.object(setup, "_docker_mounts", side_effect=AssertionError("daemon")), \
                self.assertRaisesRegex(RuntimeError, "本机 Python.*移出 reinstall-python.json"):
            setup.provision_local_docker_env(runtime_dir=self.new, state_dir=self.state)
        self.assertEqual(self.profile.read_bytes(), profile)
        self.assertTrue(self.marker.is_file())
        self.assertFalse((self.state / "compose.active.json").exists())

    def test_request_arriving_during_docker_configuration_rolls_back_compose(self):
        prior = self.profile.read_bytes()
        pending = self.marker.rename(self.state / "pending")
        original = setup._write_if_changed
        compose = self.state / "compose.active.json"

        def issue_request(path, *args, **kwargs):
            result = original(path, *args, **kwargs)
            if path == compose:
                pending.rename(self.marker)
            return result

        with mock.patch.object(setup, "_write_if_changed", issue_request), \
                self.assertRaisesRegex(RuntimeError, "本机 Python.*移出 reinstall-python.json"):
            setup.provision_local_docker_env(runtime_dir=self.new, state_dir=self.state, build_now=False)
        self.assertEqual(self.profile.read_bytes(), prior)
        self.assertTrue(self.marker.is_file())
        self.assertFalse(compose.exists())

    def test_incomplete_or_changed_preflight_receipt_rejects_confirmed_switch(self):
        token = self.offer()["recoveryId"]
        permit = dict(blockers=[], ok=True, checks={}, candidate={})
        with mock.patch.object(setup, "_run_preflight", return_value=permit):
            with self.assertRaisesRegex(RuntimeError, "磁盘"):
                setup.provision_local_python_env(runtime_dir=self.new, state_dir=self.state, recovery_id=token)
            permit["checks"]["recoveryDisk"] = {"sufficient": True}
            with self.assertRaisesRegex(RuntimeError, "安装包"):
                setup.provision_local_python_env(runtime_dir=self.new, state_dir=self.state, recovery_id=token)
        self.assertTrue(self.marker.is_file())
        self.assertFalse(list(self.state.glob("python-recovered-*")))
        result = setup.provision_local_python_env(runtime_dir=self.new, state_dir=self.state, recovery_id=token)
        self.assertEqual(result, json.loads(self.profile.read_bytes()))
        self.assertFalse(self.marker.exists())

    def test_cleanup_never_removes_a_different_request_or_replays_after_publication(self):
        token = self.offer()["recoveryId"]
        original = setup._write_if_changed

        def during_publish(path, *args, **kwargs):
            value = original(path, *args, **kwargs)
            if path == self.profile:
                other = self.state / "next"
                other.write_bytes(self.marker.read_bytes())
                other.replace(self.marker)
            return value

        with mock.patch.object(setup, "_write_if_changed", during_publish), \
                self.assertRaisesRegex(RuntimeError, "新环境已切换"):
            setup.provision_local_python_env(runtime_dir=self.new, state_dir=self.state, recovery_id=token)
        self.assertTrue(self.marker.exists())
        published = self.profile.read_bytes()
        self.assertNotEqual(json.loads(published)["venvDir"], str(self.folder))
        self.assertIn("reinstall-python.json", self.configure(1, "--recover-environment", token))
        self.assertEqual(self.profile.read_bytes(), published)

    def test_change_during_install_aborts_switch_and_keeps_pending_request(self):
        token = self.offer()["recoveryId"]
        original = setup._install_verified_pure_wheel_into_venv

        def replaced(*args, **kwargs):
            receipt = original(*args, **kwargs)
            self.marker.write_bytes(b"changed while installing")
            return receipt

        with mock.patch.object(setup, "_install_verified_pure_wheel_into_venv", replaced), \
                self.assertRaises(RuntimeError):
            setup.provision_local_python_env(runtime_dir=self.new, state_dir=self.state,
                                             base_python=Path(sys.executable), recovery_id=token)
        self.assertEqual(self.marker.read_bytes(), b"changed while installing")
        self.assertEqual(inventory(self.folder), self.old_files)
        self.assertEqual(json.loads(self.profile.read_bytes()), self.saved)
