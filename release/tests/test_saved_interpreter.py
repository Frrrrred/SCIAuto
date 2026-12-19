"""Offline checks for repeated setup and upgrades with saved Python choices."""
import json
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import patch

from release.desktop import local_setup as setup


class SavedInterpreter(TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(TemporaryDirectory())).resolve()
        self.state = self.root / "state"
        self.state.mkdir()
        self.profile = self.state / "setup-profile.json"
        self.base = self.root / "saved python"
        self.other = self.root / "other python"
        self.base.touch()
        self.other.touch()
        self.custom = self.root / "自选 venv"
        self.exe = setup._venv_python_path(self.custom)
        self.exe.parent.mkdir(parents=True)
        self.exe.touch()
        (self.custom / "pyvenv.cfg").touch()
        wheel = self.root / "fixture.whl"
        wheel.write_bytes(b"fixture")
        manifest = dict(wheel=wheel.name, wheelSHA256=setup.sha256_file(wheel),
                        version="1", applicationCommit="current")
        (self.root / "components.json").write_text(json.dumps(manifest), "utf-8")
        self.saved = dict(mode="local-python", basePython=str(self.base), managedVenv=False,
                          venvDir=str(self.custom), venvPython=str(self.exe), wheelSHA256="old",
                          projectsDir=str(self.root / "projects"))
        self.save()
        self.discover = self.enterContext(patch.object(setup, "discover_python_interpreters",
                                                      return_value=[{"path": str(self.other)}]))
        self.install = self.enterContext(patch.object(setup, "_install_verified_pure_wheel_into_venv"))
        self.enterContext(patch.object(setup.subprocess, "run", side_effect=AssertionError("unexpected venv creation")))
        self.info = self.enterContext(patch.object(setup, "_python_info", side_effect=self.inspect))

    def inspect(self, python):
        self.assertIn(python, (self.base, self.exe))
        return dict(identity=["cpython", [3, 12], str(self.base), str(self.root)],
                    prefix=self.custom, purelib=self.custom / "lib", scripts=self.exe.parent)

    def save(self):
        self.profile.write_text(json.dumps(self.saved), "utf-8")

    def configure(self, base=None):
        return setup.provision_local_python_env(runtime_dir=self.root, state_dir=self.state, base_python=base,
                                                projects_dir=self.root / "projects")

    def upgrade(self):
        return setup._python_profile(self.root, self.state, None)

    def test_missing_saved_base_stops_before_rediscovery_or_write(self):
        self.base.unlink()
        original = self.profile.read_bytes()
        for action in (self.configure, self.upgrade):
            with self.subTest(action=action.__name__), self.assertRaisesRegex(FileNotFoundError, "--python"):
                action()
        self.discover.assert_not_called()
        self.install.assert_not_called()
        self.assertEqual(self.profile.read_bytes(), original)

    def test_missing_saved_base_cannot_publish_desktop_only_upgrade(self):
        self.base.unlink()
        manifest = json.loads((self.root / "components.json").read_bytes())
        self.saved.update(wheelSHA256=manifest["wheelSHA256"], applicationCommit="earlier")
        self.save()
        original = self.profile.read_bytes()
        with self.assertRaisesRegex(FileNotFoundError, "--python"):
            self.upgrade()
        self.assertEqual(self.profile.read_bytes(), original)

    def test_repeat_setup_and_upgrade_reuse_validated_custom_venv(self):
        for action in (self.configure, lambda: self.configure(self.base), self.upgrade):
            self.save()
            result = action()
            for key in ("basePython", "managedVenv", "venvDir", "venvPython"):
                self.assertEqual(result[key], self.saved[key])
            self.assertEqual(self.install.call_args.args[0], self.exe)
        self.discover.assert_not_called()

    def test_invalid_saved_custom_environment_is_never_created_or_replaced(self):
        original = self.profile.read_bytes()
        self.exe.unlink()
        for action in (lambda: self.configure(self.base), self.upgrade):
            with self.assertRaisesRegex(ValueError, "自定义"):
                action()
        self.install.assert_not_called()
        self.assertFalse(self.exe.exists())
        self.assertEqual(self.profile.read_bytes(), original)

    def test_mismatched_custom_path_is_rejected_before_probing(self):
        self.saved["venvPython"] = str(self.other)
        self.save()
        with self.assertRaisesRegex(ValueError, "自定义"):
            self.configure(self.base)
        self.info.assert_not_called()
        self.install.assert_not_called()

    def test_external_packages_are_not_updated_through_a_saved_venv(self):
        self.info.side_effect = lambda python: dict(self.inspect(python), purelib=self.root / "external")
        with self.assertRaisesRegex(ValueError, "自定义"):
            self.upgrade()
        self.install.assert_not_called()

    def test_explicit_interpreter_change_does_not_target_saved_venv(self):
        self.base.unlink()
        with patch.object(setup, "_prepare_venv", side_effect=InterruptedError) as prepare, \
                self.assertRaises(InterruptedError):
            self.configure(self.other)
        prepare.assert_called_once_with(self.other, self.state, None)

    def test_legacy_profile_without_base_retains_discovery(self):
        self.profile.write_text(json.dumps(dict(venvPython=str(self.exe))), "utf-8")
        with patch.object(setup, "_prepare_venv", side_effect=InterruptedError) as prepare, \
                self.assertRaises(InterruptedError):
            self.upgrade()
        prepare.assert_called_once_with(self.other, self.state, None)
