"""Offline checks for selecting a desktop Python without modifying another environment."""
import json
from pathlib import Path
from subprocess import CalledProcessError
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import patch

from release.desktop import local_setup as setup


class InterpreterSelection(TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(TemporaryDirectory())).resolve()
        self.state = self.root / "state"
        self.profile = self.state / "setup-profile.json"
        self.first = self.root / "Python A" / "python"
        self.second = self.root / "Python B" / "python"
        for python in (self.first, self.second):
            python.parent.mkdir()
            python.touch()
        wheel = self.root / "fixture.whl"
        wheel.write_bytes(b"test wheel")
        manifest = {"version": "1.0.0", "applicationCommit": "test", "wheel": wheel.name,
                    "wheelSHA256": setup.sha256_file(wheel)}
        (self.root / "components.json").write_text(json.dumps(manifest), "utf-8")
        self.origins = {}
        self.version = [3, 11, 0]
        self.enterContext(patch.object(setup.subprocess, "check_output", side_effect=self.inspect_python))
        self.create = self.enterContext(patch.object(setup.subprocess, "run", side_effect=self.create_venv))
        self.install = self.enterContext(patch.object(setup, "_install_verified_pure_wheel_into_venv"))

    def inspect_python(self, cmd, **kwargs):
        executable = Path(cmd[0])
        base = self.origins.get(executable, executable)
        if base is None:
            raise CalledProcessError(1, cmd)
        prefix = base.parent if base == executable else executable.parent.parent
        return json.dumps({"identity": ["cpython", self.version, str(base), str(base.parent)],
                           "prefix": str(prefix), "purelib": str(prefix / "lib"), "scripts": str(prefix / "scripts")})

    def create_venv(self, cmd, **kwargs):
        self.assertIn("--without-pip", cmd)
        self.assertNotIn("--clear", cmd)
        self.assertTrue(kwargs["check"])
        self.environment(Path(cmd[-1]), Path(cmd[0]))

    def environment(self, root, base):
        exe = setup._venv_python_path(root)
        exe.parent.mkdir(parents=True, exist_ok=True)
        exe.touch()
        (root / "pyvenv.cfg").write_text("fixture", "utf-8")
        self.origins[exe] = base
        return exe

    def configure(self, python, target=None):
        return setup.provision_local_python_env(
            runtime_dir=self.root, state_dir=self.state, projects_dir=self.root / "projects",
            base_python=python, venv_dir=target)

    def test_selected_python_creates_and_verifies_explicit_target(self):
        target = self.root / "custom path"
        target.mkdir()
        profile = self.configure(self.second, target)
        self.assertEqual(profile["basePython"], str(self.second))
        self.assertEqual(profile["venvDir"], str(target))
        self.assertFalse(profile["managedVenv"])
        self.assertEqual(self.origins[Path(profile["venvPython"])], self.second)
        self.assertEqual(self.install.call_args.args[0], Path(profile["venvPython"]))
        self.assertEqual(self.configure(self.second, target)["venvDir"], str(target))
        self.create.assert_called_once()

    def test_unusable_selection_stops_before_creating_an_environment(self):
        with self.assertRaises(FileNotFoundError):
            self.configure(self.root / "missing")
        with patch.object(setup, "discover_python_interpreters", return_value=[]), self.assertRaises(RuntimeError):
            self.configure(None)
        self.version = [3, 10, 15]
        with self.assertRaisesRegex(ValueError, "3.11"):
            self.configure(self.first)
        self.create.assert_not_called()
        self.install.assert_not_called()

    def test_default_selection_still_uses_first_discovered_python(self):
        choices = [{"path": str(self.second)}, {"path": str(self.first)}]
        with patch.object(setup, "discover_python_interpreters", return_value=choices):
            profile = self.configure(None)
        self.assertEqual(self.origins[Path(profile["venvPython"])], self.second)
        self.assertTrue(profile["managedVenv"])

    def test_switch_preserves_legacy_environment_and_reuses_each_selected_runtime(self):
        old = setup.default_venv_dir(self.state)
        old_python = self.environment(old, self.first)
        marker = old / "untouched"
        marker.write_bytes(b"keep")
        changed = self.configure(self.second)
        self.assertNotEqual(Path(changed["venvDir"]), old)
        self.assertEqual(self.origins[Path(changed["venvPython"])], self.second)
        self.assertEqual(self.configure(self.second)["venvDir"], changed["venvDir"])
        self.assertNotIn(old_python, [call.args[0] for call in self.install.call_args_list])
        self.assertEqual(self.configure(self.first)["venvDir"], str(old))
        self.create.assert_called_once()
        self.assertEqual(marker.read_bytes(), b"keep")

    def test_explicit_mismatch_or_unrelated_directory_must_not_be_overwritten(self):
        existing = self.root / "legacy"
        self.environment(existing, self.first)
        self.configure(self.first, existing)
        before = self.profile.read_bytes()
        self.install.reset_mock()
        for target in (existing, self.first.parent):
            with self.subTest(target=target), self.assertRaises(ValueError):
                self.configure(self.second, target)
        self.assertEqual(self.profile.read_bytes(), before)
        self.create.assert_not_called()
        self.install.assert_not_called()

    def test_nonfunctional_legacy_environment_is_not_repaired_in_place(self):
        old = setup.default_venv_dir(self.state)
        old_python = self.environment(old, None)
        chosen = self.configure(self.second)
        self.assertNotEqual(Path(chosen["venvDir"]), old)
        self.assertEqual(self.origins[Path(chosen["venvPython"])], self.second)
        self.assertIsNone(self.origins[old_python])

    def test_wrong_new_environment_cannot_receive_wheel_or_replace_profile(self):
        self.create.side_effect = lambda cmd, **kw: self.environment(Path(cmd[-1]), self.first)
        with self.assertRaises(RuntimeError):
            self.configure(self.second)
        self.assertFalse(self.profile.exists())
        self.install.assert_not_called()

    def test_wrong_prefix_and_external_package_paths_are_never_modified(self):
        target = self.root / "bound"
        candidate = self.environment(target, self.first)
        original = self.inspect_python

        def outside(cmd, **kw):
            payload = json.loads(original(cmd, **kw))
            if Path(cmd[0]) == candidate:
                payload[field] = str(self.root / "unrelated")
            return json.dumps(payload)

        for field in ("prefix", "purelib", "scripts"):
            with self.subTest(field=field), patch.object(setup.subprocess, "check_output", side_effect=outside), \
                 self.assertRaises(ValueError):
                self.configure(self.first, target)
        self.install.assert_not_called()

    def test_wheel_upgrade_preserves_local_python_preferences(self):
        existing = self.configure(self.first)
        existing.update(wheelSHA256="previous", custom={"theme":"dark"})
        self.profile.write_text(json.dumps(existing), "utf8")
        updated = setup._python_profile(self.root, self.state, None)
        self.assertEqual(updated["custom"],existing["custom"])
        self.assertEqual(json.loads(self.profile.read_bytes()),updated)
        self.assertNotEqual(updated["wheelSHA256"],"previous")

    def test_concurrent_configuration_change_is_not_overwritten(self):
        existing = self.configure(self.first)
        existing.update(wheelSHA256="previous")
        self.profile.write_text(json.dumps(existing),"utf8")
        edited = dict(existing,port=57400)
        self.install.side_effect = lambda *args,**kwargs: self.profile.write_text(json.dumps(edited),"utf8")
        with self.assertRaisesRegex(RuntimeError,"配置已更改"):
            setup._python_profile(self.root,self.state,None)
        self.assertEqual(json.loads(self.profile.read_bytes()),edited)

    def test_old_default_profile_with_missing_executable_can_repair_beside_it(self):
        legacy = self.configure(self.first)
        legacy.pop("managedVenv", None)
        self.profile.write_text(json.dumps(legacy), "utf-8")
        Path(legacy["venvPython"]).unlink()
        with patch.object(setup, "stop_local_python_workbench", side_effect=InterruptedError("fixture stop")), \
             patch.object(setup.subprocess, "Popen", side_effect=AssertionError("must not start server")), \
             self.assertRaisesRegex(InterruptedError, "fixture stop"):
            setup.start_local_python_workbench(self.root, self.state)
        repaired = json.loads(self.profile.read_text("utf-8"))
        self.assertNotEqual(legacy["venvDir"], repaired["venvDir"])
        self.assertEqual(self.origins[Path(repaired["venvPython"])], self.first)
        self.assertEqual(self.configure(self.first)["venvDir"], repaired["venvDir"])
