"""Offline checks for binding a selected model to its actual execution route."""
import io
import os
import json
import sys
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
from unittest import TestCase
from unittest.mock import Mock, patch

from sciauto import route_policy
from sciauto.catalog import PublishedModel
from sciauto.messages import CompleteReplyMismatch, Round
from workbench import cc_routes, cc_switch_client as cc, models, research_turn, telemetry, wire
from workbench.services.turn_orchestrator import select_admitted_failover_models

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "frontend"))
from local_backend import Library


PRIMARY = PublishedModel("ccs-claude--claude-opus-5-5", "Research")
BACKUP = PublishedModel("agy-gemini--gemini-4-carbon", "Research")
PAID = PublishedModel("ccs-claude-a6api--claude-sonnet-4-6", "Managed")


class InlineRoute(TestCase):
    def setUp(self):
        root = Path(self.enterContext(TemporaryDirectory()))
        endpoint = models.Endpoint(str(root / "test.exe"), "b" * 64, 15721)
        self.lib = Library(root, [], endpoint)
        self.lib.manager = Mock()
        self.pid = self.lib.create("Synthetic")["id"]
        self.chat = self.lib.new_chat(self.pid)["id"]
        self.cat = models.Catalogue(endpoint, (45, 3), (PRIMARY, BACKUP))
        self.lib.manager.catalogue.return_value = self.cat
        self.lib.inline_transform_answer = Mock(return_value="Edited.")
        self.enterContext(patch.object(route_policy, "_ADMITTED_CCSWITCH_MODELS", {PAID.id}))

    def edit(self, **extra):
        return self.lib.inline_edit_rpc(self.pid, {"selectedText": "Draft.", "action": "custom",
            "instruction": "Please polish this.", "chat": self.chat, **extra})

    def bind(self, item):
        with self.lib.selected(self.pid) as (project, lease, jobs):
            jobs.choose(lease, self.chat, item, models.Catalogue(self.cat.endpoint, self.cat.process, (item,)))

    def test_stale_or_unapproved_channel_cannot_switch_to_another_model(self):
        for mid in ("removed", "a6api--other"):
            with self.subTest(mid=mid):
                result = self.edit(model=mid)
                self.assertTrue(result["requiresModel"])
                self.assertFalse(result["changed"])
                self.assertIn("重新选择", result["explanation"])
        self.lib.inline_transform_answer.assert_not_called()

    def test_chat_choice_and_display_name_must_still_match(self):
        self.bind(PRIMARY)
        for wanted in ("", PRIMARY.id, BACKUP.id):
            with self.subTest(wanted=wanted):
                changed_label = PublishedModel(PRIMARY.id, "Different channel")
                self.lib.manager.catalogue.return_value = models.Catalogue(
                    self.cat.endpoint, self.cat.process, (changed_label, BACKUP))
                self.assertTrue(self.edit(model=wanted)["requiresModel"])
        self.lib.inline_transform_answer.assert_not_called()

    def test_selection_is_rechecked_after_waiting_for_catalogue(self):
        self.bind(PRIMARY)
        def refresh(endpoint):
            self.bind(BACKUP)
            return self.cat
        self.lib.manager.catalogue.side_effect = refresh
        self.assertTrue(self.edit(model=PRIMARY.id)["requiresModel"])
        self.lib.inline_transform_answer.assert_not_called()

    def test_other_chat_is_never_used_to_infer_a_choice(self):
        self.bind(BACKUP)
        self.chat = self.lib.new_chat(self.pid)["id"]
        result = self.edit()
        self.assertEqual(result["selectedModel"], PRIMARY.id)
        self.assertEqual(self.lib.inline_transform_answer.call_args.args[2], PRIMARY)

    def test_access_failure_must_not_send_project_text_without_a_lease(self):
        with patch.object(self.lib, "selected", side_effect=PermissionError("denied")):
            with self.assertRaises(PermissionError):
                self.edit(model=PRIMARY.id)
        self.lib.inline_transform_answer.assert_not_called()

    def test_removed_chat_prevents_resending_as_an_unscoped_request(self):
        self.assertTrue(self.edit(chat="missing",model=PRIMARY.id)["requiresModel"])
        self.lib.inline_transform_answer.assert_not_called()

    def test_explicit_but_unadmitted_paid_relay_is_blocked_even_if_listed(self):
        paid = PublishedModel("a6api--other", "A6API")
        self.lib.manager.catalogue.return_value = models.Catalogue(self.cat.endpoint, self.cat.process, (paid,))
        self.assertTrue(self.edit(model=paid.id)["requiresModel"])
        self.lib.inline_transform_answer.assert_not_called()

    def test_managed_paid_channel_needs_explicit_choice(self):
        self.lib.manager.catalogue.return_value = models.Catalogue(self.cat.endpoint, self.cat.process, (PAID,))
        self.assertTrue(self.edit()["requiresModel"])
        self.lib.inline_transform_answer.assert_not_called()
        self.bind(PAID)
        self.assertEqual(self.edit()["selectedModel"], PAID.id)
        self.lib.inline_transform_answer.assert_called_once()

    def test_enqueue_preserves_manual_or_balanced_routing_policy(self):
        with self.lib.selected(self.pid) as (project, lease, jobs):
            self.bind(PRIMARY)
            manual = jobs.enqueue(lease, self.chat, self.cat, "demo", expected=PRIMARY)
            self.assertEqual(manual.routing_stage, "locked")
            new_chat = self.lib.new_chat(self.pid)["id"]
            auto = jobs.enqueue(lease, new_chat, self.cat, "demo", expected=PRIMARY)
            self.assertEqual(auto.routing_stage, "balanced")

    def test_local_replacement_does_not_probe_or_use_any_model(self):
        out = self.edit(instruction="将 Draft 改为 Paper", model="removed")
        self.assertEqual(out["transformedText"], "Paper.")
        self.assertEqual(out["selectedModel"], "")
        self.lib.manager.catalogue.assert_not_called()


