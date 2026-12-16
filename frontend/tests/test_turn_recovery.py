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

    def interrupted(self, home=False, *, track=True):
        def interrupt(task, stack):
            task.receipt.write_attempted = True
            raise OSError("lost response")
        self.model.side_effect = interrupt
        if home:
            result = self.lib.start_home_turn(self.pid, self.version, TARGET_MODEL, self.intent, "问题",
                                              None, [], self.options, track_receipt=track)
            self.chat = result["id"]
        else:
            result = self.send(track=track)
        self.model.side_effect = None
        self.assertEqual(result["status"], "unknown")
        return next(iter(self.lib.uncertain))

    def test_interrupted_first_message_can_be_released_without_replay(self):
        job = self.interrupted(home=True)
        view = self.lib.conversation(self.pid, self.chat)
        self.assertEqual(view["messages"], [])
        self.assertIsNone(view["stopId"])
        self.assertEqual(view.get("unconfirmedJob"), job)
        summary = next(c for c in self.lib.open(self.pid)["chats"] if c["id"] == self.chat)
        self.assertEqual(summary["active"], "unknown")
        with self.assertRaises(Busy):
            self.lib.ack_home_turn(self.pid, self.chat, self.intent)
        released = self.lib.release_unconfirmed_turn(self.pid, self.chat, job)
        self.assertEqual(released, dict(project=self.pid, chat=self.chat, job=job, released=True,
                                        homeIntent=self.intent))
        self.assertFalse(self.lib.uncertain)
        self.assertFalse(self.lib.open(self.pid)["pendingHome"])
        self.assertIsNone(self.lib.conversation(self.pid, self.chat)["active"])
        self.assertEqual(self.lib.home_status(self.pid, self.intent)["status"], "stopped")
        self.assertEqual(self.lib.start_home_turn(self.pid, self.version, TARGET_MODEL, self.intent, "问题",
                                                  None, [], self.options, track_receipt=True)["status"], "stopped")
        self.model.assert_called_once()
        self.assertEqual(self.send("b")["status"], "done")

    def test_shutdown_never_waits_for_its_own_gateway_or_confirms_on_behalf_of_user(self):
        from dataclasses import replace
        from workbench.identity import current_process
        catalog = self.lib.manager.catalogue(self.lib.endpoint)
        self.lib.manager.catalogue = lambda endpoint: replace(catalog, process=current_process())
        self.version = self.lib.models(self.pid, self.chat)["version"]
        job = self.interrupted()
        with patch("local_backend.time.sleep", side_effect=AssertionError("waiting for self")), patch("builtins.print"):
            self.lib.wait_for_exit()
        self.assertFalse(self.lib.uncertain)
        self.assertEqual(self.lib.conversation(self.pid, self.chat)["unconfirmedJob"], job)
        self.assertEqual(self.pending()["intent"], self.intent)

    def test_transaction_failure_keeps_held_owner_and_pending_receipt(self):
        job = self.interrupted()
        with patch("workbench.turn_permission.settle", side_effect=RuntimeError("rollback")):
            with self.assertRaisesRegex(RuntimeError, "rollback"):
                self.lib.release_unconfirmed_turn(self.pid, self.chat, job)
        self.assertEqual(self.pending()["intent"], self.intent)
        self.assertIn(job, self.lib.uncertain)
        self.assertEqual(self.lib.release_unconfirmed_turn(self.pid, self.chat, job)["turnIntent"], self.intent)

    def test_manager_cleanup_error_cannot_resurrect_a_committed_release(self):
        job = self.interrupted()
        jobs, _ = self.lib.uncertain[job]
        def broken_close():
            raise OSError("close failed")
        jobs._owners[job].callback(broken_close)
        with self.assertLogs("workbench.jobs", level="WARNING"):
            self.assertTrue(self.lib.release_unconfirmed_turn(self.pid, self.chat, job)["released"])
        self.assertFalse(self.lib.uncertain)
        self.assertFalse(jobs.outstanding())
        self.assertIsNone(self.pending())
        self.assertEqual(self.send()["status"], "stopped")

    def test_unexpected_adapter_error_is_raised_without_leaving_a_phantom_worker(self):
        def broken_adapter(task, stack):
            task.receipt.write_attempted = True
            raise TypeError("bad provider frame")
        self.model.side_effect = broken_adapter
        with self.assertRaisesRegex(TypeError, "bad provider frame"):
            self.send()
        state = self.lib.conversation(self.pid, self.chat)
        self.assertEqual(state["active"], "unknown")
        self.assertIsNone(state["stopId"])
        self.assertTrue(self.lib.release_unconfirmed_turn(self.pid, self.chat, state["unconfirmedJob"])["released"])
        self.model.side_effect = TypeError("before writing")
        with self.assertRaisesRegex(TypeError, "before writing"):
            self.send("b")
        self.assertEqual(self.lib.turn_status(self.pid, self.chat, "b"*32)["status"], "failed")
        self.assertFalse(self.lib.uncertain)

    def test_release_is_bound_to_exact_job_and_does_not_remove_other_receipts(self):
        job = self.interrupted()
        other = self.lib.new_chat(self.pid)["id"]
        for chat, token in [(other, job), (self.chat, "e"*32)]:
            with self.assertRaises(Busy):
                self.lib.release_unconfirmed_turn(self.pid, chat, token)
        self.assertIsNotNone(self.pending())
        self.assertIn(job, self.lib.uncertain)
        released = self.lib.release_unconfirmed_turn(self.pid, self.chat, job)
        self.assertEqual(released["turnIntent"], self.intent)
        self.assertNotIn("homeIntent", released)
        self.assertIsNone(self.pending())
        self.assertEqual(self.send()["status"], "stopped")
        self.model.assert_called_once()
        self.assertEqual(self.send("b")["status"], "done")
        with self.assertRaises(Busy):
            self.lib.release_unconfirmed_turn(self.pid, self.chat, job)
        self.assertEqual(self.pending()["intent"], "b"*32)
        with self.lib.lane_reader(self.pid) as (p, _, _), p.transaction() as db:
            self.assertEqual(db.execute("SELECT count(*) FROM changes WHERE event='released_unknown_turn' AND subject=?",
                                        (job,)).fetchone()[0], 1)

    def test_other_live_owner_active_job_and_old_grant_fail_closed(self):
        job = self.interrupted(track=False)
        other = fixture_library(self.root)
        with self.assertRaises(Busy):
            other.release_unconfirmed_turn(self.pid, self.chat, job)
        for state in ["queued", "armed", "sent", "done", "failed", "stopped"]:
            with self.lib.lane_reader(self.pid) as (p, _, _), p.transaction(write=True) as db:
                db.execute("UPDATE jobs SET status=?", (state,))
            with self.assertRaises(Busy):
                self.lib.release_unconfirmed_turn(self.pid, self.chat, job)
        with self.lib.lane_reader(self.pid) as (p, _, _), p.transaction(write=True) as db:
            db.execute("UPDATE jobs SET status='unknown',generation=generation-1")
        self.assertNotIn("unconfirmedJob", self.lib.conversation(self.pid, self.chat))
        with self.assertRaises(Busy):
            self.lib.release_unconfirmed_turn(self.pid, self.chat, job)
        self.assertIn(job, self.lib.uncertain)

    def test_restart_requires_proven_exit_and_preserves_unpublished_reply(self):
        import subprocess
        import sys

        job = self.interrupted(track=False)
        self.lib = fixture_library(self.root)
        with self.lib.lane_reader(self.pid) as (p, _, _), p.transaction(write=True) as db:
            db.execute("UPDATE jobs SET owner_birth=NULL")
        with self.assertRaises(Busy):
            self.lib.release_unconfirmed_turn(self.pid, self.chat, job)
        exited = subprocess.check_output([sys.executable, "-B", "-c",
            "from workbench.identity import current_process; print(*current_process())"], text=True)
        with self.lib.lane_reader(self.pid) as (p, _, _), p.transaction(write=True) as db:
            db.execute("UPDATE jobs SET owner_pid=?,owner_birth=?", tuple(map(int, exited.split())))
            db.execute("CREATE TABLE finished_research(job TEXT PRIMARY KEY)")
            db.execute("INSERT INTO finished_research VALUES(?)", (job,))
        with self.assertRaises(Busy):
            self.lib.release_unconfirmed_turn(self.pid, self.chat, job)
        with self.lib.lane_reader(self.pid) as (p, _, _), p.transaction(write=True) as db:
            db.execute("DELETE FROM finished_research")
        self.assertEqual(self.lib.release_unconfirmed_turn(self.pid, self.chat, job),
                         dict(project=self.pid, chat=self.chat, job=job, released=True))
        self.assertEqual(self.send("d")["status"], "done")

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
