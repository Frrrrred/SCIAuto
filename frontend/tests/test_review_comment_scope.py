"""Review comments belong to the authorized private chat of the current lease."""
from concurrent.futures import ThreadPoolExecutor
from contextlib import nullcontext
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from local_backend import Library
from workbench.project import AccessDenied, Lease
from workbench.checkpoints import ReviewCommentStore


class CommentScope(unittest.TestCase):
    def setUp(self):
        home = Path(self.enterContext(TemporaryDirectory()))
        self.lib = Library(home, [])
        item = self.lib.create("scope")
        self.key = item["id"]
        self.root = Path(item["workdir"])
        self.chat = self.lib.new_chat(self.key)["id"]

    def op(self, action, **fields):
        return self.lib.lab_resources(self.key, "r12-comment-manage", {"chat": self.chat, "action": action, **fields})

    def add(self):
        return self.op("add", body="Check standard error", targetPath="fit.csv", anchor={"row": 3})["comment"]

    def test_supported_transitions_keep_anchor_and_reopen(self):
        row = self.add()
        self.assertEqual([row["id"]], self.op("bundle")["commentIds"])
        def resolve(note):
            return self.op("resolve", commentId=row["id"], resolutionNote=note)["comment"]
        with ThreadPoolExecutor(2) as pool:
            done = list(pool.map(resolve, ("review A", "review B")))
        self.assertEqual(done[0], done[1])
        self.assertEqual("resolved", done[0]["status"])
        reopened = self.op("reopen", commentId=row["id"])["comment"]
        self.assertEqual(("open", row["anchor"]), (reopened["status"], reopened["anchor"]))
        self.assertEqual(reopened, self.op("list")["items"][0])

    def test_sessionless_and_orphan_history_stay_private(self):
        store = ReviewCommentStore(self.root)
        orphan = store.add_comment(chat_id="default-chat", target_path="old.csv", body="orphan")
        self.assertEqual([], self.op("list")["items"])
        for chat in (None, "default-chat"):
            with self.assertRaises((ValueError, AccessDenied)):
                self.op("list", chat=chat)
        self.assertEqual(orphan, store.list_comments("default-chat")[0])
        known = store.add_comment(chat_id=self.chat, target_path="known.csv", body="archived")
        self.assertEqual([known], self.op("list")["items"])

    def test_actor_roles_and_lease_generation(self):
        row = self.add()
        with self.lib.selected(self.key) as (project, owner, jobs):
            with project.transaction(write=True) as db:
                db.execute("INSERT INTO grants VALUES(?,?,?)", ("reviewer", "reader", 1))
                db.execute("INSERT INTO chats(id,actor) VALUES(?,?)", ("review-chat", "reviewer"))
            reader = Lease(project.id, "reviewer", "reader", 1)
            project._leases.add(reader)
            with patch.object(self.lib, "selected", side_effect=lambda _: nullcontext((project,reader,jobs))):
                self.assertEqual([], self.op("list", chat="review-chat")["items"])
                for action in ("list","add","bundle","resolve","reopen"):
                    with self.subTest(action=action), self.assertRaises(AccessDenied):
                        self.op(action, commentId=row["id"], targetPath="fit.csv", body="review")
                    if action != "list":
                        with self.subTest(reader_action=action), self.assertRaises(AccessDenied):
                            self.op(action, chat="review-chat", commentId=row["id"], body="review")

                with self.assertRaises(AccessDenied):
                    self.lib.lab_resources(self.key, "r12-supervision-state", {"chat":self.chat})
                with self.assertRaises(AccessDenied):
                    self.op("add", chat="review-chat", targetPath="notes", body="review")
                with project.transaction(write=True) as db:
                    db.execute("UPDATE grants SET generation=2 WHERE sid=?", (reader.sid,))
                with self.assertRaises(AccessDenied):
                    self.op("list", chat="review-chat")
        self.assertEqual(row, self.op("list")["items"][0])

    def test_different_chats_keep_independent_state(self):
        row = self.add()
        second = self.lib.new_chat(self.key)["id"]
        with self.assertRaises(KeyError):
            self.op("resolve", chat=second, commentId=row["id"])
        own = self.op("add", chat=second, targetPath="second.csv", body="independent")["comment"]
        with self.assertRaises(KeyError):
            self.op("bundle", chat=second, commentIds=[own["id"], row["id"]])
        self.assertEqual([own], self.op("list", chat=second)["items"])
        self.assertEqual(row, self.op("list")["items"][0])
