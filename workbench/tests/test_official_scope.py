"""Offline checks at the Jobs -> loopback boundary. No real socket or provider."""
from contextlib import nullcontext
from contextvars import copy_context
from copy import deepcopy
from dataclasses import replace
import json
import os
from pathlib import Path
import sys
from tempfile import TemporaryDirectory
from types import SimpleNamespace
from unittest import TestCase
from unittest.mock import MagicMock, patch
from uuid import uuid4

from sciauto.catalog import PublishedModel
from sciauto.messages import Round
from workbench import official_session, request_scope, turns, wire
from workbench.jobs import Jobs
from workbench.project import Project
from workbench.tests.test_models import Catalogue, PROFILE


MODEL = PublishedModel("ccs-via-official--gpt-demo", "Fixture", route_sha256="a"*64)
KEY = "sciautoContinuation"


class OfficialScope(TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(TemporaryDirectory())).resolve()
        self.project = Project.create(self.root/"Synthetic")
        self.addCleanup(self.project.close)
        self.lease = self.project.enter()
        self.owner = MagicMock(port=12345)
        self.packets = []
        self.enterContext(patch.object(wire, "require_local_gateway"))
        sock = self.enterContext(patch.object(wire.socket, "create_connection"))
        sock.return_value.__enter__.return_value.sendall.side_effect = self.packets.append
        self.reply = self.enterContext(patch.object(wire, "read_reply",
            return_value=("end_turn", [{"type":"text", "text":"accepted"}])))

    def packet(self, model=MODEL, **fields):
        body = {"model":model.id, "messages":[{"role":"user", "content":"synthetic"}], **fields}
        expected = deepcopy(body)
        wire.streaming(self.owner, body, model, lambda action:action(), Round(), None, None)
        self.assertEqual(body, expected)
        return json.loads(self.packets[-1].split(b"\r\n\r\n", 1)[1])

    def test_tracked_home_and_followup_use_the_actual_desktop_research_mode(self):
        self.enterContext(patch.object(sys, "path", [str(Path(__file__).resolve().parents[2]/"frontend"), *sys.path]))
        self.enterContext(patch.dict(os.environ, {"SCIAUTO_BLIND_VAULT_DIR": str(self.root/"vault")}))
        from local_backend import Library
        self.jobs()
        library = Library(self.root/"local", [], PROFILE)
        key = library.create("desktop")["id"]
        library.manager = self.service.manager
        library.manager.catalogue.return_value = self.catalogue
        version = library.draft_models()["version"]
        options = {**turns.defaults(MODEL.id), "mode":"research"}
        first = library.start_home_turn(key, version, MODEL.id, uuid4().hex, "first", None, [],
                                        options, track_receipt=True)
        self.assertEqual(first["status"], "done")
        library.ack_home_turn(key, first["id"], first["intent"])
        next_turn = library.send_turn(key, first["id"], version, MODEL.id, uuid4().hex, "next",
                                      options, [], None, None, True)
        self.assertEqual(next_turn["status"], "done")
        home, follow = [json.loads(packet.split(b"\r\n\r\n",1)[1]) for packet in self.packets]
        self.assertIn(KEY, home.keys())
        self.assertEqual(follow[KEY], {"scope": home[KEY]["scope"], "order": 2})
        self.assertEqual(home["system"], follow["system"])
        self.assertEqual(home["tools"], follow["tools"])
        self.assertEqual(follow["messages"][1]["content"], [{"type":"text","text":"accepted"}])
        stamp = "synthetic"
        expected = official_session.request(home, official_session.ticket(home), stamp).successor(home, "accepted")
        self.assertEqual(expected, official_session.request(follow, official_session.ticket(follow), stamp))

    def test_research_late_agent_context_or_approvals_require_a_fresh_request(self):
        self.jobs()
        def add_peers(db, task, body):
            body["messages"][-1]["content"] += " temporary agent note"
        with patch("workbench.agent_exchange.configure", side_effect=add_peers):
            self.assertNotIn(KEY, self.run_turn("plain", "research").keys())
        with patch("workbench.turn_decisions.consume"):
            self.assertNotIn(KEY, self.run_turn("approval", decision={"kind":"answer"}).keys())
        self.assertNotIn(KEY, self.run_turn("plan", "plan").keys())

    def test_optional_metadata_never_pushes_a_valid_turn_over_the_wire_limit(self):
        limit = len(json.dumps(self.packet()).encode())
        with patch.object(wire, "MAX_MESSAGE_PAYLOAD_BYTES", limit), request_scope.scope(
                self.project, self.lease, "chat", "job", MODEL, official_mode="quick", official_prompt="synthetic"):
            self.assertNotIn(KEY, self.packet())
        with patch.object(wire, "MAX_MESSAGE_PAYLOAD_BYTES", limit-1), self.assertRaises(wire.RequestBodyTooLarge):
            self.packet()
        self.assertEqual(len(self.packets), 2)

    def test_model_history_and_actual_user_prompt_must_be_plain_text(self):
        user = {"role":"user", "content":"synthetic"}
        tool = {"role":"assistant", "content":[{"type":"tool_use", "id":"a"}]}
        for messages in (None, [None], [{}], [dict(user,content="injected")], [user,tool,user]):
            with self.subTest(messages=messages), request_scope.scope(
                    self.project, self.lease, "chat", "job", MODEL, official_mode="research", official_prompt="synthetic"):
                self.assertIsNone(request_scope.official_continuation({"model":MODEL.id, "messages":messages}, MODEL))

    def test_only_one_live_main_packet_and_no_caller_supplied_ticket(self):
        forged = {KEY:{"scope":"9"*64, "order":42}}
        self.assertNotIn(KEY, self.packet(**forged))
        with request_scope.scope(self.project, self.lease, "chat", "job", MODEL,
                                 official_mode="quick", official_prompt="synthetic"):
            first = self.packet()
            self.assertRegex(first[KEY]["scope"], r"^[0-9a-f]{64}$")
            self.assertEqual(first[KEY]["order"], 1)
            self.assertEqual(set(first[KEY]), {"scope", "order"})
            self.assertNotIn(first[KEY]["scope"], json.dumps(request_scope.current_sample("job")))
            self.assertNotIn(KEY, self.packet(**forged))
        with request_scope.scope(self.project, self.lease, "chat", "next", MODEL,
                                 official_mode="quick", official_prompt="synthetic"):
            stale = copy_context()
        self.assertNotIn(KEY, stale.run(self.packet))

    def test_ineligible_or_changed_channel_cannot_reuse_an_active_scope(self):
        changed = replace(MODEL, route_sha256="b"*64)
        for kwargs, model in [({}, MODEL), ({"official_mode":"plan"}, MODEL),
                ({"official_mode":"quick", "child":"analysis"}, MODEL),
                ({"official_mode":"quick", "memory":"temporary"}, MODEL),
                ({"official_mode":"quick", "files":[{"name":"x"}]}, MODEL),
                ({"official_mode":"quick"}, changed)]:
            with self.subTest(kwargs=kwargs, model=model.id), request_scope.scope(
                    self.project, self.lease, "chat", "job", MODEL, official_prompt="synthetic", **kwargs):
                self.assertNotIn(KEY, self.packet(model))
        for model in (replace(MODEL, route_sha256=""), replace(MODEL, id="ccs-via-responses--gpt-demo")):
            with request_scope.scope(self.project, self.lease, "chat", "job", model,
                                     official_mode="quick", official_prompt="synthetic"):
                self.assertNotIn(KEY, self.packet(model))
        with request_scope.scope(self.project, self.lease, "chat", "job", MODEL,
                                 official_mode="solo", official_prompt="synthetic"):
            self.assertNotIn(KEY, self.packet(messages=[dict(role="user", content=[dict(type="image")])]))
            self.assertNotIn(KEY, self.packet())

    def test_boundaries_are_distinct_even_when_transcript_is_identical(self):
        # Keep identity variations synthetic. No project ACL or grant is changed.
        lease = replace(self.lease, sid="synthetic-owner")
        project = SimpleNamespace(id="p", path="fixture", key="root", db_key=(1,2),
            transaction=self.project.transaction, authorize=lambda *_:None)
        def scope(*, member=lease, source=project, chat="chat", mode="quick", model=MODEL, stage="locked"):
            with request_scope.scope(source, member, chat, "job", model, official_mode=mode,
                                     official_prompt="synthetic", routing_stage=stage):
                return self.packet(model)[KEY]["scope"]
        expected = scope()
        self.assertEqual(scope(), expected)
        with patch.object(request_scope, "_official_key", b"synthetic-restart"):
            self.assertNotEqual(scope(), expected)
        changes = [dict(member=replace(lease, sid="other")), dict(member=replace(lease, role="editor")),
            dict(member=replace(lease, generation=lease.generation+1)), dict(chat="branch"), dict(mode="solo"),
            dict(stage="balanced"), dict(model=replace(MODEL, id=MODEL.id+"2")),
            dict(model=replace(MODEL, route_sha256="b"*64))]
        for key, value in (("id","other"), ("path","copy"), ("key","replacement"), ("db_key",(1,3))):
            changes.append(dict(source=SimpleNamespace(**{**vars(project), key:value})))
        self.assertEqual(len({expected, *(scope(**kw) for kw in changes)}), 1+len(changes))

    def jobs(self):
        manager = MagicMock()
        manager.admit.side_effect = lambda _: nullcontext()
        manager.connect.side_effect = lambda _: nullcontext(self.owner)
        self.catalogue = Catalogue(PROFILE, (11,22), (MODEL,))
        self.enterContext(patch("workbench.jobs.process_key", return_value=self.catalogue.process))
        self.enterContext(patch("workbench.wire.published", return_value=self.catalogue.items))
        self.enterContext(patch("workbench.telemetry.record_model_reply"))
        self.enterContext(patch("workbench.turn_permission.once", return_value="allowed"))
        self.service = Jobs(self.project, manager, read_instructions=lambda:"fixed rules")
        self.service.live = turns.LiveReplies()
        self.chat = self.service.new_chat(self.lease, MODEL)

    def run_turn(self, text, mode="quick", **extra):
        turn = None
        if mode:
            opts = {**turns.defaults(MODEL.id), "mode":mode}
            with self.project.transaction(write=True) as db:
                turns.save(db, self.chat, MODEL.id, opts)
            turn = {"draft":text, "files":[], "options":opts, "handoffPolicy":{"enabled":True}, **extra}
        task = self.service.enqueue(self.lease, self.chat, self.catalogue, text, turn=turn,
                                    user_draft=None if turn else text)
        self.assertEqual(self.service.run(task), "done")
        return json.loads(self.packets[-1].split(b"\r\n\r\n",1)[1])

    def test_jobs_plain_and_solo_turns_and_tool_synthesis(self):
        self.jobs()
        first = self.run_turn("first", mode=None)
        second = self.run_turn("second")
        self.assertEqual(second[KEY], {"scope":first[KEY]["scope"], "order":2})
        self.assertEqual(second["messages"][:-1], [*first["messages"], {"role":"assistant", "content":"accepted"}])
        self.assertEqual(second["system"], first["system"])
        solo = self.run_turn("third", "solo")
        self.assertTrue(solo["tools"])
        self.assertNotEqual(solo[KEY]["scope"], first[KEY]["scope"])
        self.assertEqual(self.run_turn("fourth", "solo")[KEY], {"scope":solo[KEY]["scope"], "order":4})
        self.reply.side_effect = [("tool_use",[dict(type="tool_use",name="sciauto_project_info",id="a",input={})]),
                                  ("end_turn",[dict(type="text",text="result")])]
        self.assertNotIn(KEY, self.run_turn("fifth", "solo"))
        self.assertIn(KEY, json.loads(self.packets[-2].split(b"\r\n\r\n",1)[1]))
        self.assertEqual(len(self.packets), 6)

    def test_jobs_ephemeral_data_or_non_user_turns_do_not_receive_a_ticket(self):
        self.jobs()
        for extra in (dict(draft="unexpanded"), dict(relay=True), dict(expandedContext="longer"),
                      dict(responseStyle="concise"), dict(files=[{"name":"demo.txt","text":"test"}]),
                      dict(officialInputs=[{"type":"text","text":"paper"}])):
            with self.subTest(fields=list(extra)):
                self.assertNotIn(KEY, self.run_turn("text", **extra))
        with patch("workbench.memory_policy.context", return_value="temporary"):
            self.assertNotIn(KEY, self.run_turn("text"))
        self.assertNotIn(KEY, self.run_turn("@turn:"+"1"*32))
        self.assertIn(KEY, self.run_turn("clean"))
