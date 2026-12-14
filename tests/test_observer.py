from pathlib import Path
import unittest


class PublicReceiptTests(unittest.TestCase):
    def test_fault_after_admission_denies_next_grant_and_drains_to_release(self):
        import io
        import json
        import os
        from unittest.mock import Mock, patch
        from native.observe import Conversation
        ready = {"event": "source-ready", "pid": 42, "observer_pid": os.getpid(), "assets": 3}
        frames = [ready, {"event": "bad"}, {"event": "check-grant"},
                  {"event": "challenge", "ok": False, "unknown": False, "rounds": [], "error_class": "PermissionError"},
                  {"event": "source-released", "retained": 0}]
        process = Mock(pid=42, stdin=io.BytesIO(), stdout=[json.dumps(f) for f in frames])
        receipt = {"mode": "live", "checks": 0, "source_ready": False, "source_released": False, "result": None}
        with patch("native.observe.record"), patch("builtins.print"):
            Conversation(receipt, process, 3, None, Path("unused")).consume()
        self.assertTrue(receipt["supervision_error"])
        self.assertTrue(receipt["source_released"])
        self.assertEqual([{"mode": "live"}, {"grant": False}],
                         [json.loads(line) for line in process.stdin.getvalue().splitlines()])

    def test_offline_gate_requires_exact_test_ids_and_success(self):
        from native.observe import offline_result
        expected = ["module.Example.test_one"]
        correct = {"event": "offline", "ok": True, "cases": 1, "executed": expected, "failures": []}
        self.assertTrue(offline_result(correct, expected)["ok"])
        for edit in ({"ok": "true"}, {"executed": []}, {"cases": 0}, {"failures": expected}):
            self.assertFalse(offline_result({**correct, **edit}, expected)["ok"])

    def test_live_receipt_projects_only_fixed_public_facts(self):
        # The observer runs outside the frozen image; exercise its own public boundary on the host.
        from native import observe as observer
        round_data = {"write_attempted": True, "http_complete": False, "message_complete": False}
        public = observer.public_failure({"event": "challenge", "ok": False, "error_class": "MessageError",
                                          "unknown": True, "rounds": [{**round_data, "text": "fixture"}],
                                          "body": "fixture"})
        self.assertEqual({"event": "challenge", "ok": False, "error_class": "MessageError",
                          "unknown": True, "rounds": [round_data]}, public)
