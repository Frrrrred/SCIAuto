"""Read progress across process boundaries without decoding a user's runtime state."""
import hashlib
import json
from pathlib import Path
import random
import subprocess
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import patch

from workbench import agent_tools as tools, container_rpc, program_checkpoint as checkpoint, runtime_paths


BATCH_CODE = """import random, time, os
random.seed(47)
def step(state, index):
    print("batch", index, flush=True)
    if index == 3 and os.path.isfile("hold"):
        time.sleep(90)
    return state + random.randrange(1000000)
print(sci_run_batches(6, 0, step))
"""

# Each invocation can complete just one batch before requesting another process.
RETRY_CODE = """import random
random.seed(47)
fresh = True
def step(state, index):
    global fresh
    if not fresh:
        raise SystemExit(75)
    fresh = False
    return state + random.randrange(1000000)
print(sci_run_batches(3, 0, step))
"""


class Progress(TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(TemporaryDirectory()))
        self.args = dict(code=BATCH_CODE, checkpoint_id="study", checkpoint_inputs=["data.txt"], use_docker=False)
        (self.root/"data.txt").write_text("seed=47")
        self.ctx = tools.ToolContext(self.root, "chat", "job")
        self.enterContext(patch.object(container_rpc, "can_use_project_sandbox", return_value=False))
        self.enterContext(patch.object(tools, "_host_has_real_scancel", return_value=False))

    def inspect(self, **kwargs):
        return checkpoint.read_progress(self.root, "python", {**self.args, **kwargs})

    def execute(self, **kwargs):
        return tools._HANDLERS["sciauto_run_python"](self.ctx, {**self.args, **kwargs})

    def test_exactly_two_authorized_restarts_and_one_use_grant(self):
        self.ctx.program_retry_limit = 2
        args = dict(self.args, code=RETRY_CODE, checkpoint_retries=2)
        result = json.loads(tools.execute_tool(self.ctx, "sciauto_run_python", args))
        self.assertTrue(result["ok"], result)
        rng = random.Random(47)
        self.assertEqual(int(result["stdout"]), sum(rng.randrange(1000000) for _ in range(3)))
        summary = result["checkpoint"]
        self.assertEqual((summary["retryCount"], summary["retryLimit"]), (2, 2))
        self.assertEqual(summary["retries"], [dict(sequence=i, completed=i, total=3, exitCode=75) for i in (1, 2)])
        self.assertTrue(summary["resumed"])
        self.assertEqual(self.ctx.program_retry_count, 2)
        later = self.execute(code=RETRY_CODE, checkpoint_id="another", checkpoint_retries=2)
        self.assertFalse(later["ok"])
        self.assertEqual(later["checkpoint"]["retryCount"], 0)

    def test_no_grant_mismatch_or_boolean_does_not_restart(self):
        for key, requested, grant in [("none", 1, 0), ("mismatch", 1, 2), ("bool", 1, True), ("off", 0, 2)]:
            self.ctx.program_retry_limit = grant
            result = self.execute(checkpoint_id=key, code=RETRY_CODE, checkpoint_retries=requested)
            self.assertEqual(result["exitCode"], 75)
            self.assertEqual(result["checkpoint"]["sequence"], 1)
            self.assertEqual(result["checkpoint"]["retryCount"], 0)
        for bad in (True, False, 3, -1, "1", 1.0):
            with self.assertRaises(ValueError):
                self.execute(code=RETRY_CODE, checkpoint_retries=bad)

    def test_preserves_last_failure_and_stops_after_no_further_progress(self):
        self.ctx.program_retry_limit = 1
        result = self.execute(code=RETRY_CODE, checkpoint_retries=1)
        self.assertEqual(result["exitCode"], 75)
        self.assertEqual(result["checkpoint"]["retryCount"], 1)
        self.assertEqual(result["checkpoint"]["completed"], 2)
        self.ctx.program_retry_limit = 2
        result = self.execute(code=RETRY_CODE.replace("not fresh", "index==2"), checkpoint_id="stuck",
                              checkpoint_retries=2)
        self.assertEqual(result["exitCode"], 75)
        self.assertEqual(result["checkpoint"]["retryCount"], 1)
        self.assertEqual(result["checkpoint"]["completed"], 1)

    def test_retry_never_replays_errors_manual_saves_or_completed_work(self):
        cases = [
            RETRY_CODE.replace("SystemExit(75)", "RuntimeError('solver failed')"),
            RETRY_CODE.replace("SystemExit(75)", "SystemExit(137)"),
            RETRY_CODE.replace("raise SystemExit", "import sys; print('denied', file=sys.stderr); raise SystemExit"),
            "sci_load(); sci_save(0, completed=1, total=2); raise SystemExit(75)",
            "sci_run_batches(1, 0, lambda x,i: x+i); raise SystemExit(75)",
            "raise SystemExit(75)",
        ]
        for index, code in enumerate(cases):
            self.ctx.program_retry_limit = 2
            result = self.execute(code=code, checkpoint_id=f"error-{index}", checkpoint_retries=2)
            self.assertFalse(result["ok"])
            self.assertEqual(result["checkpoint"]["retryCount"], 0)

    def test_external_file_change_stops_before_another_process(self):
        self.ctx.program_retry_limit = 2
        code = RETRY_CODE.replace("raise SystemExit", "open('results.txt','x').close(); raise SystemExit")
        result = self.execute(code=code, checkpoint_retries=2)
        self.assertTrue((self.root/"results.txt").exists())
        self.assertEqual(result["exitCode"], 75)
        self.assertEqual(result["checkpoint"]["retryCount"], 0)

    def test_revoked_grant_prevents_restarting_after_a_new_batch(self):
        self.ctx.program_retry_limit = 2
        cancelled = False
        calls = []

        def guard():
            if cancelled:
                raise PermissionError("revoked")

        def revoke(ctx, root, args, program):
            nonlocal cancelled
            calls.append(True)
            result = tools._run_python_program(ctx, root, args, program)
            cancelled = True
            return result

        self.ctx.guard = guard
        args = dict(self.args, code=RETRY_CODE, checkpoint_retries=2)
        with self.assertRaisesRegex(PermissionError, "revoked"):
            checkpoint.run(self.ctx, self.root, "python", args, revoke)
        self.assertEqual(calls, [True])
        self.assertEqual(self.ctx.program_retry_count, 0)

    def test_same_counters_but_different_checkpoint_state_blocks_restart(self):
        self.ctx.program_retry_limit = 1
        args = dict(self.args, code=RETRY_CODE, checkpoint_retries=1)
        original = checkpoint._workspace_signature

        def substitute(ctx, program):
            path = program.root / program.relative
            if path.is_file():
                header, body = path.read_bytes().split(b"\n", 1)
                parts = header.split()
                capture = json.loads(body)
                capture["state"] += 37
                body = json.dumps(capture, separators=(",", ":")).encode()
                parts[2] = hashlib.sha256(b' '.join(parts[3:]) + b'\n' + body).hexdigest().encode()
                path.write_bytes(b' '.join(parts) + b'\n' + body)
                self.assertEqual(program.sequence(), 1)
            return original(ctx, program)

        with patch.object(checkpoint, "_workspace_signature", substitute):
            with self.assertRaisesRegex(ValueError, "重启前断点"):
                checkpoint.run(self.ctx, self.root, "python", args, tools._run_python_program)
        self.assertEqual(self.ctx.program_retry_count, 0)

    def test_input_changes_stop_before_another_process(self):
        self.ctx.program_retry_limit = 2
        calls = []
        def change(ctx, root, args, program):
            calls.append(True)
            result = tools._run_python_program(ctx, root, args, program)
            (root/"data.txt").write_text("changed")
            return result

        args = dict(self.args, code=RETRY_CODE, checkpoint_retries=2)
        with self.assertRaisesRegex(ValueError, "输入"):
            checkpoint.run(self.ctx, self.root, "python", args, change)
        self.assertEqual(calls, [True])
        self.assertEqual(self.ctx.program_retry_count, 0)

    def test_container_stop_probe_is_read_only_and_rejects_incomplete_records(self):
        import os
        from workbench import program_recovery
        vault = self.root/"service-state"
        with patch.dict(os.environ,SCIAUTO_CONTAINER_MODE="1",SCIAUTO_BLIND_VAULT_DIR=str(vault)):
            self.assertEqual(program_recovery.stop_generation(),"")
            self.assertFalse(vault.exists())
            vault.mkdir()
            for size in (0,31,33):
                with self.subTest(size=size), self.assertRaises(PermissionError):
                    (vault/"program-stop").write_bytes(b"x"*size)
                    program_recovery.stop_generation()
            (vault/"program-stop").write_bytes(b"x"*32)
            self.assertEqual(program_recovery.stop_generation(),hashlib.sha256(b"x"*32).hexdigest())

    def test_intentional_stop_between_attempts_prevents_any_retry(self):
        import os
        with TemporaryDirectory() as state, patch.dict(os.environ,SCIAUTO_BROWSER_URL_FILE=str(Path(state)/"browser-url")):
            self.ctx.program_retry_limit = 2
            previous_guard = self.ctx.guard
            calls = []
            def stop(ctx, root, args, program):
                calls.append(ctx.program_retry_count)
                result = tools._run_python_program(ctx, root, args, program)
                (Path(state)/"program-stop").write_bytes(os.urandom(32))
                return result

            args = dict(self.args,code=RETRY_CODE,checkpoint_retries=2)
            with self.assertRaisesRegex(PermissionError, "停止"):
                checkpoint.run(self.ctx,self.root,"python",args,stop)
            self.assertEqual(calls,[0])
            self.assertIs(self.ctx.guard,previous_guard)
            self.assertEqual(self.inspect(code=RETRY_CODE)["completed"],1)
            # A subsequent explicit request is not the cancelled automatic retry.
            result = self.execute(code=RETRY_CODE)
            self.assertEqual(result["checkpoint"]["completed"],2)

    def test_exception_on_retry_keeps_original_type_and_count(self):
        self.ctx.program_retry_limit = 2
        def fail_second(ctx, root, args, program):
            if ctx.program_retry_count:
                raise TimeoutError("expired")
            return tools._run_python_program(ctx, root, args, program)

        args = dict(self.args, code=RETRY_CODE, checkpoint_retries=2)
        with self.assertRaisesRegex(TimeoutError, "expired"):
            checkpoint.run(self.ctx, self.root, "python", args, fail_second)
        self.assertEqual(self.ctx.program_retry_count, 1)

    def test_progress_during_live_process_kill_and_resume(self):
        self.assertIsNone(self.inspect())
        self.assertEqual([file.name for file in self.root.iterdir()], ["data.txt"])
        program = checkpoint.prepare(self.root, "python", self.args)
        (self.root/"hold").touch()
        with subprocess.Popen([runtime_paths.execution_python(), "-I", "-B", "-"], cwd=self.root,
                              stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE) as child:
            try:
                child.stdin.write(program.code.encode())
                child.stdin.close()
                for index in (1, 2, 3):
                    self.assertEqual(child.stdout.readline().strip(), f"batch {index}".encode())
                self.assertIsNone(child.poll())
                summary = self.inspect()
                self.assertGreater(summary.pop("updatedAt"), 0)
                self.assertEqual(summary, dict(id="study", completed=2, total=6, sequence=2,
                                               mode="batches", source="checkpoint"))
            finally:
                child.kill()
                child.wait(10)
        (self.root/"hold").unlink()
        restored = self.execute()
        rng = random.Random(47)
        result = str(sum(rng.randrange(1000000) for _ in range(6)))
        self.assertEqual(restored["stdout"].splitlines(), [f"batch {i}" for i in range(3, 7)] + [result], restored)
        self.assertEqual(restored["checkpoint"]["completed"], 6)
        self.assertEqual(self.inspect()["completed"], 6)
        self.assertEqual(self.execute()["stdout"].strip(), result)

    def test_explicit_progress_rejects_regressions_and_changed_inputs(self):
        self.args["code"] = "sci_load(); sci_save(12, completed=4, total=8); sci_save(13, completed=3, total=8)"
        self.assertFalse(self.execute()["ok"])
        with patch.object(checkpoint, "sha256_file", wraps=checkpoint.sha256_file) as digest:
            self.assertEqual(self.inspect()["completed"], 4)
            self.assertEqual(self.inspect()["total"], 8)
            self.assertEqual(digest.call_count, 1)
            self.assertIsNone(self.inspect(code="print(0)"))
            (self.root/"data.txt").write_text("seed=123")
            self.assertIsNone(self.inspect())
            self.assertEqual(digest.call_count, 2)

    def test_old_record_no_progress_and_corrupted_counter_hidden(self):
        self.args["code"] = "sci_load(); sci_save({'secret':123})"
        self.assertTrue(self.execute()["ok"])
        self.assertIsNone(self.inspect()["completed"])
        self.assertNotIn("secret", json.dumps(self.inspect()))
        old, = self.root.glob(".sciauto-progress/*.bin")
        old.rename(self.root / (".sciauto-progress-" + old.name))
        self.assertEqual(self.inspect()["sequence"], 1)
        self.assertFalse(old.exists())
        self.args["checkpoint_id"] = "other"
        self.args["code"] = BATCH_CODE
        self.assertTrue(self.execute()["ok"])
        slot = self.root/".sciauto-progress"/(hashlib.sha256(b"other").hexdigest()+".bin")
        head, _, payload = slot.read_bytes().partition(b"\n")
        slot.write_bytes(head[:-1] + b"9\n" + payload)
        self.assertIsNone(self.inspect())
        with self.assertRaises(ValueError):
            self.execute()

    def test_batch_error_and_different_total_cannot_skip_or_publish(self):
        self.args["code"] = """import os
def step(state, index):
    if index==3: raise RuntimeError("invalid sample")
    return state+index
sci_run_batches(4 if os.path.isfile("extra") else 3, 0, step)
"""
        interrupted = self.execute()
        self.assertFalse(interrupted["ok"])
        self.assertIn("invalid sample", interrupted["stderr"])
        old = self.inspect()
        self.assertEqual(old["completed"], 2)
        (self.root / "extra").touch()
        mismatch = self.execute()
        self.assertFalse(mismatch["ok"])
        self.assertIn("total changed", mismatch["stderr"])
        self.assertEqual(self.inspect(), old)

    def test_only_valid_counters_and_totals_can_be_published(self):
        from workbench.program_runtime import _sci_program
        slot = self.root / "test.bin"
        for args in ((0, 0), (1, 0), (-1, 1), (0, 2**31), (1.5, 3), (True, 2), (2, 1)):
            with self.subTest(values=args):
                load, save = _sci_program(slot, "abc", 32768)
                load()
                with self.assertRaises(ValueError):
                    save(0, *args)
                self.assertFalse(slot.exists())
        load, save = _sci_program(slot, "abc", 32768)
        load()
        save(0, 0, 2)
        save(1, 1, 2)
        with self.assertRaises(ValueError):
            save(1, 1, 3)
        with self.assertRaises(ValueError):
            save(1, 0, 2)
        self.assertEqual(_sci_program(slot, "abc", 32768)[0](), 1)

    def test_read_r_envelope_never_decodes_user_payload(self):
        program = checkpoint.prepare(self.root, "r", self.args)
        path = self.root/program.relative
        # Deliberately opaque bytes. No interpreter object deserialization in the host.
        body = b"\x00\xfa\xda\x00\x00"
        counts = b"1 manual 10 100\n"
        digest = hashlib.md5(counts + body, usedforsecurity=False).hexdigest()
        path.write_bytes(f"SCI2 {program.identity} {digest} ".encode() + counts + body)
        summary = checkpoint.read_progress(self.root, "r", self.args)
        self.assertEqual((summary["completed"], summary["total"]), (10, 100))
        self.assertIsNone(self.inspect())
        self.assertIsNone(checkpoint.read_progress(self.root, "r", None))

    def test_staged_progress_is_visible_but_not_committed_until_verified(self):
        def stage(argv, root, guard, timeout, *, stdin_bytes, **options):
            stage_root = Path(argv[argv.index("-v")+1].removesuffix(":/workspace"))
            result = subprocess.run([runtime_paths.execution_python(), "-I", "-B", "-"], cwd=stage_root,
                                    input=stdin_bytes, capture_output=True, timeout=15)
            self.assertEqual(result.returncode, 0, result.stderr)
            guard()
            guard()  # A second adjacent admission check does not republish.
            self.assertFalse(list(self.root.glob(".sciauto-progress/*.bin")))
            self.assertEqual(self.inspect()["source"], "staged")
            self.assertEqual(self.inspect()["completed"], 6)
            return 0, "", ""
        with patch.object(tools, "_run_guarded_process", side_effect=stage), \
                patch.object(tools, "_kill_docker_container"), patch.object(tools, "_assert_docker_container_gone"):
            self.assertTrue(self.execute(use_docker=True)["ok"])
        self.assertEqual(self.inspect()["source"], "checkpoint")
        self.assertEqual(self.inspect()["completed"], 6)
