"""Offline batch jobs using real interpreters, synthetic files and no cluster."""
import hashlib
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
from tempfile import TemporaryDirectory
from unittest import TestCase, skipUnless
from unittest.mock import patch

import remote_batch as batch

PY = """from __future__ import annotations
import sys
def step(state, index):
    print('step', index, flush=True)
    if index == 3 and not sci_resuming:
        sys.exit(75)
    return state + index
print('result', sci_run_batches(5, 0, step))
"""
R = """step <- function(state, index) {
    cat('step', index, '\\n')
    if (index == 3 && !sci_resuming) quit(status=75)
    state + index
}
cat('result', sci_run_batches(5, 0, step), '\\n')
"""


class RemoteBatch(TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(TemporaryDirectory()))
        self.files = self.root / "files"
        self.files.mkdir()
        self.seed("study.py", PY)

    def seed(self, script, code):
        self.script = script
        self.cmd = ["python3" if script.endswith(".py") else "Rscript", "./" + script]
        (self.files / script).write_text(code, encoding="utf8")
        (self.files / "input").write_bytes(b"18")
        hashes = {p.name: hashlib.sha256(p.read_bytes()).hexdigest() for p in self.files.iterdir()}
        (self.root / "receipt.json").write_text(json.dumps(dict(files=hashes)))
        self.request = dict(batchScript=script, batchAttempt="a"*32, expected=0)

    def call(self, attempt="a", **opts):
        params = dict(self.request, command=self.cmd, batchAttempt=attempt*32)
        params.update(opts)
        return batch.workstation(self.root, batch.attach(params))

    def check_resume(self):
        first = self.call()
        self.assertEqual(first["exitCode"], 75, first)
        state = batch.progress(self.root, self.script)
        self.assertEqual((state["completed"], state["total"], state["available"]), (2, 5, True))
        self.assertNotIn("reason", state)
        with self.assertRaises(ValueError):
            self.call()
        second = self.call("b")
        self.assertEqual(second["exitCode"], 0, second)
        self.assertIn("step 3", second["stdout"])
        self.assertNotIn("step 2", second["stdout"])
        self.assertIn("result 15", second["stdout"])
        self.assertTrue(batch.progress(self.root, self.script)["finished"])
        with self.assertRaises(ValueError):
            self.call("c")

    def test_finished_requires_process_success_and_a_persisted_receipt(self):
        self.seed("study.py", "sci_run_batches(2, 0, lambda state, index: state+index)\nraise SystemExit(9)")
        result = self.call()
        self.assertEqual(result["exitCode"], 9)
        self.assertFalse(result["checkpoint"]["finished"])
        saved = batch.progress(self.root, self.script)
        self.assertEqual((saved["completed"], saved["total"], saved["exitCode"]), (2, 2, 9))
        self.assertFalse(saved["available"])
        self.assertFalse(saved["finished"])
        self.assertIn("退出码", saved["reason"])
        with self.assertRaises(ValueError):
            self.call("b")

    def test_restart_verifies_the_exit_receipt_even_after_the_last_batch(self):
        self.call()
        result = self.call("b", priorAttempt="a"*32)
        saved = batch.progress(self.root, self.script)
        self.assertTrue(saved["finished"])
        self.assertEqual(saved["exitCode"], 0)
        self.assertEqual(saved["attempt"], "b"*32)
        self.assertEqual(result["durationMs"], saved["durationMs"])
        area = batch._folder(self.root, self.script)
        legacy = batch._record(area)
        legacy.pop("exitCode")
        batch._save(area, legacy)
        recovered = batch.progress(self.root, self.script)
        self.assertFalse(recovered["finished"])
        self.assertFalse(recovered["available"])
        self.assertIn("核对", recovered["reason"])
        with batch._lock(area):
            live = batch.progress(self.root, self.script)
            self.assertTrue(live["running"])
            self.assertFalse(live["finished"])
            self.assertNotIn("reason", live)

    def test_changed_attempt_cannot_implicitly_resume_a_different_checkpoint(self):
        self.call(priorAttempt=None)
        for stale in [None, "e"*32]:
            with self.subTest(stale=stale), patch.object(batch.subprocess, "run") as launch:
                with self.assertRaisesRegex(ValueError, "断点"):
                    self.call("b", priorAttempt=stale)
                launch.assert_not_called()

    def test_missing_first_checkpoint_is_not_an_invitation_to_restart(self):
        self.assertNotIn("reason", batch.progress(self.root, self.script))
        self.seed("study.py", "raise SystemExit(2)\nsci_run_batches(2, 0, lambda state, index: state+index)")
        self.call()
        status = batch.progress(self.root, self.script)
        self.assertFalse(status["available"])
        self.assertIn("断点", status["reason"])

    def test_old_execution_modes_are_visible_but_never_resumed(self):
        self.call()
        area = batch._folder(self.root, self.script)
        receipt = batch._record(area)
        for mode in ("slurm", "future"):
            with self.subTest(mode=mode):
                batch._save(area, dict(receipt, mode=mode))
                status = batch.progress(self.root, self.script)
                self.assertEqual(status["completed"], 2)
                self.assertFalse(status["available"])
                self.assertEqual(status["mode"], "archive")
                with patch.object(batch.subprocess, "run") as launch, self.assertRaisesRegex(ValueError, "仅供查阅"):
                    self.call("b")
                launch.assert_not_called()

    def test_python_resume(self):
        self.check_resume()

    @skipUnless(sys.platform.startswith("linux"),"SSH session with an empty PATH")
    def test_allocated_python_with_no_executable_name(self):
        with patch.object(sys,"executable",""), patch.dict(os.environ,{"PATH":""}):
            self.check_resume()

    @skipUnless(shutil.which("Rscript"), "requires an offline R interpreter")
    def test_r_resume(self):
        self.seed("study.R", R)
        self.check_resume()

    def test_corrupt_state_and_input_and_generation_changes_fail_closed(self):
        self.call()
        with self.assertRaises(ValueError):
            self.call("b", expected=1)
        for name in ["input", self.script]:
            path = self.files / name
            original = path.read_bytes()
            path.write_bytes(b"altered")
            self.assertFalse(batch.progress(self.root, self.script)["available"])
            with self.assertRaises(ValueError):
                self.call("b")
            path.write_bytes(original)
        state, = self.root.rglob("state.bin")
        state.write_bytes(state.read_bytes() + b"x")
        with self.assertRaises(ValueError):
            self.call("b")

    def test_invalid_requests_never_run_a_command(self):
        for invalid in (dict(batchScript="../study.py"), dict(batchAttempt="wrong"),
                        dict(command=["python3", "-c", "pass"])):
            with self.assertRaises(ValueError):
                self.call(**invalid)
        self.assertFalse(batch.progress(self.root, self.script)["available"])

    def test_running_lock_blocks_a_second_dispatch_and_reports_progress(self):
        self.call()
        with batch._lock(batch._folder(self.root, self.script)) as lock:
            self.assertIsNotNone(lock)
            progress = batch.progress(self.root, self.script)
            self.assertTrue(progress["running"])
            self.assertFalse(progress["available"])
            with self.assertRaises(ValueError):
                self.call("b")

    def test_stale_batch_and_mixed_requests_cannot_start_workstation_tasks(self):
        for invalid in (dict(op="gpu-submit"), dict(resumeJob="12"), dict(sessionScope="old"), dict(script="echo x")):
            with self.subTest(invalid=invalid), self.assertRaises(ValueError):
                self.call(**invalid)
        self.assertIsNone(batch.progress(self.root, self.script)["attempt"])

    def test_portable_peer_works_without_installing_workbench(self):
        payload = batch.attach(dict(self.request, command=self.cmd))
        code = batch.portable() + (
            "import remote_batch as peer, json\nfrom pathlib import Path\n"
            "result = peer.workstation(Path.cwd(), " + ascii(payload) + ")\n"
            "print(json.dumps(result))\n").encode("ascii")
        proc = subprocess.run([sys.executable, "-I", "-B", "-"], input=code, cwd=self.root,
                              capture_output=True, timeout=15)
        self.assertEqual(proc.returncode, 0, proc.stderr)
        self.assertEqual(json.loads(proc.stdout)["checkpoint"]["completed"], 2)
        self.assertEqual(self.call("b")["exitCode"], 0)
