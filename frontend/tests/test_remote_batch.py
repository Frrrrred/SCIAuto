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

import gpu_slurm as gpu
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

    def test_portable_slurm_payload_can_resume_after_verified_preemption(self):
        # Run only the generated Python payload on this machine. All scheduler
        # responses are synthetic and no shell or remote transport is started.
        params = batch.attach(dict(self.request, node="node03", partition="cpu", sessionScope="authorized",
                                   gpus=0, op="gpu-submit"))
        proof = dict(node="node03", partition="cpu", state="IDLE", queueEmpty=True)
        jobs = []
        def scheduler(tool, *argv):
            if tool == "sbatch":
                jobs.append(Path(argv[-1]))
                return str(10 + len(jobs))
            if tool == "scontrol":
                raise ValueError("job already retired from controller")
            if tool == "sacct":
                return f"11|PREEMPTED|0:0|node03|5|cpu=1|{first['jobName']}|fixture|cpu|{self.root}"
            raise AssertionError(tool)

        def execute_saved():
            text = jobs[-1].read_text("utf8")
            body = text.split("<<'SCIAUTO_REMOTE_BATCH'\n", 1)[1].rsplit("\nSCIAUTO_REMOTE_BATCH", 1)[0]
            return subprocess.run([sys.executable, "-I", "-B", "-"], input=body.encode("utf8"),
                                  capture_output=True, cwd=self.root, timeout=20)

        with patch.object(gpu, "idle", return_value=proof), patch.object(gpu.getpass, "getuser", return_value="fixture"), \
                patch.object(gpu, "command", side_effect=scheduler):
            first = gpu.submit(self.root, params)
            self.assertEqual(execute_saved().returncode, 75)
            self.assertTrue(gpu.status(self.root)["schedulerVerified"])
            resume = dict(params, resumeJob="11", batchAttempt="b"*32)
            self.assertEqual(gpu.submit(self.root, resume)["jobId"], "12")
            self.assertTrue(gpu.submit(self.root, resume, mark_replay=True)["replayed"])
            self.assertEqual(len(jobs), 2)
            second = execute_saved()
            self.assertEqual(second.returncode, 0, second.stderr)
            self.assertNotIn(b"step 2", second.stdout)
            self.assertIn(b"result 15", second.stdout)

    def test_python_resume(self):
        self.check_resume()

    @skipUnless(sys.platform.startswith("linux"),"Slurm worker with an empty PATH")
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

    def test_workstation_and_slurm_cannot_consume_each_others_slots(self):
        self.call()
        self.assertEqual(batch.progress(self.root, self.script)["mode"], "workstation")
        slurm = batch.attach(dict(self.request, op="gpu-submit", sessionScope="authorized", batchAttempt="b"*32))
        with self.assertRaises(ValueError):
            batch.slurm_script(self.root, slurm, None)
        with self.assertRaises(ValueError):
            batch.slurm_script(self.root, slurm, "a"*32)
        self.assertEqual(self.call("c")["exitCode"], 0)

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

    @skipUnless(os.name == "posix", "uses the POSIX sbatch interpreter")
    def test_slurm_queued_first_run_is_pinned_to_the_preflighted_files(self):
        req = batch.attach(dict(self.request, op="gpu-submit", sessionScope="authorized"))
        script = batch.slurm_script(self.root, req, None)
        self.seed(self.script, PY + "\nprint('changed')\n")
        result = subprocess.run(["sh"], input=script, text=True, cwd=self.root, capture_output=True)
        self.assertNotIn("step 1", result.stdout)
        self.assertFalse(list(self.root.rglob("state.bin")))

    @skipUnless(os.name == "posix", "uses the POSIX sbatch interpreter")
    def test_generated_slurm_script_resumes_only_terminal_owned_job(self):
        params = batch.attach(dict(self.request, node="node03", partition="cpu", sessionScope="authorized",
                                   gpus=0, op="gpu-submit"))
        proof = dict(node="node03", partition="cpu", state="IDLE", queueEmpty=True)
        control = dict(schedulerVerified=True, state="RUNNING", jobId="11", sessionScope="authorized")
        with patch.object(gpu, "idle", return_value=proof), patch.object(gpu, "status", return_value=control), \
                patch.object(gpu, "command", side_effect=["11", "12"]) as command:
            first = gpu.submit(self.root, params)
            self.assertEqual(first["jobId"], "11")
            def execute():
                argv = command.call_args.args
                self.assertEqual(argv[0], "sbatch")
                return subprocess.run(["sh", argv[-1]], cwd=self.root, capture_output=True, text=True)
            result = execute()
            self.assertEqual(result.returncode, 75, result)
            self.assertEqual(batch.progress(self.root, self.script)["mode"], "slurm")
            with self.assertRaises(ValueError):
                self.call("c")
            resume = dict(params, resumeJob="11", batchAttempt="b"*32)
            with self.assertRaises(ValueError):
                gpu.submit(self.root, resume)
            control["state"] = "FAILED"
            with self.assertRaises(ValueError):
                gpu.submit(self.root, dict(resume, sessionScope="other"))
            with self.assertRaises(ValueError):
                gpu.submit(self.root, dict(resume, resumeJob="14"))
            second = gpu.submit(self.root, resume)
            self.assertEqual(second["jobId"], "12")
            self.assertEqual(gpu.submit(self.root, resume)["jobId"], "12")
            self.assertEqual(command.call_count, 2)
            saved = execute()
            self.assertEqual(saved.returncode, 0, saved)
            self.assertNotIn("step 2", saved.stdout)
            self.assertIn("result 15", saved.stdout)
            self.assertNotEqual(execute().returncode, 0)
