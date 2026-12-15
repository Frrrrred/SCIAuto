import json
import os
from pathlib import Path
import subprocess
from tempfile import TemporaryDirectory
from unittest import TestCase, mock
import zipfile

from docker import sandbox_runner
from release.desktop import local_setup


class RuntimeUpdate(TestCase):
    def setUp(self):
        self.home = Path(self.enterContext(TemporaryDirectory()))
        self.packages = self.home / "site-packages"
        self.bin = self.home / "bin"
        self.wheel = self.home / "test.whl"

    def install(self, files):
        with zipfile.ZipFile(self.wheel, "w") as wheel:
            for name, content in files.items():
                wheel.writestr(name, content)
        local_setup._install_verified_pure_wheel_into_venv(
            self.bin / "python", self.wheel, self.packages, self.bin)

    def test_keep_unchanged_files_repair_drift_and_retire_old_entries(self):
        source = {"frontend/ui.js": "one", "workbench/old.py": "gone",
                  "workbench/core.py": "same", "sciauto-1.dist-info/METADATA": "v1"}
        self.install(source)
        stable = self.packages / "frontend/ui.js"
        core = self.packages / "workbench/core.py"
        core.write_text("edit")
        other = self.packages / "external.py"
        other.write_text("keep")
        os.utime(stable, (1000000000, 1000000000))
        self.install({"frontend/ui.js": "one", "workbench/core.py": "same",
                      "sciauto-2.dist-info/METADATA": "v2"})
        self.assertEqual(stable.stat().st_mtime, 1000000000)
        self.assertEqual(core.read_text(), "same")
        self.assertEqual(other.read_text(), "keep")
        self.assertFalse((self.packages / "workbench/old.py").exists())
        self.assertFalse((self.packages / "sciauto-1.dist-info").exists())

    def fail_replace(self, target):
        replace = os.replace

        def locked(source, destination):
            if Path(destination) == target:
                raise PermissionError("busy")
            return replace(source, destination)

        return mock.patch.object(local_setup.os, "replace", side_effect=locked)

    def test_later_locked_module_restores_earlier_replacements_and_new_files(self):
        self.install({"workbench/core.py":"old", "frontend/ui.js":"first"})
        with self.fail_replace(self.packages/"frontend/ui.js"), self.assertRaises(PermissionError):
            self.install({"workbench/core.py":"next", "frontend/new.py":"added", "frontend/ui.js":"next"})
        self.assertEqual((self.packages/"workbench/core.py").read_text(), "old")
        self.assertFalse((self.packages/"frontend/new.py").exists())
        self.assertEqual((self.packages/"frontend/ui.js").read_text(), "first")

    def test_concurrent_release_owns_the_new_files_even_if_content_was_reused(self):
        self.install({"workbench/core.py":"v1", "workbench/retired.py":"v1"})
        profile = self.home / "setup-profile.json"
        base = self.home / "fixture"
        base.touch()
        previous = dict(version="1", wheelSHA256="v1", mode="local-python", basePython=str(base))
        profile.write_text(json.dumps(previous))
        with zipfile.ZipFile(self.wheel, "w") as wheel:
            wheel.writestr("workbench/core.py", "v2")
            wheel.writestr("frontend/new.py", "shared")
        manifest = dict(wheel=self.wheel.name, wheelSHA256=local_setup.sha256_file(self.wheel),
                        applicationCommit="v2", version="2")
        (self.home / "components.json").write_text(json.dumps(manifest))
        install = local_setup._install_verified_pure_wheel_into_venv
        published = dict(previous,version="3",wheelSHA256="v3")

        def competing_installer(*args, **kwargs):
            install(*args, **kwargs)
            if "rollback" in kwargs:
                self.assertEqual((self.packages/"workbench/core.py").read_text(),"v2")
                self.install({"workbench/core.py":"v3","frontend/new.py":"shared"})
                profile.write_text(json.dumps(published))

        with mock.patch.object(local_setup, "_prepare_venv", return_value=(self.home,self.packages,self.bin)), \
             mock.patch.object(local_setup, "_install_verified_pure_wheel_into_venv", side_effect=competing_installer), \
             self.assertRaisesRegex(RuntimeError,"配置已更改"):
            local_setup._python_profile(self.home, self.home, None)
        self.assertEqual(json.loads(profile.read_bytes()), published)
        self.assertEqual((self.packages/"workbench/core.py").read_text(),"v3")
        self.assertEqual((self.packages/"frontend/new.py").read_text(),"shared")
        self.assertFalse((self.packages/"workbench/retired.py").exists())

    def test_rollback_skips_files_replaced_by_another_writer_before_failure(self):
        self.install({"workbench/core.py":"v1", "workbench/safe.py":"v1"})

        def replace_then_fail(*args):
            (self.packages/"workbench/core.py").write_text("external")
            (self.packages/"frontend/new.py").write_text("external")
            raise PermissionError("busy")

        with mock.patch.object(local_setup, "_write_entry_points", side_effect=replace_then_fail), \
             self.assertRaisesRegex(PermissionError,"busy"):
            self.install({"workbench/core.py":"v2","workbench/safe.py":"v2","frontend/new.py":"new"})
        self.assertEqual((self.packages/"workbench/core.py").read_text(),"external")
        self.assertEqual((self.packages/"frontend/new.py").read_text(),"external")
        self.assertEqual((self.packages/"workbench/safe.py").read_text(),"v1")

    def test_rollback_does_not_recreate_moved_files_or_replace_an_identical_new_owner(self):
        self.install({"workbench/owned.py":"v1", "workbench/moved.py":"v1"})
        owned = self.packages / "workbench/owned.py"
        moved = self.packages / "workbench/moved.py"

        def move_then_fail(*args):
            owned.rename(self.home/"original")
            owned.write_bytes(b"v2")
            moved.rename(self.home/"saved")
            raise PermissionError("busy")

        with mock.patch.object(local_setup, "_write_entry_points", side_effect=move_then_fail), \
             self.assertRaisesRegex(PermissionError,"busy"):
            self.install({"workbench/owned.py":"v2", "workbench/moved.py":"v2"})
        self.assertEqual(owned.read_bytes(), b"v2")
        self.assertFalse(moved.exists())
        self.assertEqual((self.home/"saved").read_bytes(), b"v2")

    def test_configure_waits_for_the_startup_lock(self):
        args = ["local_setup.py","configure","--mode","local-python","--state",str(self.home),
                "--runtime",str(self.home)]
        with local_setup._local_service_lock(self.home), mock.patch.object(local_setup.sys,"argv",args), \
             mock.patch.object(local_setup.time,"monotonic",side_effect=[0,46]), \
             mock.patch.object(local_setup,"provision_local_python_env",return_value={}) as configure, \
             self.assertRaisesRegex(RuntimeError,"稍后再试"):
            local_setup._cli()
        configure.assert_not_called()

    def test_failed_profile_publication_restores_previous_release(self):
        self.install({"workbench/core.py":"old", "workbench/retired.py":"keep", "sciauto-1.dist-info/METADATA":"v1"})
        wrappers = {path.name:path.read_bytes() for path in self.bin.iterdir()}
        state = self.home / "state"
        state.mkdir()
        profile = state / "setup-profile.json"
        profile.write_bytes(b'{"version":"1"}')
        base = self.home / "fixture"
        base.touch()
        with zipfile.ZipFile(self.wheel, "w") as wheel:
            wheel.writestr("workbench/core.py","next")
            wheel.writestr("sciauto-2.dist-info/METADATA","v2")
        manifest = dict(wheel=self.wheel.name, wheelSHA256=local_setup.sha256_file(self.wheel),
                        applicationCommit="test", version="2")
        (self.home / "components.json").write_text(json.dumps(manifest))
        with mock.patch.object(local_setup, "_prepare_venv", return_value=(self.home,self.packages,self.bin)), \
             self.fail_replace(profile), self.assertRaises(PermissionError):
            local_setup.provision_local_python_env(runtime_dir=self.home,state_dir=state,
                                                   base_python=base,projects_dir=self.home/"projects")
        self.assertEqual(profile.read_bytes(),b'{"version":"1"}')
        self.assertEqual((self.packages / "workbench/core.py").read_text(),"old")
        self.assertEqual((self.packages / "workbench/retired.py").read_text(),"keep")
        self.assertEqual((self.packages / "sciauto-1.dist-info/METADATA").read_text(),"v1")
        self.assertFalse((self.packages/"sciauto-2.dist-info").exists())
        self.assertEqual({path.name:path.read_bytes() for path in self.bin.iterdir()}, wrappers)

    def test_bad_wheel_cannot_destroy_previous_runtime(self):
        self.install({"workbench/ok.py": "original"})
        with self.assertRaises(ValueError):
            self.install({"workbench/ok.py": "partial", "../bad.py": "bad"})
        self.assertEqual((self.packages / "workbench/ok.py").read_text(), "original")
        self.assertFalse((self.home / "bad.py").exists())

    def test_replace_failure_keeps_previous_module_and_no_temp_file(self):
        self.install({"sciauto/app.py": "first"})
        with mock.patch.object(local_setup.os, "replace", side_effect=OSError("busy")):
            with self.assertRaisesRegex(OSError, "busy"):
                self.install({"sciauto/app.py": "next"})
        folder = self.packages / "sciauto"
        self.assertEqual(list(folder.iterdir()), [folder / "app.py"])
        self.assertEqual((folder / "app.py").read_text(), "first")


class RunnerInput(TestCase):
    @mock.patch.object(sandbox_runner.shutil, "which", return_value="Rscript")
    @mock.patch.object(sandbox_runner, "_run_child_subprocess")
    def test_long_r_program_uses_utf8_stdin(self, child, _which):
        child.return_value = subprocess.CompletedProcess([], 0, stdout=b"73", stderr=b"")
        for length in (15000, 512288):
            code = "x" * (length - 2) + "#值"
            result = sandbox_runner._execute_sandbox_inner(Path.cwd(), "r", {"code": code}, 10, "science")
            self.assertTrue(result["ok"])
            self.assertEqual(child.call_args.args[0][-1], "-")
            self.assertEqual(child.call_args.kwargs["input_bytes"], code.encode("utf8"))
        invalid = sandbox_runner._execute_sandbox_inner(
            Path.cwd(), "r", {"code": "x"*512289}, 10, "science")
        self.assertFalse(invalid["ok"])
        self.assertEqual(child.call_count, 2)
