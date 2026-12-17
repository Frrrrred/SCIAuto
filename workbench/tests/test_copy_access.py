"""Exercise real child interpreters in disposable sibling workspaces."""
from hashlib import sha256
import os
from pathlib import Path
import subprocess
import sys
from tempfile import TemporaryDirectory
from types import SimpleNamespace
import unittest

from workbench import copy_access, program_runtime as runtime


class CopyAccess(unittest.TestCase):
    def setUp(self):
        base = Path(self.enterContext(TemporaryDirectory())).resolve()
        self.origin = base / "原文件"
        self.work = base / "计算 副本"
        self.origin.mkdir()
        self.work.mkdir()
        self.private = self.origin / "secret.txt"
        self.private.write_bytes(b"not an input")
        self.external = base / "outside.txt"
        self.external.write_bytes(b"untouched")
        self.input = self.work / "数据 1.csv"
        self.input.write_bytes(b"2,6")
        self.output = self.work / "report" / "result.json"
        self.output.parent.mkdir()
        self.progress = self.work / ".sciauto-progress"
        self.progress.mkdir()
        self.slot = ".sciauto-progress/" + sha256(b"s1").hexdigest() + ".bin"

    def payload(self, code, *, inputs=("数据 1.csv",), outputs=("report/result.json",)):
        instrumented = runtime.instrument("python", code, self.slot, "a"*64, 65536)
        return runtime.guarded_copy(instrumented, self.origin, inputs=inputs, outputs=outputs, checkpoint_id="s1")

    def execute(self, code):
        return subprocess.run([sys.executable, "-B", "-s", "-P", "-"], cwd=self.work,
                              input=self.payload(code).encode(), capture_output=True, timeout=15)

    def denied(self, action):
        # Even catching the error and returning success cannot publish a receipt.
        script = ("import os, sys\nfrom pathlib import Path\ntry:\n    " + action +
                  "\nexcept BaseException:\n    pass\nprint('continued')\n")
        proc = self.execute(script)
        self.assertEqual(proc.returncode, 77, proc.stderr)
        self.assertIn(b"SCIAUTO_COPY_ACCESS_DENIED", proc.stderr)
        self.assertNotIn(b"continued", proc.stdout)
        self.assertNotIn(b"secret.txt", proc.stderr)
        self.assertEqual(self.input.read_bytes(), b"2,6")
        self.assertEqual(self.private.read_bytes(), b"not an input")
        self.assertEqual(self.external.read_bytes(), b"untouched")

    def test_caught_undeclared_write_cannot_publish_a_result(self):
        self.denied("Path('other.bin').write_bytes(b'bad')")
        self.assertFalse((self.work / "other.bin").exists())

    def test_specific_files_read_only_inputs_and_fresh_output(self):
        code = """from __future__ import annotations
import csv, json, statistics
from pathlib import Path
src = Path.cwd() / '数据 1.csv'
with src.open('r', encoding='utf-8') as data:
    row = list(map(int, next(csv.reader(data))))
out = Path('report') / 'result.json'
out.write_text(json.dumps([statistics.mean(row)]))
assert json.loads(out.read_bytes()) == [4]
"""
        proc = self.execute(code)
        self.assertEqual(proc.returncode, 0, proc.stderr)
        self.assertEqual(self.output.read_bytes(), b"[4]")

    def test_trusted_runtime_package_import_has_only_its_own_resources(self):
        from importlib.util import find_spec
        if find_spec("pandas") is None:
            self.skipTest("Optional pandas unavailable")
        code = """import pandas as pd
frame = pd.read_csv('数据 1.csv', header=None)
frame.to_csv('report/result.json', index=False, header=False)"""
        proc = self.execute(code)
        self.assertEqual(proc.returncode, 0, proc.stderr)
        self.assertEqual(self.output.read_bytes().strip(), b"2,6")

    @unittest.skipUnless(sys.platform == "win32", "Windows platform detection")
    def test_platform_query_without_wmi_never_starts_a_shell(self):
        # CPython may ask cmd.exe for its version if WMI times out.
        setup = """import platform, sys, os
def unavailable(*args):
    raise OSError
def no_child(event, args):
    if event == 'subprocess.Popen':
        os._exit(88)
platform._wmi_query = unavailable
sys.addaudithook(no_child)
"""
        code = self.payload("import platform\nassert platform.machine()")
        proc = subprocess.run([sys.executable, "-B", "-s", "-P", "-"], cwd=self.work,
                              input=(setup + code).encode(), capture_output=True, timeout=15)
        self.assertEqual(proc.returncode, 0, proc.stderr)

    def test_precreated_output_parent_is_idempotent_only(self):
        proc = self.execute("from pathlib import Path\nPath('report').mkdir(parents=True, exist_ok=True)")
        self.assertEqual(proc.returncode, 0, proc.stderr)
        self.denied("Path('report/subdir').mkdir()")

    def test_real_checkpoint_atomic_publish_and_restore_still_work(self):
        code = """from pathlib import Path
n = sci_load(1)
sci_save(n + 1)
sci_save(n + 2)
Path('report/result.json').write_text(str(n))"""
        for expected in (b"1", b"3"):
            proc = self.execute(code)
            self.assertEqual(proc.returncode, 0, proc.stderr)
            self.assertEqual(self.output.read_bytes(), expected)
            self.assertEqual(list(self.progress.iterdir()), [self.work / self.slot])

    def test_control_files_outside_files_and_directory_walk_are_not_inputs(self):
        (self.work / "other.csv").write_bytes(b"0")
        (self.work / self.slot).write_bytes(b"private")
        for action in (
                "open('other.csv').read()", "os.listdir('.')", "list(os.scandir('report'))",
                f"Path({str(self.private)!r}).read_text()", f"os.listdir({str(self.origin)!r})",
                "open('../outside.txt').read()", f"open({str(self.external)!r}).read()",
                "open('report/../数据 1.csv').read()", f"open({self.slot!r}).read()",
                "open('.sciauto-progress/.sci-saving-injected', 'w')",
                "open(os.__file__, 'rb')", "open('missing', 'rb')"):
            with self.subTest(action=action):
                self.denied(action)

    def test_declared_input_cannot_be_rewritten_or_temporarily_moved(self):
        for action in (
                "open('数据 1.csv', 'r+')", "os.open('数据 1.csv', os.O_TRUNC | os.O_WRONLY)",
                "Path('数据 1.csv').unlink()", "os.rename('数据 1.csv', 'report/result.json')",
                "os.truncate('数据 1.csv', 0)", "os.utime('数据 1.csv')",
                "Path('other').mkdir()", f"open({str(self.external)!r},'wb')"):
            with self.subTest(action=action):
                self.denied(action)

    def test_child_process_links_network_and_native_database_files(self):
        for action in (
                "import subprocess; subprocess.run([sys.executable, '-V'])",
                "os.link('数据 1.csv', 'report/result.json')", "os.symlink('数据 1.csv', 'report/result.json')",
                "import socket; socket.socket()", "import sqlite3; sqlite3.connect('other.db')"):
            with self.subTest(action=action):
                self.denied(action)
        self.assertFalse((self.work / "other.db").exists())

    def test_existing_hard_link_cannot_be_used_as_output(self):
        os.link(self.external, self.output)
        self.denied("Path('report/result.json').write_bytes(b'bad')")

    def test_existing_directory_link_cannot_be_used_as_output(self):
        self.output.parent.rmdir()
        try:
            self.output.parent.symlink_to(self.origin, target_is_directory=True)
        except OSError as exc:
            self.skipTest(str(exc))
        self.denied("Path('report/result.json').write_bytes(b'bad')")
        self.assertFalse((self.origin / "result.json").exists())

    def test_approved_manifest_is_canonical_and_cannot_grant_invalid_paths(self):
        first = self.payload("pass", inputs=["x", "y"], outputs=["a", "b"])
        self.assertEqual(first, self.payload("pass", inputs={"y":"", "x":""}, outputs=["b", "a"]))
        self.assertNotEqual(first, self.payload("pass", inputs=["x", "y"], outputs=["a", "c"]))
        for outputs in ("a", [], ["数据 1.csv"], ["../evil"], ["C:/x"], [".sciauto/w"], [self.slot],
                        ["./evil"], ["report//out"], ["*"], ["a", "a"]):
            with self.subTest(outputs=outputs), self.assertRaises(ValueError):
                self.payload("pass", outputs=outputs)

    def policy(self):
        return copy_access.CopyAccess(self.work, self.origin, ["数据 1.csv"], ["report/result.json"], self.slot)

    def test_audit_stops_on_malformed_path_even_if_diagnostic_pipe_breaks(self):
        from unittest.mock import Mock, patch
        policy = self.policy()
        child_os = Mock(wraps=os, devnull=os.devnull)
        child_os._exit = Mock(side_effect=SystemExit(77))
        child_os.write = Mock(side_effect=BrokenPipeError)
        with patch.object(copy_access, "os", child_os):
            policy.audit("open", ("数据 1.csv", "r", os.O_RDONLY))
            child_os._exit.assert_not_called()
            with self.assertRaises(SystemExit):
                policy.audit("open", ("../outside.txt", "r", os.O_RDONLY))
            child_os.write.assert_called_once_with(2, b"SCIAUTO_COPY_ACCESS_DENIED\n")
            child_os._exit.assert_called_once_with(77)
            policy._platform_probe = True
            with self.assertRaises(PermissionError):
                policy.audit("open", (os.devnull, None, os.O_RDONLY))
            child_os._exit.assert_called_once()

    def test_ordinary_open_metadata_and_descriptor_policy(self):
        policy = self.policy()
        self.assertTrue(policy.allows("open", (str(self.input), "r", os.O_RDONLY)))
        self.assertFalse(policy.allows("open", (str(self.input), None, os.O_RDWR)))
        self.assertFalse(policy.allows("open", (str(self.private), "r", os.O_RDONLY)))
        self.assertTrue(policy.allows("open", (b"report/result.json", None, os.O_CREAT)))
        self.assertTrue(policy.allows("os.mkdir", ("report", 511, -1)))
        self.assertFalse(policy.allows("os.mkdir", ("report", 511, 5)))
        self.assertTrue(policy.allows("os.remove", (str(self.output), -1)))
        self.assertFalse(policy.allows("os.remove", (str(self.output), 9)))
        self.assertFalse(policy.allows("os.rename", (str(self.input), str(self.output), -1, -1)))
        self.assertFalse(policy.allows("os.rename", (str(self.output), str(self.output), -1, 9)))
        with self.assertRaises(ValueError):
            policy.allows("open", ("../outside.txt", "r", os.O_RDONLY))
        os.link(self.external, self.output)
        self.assertFalse(policy.allows("open", (str(self.output), "w", os.O_TRUNC)))

    def test_trusted_imports_never_make_runtime_data_general_inputs(self):
        policy = self.policy()
        # The distinction depends on the frame of the caller opening the file.
        loader = SimpleNamespace(f_code=SimpleNamespace(co_filename="<frozen importlib._bootstrap_external>"),
                                 f_globals={"__name__":"_frozen_importlib_external"})
        library = Path(os.__file__)
        self.assertTrue(policy._filesystem_access("open", (library, "r", os.O_RDONLY), loader))
        self.assertFalse(policy._filesystem_access("open", (library, "w", os.O_WRONLY), loader))
        self.assertFalse(policy._filesystem_access("open", (self.external, "r", os.O_RDONLY), loader))
        for folder in (self.origin, self.work):
            self.assertFalse(policy._filesystem_access("os.listdir", (folder,), loader))
        self.assertTrue(policy._filesystem_access("os.listdir", (library.parent,), loader))
        self.assertTrue(policy._filesystem_access("os.listdir", (library.parent.parent,), loader))
        self.assertFalse(policy.allows("os.scandir", (str(library.parent),)))

    def test_only_the_reviewed_slot_may_be_published_by_the_checkpoint_helper(self):
        policy = self.policy()
        slot = self.work / self.slot
        publisher = SimpleNamespace(f_code=SimpleNamespace(co_filename="<recompute>", co_name="publish"),
                                    f_locals={"target":slot})
        opener = SimpleNamespace(f_code=SimpleNamespace(co_filename="tempfile.py"), f_back=publisher)
        temporary = self.progress / ".sci-saving-temp"
        self.assertTrue(policy._filesystem_access("open", (temporary, None, os.O_CREAT), opener))
        self.assertTrue(policy._filesystem_access("os.rename", (temporary, slot, -1, -1), publisher))
        self.assertFalse(policy._filesystem_access("os.rename", (temporary, slot.with_suffix(".bad"), -1, -1),
                                                   publisher))
        self.assertFalse(policy.allows("open", (slot, "r", os.O_RDONLY)))

    def test_no_process_or_network_capability_and_no_redirected_result(self):
        policy = self.policy()
        for event in ("os.startfile", "os.fork", "os.link", "subprocess.Popen", "socket.connect"):
            self.assertFalse(policy.allows(event, ()))
        self.assertTrue(policy.allows("socket.gethostname", ()))
        self.assertTrue(policy.allows("sqlite3.connect", (":memory:",)))
        self.assertFalse(policy.allows("sqlite3.connect", (str(self.external),)))
        self.assertTrue(policy.allows("compile", ()))
        try:
            self.output.symlink_to(self.external)
        except OSError as exc:
            self.skipTest(str(exc))
        self.assertFalse(policy.allows("open", (self.output, "w", os.O_WRONLY)))