class ProxyRoute(TestCase):
    @patch.dict(os.environ, {}, clear=True)
    def test_bound_key_preserves_auto_profile_and_exact_post(self):
        for app, row, path in (
            ("agy", {"name": "models/study"}, "/agy/v1beta/models/study:streamGenerateContent?alt=sse"),
            ("codex", {"slug": "study"}, "/v1/responses"),
        ):
            with self.subTest(app=app):
                conn = cc.CCSwitchConnection("127.0.0.1", 18282, stack_enabled=True, app_type=app)
                bound = cc._apply_proxy_override(conn, {
                    "apiKey": "bound", "apiKeyBaseUrl": conn.base_url, "apiKeyProfile": app,
                })
                with patch.object(cc, "_http_get_models_page", return_value=json.dumps({"models": [row]}).encode()):
                    routes = cc_routes.discover(bound)
                self.assertEqual(routes.status, "ready")
                route, = routes.routes.values()
                actual, headers, payload = cc_routes._request(route, {"messages":[{"role":"user","content":"hi"}]})
                self.assertEqual(actual, path)
                self.assertIn("bound", str(headers))
                self.assertEqual(cc._apply_proxy_override(conn, {"baseUrl": "localhost:17444"}).profile, app)

    def test_unknown_codex_wire_is_not_silently_treated_as_chat(self):
        conn = cc.CCSwitchConnection("127.0.0.1", 18282, stack_enabled=True, app_type="codex")
        rows = {"models": [{"slug": "hidden", "wire_api": "other"}, {"id": "allowed"}]}
        with patch.object(cc, "_http_get_models_page", return_value=json.dumps(rows).encode()):
            self.assertEqual(list(cc_routes.discover(conn).routes), ["ccs-via-chat--allowed"])

    def test_gemini_cc_switch_version_checked_before_forwarding(self):
        route = cc_routes.Route(cc.CCSwitchConnection("127.0.0.1", 18282, stack_enabled=True, app_type="agy"), "gemini",
                                "models/study", {"id":"ccs-via-gemini--models/study"})
        doc = {"modelVersion":"other", "candidates":[{"content":{"parts":[{"text":"test"}]},"finishReason":"STOP"}]}
        response = io.BytesIO(json.dumps(doc).encode())
        response.getheader = lambda _: "application/json"
        send = Mock()
        with patch.object(telemetry, "record_gateway_round"), self.assertRaises(ValueError):
            cc_routes._convert(route, response, send, lambda: False)
        send.assert_not_called()


