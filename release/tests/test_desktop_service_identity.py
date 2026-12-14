"""Exercise startup and stop decisions with no real server, installs or termination."""
import json
import os
from contextlib import nullcontext
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
from unittest import TestCase, skipUnless
from unittest.mock import patch

from release.desktop import local_setup as setup


class ProcessIdentity(TestCase):
    def test_data_paths_keep_existing_case_and_separate_venv_override(self):
        root = Path.home()
        for platform, app, projects in [("win32", root / "SCIAuto", root / "SCIAuto"),
                                        ("linux", root / "sciauto", root / "SCIAuto"),
                                        ("darwin", root / "Library/Application Support/SCIAuto",
                                         root / "Library/Application Support/SCIAuto")]:
            system = SimpleNamespace(name="nt" if platform == "win32" else "posix",
                                     environ=dict(LOCALAPPDATA=str(root), XDG_DATA_HOME=str(root)))
            with patch.object(setup, "os", system), patch.object(setup.sys, "platform", platform):
                self.assertEqual(setup.default_venv_dir(), app / "venv")
                expected = "custom/state/venv" if platform == "darwin" else "custom/venv"
                self.assertEqual(setup.default_venv_dir(root / "custom/state"), root / expected)
                self.assertEqual(setup.default_projects_dir(), projects / "projects")

    def test_current_process_has_stable_birth_time(self):
        with setup._process_instance(os.getpid()) as first, setup._process_instance(os.getpid()) as second:
            self.assertTrue(first)
            self.assertEqual(first, second)


