"""Exercise knowledge-card references through the real chat and ephemeral side chat."""
from contextlib import nullcontext
from unittest import TestCase
from unittest.mock import Mock, patch
from urllib.parse import quote
from uuid import uuid4

from frontend.tests import test_official_inputs as fixture
from workbench.project import AccessDenied


QUERY = "calibration"
TITLE = "DetectorRule"
MARKER = "synthetic-threshold-719"


class KnowledgeDispatch(TestCase):
    def setUp(self):
        fx = self.fx = fixture.OfficialAttachments()
        self.addCleanup(fx.doCleanups)
        fx.setUp()
        self.lib, self.pid = fx.lib, fx.pid
        self.lib.manager.admit.side_effect = lambda endpoint: nullcontext()
        self.enterContext(patch("local_panel_model.process_key", return_value=(42, 3)))
        self.enterContext(patch("local_memory_search.semantic_scores", side_effect=OSError()))
        self.enterContext(patch("workbench.memory_dreamer.schedule_post_turn_dream"))
        self.sources = [self.note("SourceA", "synthetic-input-A"), self.note("SourceB", "synthetic-input-B")]
        self.sent = Mock()
        self.fx.answer.side_effect = self.stream
        self.changed = None

    def note(self, title, body):
        return self.lib.save_memory(self.pid, None, None, dict(
            title=title, body=body, description="fixture", type="reference"))

    def change_source(self):
        old = self.sources[0]
        self.sources[0] = self.lib.save_memory(self.pid, old["filename"], old["version"], dict(
            title=old["title"], body="revised-input", description="fixture", type="reference"))

    def adopt(self, previous=None, marker=MARKER):
        from workbench import knowledge_history
        refs = [{k: row[k] for k in ("filename", "version", "title")} for row in self.sources]
        identity = {k: (previous or {}).get(k) for k in ("filename", "version")}
        with self.lib.selected(self.pid) as (project, lease, _), project.transaction(write=True) as db:
            project.authorize(db, lease, "manage")
            return knowledge_history.adopt(db, **identity, title=TITLE, body=QUERY+" "+marker,
                                           query=QUERY, sources=refs)

    def allow(self, card):
        grants = self.lib.memory_policy(self.pid)["notes"]
        revision = grants.get(card["filename"], {}).get("revision", 0)
        self.lib.set_memory_policy(self.pid, card["filename"], card["version"], revision, True)

    def stream(self, owner, body, model, dispatch, *args, **kwargs):
        if self.changed:
            self.changed()
        dispatch(lambda: self.sent(str(body["messages"])))
        return "end_turn", [dict(type="text", text="synthetic reply")]

    def send(self, draft=QUERY, chat=None, *, expected="done"):
        opts = dict(mode="research", effort="default")
        if chat:
            version = self.lib.models(self.pid, chat)["version"]
            result = self.lib.send_turn(self.pid, chat, version, fixture.OFFICIAL, uuid4().hex, draft, opts, [])
        else:
            result = self.lib.start_home_turn(self.pid, self.lib.draft_models()["version"],
                fixture.OFFICIAL, uuid4().hex, draft, None, [], opts)
            chat = result["id"]
        self.assertEqual(result["status"], expected)
        return chat

    def side(self, row):
        return self.lib.lab_resources(self.pid, "r16-side-chat",
            dict(question="@memory:"+row["filename"], model=fixture.OFFICIAL))

    def suggestions(self):
        return self.lib.lab_resources(self.pid, "r16-mentions", dict(query=TITLE, scope="memory"))["items"]

    def test_side_chat_revalidates_selected_note_at_send(self):
        self.changed = self.change_source
        with self.assertRaises(AccessDenied):
            self.side(self.sources[0])
        self.sent.assert_not_called()

    def observation(self):
        from workbench.memory_fabric import MemoryFabric
        with self.lib.selected(self.pid) as (project, _, _):
            path = project.path / "observation.txt"
            path.write_text("before", encoding="utf8")
            fabric = MemoryFabric(project.path)
            row = fabric.propose_memory(title=TITLE+"Input", body="observed", claim_type="verified_observation",
                                        provenance={"file_line": "observation.txt:L1"})
            fabric.decide_proposal(row["id"], action="approve", expected_revision=row["revision"])
        return path, fabric, fabric.get_entry(row["id"])

    def test_raw_mention_lookup_rechecks_file_bound_observations(self):
        path, fabric, row = self.observation()
        self.assertIn(row["id"], {item["value"] for item in self.suggestions()})
        path.write_text("after", encoding="utf8")
        self.assertNotIn(row["id"], {item["value"] for item in self.suggestions()})
        self.assertEqual(fabric.get_entry(row["id"])["review_state"], "approved")
        with self.assertRaises(ValueError):
            self.side(dict(filename=row["id"]))
        self.sent.assert_not_called()

    def test_file_edit_drops_card_before_automatic_recall(self):
        path, _, row = self.observation()
        self.sources.append(dict(filename="fabric:"+row["id"], version=str(row["revision"]), title=row["title"]))
        card = self.adopt()
        self.allow(card)
        self.assertIn(card["filename"], {item["value"] for item in self.suggestions()})
        path.write_text("updated instrument measurement", encoding="utf8")
        self.send()
        self.assertNotIn(MARKER, self.sent.call_args.args[0])
        self.assertNotIn(card["filename"], {item["value"] for item in self.suggestions()})

    def test_explicit_mentions_and_side_chat_reject_stale_card(self):
        card = self.adopt()
        self.assertIn(card["filename"], {item["value"] for item in self.suggestions()})
        self.assertTrue(self.side(card)["available"])
        self.assertIn(MARKER, self.sent.call_args.args[0])
        chat = self.send("@memory:"+TITLE)
        self.assertIn(MARKER, self.sent.call_args.args[0])
        self.assertNotIn("synthetic-input-A", self.sent.call_args.args[0])
        self.assertNotIn(MARKER, str(self.lib.conversation(self.pid, chat)))
        self.change_source()
        self.assertNotIn(card["filename"], {item["value"] for item in self.suggestions()})
        self.sent.reset_mock()
        with self.assertRaises(ValueError):
            self.send("@memory:"+card["filename"], chat)
        with self.assertRaises(ValueError):
            self.side(card)
        self.sent.assert_not_called()

    def test_new_version_requires_fresh_individual_grant(self):
        card = self.adopt()
        chat = self.send()
        self.assertNotIn(MARKER, self.sent.call_args.args[0])
        self.allow(card)
        self.send(chat=chat)
        self.assertIn(MARKER, self.sent.call_args.args[0])
        newer = self.adopt(card, "replacement-value")
        self.send(chat=chat)
        self.assertNotIn("replacement-value", self.sent.call_args.args[0])
        self.assertNotIn(MARKER, self.sent.call_args.args[0])
        self.allow(newer)
        self.send(chat=chat)
        self.assertIn("replacement-value", self.sent.call_args.args[0])
        self.change_source()
        self.send(chat=chat)
        self.assertNotIn("replacement-value", self.sent.call_args.args[0])

    def test_archive_and_restore_never_revive_the_old_grant(self):
        from workbench import knowledge_history
        card = self.adopt()
        name = card["filename"]
        self.allow(card)
        with self.lib.selected(self.pid) as (project, lease, _):
            with project.transaction(write=True) as db:
                project.authorize(db, lease, "manage")
                archived = knowledge_history.archive(db, name, card["version"])
            with self.assertRaises(ValueError):
                self.side(card)
            with project.transaction(write=True) as db:
                project.authorize(db, lease, "manage")
                restored = knowledge_history.restore(db, name, archived["version"], card["version"])
        chat = self.send()
        self.assertNotIn(MARKER, self.sent.call_args.args[0])
        self.allow(restored)
        self.send(chat=chat)
        self.assertIn(MARKER, self.sent.call_args.args[0])

    def test_selected_revision_is_bound_from_insertion_through_all_three_sends(self):
        card = self.adopt()
        token = card["filename"] + "#" + card["version"]
        draft = "@memory:" + token
        chat = self.send(draft)
        self.send(draft, chat)
        self.side(dict(filename=token))
        self.assertEqual(len(self.sent.call_args_list), 3)
        self.assertTrue(all(MARKER in call.args[0] for call in self.sent.call_args_list))
        self.adopt(card, "revised-threshold")
        self.note(token, "misleading alias")
        self.sent.reset_mock()
        with self.assertRaisesRegex(ValueError, "版本"):
            self.send(draft)
        with self.assertRaisesRegex(ValueError, "版本"):
            self.send(draft, chat)
        with self.assertRaisesRegex(ValueError, "版本"):
            self.side(dict(filename=token))
        self.sent.assert_not_called()
        self.send("@memory:" + card["filename"], chat)
        self.assertIn("revised-threshold", self.sent.call_args.args[0])

    def test_suggestions_pin_fabric_revisions_and_allow_legacy_hash_titles(self):
        _, _, row = self.observation()
        choice, = [x for x in self.suggestions() if x["value"] == row["id"]]
        self.assertEqual(choice["version"], str(row["revision"]))
        for name in (choice["value"], quote("fabric:"+choice["value"])):
            self.side(dict(filename=name+"#"+choice["version"]))
            self.assertIn("observed", self.sent.call_args.args[0])
        with self.assertRaisesRegex(ValueError, "版本"):
            self.side(dict(filename=choice["value"]+"#0"))
        old = self.note("trial#42", "pilot-only")
        self.send("@memory:" + quote(old["title"]))
        self.assertIn("pilot-only", self.sent.call_args.args[0])

    def test_source_changes_after_assembly_block_both_model_writes(self):
        card = self.adopt()
        self.changed = self.change_source
        with self.assertRaises(AccessDenied):
            self.side(card)
        current = self.adopt(card, "replacement-value")
        self.allow(current)
        self.send(expected="stopped")
        self.sent.assert_not_called()