class ResearchRoute(TestCase):
    def test_manual_and_scientific_stage_selections_cannot_change_on_capacity_errors(self):
        for stage in ("locked", "statistical_inference", "final_review"):
            with self.subTest(stage=stage):
                task = SimpleNamespace(id="offline", routing_stage=stage, catalogue=SimpleNamespace(items=(PRIMARY,BACKUP)))
                request = Mock(side_effect=[RuntimeError("503 overloaded"),("end_turn",[{"type":"text","text":"other"}])])
                with self.assertRaisesRegex(RuntimeError,"503"):
                    research_turn.run(task, {"model":PRIMARY.id,"messages":[{"role":"user","content":"hello"}]}, request, lambda: None)
                request.assert_called_once()

    def test_balanced_can_fail_over_but_not_to_a_managed_paid_label(self):
        managed = PublishedModel("agy-claude--claude-sonnet", "A6API relay")
        with patch.object(route_policy, "_ADMITTED_CCSWITCH_MODELS", {managed.id}):
            self.assertEqual(select_admitted_failover_models(PRIMARY.id, SimpleNamespace(items=(managed,BACKUP))), [BACKUP.id])

    def test_capacity_fallback_enabled_for_balanced_turn(self):
        task = SimpleNamespace(id="demo", routing_stage="balanced", catalogue=SimpleNamespace(items=(PRIMARY, BACKUP)))
        request = Mock(side_effect=[RuntimeError("503 overloaded"), ("end_turn", [{"type":"text","text":"ok"}])])
        body = {"model":PRIMARY.id,"messages":[{"role":"user","content":"hello"}]}
        result = research_turn.run(task, body, request, lambda: None)
        self.assertEqual(result.final[0]["text"], "ok")
        self.assertEqual([c.args[0]["model"] for c in request.call_args_list], [PRIMARY.id, BACKUP.id])

    def test_gateway_timeline_exposes_the_requested_and_actual_channels(self):
        self.addCleanup(telemetry.reset_all)
        telemetry.record_gateway_round(host="hub:backup", model="hub-backup--study",
                                       requested_model="hub-primary--study", input_tokens=1, output_tokens=2)
        row = telemetry.context_efficiency_snapshot()["timeline"][-1]
        self.assertEqual(row["requestedModel"], "hub-primary--study")
        self.assertEqual(row["model"], "hub-backup--study")

    def test_turn_records_requested_and_actual_model(self):
        task = SimpleNamespace(chat="sample", id="reply", model=PRIMARY, turn={"options":{"mode":"research"}})
        self.addCleanup(telemetry.reset_all)
        telemetry.record_model_reply(task, BACKUP.id, {"input_tokens":5,"output_tokens":2}, [])
        event = telemetry.chat_snapshot(task.chat)["timeline"][-1]
        self.assertEqual(event["requestedModel"], PRIMARY.id)
        self.assertEqual(event["model"], BACKUP.id)

    def test_cc_switch_same_family_wrong_model_cannot_publish(self):
        def consume(returned):
            raw = b"".join(models.build_agy_sse_frames(returned, "sample"))
            reader = io.BytesIO(f"HTTP/1.1 200 OK\r\nContent-Type: text/event-stream\r\nContent-Length: {len(raw)}\r\n\r\n".encode()+raw)
            return wire.read_reply(reader, Mock(), PRIMARY, Round(), publish)
        publish = Mock()
        with self.assertRaises(CompleteReplyMismatch):
            consume("claude-haiku-4-5")
        publish.assert_not_called()
        self.assertEqual(consume("claude-opus-5-5-20260101")[0], "end_turn")
