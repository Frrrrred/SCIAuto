"""Synthetic workstations exercise the real local RPC, peer, claims and receipts."""
import hashlib
import json
from pathlib import Path
from unittest import TestCase
from unittest.mock import patch

from frontend.tests import test_remote_blocks as fixture
from local_backend import Library
import local_ssh_transport as transport
from local_ssh_transport import project_request
import remote_project_runtime as peer
from workbench.project import Busy


def output(path, check="nonempty"):
    return {"path": path, "check": check}


class ResultEvidence(TestCase):
    def setUp(self):
        self.c = fixture.BlockSync()
        self.addCleanup(self.c.doCleanups)
        self.c.setUp()
        self.enterContext(patch("shutil.which", return_value=None))
        self.script = "计算 A.py"
        self.cmd = ["python3", "./" + self.script]
        self.parameters = dict(command=self.cmd, timeoutSec=120, commandAttempt="a"*32, priorCommand=None)

    def seed(self, code):
        (self.c.src / self.script).write_text("from pathlib import Path\n" + code, encoding="utf-8")
        (self.c.src / "inputs.txt").write_text("frozen", encoding="utf-8")
        saved = self.c.finish()
        self.root = Path(saved["directory"])
        self.remote_id = self.root.name.removeprefix("sciauto-r3-")
        self.files = self.root / "files"

    def execute(self, expected=None, **opts):
        if expected is not None:
            opts["expectedOutputs"] = expected
        return self.c.call("run-command", **dict(self.parameters, **opts))

    def reopen(self):
        self.c.lib = Library(self.c.base / "client", [])
        return self.c.call("list-artifacts")

    def test_exit_zero_without_outputs_needs_manual_review(self):
        self.seed("print('done')")
        reply = self.execute()
        self.assertEqual(reply["exitCode"], 0)
        self.assertEqual(reply["verification"]["status"], "unverified")
        self.assertEqual(reply["verification"]["outputs"], [])

    def test_result_strictly_binds_attempt_copy_host_directory_and_input_versions(self):
        self.seed("Path('结果 50%.json').write_text('{\"value\": 1}')\nPath('old').write_text('changed')")
        (self.files / "old").write_text("prior")
        declared = [output("结果 50%.json", "json"), output("old")]
        reply = self.execute(declared)
        proof = reply["verification"]
        self.assertEqual(proof["status"], "verified")
        self.assertEqual((proof["attempt"], proof["remoteId"], proof["script"]), ("a"*32, self.remote_id, self.script))
        self.assertEqual(Path(proof["cwd"]), self.files.resolve())
        self.assertEqual(proof["host"], reply["host"])
        self.assertRegex(proof["inputsSha256"], "^[0-9a-f]{64}$")
        self.assertEqual(proof["scriptSha256"], hashlib.sha256((self.files / self.script).read_bytes()).hexdigest())
        self.assertEqual([row["state"] for row in proof["outputs"]], ["new", "updated"])
        self.assertEqual(proof["outputs"][1]["beforeSha256"], hashlib.sha256(b"prior").hexdigest())
        self.assertEqual(self.reopen()["commandStatus"]["verification"], proof)
        self.assertNotIn("frozen", json.dumps(proof))

    def test_missing_empty_unchanged_and_invalid_json_are_distinct(self):
        self.seed("Path('empty').touch()\nPath('bad').write_text('not-json')\nPath('old').write_text('same')")
        (self.files / "old").write_text("same")
        reply = self.execute([output("absent"), output("empty"), output("old"), output("bad", "json")])
        self.assertEqual(reply["exitCode"], 0)
        proof = reply["verification"]
        self.assertEqual(proof["status"], "failed")
        self.assertEqual([item["state"] for item in proof["outputs"]], ["missing", "empty", "unchanged", "invalid"])
        self.assertFalse(any(item["valid"] for item in proof["outputs"]))

    def test_nonzero_with_partial_output_is_not_verified(self):
        self.seed("Path('partial').write_text('some')\nraise SystemExit(4)")
        result = self.execute([output("partial")])
        self.assertEqual(result["exitCode"], 4)
        self.assertEqual(result["verification"]["status"], "failed")
        self.assertEqual(result["verification"]["outputs"][0]["state"], "new")

    def test_input_mutation_during_execution_blocks_verification(self):
        self.seed("Path('inputs.txt').write_text('mutated')\nPath('actual').write_text('some')")
        proof = self.execute([output("actual")])["verification"]
        self.assertFalse(proof["inputsStable"])
        self.assertNotEqual(proof["status"], "verified")

    def test_declaring_a_synchronized_input_as_output_cannot_mask_an_input_change(self):
        self.seed("Path('inputs.txt').write_text('modified')")
        with patch.object(peer.subprocess, "run") as launched, self.assertRaises(ValueError):
            self.execute([output("inputs.txt")])
        launched.assert_not_called()
        self.assertEqual((self.files / "inputs.txt").read_text(), "frozen")
        self.assertNotIn("commandStatus", self.reopen())

    def test_lost_preflight_refusal_recovers_the_previous_receipt_not_a_new_attempt(self):
        self.seed("with open('count','a') as out: out.write('x')")
        self.execute([output("count")])
        previous = self.reopen()["commandStatus"]
        def drop(*args):
            self.c.dispatch(*args)
            raise TimeoutError("lost rejection")
        with patch.object(transport, "project_request", side_effect=drop), self.assertRaises(TimeoutError):
            self.execute([output("inputs.txt")], commandAttempt="b"*32, priorCommand="a"*32)
        self.assertEqual((self.files / "count").read_text(), "x")
        status = self.reopen()
        self.assertEqual(status["rejectedAttempt"], "b"*32)
        self.assertEqual(status["commandStatus"], previous)
        self.execute([output("count")], commandAttempt="c"*32, priorCommand="a"*32)
        self.assertEqual((self.files / "count").read_text(), "xx")

    def test_extra_log_is_not_an_input_and_nonstandard_json_is_invalid(self):
        self.seed("Path('log').write_text('trace')\nPath('out').write_text('NaN')")
        proof = self.execute([output("out", "json")])["verification"]
        self.assertTrue(proof["inputsStable"])
        self.assertEqual(proof["outputs"][0]["state"], "invalid")

    def test_contradictory_outcome_with_recomputed_digest_is_not_a_receipt(self):
        self.seed("Path('out').write_text('ok')")
        def alter(*args):
            result = self.c.dispatch(*args)
            proof = result["verification"]
            proof["outputs"][0].update(state="missing", bytes=0)
            proof.pop("evidenceSha256")
            proof["evidenceSha256"] = hashlib.sha256(peer.encoded(proof)).hexdigest()
            return result
        with patch.object(transport, "project_request", side_effect=alter), self.assertRaises(Busy):
            self.execute([output("out")])

    def test_untrusted_receipt_requires_a_complete_identity_and_consistent_file_history(self):
        import copy
        import remote_verification as verification

        self.seed("Path('out').write_text('ok')")
        declared = [output("out")]
        real = self.execute(declared)["verification"]
        contract = verification.contract(dict(self.parameters, expectedOutputs=declared, intent=self.remote_id, expected=0))
        self.assertTrue(verification.valid(real, contract, 0))
        self.assertFalse(verification.valid(real, None, 0))
        self.assertFalse(verification.valid(None, contract, 0))
        self.assertFalse(verification.valid(dict(real, status="changed"), contract, 0))
        for label, corrupt in (
            ("missing attempt", lambda p: p.pop("attempt")),
            ("missing output check", lambda p: p["outputs"][0].pop("check")),
            ("wrong working directory", lambda p: p.update(cwd="/tmp/other")),
            ("unknown inputs", lambda p: p.update(inputCount=0)),
            ("untyped input state", lambda p: p.update(inputsStable=1)),
            ("zero bytes", lambda p: p["outputs"][0].update(bytes=0)),
            ("not a byte count", lambda p: p["outputs"][0].update(bytes=True)),
            ("updated without an old hash", lambda p: p["outputs"][0].update(state="updated")),
        ):
            with self.subTest(reason=label):
                candidate = copy.deepcopy(real)
                corrupt(candidate)
                candidate.pop("evidenceSha256")
                candidate["evidenceSha256"] = verification.digest(candidate)
                self.assertFalse(verification.valid(candidate, contract, 0))

    def test_linked_output_is_unavailable_even_if_the_script_exits_normally(self):
        self.seed("Path('out').hardlink_to('inputs.txt')")
        reply = self.execute([output("out")])
        self.assertEqual(reply["exitCode"], 0)
        proof = reply["verification"]
        self.assertEqual(proof["status"], "failed")
        self.assertEqual(proof["outputs"][0]["state"], "unavailable")
        self.assertFalse(proof["inputsStable"])

    def test_authorization_changed_during_baseline_capture_prevents_launch(self):
        self.seed("Path('out').write_text('ok')")
        import remote_verification
        original = remote_verification.capture
        def revoke(path, req):
            baseline = original(path, req)
            from contextlib import closing
            with closing(peer.database(path)) as db, db:
                db.execute("UPDATE access SET generation=generation+1")
            return baseline
        with patch.object(remote_verification, "capture", side_effect=revoke), self.assertRaises(peer.GrantDenied):
            self.execute([output("out")])
        self.assertFalse((self.files / "out").exists())

    def test_forbidden_declarations_are_rejected_before_transport(self):
        self.seed("print('nothing')")
        self.c.sent.clear()
        for bad in ([output(s)] for s in ["../a", "/abs", ".sciauto/local", "a\\b", self.script, "a//b"]):
            with self.subTest(bad=bad), self.assertRaises(ValueError):
                self.execute(bad)
        for bad in ([output("a"), output("a")], [output("a", "command")], [output(str(i)) for i in range(17)]):
            with self.subTest(bad=bad), self.assertRaises(ValueError):
                self.execute(bad)
        self.assertEqual(self.c.sent, [])

    def test_lost_reply_recovers_frozen_verification_and_never_resubmits(self):
        self.seed("with open('count', 'a') as f: f.write('x')")
        def drop(*args):
            self.c.dispatch(*args)
            raise TimeoutError("lost after publication")
        with patch.object(transport, "project_request", side_effect=drop), self.assertRaises(TimeoutError):
            self.execute([output("count")])
        with self.assertRaises(Busy):
            self.execute([output("count")], commandAttempt="b"*32)
        status = self.reopen()["commandStatus"]
        self.assertEqual(status["verification"]["status"], "verified")
        self.assertEqual((self.files / "count").read_text(), "x")
        self.assertEqual(status, self.reopen()["commandStatus"])

    def test_mismatched_verification_cannot_clear_an_unknown_attempt(self):
        self.seed("Path('result').write_text('x')")
        def swap(*args):
            reply = self.c.dispatch(*args)
            reply["verification"]["attempt"] = "f"*32
            return reply
        with patch.object(transport, "project_request", side_effect=swap), self.assertRaises(Busy):
            self.execute([output("result")])
        with self.assertRaises(Busy):
            self.execute([output("result")], commandAttempt="b"*32)
        self.assertEqual(self.reopen()["commandStatus"]["verification"]["attempt"], "a"*32)

    def batch(self):
        return self.c.call("run-command", command=self.cmd, timeoutSec=3600, batchScript=self.script,
                           batchAttempt="b"*32, priorAttempt=None, expectedOutputs=[output("result")])

    def test_batch_lost_reply_reopens_same_attempt_and_verification(self):
        self.seed("sci_run_batches(2, 0, lambda s, i: s+i)\nPath('result').write_text('ok')")
        def exchange(row, password, command, frame, timeout, **kw):
            n, data = frame.split(b"\n", 1)
            req = json.loads(data[int(n):])
            response = self.c.dispatch(row, password, req)
            if req["op"] == "run-command":
                self.assertEqual(response["verification"], response["checkpoint"]["verification"])
                raise TimeoutError("lost after publication")
            return json.dumps({"ok": dict(response, intent=req["intent"])}).encode()
        with patch.object(transport, "project_request", project_request), patch.object(transport, "exchange", side_effect=exchange):
            with self.assertRaises(TimeoutError):
                self.batch()
            self.assertEqual(self.reopen()["batchStatus"]["attempt"], "b"*32)
            with self.assertRaises(Busy):
                self.execute()
            state = self.c.call("batch-progress", batchScript=self.script)
            self.assertEqual(state["verification"]["status"], "verified")
            self.assertTrue(state["finished"])
            self.assertNotIn("batchStatus", self.reopen())
            self.assertEqual(self.c.call("batch-progress", batchScript=self.script), state)

    def test_unacknowledged_batch_blocks_both_modes_after_restart(self):
        self.seed("sci_run_batches(1, 0, lambda s, i: s+i)")
        with patch.object(transport, "project_request", side_effect=TimeoutError), self.assertRaises(TimeoutError):
            self.batch()
        self.assertEqual(self.reopen()["batchStatus"]["state"], "unknown")
        self.c.call("batch-progress", batchScript=self.script)
        with self.assertRaises(Busy):
            self.batch()
        with self.assertRaises(Busy):
            self.execute()

    def test_invalid_completion_claim_keeps_batch_locked_until_real_progress_is_read(self):
        self.seed("sci_run_batches(1, 0, lambda s, i: s+i)\nPath('result').write_text('ready')")
        import remote_batch
        def incorrect(row, password, args):
            result = self.c.dispatch(row, password, remote_batch.attach(args))
            result["checkpoint"]["completed"] = 0
            return result
        with patch.object(transport, "project_request", side_effect=incorrect), self.assertRaises(Busy):
            self.batch()
        self.assertEqual(self.reopen()["batchStatus"]["attempt"], "b"*32)
        status = self.c.call("batch-progress", batchScript=self.script)
        self.assertEqual(status["verification"]["status"], "verified")
        self.assertNotIn("batchStatus", self.reopen())

    def test_cross_attempt_and_malformed_batch_responses_cannot_release_a_reservation(self):
        import remote_batch
        for index, change in enumerate(("not a checkpoint", "other attempt", "missing proof"), 1):
            with self.subTest(change=change):
                (self.c.src / self.script).write_text("sci_run_batches(1, 0, lambda s, i: s+i)", encoding="utf-8")
                self.c.finish(n=index)
                def wrong(row, password, args):
                    result = self.c.dispatch(row, password, remote_batch.attach(args))
                    if change == "not a checkpoint":
                        result["checkpoint"] = None
                    elif change == "other attempt":
                        result["checkpoint"]["attempt"] = "c"*32
                    else:
                        result["verification"].pop("inputsSha256")
                    return result
                with patch.object(transport, "project_request", side_effect=wrong), self.assertRaises(Busy):
                    self.c.call("run-command", n=index, command=self.cmd, timeoutSec=3600, batchScript=self.script,
                                batchAttempt="b"*32, priorAttempt=None)
                self.assertEqual(self.c.call("list-artifacts", n=index)["batchStatus"]["attempt"], "b"*32)

    def test_path_replaced_after_validation_is_not_downloaded_as_the_checked_result(self):
        self.seed("Path('result').write_text('validated')")
        digest = self.execute([output("result")])["verification"]["outputs"][0]["sha256"]
        target = dict(artifact="files/result", expectedSha256=digest)
        (self.files / "result").write_text("replacement")
        for op in ("download-artifact", "fetch-result"):
            with self.subTest(op=op), self.assertRaisesRegex(Busy, "核验"):
                self.c.call(op, **target)
        self.assertFalse((self.c.src / "result").exists())
        (self.files / "result").write_text("validated")
        self.assertEqual(self.c.call("download-artifact", **target)["sha256"], digest)
        self.assertEqual(self.c.call("fetch-result", **target)["sha256"], digest)
        self.assertEqual((self.c.src / "result").read_text(), "validated")

    def test_interrupted_download_keeps_the_first_verification_digest_on_resume(self):
        import remote_blocks
        self.seed("Path('result').write_bytes(b'x' * " + str(remote_blocks.BLOCK + 1) + ")")
        digest = self.execute([output("result")])["verification"]["outputs"][0]["sha256"]
        target = dict(artifact="files/result")
        first = self.c.call("fetch-result", expectedSha256=digest, **target)
        self.assertTrue(first["pending"])
        with self.assertRaisesRegex(Busy, "核验"):
            self.c.call("fetch-result", expectedSha256="f"*64, **target)
        self.assertFalse((self.c.src / "result").exists())
        self.assertEqual(self.c.call("fetch-result", **target)["sha256"], digest)

    def replacement(self):
        import remote_blocks
        size = remote_blocks.BLOCK + 7
        self.seed("out = Path('result')\n"
                  f"out.write_bytes((b'B' if out.exists() else b'A') * {size})")
        target = dict(artifact="files/result")
        first = self.execute([output("result")])["verification"]["outputs"][0]
        self.assertTrue(self.c.call("fetch-result", expectedSha256=first["sha256"], **target)["pending"])
        result = self.execute([output("result")], commandAttempt="b"*32, priorCommand="a"*32)
        second = result["verification"]["outputs"][0]
        self.assertEqual(second["state"], "updated")
        self.assertEqual(second["beforeSha256"], first["sha256"])
        self.assertEqual(self.reopen()["commandStatus"]["verification"], result["verification"])
        return target, second, size

    def test_verified_replacement_retires_only_the_matching_older_partial_download(self):
        import remote_blocks
        target, second, size = self.replacement()
        with self.assertRaisesRegex(Busy, "^旧版下载进度已失效，请重新取回当前版本。$"):
            self.c.call("fetch-result", expectedSha256=second["sha256"], **target)
        self.assertFalse((self.c.src / "result").exists())
        self.assertNotIn("downloads", self.c.call("copy-history")["items"][0])
        repeated = self.c.call("fetch-result", expectedSha256=second["sha256"], **target)
        self.assertEqual(repeated["doneBytes"], remote_blocks.BLOCK)
        final = self.c.call("fetch-result", expectedSha256=second["sha256"], **target)
        self.assertEqual(final["sha256"], second["sha256"])
        self.assertEqual((self.c.src / "result").read_bytes(), b"B" * size)

    def test_late_replacement_probe_never_discards_newer_download_progress(self):
        target, second, _ = self.replacement()
        target["expectedSha256"] = second["sha256"]

        def another_window(row, pwd, request):
            original = self.c.dispatch(row, pwd, request)
            with patch.object(transport, "project_request", self.c.dispatch):
                with self.assertRaisesRegex(Busy, "旧版下载进度已失效"):
                    self.c.call("fetch-result", **target)
                self.assertTrue(self.c.call("fetch-result", **target)["pending"])
            return original

        with patch.object(transport, "project_request", side_effect=another_window), \
                self.assertRaisesRegex(Busy, "同步进度已更新"):
            self.c.call("fetch-result", **target)
        self.assertEqual(self.c.call("fetch-result", **target)["sha256"], second["sha256"])

    def test_unstable_replacement_probe_keeps_the_original_verified_partial(self):
        import remote_blocks
        self.seed(f"Path('result').write_bytes(b'A' * {remote_blocks.BLOCK + 1})")
        digest = self.execute([output("result")])["verification"]["outputs"][0]["sha256"]
        target = dict(artifact="files/result")
        self.assertTrue(self.c.call("fetch-result", expectedSha256=digest, **target)["pending"])
        probes = []
        def changing(row, pwd, request):
            probes.append(request["offset"])
            return dict(self.c.dispatch(row, pwd, request), changed=True)
        with patch.object(transport, "project_request", side_effect=changing), self.assertRaises(Busy):
            self.c.call("fetch-result", expectedSha256="f"*64, **target)
        self.assertEqual(probes, [0])
        self.assertEqual(self.c.call("fetch-result", expectedSha256=digest, **target)["sha256"], digest)

    def test_bad_requested_digest_rejected_before_any_transport(self):
        self.seed("print('nothing')")
        self.c.sent.clear()
        with self.assertRaises(ValueError):
            self.c.call("download-artifact", artifact="files/result", expectedSha256="not-a-digest")
        self.assertFalse(self.c.sent)

    def test_isolated_wire_bundle_supports_declared_outputs_recovery_and_batch_progress(self):
        import subprocess
        import sys

        # The only code available to this isolated peer is the shipping SSH frame.
        bootstrap = """import json, pathlib, sys
source = sys.stdin.buffer
program = source.read(int(source.readline()))
ns = {"__name__": "workstation"}
exec(program, ns)
request = json.loads(source.read())
result = ns["dispatch"](pathlib.Path.cwd(), request)
print(json.dumps({"ok":dict(result, intent=request["intent"])}))
"""
        def local(_row, _pwd, _command, frame, _timeout):
            proc = subprocess.run([sys.executable, "-I", "-B", "-c", bootstrap],
                                  cwd=self.c.home, input=frame, capture_output=True, timeout=20)
            self.assertEqual(proc.returncode, 0, proc.stderr)
            if json.loads(proc.stdout)["ok"].get("commandAttempt"):
                raise TimeoutError("published without receipt")
            return proc.stdout

        self.seed("Path('ordinary.txt').write_text('ready')")
        with patch.object(transport, "project_request", project_request), patch.object(transport, "exchange", side_effect=local):
            with self.assertRaises(TimeoutError):
                self.execute([output("ordinary.txt")])
            proof = self.reopen()["commandStatus"]["verification"]
            self.assertEqual(proof["status"], "verified")
            self.assertEqual(proof["attempt"], "a"*32)
        (self.c.src / self.script).write_text(
            "sci_run_batches(2, 0, lambda s, i: s+i)\nopen('result','w').write('ok')", encoding="utf-8")
        self.c.finish(n=2)
        with patch.object(transport, "project_request", project_request), patch.object(transport, "exchange", side_effect=local):
            reply = self.c.call("run-command", n=2, command=self.cmd, timeoutSec=3600, batchScript=self.script,
                                batchAttempt="b"*32, priorAttempt=None, expectedOutputs=[output("result")])
            status = self.c.call("batch-progress", n=2, batchScript=self.script)
        self.assertEqual(reply["verification"], status["verification"])
        self.assertEqual(status["verification"]["status"], "verified")
