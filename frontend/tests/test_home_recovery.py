"""Lost desktop replies must be recoverable from the project, even with a new client."""
from pathlib import Path
import json
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import Mock, patch

from local_backend import Library
import local_home
from workbench.models import Catalogue, Endpoint, PublishedModel
from workbench.project import Busy


class HomeRecoveryTests(TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(TemporaryDirectory()))
        self.endpoint = Endpoint(str(self.root / "test.exe"), "a" * 64, 15721)
        self.lib = self.reopen()
        self.pid = self.lib.create("首发恢复")["id"]
        self.answer = self.enterContext(patch("workbench.jobs.Jobs._request",
                                              return_value=("end_turn", [{"type":"text","text":"已完成"}])))

    def reopen(self):
        lib = Library(self.root, [], self.endpoint)
        lib.manager = Mock()
        lib.manager.catalogue.return_value = Catalogue(self.endpoint, (42, 3), (PublishedModel("fixture", "校准"),))
        return lib

    def send(self, token="a", text="样本", track=True):
        return self.lib.start_home_turn(self.pid, self.lib.draft_models()["version"], "fixture",
                                        token * 32, text, None, [], {"mode":"solo", "effort":"default"},
                                        track_receipt=track)

    def pending(self):
        return self.lib.open(self.pid).get("pendingHome", [])

    def test_reopen_verifies_original_without_a_second_model_request(self):
        first = self.send()
        self.lib = self.reopen()
        self.assertEqual(self.pending(), [dict(id=first["id"], intent="a"*32)])
        self.assertEqual(self.lib.home_status(self.pid, "a"*32), first)
        self.assertEqual(self.send(), first)
        with self.assertRaises(Busy):
            self.send("b")
        self.answer.assert_called_once()
        self.assertEqual(len(self.lib.open(self.pid)["chats"]), 1)
        for _ in range(2):
            self.assertTrue(self.lib.ack_home_turn(self.pid, first["id"], "a"*32)["acknowledged"])
        self.assertFalse(self.pending())
        self.assertEqual(self.send()["id"], first["id"])
        self.assertNotEqual(self.send("b")["id"], first["id"])
        self.assertEqual(self.answer.call_count, 2)

    def test_new_draft_and_old_grant_cannot_ack_another_receipt(self):
        first = self.send()
        second = self.send("b", "新问题")
        with self.assertRaises(Busy):
            self.lib.ack_home_turn(self.pid, second["id"], "a"*32)
        self.assertEqual(len(self.pending()), 2)
        self.lib.delete_task(self.pid, second["id"])
        self.assertEqual(self.pending(), [dict(id=first["id"], intent="a"*32)])
        with self.lib.selected(self.pid) as (p, _, _), p.transaction(write=True) as db:
            db.execute("UPDATE home_submissions SET generation=generation-1")
        self.assertFalse(self.pending())
        with self.assertRaises(Busy):
            self.lib.ack_home_turn(self.pid, first["id"], "a"*32)

    def test_untracked_client_and_invalid_flag(self):
        with self.assertRaises(ValueError):
            self.send(track="false")
        self.answer.assert_not_called()
        self.assertNotIn("intent", self.send(track=False))
        self.assertFalse(self.pending())

    def test_ack_requires_a_confirmable_state_and_loss_can_be_reconciled(self):
        token = "5"*32
        with local_home.prepared(self.lib, self.pid, self.lib.draft_models()["version"], "fixture",
                                 token, "未完成", None, [], {"mode":"solo","effort":"default"}, track=True) as (row, execute):
            current = self.lib.home_status(self.pid, token)
            self.assertEqual(current["id"], row["id"])
            self.assertEqual(self.lib.turn_preview(self.pid, current["id"])["preview"], {"prompt":"未完成","text":""})
            with self.assertRaises(Busy):
                self.lib.ack_home_turn(self.pid, row["id"], token)
            self.assertEqual(len(self.pending()), 1)
            self.assertEqual("done", execute())
        self.lib.ack_home_turn(self.pid, row["id"], token)
        self.assertEqual(self.lib.home_status(self.pid, token, row["id"])["intent"], token)
        with self.assertRaises(Busy):
            self.lib.home_status(self.pid, token, "different")

    def test_goal_receipt_cannot_report_a_failed_tool_as_complete(self):
        with patch("local_goals.resume"):
            self.send(text="/goal research")
        with self.lib.selected(self.pid) as (p, _, _), p.transaction(write=True) as db:
            state = json.loads(db.execute("SELECT state FROM research_goals").fetchone()[0])
            state.update(status="complete", done=["bad"],
                         events=[{"kind":"工具","detail":{"id":"bad","result":{"ok":False}}}])
            db.execute("UPDATE research_goals SET state=?", (json.dumps(state),))
        self.assertEqual(self.lib.home_status(self.pid, "a"*32)["status"], "blocked")

    def test_goal_validation_cannot_leave_a_permanently_queued_chat(self):
        with self.assertRaises(ValueError):
            self.send(text="/goal [contract:invalid] research")
        with patch("local_goal_store.dump", side_effect=RuntimeError("failed to save goal")):
            with self.assertRaisesRegex(RuntimeError, "failed to save goal"):
                self.send(text="/goal research")
        self.assertEqual([], self.lib.open(self.pid)["chats"])
        self.assertFalse(self.pending())

    def test_old_missing_goal_is_not_reported_as_queued(self):
        with patch("local_goals.resume"):
            self.send(text="/goal research")
        with self.lib.selected(self.pid) as (p, _, _), p.transaction(write=True) as db:
            db.execute("DELETE FROM research_goals")
        self.assertEqual(self.lib.home_status(self.pid, "a"*32)["status"], "unknown")

    def test_goal_replay_does_not_restart_an_existing_goal(self):
        with patch("local_goals.resume") as resume:
            first = self.send(text="/goal research")
            self.lib = self.reopen()
            replay = self.send(text="/goal research")
            self.assertEqual(replay["id"], first["id"])
            self.assertEqual(replay["status"], "ready")
            self.assertEqual(self.pending(), [dict(id=first["id"], intent="a"*32)])
            resume.assert_called_once()
