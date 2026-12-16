"""Exercise the normal send path with local notes and an isolated ranking boundary."""
from unittest import TestCase
from unittest.mock import patch
from threading import Event, Thread

import local_memory_auto as auto
from frontend.tests import test_official_inputs as fixture
from workbench.event_log import get_workspace_guard_lock
from workbench import memory_policy as policy


def identity(row):
    return row["filename"], row["version"]


class Ranking(TestCase):
    def setUp(self):
        self.fx = fixture.OfficialAttachments()
        self.addCleanup(self.fx.doCleanups)
        self.fx.setUp()
        self.lib, self.pid = self.fx.lib, self.fx.pid
        self.rank = self.enterContext(patch("local_hindsight.auto_rank", return_value=[]))
        self.local = self.enterContext(patch("local_memory_search.matching", return_value=([], "")))
        self.lib.hindsight_sessions["synthetic"] = object()

    def note(self, title, enabled=True):
        row = self.lib.save_memory(self.pid, None, None,
            dict(title=title, description="synthetic", body=title+"-rule", type="reference"))
        if enabled:
            self.flag(row, True)
        return row

    def flag(self, row, enabled):
        state = self.lib.memory_policy(self.pid)
        name = row["filename"] if row else ""
        revision = state["notes"].get(name, {}).get("revision", 0) if row else state["project"]["revision"]
        self.lib.set_memory_policy(self.pid, name, row and row["version"], revision, enabled)

    def select(self, draft="draw chart", prompt="context and private data", explicit=None):
        with self.lib.selected(self.pid) as (project, lease, _):
            return auto.for_turn(project, lease, draft, prompt, explicit or [], library=self.lib)

    def test_home_and_followup_query_only_current_draft(self):
        row = self.note("Calibration")
        self.rank.return_value = [identity(row)]
        attachment = self.fx.stage("sample.md", b"Never send this attachment to recall")
        first = self.fx.home([attachment])
        self.assertEqual(first["status"], "done")
        self.rank.assert_called_once()
        self.assertEqual(self.rank.call_args.args[3], "inspect")
        self.assertIn("Calibration-rule", str(self.fx.answer.call_args.args[1]["messages"][-1]))

        chat = first["id"]
        version = self.lib.models(self.pid, chat)["version"]
        result = self.lib.send_turn(self.pid, chat, version, fixture.OFFICIAL, "b"*32, "next step",
                                    {"mode":"research", "effort":"default"}, [])
        self.assertEqual(result["status"], "done")
        self.assertEqual([c.args[3] for c in self.rank.call_args_list], ["inspect", "next step"])
        self.assertIn("Calibration-rule", str(self.fx.answer.call_args.args[1]["messages"][-1]))
        self.assertNotIn("Calibration-rule", str(self.lib.conversation(self.pid, chat)))

    def test_named_rule_and_explicit_reference_reach_the_model_exactly_once(self):
        row = self.note("仪器标定规则")
        self.rank.return_value = [identity(row)]
        options = {"mode":"research", "effort":"default"}
        result = self.lib.start_home_turn(self.pid, self.lib.draft_models()["version"], fixture.OFFICIAL,
                                          "a"*32, "请按仪器标定规则复算", None, [], options)
        self.assertEqual(result["status"], "done")
        chat = result["id"]
        def check(mode, route):
            messages = self.fx.answer.call_args.args[1]["messages"]
            self.assertEqual(str(messages).count("仪器标定规则-rule"), 1)
            saved = self.lib.conversation(self.pid, chat)
            self.assertNotIn("仪器标定规则-rule", str(saved))
            reply = saved["messages"][-1]
            source, = reply["memorySources"]
            self.assertEqual(identity(source), identity(row))
            self.assertEqual(source.get("mode","auto"), mode)
            self.assertEqual(reply["memorySourceStatus"][0]["selection"], route)
        check("auto","title")
        self.rank.assert_not_called()
        self.local.assert_not_called()
        for intent, draft, mode, route in [
            ("b","请复算","auto","hindsight"),
            ("c","请按仪器标定规则复算 @memory:仪器标定规则 @memory:仪器标定规则","explicit","explicit")]:
            version = self.lib.models(self.pid, chat)["version"]
            self.lib.send_turn(self.pid, chat, version, fixture.OFFICIAL, intent*32, draft, options, [])
            check(mode, route)
        self.rank.assert_called_once()
        self.flag(row, False)
        replies = [m for m in self.lib.conversation(self.pid,chat)["messages"] if m["role"]=="assistant"]
        self.assertEqual([m["memorySourceStatus"][0]["consent"] for m in replies], ["inactive","inactive","explicit"])
        self.assertFalse(self.select("请按仪器标定规则复算"))

    def test_ordinary_text_never_grants_access_or_resolves_ambiguous_titles(self):
        row = self.note("仪器标定规则", False)
        self.assertFalse(self.select("请按仪器标定规则复算"))
        self.flag(row, True)
        self.assertFalse(self.select("不要使用仪器标定规则复算"))
        self.assertFalse(self.select("@file:仪器标定规则"))
        self.note("仪器标定规则")
        self.assertFalse(self.select("请按仪器标定规则复算"))
        self.rank.assert_not_called()

    def test_turn_opt_out_precedes_both_local_matches_and_remote_ranking(self):
        one = self.note("仪器标定规则")
        other = self.note("空白样本")
        self.rank.return_value = [identity(other)]
        self.local.return_value = ([one],"")
        for prompt in ("本轮不要使用记忆，复算仪器标定规则。", "请不要调用 Hindsight，检查实验。",
                       "本轮不要使用SCIAutoMemory，复算仪器标定规则。", "不要检索 SCIAutoMemory。",
                       "Do not use SCIAutoMemory.", "Don't query sciautomemory.", "Never access Hindsight.",
                       "Don't call SCIAutoMemory.", "Do not invoke Hindsight.",
                       "Do not use memory for this request.", "Recompute without recalling memories."):
            self.assertEqual(self.select(prompt), [], prompt)
        self.rank.assert_not_called()
        self.local.assert_not_called()

    def test_named_rule_priority_is_still_bounded_and_revision_specific(self):
        row = self.note("仪器标定规则")
        self.assertFalse(self.select("请按仪器标定规则复算",prompt="x"*65530))
        claims = self.select("请按仪器标定规则复算")
        self.assertEqual([identity(item) for item in claims],[identity(row)])
        self.flag(row, False)
        self.flag(row, True)
        from workbench.project import AccessDenied
        with self.lib.selected(self.pid) as (project,lease,_), project.transaction() as db:
            with self.assertRaises(AccessDenied):
                policy.context(db,lease,claims)
        self.rank.assert_not_called()

    def test_title_matches_follow_text_order_and_exclude_partial_identifiers(self):
        self.note("RNA")
        self.note("标定规则")
        full = self.note("仪器标定规则")
        qc = self.note("QC")
        claims = self.select("先检查 QC，再按仪器标定规则复算 mRNA 和 RNA_2")
        self.assertEqual([identity(item) for item in claims], [identity(qc),identity(full)])
        self.rank.assert_not_called()
        self.local.assert_not_called()

    def test_current_authorized_references_only_and_no_remote_body(self):
        denied = self.note("Denied", False)
        allowed = self.note("Allowed")
        old = self.note("Old")
        self.rank.return_value = [("foreign", "version"), identity(denied), (old["filename"], "stale"),
                                  identity(allowed), identity(allowed)]
        claims = self.select()
        self.assertEqual([identity(r) for r in claims], [identity(allowed)])
        self.assertEqual(claims[0]["ranking"], "hindsight")
        self.assertNotIn("Allowed-rule", str(claims))
        with self.lib.selected(self.pid) as (project, lease, _), project.transaction() as db:
            self.assertIn("Allowed-rule", policy.context(db, lease, claims))

    def test_ranked_and_local_results_share_one_budget(self):
        rows = [self.note("Note"+str(n)) for n in range(5)]
        self.rank.return_value = [identity(rows[2]), identity(rows[0])]
        self.local.side_effect = lambda q, candidates: (candidates, "")
        claims = self.select()
        self.assertEqual([identity(r) for r in claims[:2]], [identity(rows[2]), identity(rows[0])])
        self.assertEqual(len(set(map(identity, claims))), 3)
        self.assertNotIn("ranking", claims[2])
        room = len(policy.block(rows[0]).encode())
        self.assertEqual(len(self.select(prompt="x"*(65536-room))), 1)

    def test_unavailable_ranking_preserves_local_results(self):
        row = self.note("Native")
        self.rank.side_effect = TimeoutError()
        self.local.side_effect = lambda query, notes: (notes, "")
        claim, = self.select()
        self.assertEqual(identity(claim), identity(row))
        self.assertNotIn("ranking", claim)

    def test_no_rank_without_eligible_consent_or_room(self):
        row = self.note("Native", False)
        self.assertFalse(self.select())
        self.flag(row, True)
        self.assertFalse(self.select(prompt="x"*65535))
        self.assertEqual([identity(s) for s in self.select("Native")], [identity(row)])
        explicit = dict(row, mode="explicit")
        self.assertEqual(self.select(explicit=[explicit]), [explicit])
        self.flag(None, False)
        self.assertFalse(self.select())
        self.rank.assert_not_called()

    def test_project_or_note_permission_change_during_recall_drops_result(self):
        row = self.note("Native")
        def revoke(*_):
            self.flag(row, False)
            self.flag(row, True)
            return [identity(row)]
        self.rank.side_effect = revoke
        self.assertFalse(self.select())
        self.rank.assert_called_once()

    def test_no_guard_or_transaction_during_recall(self):
        row = self.note("Native")
        def check(lib, project, lease, query):
            done = Event()
            def write():
                with get_workspace_guard_lock(project.path), project.transaction(write=True) as db:
                    project.authorize(db, lease, "write")
                    done.set()
            thread = Thread(target=write, daemon=True)
            thread.start()
            self.assertTrue(done.wait(3))
            thread.join(3)
            return [identity(row)]
        self.rank.side_effect = check
        self.assertEqual(identity(self.select()[0]), identity(row))

    def test_mask_before_clipping_and_exclude_reference_tokens(self):
        self.note("Native")
        draft = ("review @turn:private-turn @file:private.txt Authorization: Bearer private-bearer\n"
                 + "z "*210 + "sk-" + "s"*100)
        self.select(draft)
        query = self.rank.call_args.args[3]
        self.assertLessEqual(len(query), 512)
        self.assertIn("review", query)
        for secret in ("private-", "ssss", "sk-"):
            self.assertNotIn(secret, query)
        self.rank.reset_mock()
        self.select(draft="@memory:example")
        self.select(draft="@[conversation:" + "a"*32 + "|private study] @[skill:measure|private skill]")
        self.rank.assert_not_called()

    def test_limit_unicode_query_and_skip_unrecognized_secret_values(self):
        self.note("Native")
        self.select("分析"*400)
        self.assertEqual(self.rank.call_args.args[3], "分析"*256)
        self.rank.reset_mock()
        for draft in ("inspect API_KEY=private-key", '{"password": "a private value"}',
                      "inspect accessToken: private-token", "Authorization: Basic private-token",
                      "review https://name:private@localhost/list"):
            self.select(draft)
        self.rank.assert_not_called()
