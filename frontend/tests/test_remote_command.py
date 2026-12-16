"""Local replay of the ordinary SSH script path, never contacting a real host."""
from pathlib import Path
from unittest import TestCase
from unittest.mock import patch

from frontend.tests import test_remote_blocks as fixture
from local_backend import Library
import local_ssh_transport as transport
import remote_project_runtime as peer
from workbench.project import Busy


class CommandLink(TestCase):
    def setUp(self):
        self.c = fixture.BlockSync()
        self.addCleanup(self.c.doCleanups)
        self.c.setUp()
        (self.c.src / "compute.py").write_text(
            "with open('iterations.txt','a') as f: f.write('x')\nprint(sum(range(5)))")
        self.root = Path(self.c.finish()["directory"])
        self.args = dict(command=["python3", "./compute.py"], timeoutSec=120,
                         commandAttempt="a"*32, priorCommand=None)
        self.calls = self.root / "files" / "iterations.txt"
        self.enterContext(patch("shutil.which", return_value=None))

    def run_script(self, **extra):
        return self.c.call("run-command", **dict(self.args, **extra))

    def reopen(self):
        self.c.lib = Library(self.c.base / "client", [])
        return self.c.call("list-artifacts")["commandStatus"]

    def lose_reply(self, *, arrived=True):
        def disconnect(*args):
            if arrived:
                self.c.dispatch(*args)
            raise TimeoutError("lost reply")
        with patch.object(transport, "project_request", side_effect=disconnect):
            with self.assertRaises(TimeoutError):
                self.run_script()

    def test_lost_reply_recovers_after_restart_and_rejects_outdated_confirmations(self):
        self.lose_reply()
        with self.assertRaises(Busy):
            self.run_script(commandAttempt="b"*32)
        status = self.reopen()
        self.assertEqual(status, dict(attempt="a"*32, state="finished", exitCode=0))
        self.assertEqual(self.calls.read_text(), "x")
        with self.assertRaises(Busy):
            self.run_script(commandAttempt="b"*32)
        result = self.run_script(commandAttempt="b"*32, priorCommand="a"*32)
        self.assertEqual(result["stdout"].strip(), "10")
        self.assertEqual(result["commandAttempt"], "b"*32)
        self.assertEqual(result["timeoutSec"], 120)
        self.assertEqual(self.calls.read_text(), "xx")
        with self.assertRaises(Busy):
            self.run_script(commandAttempt="b"*32, priorCommand="b"*32)
        self.assertEqual(self.reopen()["attempt"], "b"*32)
        self.assertEqual(self.calls.read_text(), "xx")

    def test_no_peer_acknowledgement_stays_unknown_across_restart_and_mode_switch(self):
        self.lose_reply(arrived=False)
        self.assertEqual(self.reopen(), dict(attempt="a"*32, state="unknown"))
        with self.assertRaises(Busy):
            self.run_script(commandAttempt="b"*32, priorCommand="a"*32)
        with self.assertRaises(Busy):
            self.c.call("run-command", command=self.args["command"], batchScript="compute.py",
                        batchAttempt="c"*32, priorAttempt=None)
        self.assertFalse(self.calls.exists())

    def test_changed_receipt_never_confirms_the_previous_attempt(self):
        import json
        self.lose_reply()
        path = self.root / "last-command-result.json"
        raw = path.read_bytes()
        saved = json.loads(raw)
        for override in (dict(commandAttempt="b"*32), dict(timeoutSec=60),
                         dict(command=["python3", "./other.py"]), dict(exitCode=False), dict(exitCode=9)):
            with self.subTest(override=override):
                path.write_text(json.dumps(dict(saved, **override)))
                self.assertEqual(self.reopen()["state"], "unknown")
        path.write_bytes(raw)
        self.assertEqual(self.reopen()["state"], "finished")
        self.assertEqual(self.calls.read_text(), "x")

    def test_invalid_parameters_fail_before_dispatch(self):
        self.c.sent.clear()
        for override in (dict(commandAttempt=None), dict(timeoutSec=3601), dict(timeoutSec=True),
                         dict(command=["python3", "./../escape.py"]), dict(command=["Rscript", "./compute.py"]),
                         dict(batchAttempt="a"*32,batchScript="compute.py")):
            with self.subTest(override=override), self.assertRaises(ValueError):
                self.run_script(**override)
        self.assertEqual(self.c.sent, [])
        self.assertEqual(self.run_script()["exitCode"], 0)

    def test_direct_reply_is_bound_to_exact_payload_attempt_and_integer_exit(self):
        receipt = dict(self.args, exitCode=0)
        def changed(row, password, request):
            return dict(self.c.dispatch(row, password, request), timeoutSec=15)
        with patch.object(transport, "project_request", side_effect=changed):
            with self.assertRaises(Busy):
                self.run_script()
        for override in (dict(commandAttempt="f"*32), dict(exitCode=True), dict(timeoutSec=15)):
            def wrong_listing(row, password, request):
                return dict(artifacts=[], commandReceipt=dict(receipt, **override))
            with self.subTest(override=override), patch.object(transport, "project_request", side_effect=wrong_listing):
                self.assertEqual(self.reopen()["state"], "unknown")
        self.assertEqual(self.reopen()["state"], "finished")
        self.assertEqual(self.calls.read_text(), "x")

    def test_inflight_query_and_peer_replay_do_not_start_a_second_task(self):
        records = []
        def dispatch(row, password, request):
            if request["op"] == "run-command":
                records.append(request)
            return self.c.dispatch(row, password, request)
        original = peer.run_command_task
        def observe(path, req):
            self.assertEqual(self.c.call("list-artifacts")["commandStatus"]["state"], "unknown")
            return original(path, req)
        with patch.object(transport, "project_request", side_effect=dispatch), patch.object(peer, "run_command_task", observe):
            self.run_script()
        with self.assertRaises(ValueError):
            peer.dispatch(self.c.home, records[0])
        self.assertEqual(self.calls.read_text(), "x")
        self.assertNotIn("compute.py", str(self.c.call("copy-history")))