class ServiceIdentity(TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(TemporaryDirectory())).resolve()
        self.profile = self.root / "setup-profile.json"
        self.manifest = self.root / "components.json"
        self.record = self.root / "local-server.json"
        self.url = self.root / "browser-url"
        self.address = "http://127.0.0.1:56543/#fixture"
        self.python = self.root / "python"
        self.python.touch()
        self.config = dict(venvPython=str(self.python), projectsDir=str(self.root / "projects"),
                           port=56543, wheelSHA256="first")
        self.profile.write_text(json.dumps(self.config), "utf8")
        self.manifest.write_text(json.dumps({"wheelSHA256": "first"}), "utf8")
        self.enterContext(patch.dict(os.environ, SCIAUTO_WEB_PORT="", SCIAUTO_DIST_DIR="fixture"))
        self.popen = self.enterContext(patch.object(setup.subprocess, "Popen", side_effect=self.launch))
        self.started = "test-process"
        self.identity = self.enterContext(patch.object(setup, "_process_instance",
                                                      side_effect=lambda pid: nullcontext(self.started)))
        self.run = self.enterContext(patch.object(setup.subprocess, "run", side_effect=self.exit))
        self.signal = self.enterContext(patch.object(setup.os, "kill", side_effect=self.exit))
        self.enterContext(patch.object(setup, "_is_port_reachable", return_value=True))
        self.provision = setup.provision_local_python_env
        self.install = self.enterContext(patch.object(setup, "provision_local_python_env",
                                                      side_effect=AssertionError("live environment modified")))

    def launch(self, *args, **kwargs):
        self.url.write_text(self.address, "utf8")
        return type("FakeProcess", (), {"pid": 43210, "poll": lambda self: None})()

    def exit(self, *args, **kwargs):
        self.started = None

    def start(self):
        return setup.start_local_python_workbench(self.root, self.root)

    def recovery_fixture(self):
        self.wheel = self.root / "runtime.whl"
        self.wheel.write_bytes(b"unchanged")
        self.config.update(mode="local-python", applicationCommit="fixture",
                           wheelSHA256=setup.sha256_file(self.wheel))
        self.profile.write_text(json.dumps(self.config), "utf8")
        self.manifest.write_text(json.dumps(dict(self.config, wheel=self.wheel.name)), "utf8")
        self.start()
        hashes = setup.sha256_file(self.profile), setup.sha256_file(self.record)
        self.started = None
        self.port = self.enterContext(patch.object(setup, "_is_port_reachable", return_value=False))
        return lambda: setup.recover_local_python_workbench(self.root, self.root, *hashes)

    def test_recover_crash_reuses_environment_and_discards_old_bootstrap(self):
        recover = self.recovery_fixture()
        self.address = "http://127.0.0.1:56543/#new"
        def crash_restart(*args, **kwargs):
            self.assertFalse(self.url.exists())
            self.started = "recovered"
            return self.launch(*args, **kwargs)
        self.popen.side_effect = crash_restart
        self.assertEqual(recover(), self.address)
        self.assertEqual(json.loads(self.record.read_bytes())["started"], "recovered")
        self.assertEqual(self.popen.call_count, 2)
        self.install.assert_not_called()

    def test_recovery_aborts_after_explicit_stop_or_ownership_change(self):
        recover = self.recovery_fixture()
        for file in (self.profile, self.record, self.wheel, self.python):
            with self.subTest(file=file.name), self.assertRaises(RuntimeError):
                saved = file.read_bytes()
                file.unlink()
                try:
                    recover()
                finally:
                    file.write_bytes(saved)
        for stamp, occupied in [(None, True), ("test-process", False), ("foreign", False)]:
            self.started, self.port.return_value = stamp, occupied
            with self.subTest(stamp=stamp), self.assertRaises(RuntimeError):
                recover()
        self.started = None
        self.profile.write_bytes(self.profile.read_bytes() + b"\n")
        with self.assertRaises(RuntimeError):
            recover()
        self.profile.write_bytes(self.profile.read_bytes().rstrip())
        setup.stop_local_python_workbench(self.root)
        with self.assertRaises(RuntimeError):
            recover()
        self.assertEqual(self.popen.call_count, 1)
        self.install.assert_not_called()
        self.signal.assert_not_called()
        self.run.assert_not_called()

    def test_failed_restart_preserves_only_the_unchanged_crash_record_for_retry(self):
        recover = self.recovery_fixture()
        original = self.record.read_bytes()
        def fail_to_start(*args, **kwargs):
            self.started = "failed-restart"
            def exited():
                self.started = None
                return 3
            return SimpleNamespace(pid=43211, poll=exited, returncode=3)
        self.popen.side_effect = fail_to_start
        for attempt in (1, 2):
            with self.assertRaisesRegex(RuntimeError, "code=3"):
                recover()
            self.assertEqual(self.record.read_bytes(), original)
            self.assertEqual(self.popen.call_count, 1 + attempt)

    def test_recovery_rejects_changed_runtime_or_port(self):
        recover = self.recovery_fixture()
        original = self.manifest.read_bytes()
        for key in ("wheelSHA256", "wheel", "applicationCommit"):
            self.manifest.write_text(json.dumps(dict(json.loads(original), **{key: "changed"})), "utf8")
            with self.subTest(key=key), self.assertRaises(RuntimeError):
                recover()
        self.manifest.write_bytes(original)
        with patch.dict(os.environ, SCIAUTO_WEB_PORT="55555"), self.assertRaises(RuntimeError):
            recover()
        self.wheel.write_bytes(b"changed")
        with self.assertRaises(RuntimeError):
            recover()
        self.assertEqual(self.popen.call_count, 1)

    @skipUnless(os.name == "nt", "Windows service lock")
    def test_stop_and_start_cannot_enter_one_anothers_critical_section(self):
        with setup._local_service_lock(self.root):
            with patch.object(setup.time, "monotonic", side_effect=[0, 46]), self.assertRaises(RuntimeError):
                with setup._local_service_lock(self.root):
                    self.fail("Second launcher acquired an active lock")
        with setup._local_service_lock(self.root):
            self.assertTrue(self.profile.is_file())

    def test_desktop_only_upgrade_preserves_the_existing_interpreter_and_configuration(self):
        wheel = self.root / "runtime.whl"
        wheel.write_bytes(b"unchanged")
        self.config.update(applicationCommit="old", version="1.0", custom="preserve",
                           configuredAt="original", wheelSHA256=setup.sha256_file(wheel))
        self.profile.write_text(json.dumps(self.config), "utf8")
        manifest = dict(applicationCommit="new", version="1.1", wheel=wheel.name,
                        wheelSHA256=self.config["wheelSHA256"])
        self.manifest.write_text(json.dumps(manifest), "utf8")
        wheel.write_bytes(b"corrupt")
        with self.assertRaisesRegex(ValueError, "校验"):
            self.start()
        self.assertEqual(json.loads(self.profile.read_bytes()), self.config)
        self.popen.assert_not_called()
        wheel.write_bytes(b"unchanged")
        self.assertEqual(self.start(), self.address)
        self.assertEqual(json.loads(self.profile.read_bytes()),
                         dict(self.config, applicationCommit="new", version="1.1"))
        with patch.object(setup, "_write_if_changed") as writer:
            self.assertEqual(self.start(), self.address)
            writer.assert_not_called()
        self.install.assert_not_called()
        self.assertEqual(self.popen.call_count, 1)

    def test_reuse_only_the_same_service_and_configuration(self):
        self.assertEqual(self.start(), self.address)
        self.assertEqual(self.start(), self.address)
        self.assertEqual(self.popen.call_count, 1)
        for key in ("projectsDir", "venvPython", "wheelSHA256", "port"):
            with self.subTest(key=key):
                changed = dict(self.config)
                changed[key] = 57543 if key == "port" else str(self.root / "other")
                self.profile.write_text(json.dumps(changed), "utf8")
                with self.assertRaisesRegex(RuntimeError, "停止服务"):
                    self.start()
        self.assertEqual(self.popen.call_count, 1)
        self.install.assert_not_called()
        self.signal.assert_not_called()
        self.run.assert_not_called()

    def test_update_cannot_replace_wheel_in_a_running_service(self):
        self.start()
        self.manifest.write_text(json.dumps({"wheelSHA256": "second"}), "utf8")
        with self.assertRaisesRegex(RuntimeError, "停止服务"):
            self.start()
        self.install.assert_not_called()

    def test_no_reuse_of_stale_or_incomplete_launch_urls(self):
        self.start()
        for url in ("http://127.0.0.1:56544/#fixture", "https://127.0.0.1:56543/#fixture",
                    "http://127.0.0.1:56543/", "http://other.test:56543/#fixture"):
            with self.subTest(url=url), self.assertRaisesRegex(RuntimeError, "尚未就绪"):
                self.url.write_text(url, "utf8")
                self.start()
        self.url.write_text(self.address, "utf8")
        with patch.object(setup, "_is_port_reachable", return_value=False), self.assertRaisesRegex(RuntimeError, "尚未就绪"):
            self.start()
        self.assertEqual(self.popen.call_count, 1)
        self.run.assert_not_called()
        self.signal.assert_not_called()

    def test_live_configuration_cannot_be_replaced_directly(self):
        self.start()
        with self.assertRaisesRegex(RuntimeError, "停止服务"):
            self.provision(runtime_dir=self.root, state_dir=self.root)

    def test_unverifiable_live_record_is_neither_reused_nor_terminated(self):
        self.url.write_text(self.address, "utf8")
        for file, stop in [(self.record, setup.stop_local_python_workbench),
                           (self.root / "host-pair-daemon.json", setup.stop_host_pair_daemon)]:
            for stamp in (None, "another-process"):
                with self.subTest(name=file.name, stamp=stamp):
                    data = {"pid": 43210, "port": 56543}
                    if stamp:
                        data["started"] = stamp
                    file.write_text(json.dumps(data), "utf8")
                    if file == self.record:
                        with self.assertRaisesRegex(RuntimeError, "身份"):
                            self.start()
                    with self.assertRaisesRegex(RuntimeError, "身份"):
                        stop(self.root)
                    self.assertTrue(file.exists())
        self.assertTrue(self.url.exists())
        self.popen.assert_not_called()
        self.run.assert_not_called()
        self.signal.assert_not_called()

    def test_identity_is_checked_again_at_stop(self):
        self.start()
        self.identity.side_effect = [nullcontext(self.started), nullcontext("different-process")]
        with self.assertRaisesRegex(RuntimeError, "身份"):
            setup.stop_local_python_workbench(self.root)
        self.run.assert_not_called()
        self.signal.assert_not_called()
        self.assertTrue(self.record.exists())

    def test_explicit_stop_only_clears_record_after_verified_exit(self):
        self.start()
        with patch.object(setup.time, "sleep"):
            self.run.side_effect = self.signal.side_effect = None
            with self.assertRaisesRegex(RuntimeError, "仍在运行"):
                setup.stop_local_python_workbench(self.root)
        self.assertTrue(self.record.exists())
        self.assertTrue(self.url.exists())
        self.run.side_effect = self.signal.side_effect = self.exit
        setup.stop_local_python_workbench(self.root)
        self.assertFalse(self.record.exists())
        self.assertFalse(self.url.exists())
