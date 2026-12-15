"""Synthetic full-turn replay at the outbound adapter, no model or file outside the fixture."""
from base64 import b64encode
from contextlib import nullcontext
from hashlib import sha256
import json
import os
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import Mock, patch
from uuid import uuid4

from local_backend import Library
import local_home
import local_models
import local_relay
import local_turns
from sciauto.messages import TARGET_MODEL
from workbench import compaction, turn_decisions
from workbench.models import Catalogue, Endpoint, PublishedModel
from workbench.project import Busy


def payload(name="paper.md", size=61_000, tail="PAPER_END"):
    return {"name": name, "text": "PAPER_OPEN" + "文" * ((size - 40) // 3) + tail}


class ExpandedPrompt(TestCase):
    def setUp(self):
        root = Path(self.enterContext(TemporaryDirectory()))
        self.enterContext(patch.dict(os.environ, {"SCIAUTO_BLIND_VAULT_DIR": str(root / "vault")}))
        self.lib = Library(root / "local", [], Endpoint(str(root / "synthetic.exe"), "a"*64, 15721))
        self.project = self.lib.create("synthetic")["id"]
        model = PublishedModel(TARGET_MODEL, "synthetic")
        self.lib.manager = Mock()
        self.lib.manager.catalogue.return_value = Catalogue(self.lib.endpoint, (42, 3), (model,))
        self.lib.manager.connect.side_effect = lambda *_: nullcontext(object())
        self.lib.manager.admit.side_effect = lambda *_: nullcontext()
        self.version = self.lib.draft_models()["version"]
        self.outgoing = []
        self.enterContext(patch("workbench.jobs.process_key", return_value=(42, 3)))
        self.enterContext(patch("workbench.wire.published", return_value=(model,)))
        self.enterContext(patch("workbench.wire.answer", side_effect=self.answer))
        self.enterContext(patch("workbench.wire.streaming", side_effect=self.streaming))

    def answer(self, owner, body, model, send, *args, **kwargs):
        send(lambda: None)
        self.outgoing.append([m["content"] for m in body["messages"] if m["role"] == "user"])
        return "合成回执"

    def streaming(self, *args, **kwargs):
        text = self.answer(*args, **kwargs)
        return "end_turn", [{"type": "text", "text": text}]

    @staticmethod
    def options(mode):
        return {"mode": mode, "effort": "default"} if mode else None

    def home(self, mode, files, intent=None):
        result = local_home.start(self.lib, self.project, self.version, TARGET_MODEL, intent or uuid4().hex,
                                  "审阅论文", None, files, self.options(mode))
        self.assertEqual(result["status"], "done")
        return result["id"]

    def follow(self, chat, mode, files, intent=None):
        return self.lib.send_turn(self.project, chat, self.version, TARGET_MODEL, intent or uuid4().hex,
                                  "核对附录", self.options(mode), files)

    def test_home_plain_solo_plan_and_research_receive_exactly_one_complete_document(self):
        paper = payload()
        for mode in (None, "solo", "plan", "research"):
            with self.subTest(mode=mode):
                self.home(mode, [paper])
                message = self.outgoing[-1][-1]
                self.assertEqual(message.count("PAPER_OPEN"), 1)
                self.assertEqual(message.count("PAPER_END"), 1)
                self.assertEqual(message.count("审阅论文"), 1)
                self.assertNotIn("附加超大附件全文", message)
                self.assertNotIn("历史节选", message)

    def test_followup_two_attachments_are_not_rejected_at_the_database_limit(self):
        files = [payload("section1.md", 35000), payload("section2.md", 35000, "APPENDIX_END")]
        for mode in ("solo", "plan", "research"):
            with self.subTest(mode=mode):
                chat = self.home(mode, [])
                intent = uuid4().hex
                sent = self.follow(chat, mode, files, intent)
                self.assertEqual(sent["status"], "done")
                last = self.outgoing[-1][-1]
                self.assertEqual(last.count("PAPER_OPEN"), 2)
                self.assertEqual(last.count("PAPER_END"), 1)
                self.assertEqual(last.count("APPENDIX_END"), 1)
                count = len(self.outgoing)
                self.follow(chat, mode, files, intent)
                self.assertEqual(len(self.outgoing), count)
                changed = [files[0], dict(files[1], text=files[1]["text"] + "change")]
                with self.assertRaises(Busy):
                    self.follow(chat, mode, changed, intent)

    def test_home_intent_binds_tail_but_next_turn_gets_only_marked_excerpt(self):
        paper, intent = payload(), uuid4().hex
        chat = self.home("solo", [paper], intent)
        full = "审阅论文\n\n【附件 paper.md】\n" + paper["text"]
        key, fingerprint = local_models.submission(chat, intent, TARGET_MODEL, full)
        with self.lib.selected(self.project) as (project, lease, _), project.transaction() as db:
            project.authorize(db, lease)
            row = db.execute("SELECT fingerprint, text FROM send_intents JOIN messages USING(job) "
                             "WHERE key=? AND role='user'", (key,)).fetchone()
            self.assertEqual(row[0], fingerprint)
            self.assertLessEqual(len(row[1].encode()), 65536)
            self.assertIn("历史节选", row[1])
            self.assertNotIn("PAPER_END", row[1])
        with self.assertRaises(Busy):
            self.home("solo", [dict(paper, text=paper["text"] + "change")], intent)
        self.assertEqual(self.follow(chat, "solo", [])["status"], "done")
        previous, current = self.outgoing[-1]
        self.assertNotIn("PAPER_END", previous)
        self.assertIn("历史节选", previous)
        self.assertNotIn("PAPER_OPEN", current)
        self.assertIn("核对附录", current)

    def test_limits_marker_and_non_ascii_boundary(self):
        short = "文" * 20000
        turn = {}
        self.assertEqual(local_home.queue_prompt(short, turn), short)
        self.assertEqual(turn, {})
        full = short + "!"
        stored = local_home.queue_prompt(full, turn)
        self.assertNotIn("\ufffd", stored)
        self.assertTrue(stored.startswith("文" * (58000 // 3)))
        self.assertEqual(turn["expandedContext"], full)
        self.assertEqual(turn["expandedContextSha256"], sha256(full.encode()).hexdigest())
        largest = "x" * local_home.DEFAULT_TURN_PROMPT_BYTES
        largest_turn = {}
        self.assertLessEqual(len(local_home.queue_prompt(largest, largest_turn).encode()), 65536)
        self.assertEqual(largest_turn["expandedContext"], largest)
        with self.assertRaises(local_home.DraftTooLarge):
            local_home.queue_prompt(largest + "x", {})
        with self.assertRaises(local_home.DraftTooLarge):
            self.home("solo", [dict(name="raw.md", text="x" * 65536)])

    def test_blind_staged_receipt_is_refused_before_read(self):
        staged = self.lib.stage_attachment(self.project, "paper.txt", b64encode(b"sample").decode())["attachment"]
        with self.lib.selected(self.project) as (project, lease, _):
            with patch("workbench.hooks._list_blind_locks_readonly", return_value=["uploads"]), \
                    patch("local_home._read_staged_member", side_effect=AssertionError("must not read locked file")):
                with self.assertRaises(PermissionError):
                    local_home.staged_bytes(project, lease, staged)

    def test_approved_plan_quoting_turn_is_not_an_authorized_mention(self):
        chat = self.home("plan", [])
        with self.lib.selected(self.project) as (project, lease, _), project.transaction() as db:
            decision = turn_decisions.decision_reference(turn_decisions.current(db, lease, chat, TARGET_MODEL))
        text = "批准计划，原文含 @turn:" + decision["sourceJob"]
        with patch("workbench.interactive_controls._collect_turns", side_effect=AssertionError("quoted history")), \
                patch("workbench.interactive_controls._reused_turn_ids", side_effect=AssertionError("replayed history")):
            result = local_turns.send(self.lib, self.project, chat, self.version, TARGET_MODEL, uuid4().hex,
                                      text, self.options("plan"), [], decision=decision)
        self.assertEqual(result["status"], "done")
        self.assertIn(text, self.outgoing[-1][-1])
        self.assertNotIn("引用历史轮次", self.outgoing[-1][-1])

    def test_verified_relay_prompt_has_no_authority_to_fetch_mentioned_turn(self):
        source = self.home("solo", [])
        chat = self.lib.new_chat(self.project)["id"]
        options = self.options("solo")
        self.lib.choose(self.project, chat, self.version, TARGET_MODEL)
        self.lib.set_options(self.project, chat, self.version, TARGET_MODEL, options)
        with self.lib.selected(self.project) as (project, lease, _), project.transaction(write=True) as db:
            project.authorize(db, lease, "write")
            job = db.execute("SELECT id FROM jobs WHERE chat=?", (source,)).fetchone()[0]
            text = "自动交接，引用 @turn:" + job
            record = dict(id=chat, bootstrapPrompt=text, handoffSha256=sha256(text.encode()).hexdigest(),
                          relayDepth=1, publicationJob=job)
            local_relay.reserve(db, lease, record, TARGET_MODEL, options, {})
            receipt = local_relay.status(db, lease, chat)
        with patch("workbench.compaction.history", wraps=compaction.history) as history:
            result = local_turns.send(self.lib, self.project, chat, self.version, TARGET_MODEL,
                                      receipt["intent"], text, options, [], relay=json.loads(receipt["payload"]))
        self.assertEqual(result["status"], "done")
        self.assertEqual(history.call_args.args[3], "")
        self.assertEqual(self.outgoing[-1], [text])

    def test_direct_context_keeps_excerpt_while_user_turn_reuses_loaded_history(self):
        chat = self.home("solo", [])
        with self.lib.selected(self.project) as (project, lease, _):
            with project.transaction() as db:
                project.authorize(db, lease)
                job = db.execute("SELECT id FROM jobs WHERE chat=?", (chat,)).fetchone()[0]
            text = "回看 @turn:" + job
            _, context = local_home.prepare_turn(project, lease, self.lib.member_key, text, None, [], chat=chat)
            self.assertIn("合成回执", context)
        result = local_turns.send(self.lib, self.project, chat, self.version, TARGET_MODEL,
                                  uuid4().hex, text, self.options("solo"), [])
        self.assertEqual(result["status"], "done")
        self.assertEqual(self.outgoing[-1][-1], text)
