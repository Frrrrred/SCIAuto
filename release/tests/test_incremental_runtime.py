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
