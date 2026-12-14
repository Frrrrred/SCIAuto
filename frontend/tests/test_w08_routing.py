"""Routing decisions consume admitted catalogue items and local recent usage."""
import sys
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
import json

from sciauto.catalog import PublishedModel
from workbench import models, telemetry

OPUS = "agy-claude--claude-opus-5-5"
GEM = "agy-gemini--gemini-4-carbon-high"
FLASH = "agy-gemini--gemini-3.8-flash-high"
SOL = "codex-oauth--gpt-6.2-sol"


class RoutingTests(unittest.TestCase):
    def setUp(self):
        telemetry.reset_all()
        self.addCleanup(telemetry.reset_all)

    def choices(self, ids, path=None):
        ep = models.Endpoint(str(Path(sys.executable).resolve()), "a"*64, 23401)
        catalogue = models.Catalogue(ep, (1,), tuple(PublishedModel(mid, mid, "") for mid in ids))
        return models.routing_recommendations(catalogue, workspace_path=path)

    def test_balance_moves_both_ways_and_stage_keeps_its_quality_floor(self):
        ids = [SOL, OPUS, GEM, FLASH]
        self.assertEqual(self.choices(ids)["balanced"]["model"], OPUS)
        telemetry.record_gateway_round(host="antigravity", model=OPUS, input_tokens=60000)
        result = self.choices(ids)
        self.assertEqual(result["balanced"]["model"], GEM)
        self.assertEqual(result["literature_screen"]["model"], FLASH)
        self.assertEqual(result["statistical_inference"]["model"], OPUS)
        telemetry.record_gateway_round(host="antigravity", model=GEM, input_tokens=120000)
        self.assertEqual(self.choices(ids)["balanced"]["model"], OPUS)
        self.assertIsNone(self.choices([FLASH])["final_review"]["model"])
        self.assertIsNone(self.choices([])["balanced"]["model"])

    def test_project_stage_override_and_removed_model(self):
        with TemporaryDirectory() as td:
            path = Path(td)
            (path/".sciauto").mkdir()
            (path/".sciauto/routing.json").write_text(json.dumps({"phases":{"coding_edit":{"prefer":["gpt-6.2-sol"]}}}))
            self.assertEqual(self.choices([OPUS, SOL], path)["coding_edit"]["model"], SOL)
            self.assertEqual(self.choices([OPUS], path)["coding_edit"]["model"], OPUS)

    def test_ledger_window_explains_estimates_and_unobserved_usage(self):
        telemetry.record_gateway_round(host="antigravity", model=OPUS, input_tokens=61000)
        for _ in range(64):
            telemetry.record_gateway_round(host="codex-oauth", model=SOL)
        snap = telemetry.quota_ledger_snapshot()
        self.assertEqual(snap["windowRounds"], 64)
        self.assertEqual(snap["pools"]["agy_claude"]["usedTokens"], 0)
        self.assertEqual(snap["pools"]["codex_oauth"]["unreportedRounds"], 64)
        self.assertIsNone(snap["providerRemaining"])
        self.assertEqual(snap["a6apiCount"], 0)

    def test_admitted_gemini_four_variants_receive_balanced_work(self):
        telemetry.record_gateway_round(host="antigravity", model=OPUS, input_tokens=60000)
        for suffix in ("hydrogen-xhigh", "argon-high"):
            gem = "agy-gemini--gemini-4-" + suffix
            self.assertEqual(self.choices([OPUS, gem])["balanced"]["model"], gem)

    def test_balance_uses_admitted_claude_replacement_and_explains_fallback(self):
        telemetry.record_gateway_round(host="antigravity", model=GEM, input_tokens=60_000)
        replacement = "agy-claude--claude-opus-7-1"
        self.assertEqual(self.choices([GEM, SOL, replacement])["balanced"]["model"], replacement)
        fallback = self.choices([GEM])["balanced"]
        self.assertEqual(fallback["model"], GEM)
        self.assertIn("不可用", fallback["reason"])
        self.assertIsNone(self.choices([])["balanced"]["model"])

    def test_chat_usage_preserves_absent_zero_and_partial_rounds_on_wire(self):
        from io import BytesIO
        from types import SimpleNamespace
        from unittest.mock import Mock, patch
        from sciauto.messages import Round
        from workbench import wire
        from workbench.jobs import Jobs

        owner = Mock()
        task = SimpleNamespace(chat="first", id="job", model=PublishedModel(OPUS, "fixture"),
                               receipt=Round(), turn=None)
        model = wire.upstream(task.model)
        for input_count, output_count in [(17, 6), (0, 4), (None, None), (None, 0)]:
            frames = models.build_agy_sse_frames(model, "ok", input_tokens=input_count, output_tokens=output_count)
            payload = b"".join(frames)
            header = f"HTTP/1.1 200 OK\r\nContent-Type: text/event-stream\r\nContent-Length: {len(payload)}\r\n\r\n"

            def stream_reply(owner, body, selected, send, receipt, publish, check, *, usage):
                return wire.read_reply(BytesIO(header.encode("ascii") + payload), owner, selected, receipt, publish, usage)

            with patch.object(wire, "streaming", side_effect=stream_reply):
                self.assertEqual(Jobs._answer(None, task, owner, {}), "ok")
        snapshot = telemetry.chat_snapshot("first")
        self.assertEqual((snapshot["inputTokens"], snapshot["outputTokens"], snapshot["totalTokens"]), (17, 10, 27))
        self.assertEqual((snapshot["rounds"], snapshot["inputReportedRounds"], snapshot["outputReportedRounds"],
                          snapshot["incompleteUsageRounds"]), (4, 2, 3, 2))
        self.assertEqual(telemetry.chat_snapshot("second")["rounds"], 0)

    def test_parallel_model_rounds_account_for_each_response_once(self):
        from concurrent.futures import ThreadPoolExecutor
        from threading import Barrier
        from types import SimpleNamespace
        from unittest.mock import patch
        from sciauto.messages import Round
        from workbench import wire
        from workbench.jobs import Jobs

        items = [PublishedModel(mid, mid) for mid in (OPUS, GEM)]
        task = SimpleNamespace(chat="parallel", id="job", receipt=Round(), turn={"options":{"mode":"research"}},
                               catalogue=SimpleNamespace(items=items))
        both_received = Barrier(2)
        def reply(owner, body, model, send, receipt, publish, check, *, usage):
            usage.update({"input_tokens": 17} if model.id == OPUS else {"output_tokens": 4})
            both_received.wait(timeout=5)
            return "end_turn", [{"type": "text", "text": model.id}]
        with patch.object(wire, "streaming", side_effect=reply), ThreadPoolExecutor(2) as pool:
            results = list(pool.map(lambda model: Jobs._stream(None, task, None, {"model":model.id}), items))
        self.assertEqual([blocks[0]["text"] for _, blocks in results], [OPUS, GEM])
        snapshot = telemetry.chat_snapshot("parallel")
        self.assertEqual((snapshot["rounds"], snapshot["totalTokens"], snapshot["incompleteUsageRounds"]), (2, 21, 2))
        self.assertEqual((snapshot["inputReportedRounds"], snapshot["outputReportedRounds"]), (1, 1))

    def test_denied_executable_never_runs_discovery(self):
        from unittest.mock import Mock
        from types import SimpleNamespace
        handler = object.__new__(models._GatewayHandler)
        handler.server = SimpleNamespace(agy_finder=lambda:sys.executable, agy_runner=Mock(), codex_finder=lambda:None,
            cc_resolver=lambda:None, native_authority=lambda *_:False)
        handler._agy_catalogue = Mock()
        handler._send_json = Mock()
        handler._handle_models()
        handler._agy_catalogue.assert_not_called()
        self.assertEqual(handler._send_json.call_args.args[1]["data"], [])

    def test_cc_row_cannot_claim_a_native_adapter_id(self):
        from unittest.mock import Mock, patch
        from contextlib import nullcontext
        from types import SimpleNamespace
        cc = SimpleNamespace(image="fixture", digest="0"*64, port=42)
        handler = object.__new__(models._GatewayHandler)
        handler.server = SimpleNamespace(agy_finder=lambda:None,codex_finder=lambda:None,cc_resolver=lambda:cc,
                                         route_authority=lambda *_:True)
        handler._send_json = Mock()
        with patch.object(models, "WindowsManager", return_value=nullcontext(object())), \
                patch.object(models, "fetch_catalog", return_value=[PublishedModel(SOL, "CC fixture", "")]):
            handler._handle_models()
        self.assertEqual(handler._send_json.call_args.args[1]["data"], [])
        self.assertEqual(handler.server.catalog_observations[0]["catalogState"], "unavailable")
