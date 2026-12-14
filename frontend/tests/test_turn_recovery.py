"""Receipt recovery for an ordinary message in an already open chat."""
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import patch

from .desktop_soak import TARGET_MODEL, fixture_library
from workbench.project import Busy


class TurnRecoveryTests(TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(TemporaryDirectory()))
        self.lib = fixture_library(self.root)
        self.pid = self.lib.create("会话恢复")["id"]
        self.chat = self.lib.new_chat(self.pid)["id"]
        self.version = self.lib.models(self.pid, self.chat)["version"]
        self.lib.choose(self.pid, self.chat, self.version, TARGET_MODEL)
        self.options = self.lib.conversation(self.pid, self.chat)["options"]
        self.model = self.enterContext(patch("workbench.jobs.Jobs._request",
                                             return_value=("end_turn", [{"type":"text","text":"已回答"}])))
        self.intent = "a"*32

    def send(self, token="a", track=True, question="问题"):
        return self.lib.send_turn(self.pid, self.chat, self.version, TARGET_MODEL, token*32, question,
                                  self.options, [], None, None, track)

    def pending(self):
        return self.lib.conversation(self.pid, self.chat)["pendingTurn"]

    def test_an_unconfirmed_turn_survives_restart_and_blocks_a_fresh_identifier(self):
        self.assertIsNone(self.pending())
        self.assertEqual(self.lib.turn_status(self.pid, self.chat, self.intent), {})
        result = self.send()
        self.assertEqual(result, dict(id=self.chat, project=self.pid, intent=self.intent, status="done"))
        self.lib = fixture_library(self.root)
        self.assertEqual(self.pending(), dict(id=self.chat, intent=self.intent))
        self.assertEqual(self.lib.turn_status(self.pid, self.chat, self.intent), result)
        self.assertEqual(self.send(), result)
        with self.assertRaises(Busy):
            self.send(question="不同内容")
        with self.assertRaisesRegex(Busy, "核对"):
            self.send("b")
        self.assertEqual(len(self.lib.history(self.pid, self.chat)["messages"]), 2)
        self.model.assert_called_once()
        for _ in range(2):
            self.assertTrue(self.lib.ack_turn(self.pid, self.chat, self.intent)["acknowledged"])
        self.assertIsNone(self.pending())
        self.assertEqual(self.send(), result)
        self.assertEqual(self.send("b")["status"], "done")
        self.lib.ack_turn(self.pid, self.chat, self.intent)
        self.assertEqual(self.pending()["intent"], "b"*32)
        self.assertEqual(self.model.call_count, 2)

    def test_scope_and_permission_generation_are_not_interchangeable(self):
        self.send()
        other = self.lib.new_chat(self.pid)["id"]
        self.assertIsNone(self.lib.conversation(self.pid, other)["pendingTurn"])
        for chat, token in [(other, self.intent), (self.chat, "d"*32)]:
            self.assertEqual(self.lib.turn_status(self.pid, chat, token), {})
            with self.assertRaises(Busy):
                self.lib.ack_turn(self.pid, chat, token)
        self.assertIsNotNone(self.pending())
        with self.lib.selected(self.pid) as (p, _, _), p.transaction(write=True) as db:
            db.execute("UPDATE jobs SET generation=generation-1")
        self.assertIsNone(self.pending())
        with self.assertRaises(Busy):
            self.lib.ack_turn(self.pid, self.chat, self.intent)
        with self.assertRaises(Busy):
            self.send()
        self.model.assert_called_once()

    def test_old_clients_cannot_duplicate_an_unconfirmed_message(self):
        self.send()
        with self.assertRaisesRegex(Busy, "核对"):
            self.send("b", track=False)
        with self.assertRaisesRegex(Busy, "核对"):
            self.lib.send(self.pid, self.chat, self.version, TARGET_MODEL, "c"*32, "问题")
        self.model.assert_called_once()

    def test_a_stale_conversation_snapshot_cannot_bypass_an_unconfirmed_first_turn(self):
        result = self.lib.start_home_turn(self.pid, self.version, TARGET_MODEL, "d"*32, "问题", None, [],
                                          self.options, track_receipt=True)
        self.chat = result["id"]
        with self.assertRaisesRegex(Busy, "核对"):
            self.send()
        self.model.assert_called_once()
        self.lib.ack_home_turn(self.pid, self.chat, "d"*32)
        self.assertEqual(self.send()["status"], "done")

    def test_malformed_chat_id_is_a_client_error(self):
        for chat in (1, True, [], {}, "bad"):
            with self.assertRaises(ValueError):
                self.lib.turn_status(self.pid, chat, self.intent)

    def test_pending_or_uncertain_jobs_require_a_terminal_result(self):
        self.send()
        for state in ("queued", "armed", "sent", "unknown"):
            with self.lib.selected(self.pid) as (p, _, _), p.transaction(write=True) as db:
                db.execute("UPDATE jobs SET status=?", (state,))
            self.assertEqual(self.lib.turn_status(self.pid, self.chat, self.intent)["status"], state)
            with self.assertRaises(Busy):
                self.lib.ack_turn(self.pid, self.chat, self.intent)
            self.assertIsNotNone(self.pending())
        with self.lib.selected(self.pid) as (p, _, _), p.transaction(write=True) as db:
            db.execute("UPDATE jobs SET status='stopped'")
        self.lib.ack_turn(self.pid, self.chat, self.intent)
        self.assertIsNone(self.pending())

    def test_invalid_flags_rollback_and_legacy_clients_leave_no_receipt(self):
        for flag in ("false", 1, None):
            with self.assertRaises(ValueError):
                self.send(track=flag)
        with patch("workbench.turns.agent_tools.bind_task_db", side_effect=RuntimeError("rollback")):
            with self.assertRaisesRegex(RuntimeError, "rollback"):
                self.send()
        self.assertIsNone(self.pending())
        self.model.assert_not_called()
        self.assertEqual(self.send(track=False), {"status":"done"})
        self.assertIsNone(self.pending())
        self.send("b")
        self.lib.delete_task(self.pid, self.chat)
        self.assertEqual(self.lib.open(self.pid)["chats"], [])

    def test_failed_turn_can_be_acknowledged_without_losing_failure_status(self):
        self.model.side_effect = ValueError("offline")
        result = self.send()
        self.assertEqual(result["status"], "failed")
        self.assertEqual(self.lib.turn_status(self.pid, self.chat, self.intent), result)
        self.lib.ack_turn(self.pid, self.chat, self.intent)
        self.assertIsNone(self.pending())
