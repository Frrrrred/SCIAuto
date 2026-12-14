"""Exercise the AppKit launcher's Python selection without executing any tools."""
import json
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase, mock
import zipfile

from release.desktop import local_setup as setup


class MacRelocation(TestCase):
    def setUp(self):
        temp = self.enterContext(TemporaryDirectory())
        self.state = Path(temp).resolve()
        self.app = self.state / "New location.app/Contents/Resources"
        self.python = self.app / "python/bin/python3"
        self.python.parent.mkdir(parents=True)
        self.python.touch()
        self.old = self.state / "Original.app/Contents/Resources/python/bin/python3"
        self.old.parent.mkdir(parents=True)
        self.old.touch()
        self.projects = self.state / "自选文库"
        wheel = self.app / "app.whl"
        with zipfile.ZipFile(wheel, "w") as pkg:
            pkg.writestr("workbench/__init__.py", "new")
        self.manifest = dict(wheel=wheel.name, wheelSHA256=setup.sha256_file(wheel),
                             applicationCommit="same", version="1.0.0")
        (self.app / "components.json").write_text(json.dumps(self.manifest))
        self.profile = self.state / "setup-profile.json"
        self.enterContext(mock.patch.object(setup.sys, "platform", "darwin"))
        self.enterContext(mock.patch.object(setup, "discover_python_interpreters",
                                            side_effect=AssertionError("Probed the host Python")))

    def previous(self, managed=True):
        root = self.state / ("venv" if managed else "external")
        exe = setup._venv_python_path(root)
        exe.parent.mkdir(parents=True)
        exe.write_text("old")
        (root / "pyvenv.cfg").write_text("original")
        profile = dict(self.manifest, managedVenv=managed, venvDir=str(root), venvPython=str(exe),
                       basePython=str(self.old), projectsDir=str(self.projects), port=56991)
        self.profile.write_text(json.dumps(profile))
        return exe

    def launch(self):
        # Inspect the durable setup immediately before the server is started.
        with mock.patch.object(setup, "stop_local_python_workbench", side_effect=InterruptedError), \
                self.assertRaises(InterruptedError):
            setup.start_local_python_workbench(self.app, self.state)
        return json.loads(self.profile.read_bytes())

    def test_move_rebinds_once_and_preserves_previous_install(self):
        old = self.previous()

        def probe(path):
            root = path.parent.parent
            base = self.old if path == old else self.python
            return dict(identity=["cpython", [3, 13], str(base), str(base.parent.parent)],
                        prefix=root, purelib=root / "lib", scripts=path.parent)

        def create(command, **kwargs):
            self.assertEqual(command[0], str(self.python))
            root = Path(command[-1])
            exe = setup._venv_python_path(root)
            exe.parent.mkdir(parents=True)
            exe.touch()
            (root / "pyvenv.cfg").touch()

        with mock.patch.object(setup, "_python_info", side_effect=probe), \
                mock.patch.object(setup.subprocess, "run", side_effect=create) as prepare:
            result = self.launch()
            self.assertEqual(result["basePython"], str(self.python))
            self.assertEqual(result["projectsDir"], str(self.projects))
            self.assertEqual(result["port"], 56991)
            self.assertNotEqual(result["venvPython"], str(old))
            self.assertEqual(old.read_text(), "old")
            self.assertEqual(result, self.launch())
            prepare.assert_called_once()

    def test_custom_venv_does_not_move(self):
        old = self.previous(managed=False)
        self.assertEqual(self.launch()["venvPython"], str(old))

    def test_managed_environment_keeps_system_python_on_other_platforms(self):
        old = self.previous()
        with mock.patch.object(setup.sys, "platform", "linux"):
            self.assertEqual(self.launch()["venvPython"], str(old))

    def test_fresh_profile_uses_app_without_scanning_host(self):
        with mock.patch.object(setup, "_prepare_venv", side_effect=InterruptedError) as prepare, \
                self.assertRaises(InterruptedError):
            setup.start_local_python_workbench(self.app, self.state)
        self.assertEqual(prepare.call_args.args[0], self.python)

    def test_missing_profile_cannot_replace_running_session(self):
        with mock.patch.object(setup, "_live_record", return_value={"pid": 1}), \
                self.assertRaisesRegex(RuntimeError, setup._STOP_BEFORE_CHANGE):
            setup.start_local_python_workbench(self.app, self.state)

    def test_unbundled_app_retains_interpreter_discovery(self):
        with mock.patch.object(setup, "discover_python_interpreters", return_value=[{"path": str(self.old)}]), \
                mock.patch.object(setup, "_prepare_venv", side_effect=InterruptedError) as prepare, \
                mock.patch.object(setup.sys, "platform", "linux"), self.assertRaises(InterruptedError):
            setup.start_local_python_workbench(self.app, self.state)
        self.assertEqual(prepare.call_args.args[0], self.old)

    def test_live_session_blocks_relocation(self):
        old = self.previous()
        with mock.patch.object(setup, "_live_record", return_value={"pid": 1}), \
                mock.patch.object(setup, "_running_url", return_value="existing"), \
                self.assertRaisesRegex(RuntimeError, setup._STOP_BEFORE_CHANGE):
            setup.start_local_python_workbench(self.app, self.state)
        self.assertEqual(json.loads(self.profile.read_bytes())["venvPython"], str(old))

    def test_host_pair_uses_app_without_scanning_host(self):
        with mock.patch.object(setup, "_host_pair_runtime", return_value=(self.app / "app.whl", "abc")), \
                mock.patch.object(setup.subprocess, "Popen", side_effect=OSError) as spawn:
            self.assertIsNone(setup.ensure_host_pair_daemon(runtime_dir=self.app, state_dir=self.state))
            self.assertEqual(Path(spawn.call_args.args[0][0]), self.python)
