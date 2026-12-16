"""No real CLI, profile, network or credentials are used here."""
import json
import os
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import patch

from workbench import dsh_client, dsh_runtime


class RuntimeDiscovery(TestCase):
    def setUp(self):
        self.home = Path(self.enterContext(TemporaryDirectory())).resolve()
        self.enterContext(patch.object(Path, "home", return_value=self.home))
        self.bin = self.home / "private-name"
        self.bin.mkdir()
        self.enterContext(patch.dict(os.environ, PATH=str(self.bin)))
        self.enterContext(patch("subprocess.Popen", side_effect=AssertionError("unexpected CLI launch")))

    def status(self):
        result = dsh_runtime.status(self.home)
        self.assertLessEqual(set(result), {"available", "notices", "version"})
        self.assertNotIn("private-name", str(result))
        self.assertNotIn("do-not-echo", str(result))
        return result

    def npm(self):
        package = self.bin / "node_modules" / "@deepseek-ai" / "dsh"
        (package / "lib").mkdir(parents=True)
        self.entry = package / "lib" / "bin.js"
        self.entry.touch(mode=0o700)
        self.manifest = package / "package.json"
        self.record = dict(name="@deepseek-ai/dsh", version="0.3.0-rc.2", bin={"dsh": "lib/bin.js"})
        self.manifest.write_text(json.dumps(self.record), encoding="utf-8")
        self.enterContext(patch.object(dsh_client, "executable", return_value=str(self.entry)))

    def test_alternate_profile_never_checks_host_path(self):
        with patch("os.get_exec_path", side_effect=AssertionError("unexpected host PATH")):
            result = dsh_runtime.status(self.home / "sandbox")
        self.assertFalse(result["available"])
        self.assertNotIn("version", result)

    def test_discovery_does_not_traverse_network_path_entries(self):
        with patch("os.get_exec_path", return_value=[r"\\example.invalid\shared"]), \
                patch.object(dsh_client, "_command", side_effect=AssertionError("network probe")):
            self.assertFalse(self.status()["available"])

    def test_wrapper_alone_is_not_an_executable(self):
        absent = self.status()
        self.assertFalse(absent["available"])
        for ext in ("cmd", "ps1", "bat"):
            with self.subTest(ext=ext), TemporaryDirectory(dir=self.home) as folder, patch.dict(os.environ, PATH=folder):
                (Path(folder)/f"dsh.{ext}").touch(mode=0o700)
                wrapper = self.status()
                self.assertFalse(wrapper["available"])
                self.assertIn("包装脚本", str(wrapper["notices"]))
                self.assertNotEqual(wrapper["notices"], absent["notices"])

    def test_static_detection_never_runs_native_binary_or_reads_adjacent_files(self):
        (self.bin / ("dsh.exe" if os.name == "nt" else "dsh")).touch(mode=0o700)
        with patch.object(Path, "open", side_effect=AssertionError("unrelated file read")):
            result = self.status()
        self.assertTrue(result["available"])
        self.assertIn("未验证", str(result["notices"]))
        self.assertNotIn("version", result)

    def test_node_entry_needs_an_interpreter_and_only_exposes_official_version(self):
        self.npm()
        missing = self.status()
        self.assertFalse(missing["available"])
        self.assertIn("Node", str(missing["notices"]))
        (self.bin / "node.exe").touch(mode=0o700)
        found = self.status()
        self.assertTrue(found["available"])
        self.assertEqual(found["version"], "0.3.0-rc.2")
        self.manifest.write_text(json.dumps({**self.record, "version": "2.1.4"}), encoding="utf-8")
        self.assertEqual(self.status()["version"], "2.1.4")

    def test_untrusted_manifest_data_never_becomes_a_version(self):
        self.npm()
        (self.bin / "node.exe").touch(mode=0o700)
        for data in ("not json", "[]", " " * 65536 + json.dumps(self.record),
                     *[json.dumps({**self.record, **bad}) for bad in (
                         {"name": "other"}, {"bin": {}}, {"bin": None}, {"version": 1},
                         {"bin": {"dsh": "../lib/bin.js"}}, {"version": "1.0.0-do-not-echo"})]):
            with self.subTest(case=data[:80]):
                self.manifest.write_text(data, encoding="utf-8")
                self.assertNotIn("version", self.status())

    def test_hardlinked_manifest_is_ignored(self):
        self.npm()
        (self.bin / "node.exe").touch(mode=0o700)
        (self.home / "other.json").hardlink_to(self.manifest)
        self.assertNotIn("version", self.status())

    def test_absent_or_swapped_manifest_preserves_cli_detection(self):
        self.npm()
        (self.bin / "node.exe").touch(mode=0o700)
        with patch("os.path.samestat", return_value=False):
            self.assertNotIn("version", self.status())
        with patch("workbench.ecosystem_hub.is_reparse_point", side_effect=lambda path: path == self.manifest):
            self.assertNotIn("version", self.status())
        with patch.object(Path, "open", side_effect=OSError("private-name")):
            self.assertTrue(self.status()["available"])
            self.assertNotIn("version", self.status())

    def test_manifest_must_fit_the_limit_even_if_it_grows_during_read(self):
        self.npm()
        (self.bin / "node.exe").touch(mode=0o700)
        body = json.dumps(self.record).rjust(65536).encode("utf-8")
        self.manifest.write_bytes(body)
        self.assertEqual(self.status()["version"], "0.3.0-rc.2")
        before = self.manifest.lstat()
        self.manifest.write_bytes(body + b" ")
        with patch.object(Path, "lstat", return_value=before):
            self.assertNotIn("version", self.status())

    def test_detects_npm_with_missing_interpreter_without_executing_wrappers(self):
        self.npm()
        with patch.object(dsh_client, "executable", return_value=None):
            self.assertIn("Node", str(self.status()["notices"]))

    def test_broken_lookup_does_not_leak_a_path_or_fail_discovery(self):
        with patch.object(dsh_client, "executable", side_effect=OSError("private-name")):
            self.assertFalse(self.status()["available"])
