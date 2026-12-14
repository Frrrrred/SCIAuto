from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import Mock, patch
from threading import Barrier, Thread
import sqlite3
from hashlib import sha256

from local_backend import Library
from workbench.models import Catalogue, Endpoint, PublishedModel, ChoiceError
from workbench.project import Busy
from workbench.jobs import Jobs
import local_models


class ConversationTests(TestCase):
    def setUp(self):
        root = Path(self.enterContext(TemporaryDirectory()))
        self.library = Library(root, [])
        self.endpoint = Endpoint(str(root/"test.exe"), "a"*64, 15721)
        self.model = PublishedModel("published-a", "Model A")
        self.other = PublishedModel("published-b", "Model B")
        self.manager = Mock()
        self.manager.catalogue.return_value = Catalogue(self.endpoint, (42, 3), (self.model, self.other))
        self.library.manager = self.manager
        self.library.endpoint = self.endpoint
        project = self.library.create("会话测试")["id"]
        self.scope = (project, self.library.new_chat(project)["id"])
        self.intent = "2"*32

    def pick(self):
        catalog = self.library.models(*self.scope)
        self.assertEqual([{"id":"published-a","label":"Model A"},{"id":"published-b","label":"Model B"}], catalog["items"])
        self.library.choose(*self.scope, catalog["version"], self.model.id)
        return catalog["version"]

    def test_finished_send_replays_without_another_business_call(self):
        version = self.pick()
        args = (*self.scope, version, self.model.id, self.intent, "你好")
        with patch("workbench.jobs.Jobs._request", return_value="**正文**") as answer:
            self.assertEqual("done", self.library.send(*args)["status"])
            self.manager.catalogue.side_effect = OSError("offline")
            self.assertEqual("done", self.library.send(*args)["status"])
            with self.assertRaises(Busy):
                self.library.send(*args[:-1], "other text")
            answer.assert_called_once()
        fresh = Library(self.library.root, []).conversation(*self.scope)
        self.assertEqual("published-a",fresh["model"])
        self.assertEqual("你好",fresh["title"])
        self.assertEqual(["你好","**正文**"],[m["content"] for m in fresh["messages"]])
        self.assertIsNone(fresh["active"])

    def test_changed_selection_and_replaced_manager_cannot_send(self):
        version = self.pick()
        self.library.choose(*self.scope, version, self.other.id)
        with self.assertRaises(ChoiceError):
            self.library.send(*self.scope, version, self.model.id, self.intent, "stale tab")
        self.manager.catalogue.return_value = Catalogue(self.endpoint, (42, 4), (self.other,))
        with self.assertRaises(ChoiceError):
            self.library.choose(*self.scope, version, self.other.id)
        self.assertEqual([], self.library.history(*self.scope)["messages"])

    def test_uncertain_write_is_durable_and_never_replayed(self):
        def interrupted(jobs, task, stack):
            task.receipt.write_attempted = True
            raise OSError("lost response")
        version = self.pick()
        args = (*self.scope, version, self.model.id, self.intent, "一次")
        with patch("workbench.jobs.Jobs._request", autospec=True, side_effect=interrupted) as answer:
            self.assertEqual("unknown", self.library.send(*args)["status"])
            self.assertEqual("unknown", self.library.send(*args)["status"])
            answer.assert_called_once()
        self.assertEqual("unknown", self.library.conversation(*self.scope)["active"])
        self.assertEqual([], self.library.history(*self.scope)["messages"])
        with patch("workbench.jobs.definitely_exited", side_effect=[False,True]), patch("local_backend.time.sleep") as wait, patch("builtins.print") as report:
            self.library.wait_for_exit()
        self.assertTrue(report.call_args.kwargs["flush"])
        wait.assert_called_once_with(1)
        self.assertEqual({}, self.library.uncertain)
        self.assertEqual("unknown", self.library.conversation(*self.scope)["active"])

    def test_duplicate_submissions_contend_for_one_sqlite_job(self):
        version = self.pick()
        args = (*self.scope, version, self.model.id, self.intent, "并发")
        barrier = Barrier(2)
        result = []
        def new_intent(*args):
            barrier.wait(5)
        with patch.object(Jobs, "submitted", new_intent), patch.object(Jobs, "_request", return_value="好") as answer:
            threads = [Thread(target=lambda: result.append(self.library.send(*args)["status"])) for _ in range(2)]
            for thread in threads: thread.start()
            for thread in threads: thread.join()
        self.assertEqual(2, len(result))
        self.assertIn("done", result)
        self.assertTrue(set(result) <= {"queued","armed","sent","done"})
        answer.assert_called_once()

    def test_enqueue_reserves_database_writer_before_reading_the_chat(self):
        version = self.pick()
        original = Jobs._new_submission
        def check_writer(jobs, db, chat, submission):
            other = sqlite3.connect(jobs.project.db, timeout=0)
            try:
                with self.assertRaisesRegex(sqlite3.OperationalError, "locked"):
                    other.execute("BEGIN IMMEDIATE")
            finally:
                other.close()
            original(jobs, db, chat, submission)
        with patch.object(Jobs, "_new_submission", check_writer), patch.object(Jobs,"_request",return_value="好"):
            self.assertEqual("done", self.library.send(*self.scope, version, self.model.id, self.intent, "一次")["status"])

    def test_invalid_intent_and_unpublished_choice_are_refused(self):
        version = self.pick()
        for key in ("bad", None):
            with self.assertRaises(ValueError):
                self.library.send(*self.scope, version, self.model.id, key, "文本")
        with self.assertRaises(ChoiceError):
            self.library.choose(*self.scope, version, "removed")
        self.assertEqual("SCIAuto", local_models.caption("ClawsGO"))
        _, fingerprint = local_models.submission(self.scope[1], self.intent, "A", "文本")
        self.assertEqual(sha256('["A", "文本"]'.encode()).hexdigest(), fingerprint)
