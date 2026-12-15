"""Synthetic provider frames through the real Messages stream and wire receipt."""
from contextlib import nullcontext
from io import BytesIO
from tempfile import TemporaryDirectory
from types import SimpleNamespace
from unittest import TestCase
from unittest.mock import Mock, patch

from sciauto.messages import Round, MessageError, ProviderTerminalError
from workbench import cc_official, cc_responses, cc_routes, jobs, parallel_subagents, provider_hub, telemetry, wire
from workbench.models import PublishedModel
from workbench.tests.test_cc_responses import completed, stream


MODEL = PublishedModel("ccs-via-official--gpt-demo", "Fixture")


def wire_result(chunks, receipt, usage=None):
    data = b"".join(chunks)
    head = f"HTTP/1.1 200 OK\r\nContent-Type: text/event-stream\r\nContent-Length: {len(data)}\r\n\r\n"
    return wire.read_reply(BytesIO(head.encode() + data), Mock(), MODEL, receipt, lambda *_: None, usage)


class UsageReceipts(TestCase):
    def setUp(self):
        self.frames = []
        self.reply = provider_hub._ModelReply(MODEL.id, self.frames.append)
        self.receipt = Round()

    def verify(self, expected):
        explicit = {}
        wire_result(self.frames, self.receipt, explicit)
        self.assertEqual(self.receipt.usage, expected)
        self.assertEqual(explicit, expected)
        self.assertTrue(self.receipt.http_complete and self.receipt.message_complete)

    def test_official_tracks_only_the_selected_turn_without_adding_reasoning_twice(self):
        client = Mock()
        def event(method, **fields):
            return dict(method=method, params={"threadId": "T", "turnId": "V", **fields})
        usage = dict(inputTokens=71, cachedInputTokens=50, outputTokens=11, reasoningOutputTokens=7)
        client.notification.side_effect = [
            event("item/agentMessage/delta", itemId="J", delta="result"),
            event("thread/tokenUsage/updated", tokenUsage={"last": usage, "total": dict(usage, inputTokens=999)}),
            event("thread/tokenUsage/updated", turnId="foreign", tokenUsage={"last":dict(usage, inputTokens=1234)}),
            event("turn/completed", turn={"id":"V", "status":"completed"}),
        ]
        cc_official._output(client, "T", "V", self.reply, SimpleNamespace(required=False), False)
        self.verify(dict(input_tokens=71, cache_read_input_tokens=50, output_tokens=11, estimated=False))
        self.assertEqual(self.reply.cache, 50)

    def test_responses_cap_and_cache_hit(self):
        route = SimpleNamespace(protocol="responses", upstream="gpt-demo", connection=SimpleNamespace(api_key=""))
        body = dict(messages=[dict(role="user", content="fixture")], max_tokens=333)
        _, _, payload = cc_routes._request(route, body)
        self.assertEqual(payload["max_output_tokens"], 333)
        self.assertNotIn("max_tokens", payload)
        for bad in (True, 0, -4, "400"):
            self.assertNotIn("max_output_tokens", cc_responses.build_payload(route.upstream, dict(body, max_tokens=bad)))
        msg = dict(type="message", content=[dict(type="output_text", text="done")])
        frame = completed(output=[msg], usage=dict(input_tokens=72, output_tokens=9, input_tokens_details={"cached_tokens":64}))
        cc_responses.read_reply(stream(frame), self.reply, lambda:False, route.upstream)
        self.verify(dict(input_tokens=72, output_tokens=9, cache_read_input_tokens=64, estimated=False))

    def test_chat_final_usage_after_delta_overrides_no_previous_receipt(self):
        self.reply.openai(dict(choices=[dict(delta={"content":"first"})]))
        self.reply.openai(dict(choices=[], usage=dict(prompt_tokens=21, completion_tokens=6,
                                                       prompt_tokens_details={"cached_tokens": 12})))
        self.reply.finish(True)
        wire_result(self.frames, self.receipt)
        self.assertEqual(self.receipt.usage, dict(input_tokens=21, output_tokens=6,
                                                cache_read_input_tokens=12, estimated=False))
        other = []
        reply = provider_hub._ModelReply(MODEL.id, other.append)
        reply.append("text", "missing token report")
        reply.finish(True)
        wire_result(other, self.receipt)
        self.assertEqual(self.receipt.usage, {"estimated":True})

    def test_partial_and_estimated_usage_do_not_become_exact(self):
        self.reply.openai(dict(choices=[dict(delta={"content":"hello"})],
                               usage=dict(prompt_tokens=True, completion_tokens=5)))
        self.reply.finish(True)
        self.verify(dict(output_tokens=5, estimated=True, reported_partial=True))
    def test_provider_estimation_is_not_relabelled_as_exact(self):
        self.reply.openai(dict(choices=[dict(delta={"content":"hello"})],
                               usage=dict(prompt_tokens=9, completion_tokens=2, estimated=True)))
        self.reply.finish(True)
        self.verify(dict(input_tokens=9, output_tokens=2, estimated=True))

    def test_estimates_protect_budget_but_never_become_reported_tokens(self):
        hub = provider_hub.ProviderHub(credentials_dir=self.enterContext(TemporaryDirectory()))
        provider = dict(id="fixture", protocol="openai_compatible", inputPricePerM=2, outputPricePerM=10)
        amounts = dict(input_tokens=1000, output_tokens=100, cache_read_tokens=400, estimated=True)
        hub.record_provider_usage(provider=provider, slug="synthetic", **amounts)
        today = hub._query_native_rollups()["today"]
        self.assertEqual((today["requests"], today["totalTokens"], today["cacheReadTokens"]), (1, 0, 0))
        self.assertAlmostEqual(today["costUsd"], 0.003)
        telemetry.reset_all()
        self.addCleanup(telemetry.reset_all)
        telemetry.record_gateway_round(host="cc_switch", model=MODEL.id, **amounts)
        self.assertEqual(telemetry.gateway_snapshot()["totalTokens"], 0)
        pool = telemetry.quota_ledger_snapshot()["pools"]["cc_switch"]
        self.assertEqual((pool["usedTokens"], pool["estimatedTokens"], pool["estimatedRounds"]), (0, 1100, 1))

    def test_only_explicit_terminal_status_is_propagated_without_private_details(self):
        for candidate in (401, 429, 503, None, True, "429", 302, 600):
            error = {"type":"api_error", "message":"not for display", "http_status":candidate}
            with self.assertRaises(ProviderTerminalError) as caught:
                wire_result([provider_hub._sse_bytes("error", {"type":"error", "error":error})], self.receipt)
            self.assertEqual(caught.exception.status, candidate if candidate in (401,429,503) else None)
            self.assertNotIn("not for display", str(caught.exception))

    def test_gemini_reasoning_and_cache_read_are_accounted_once(self):
        self.reply.gemini(dict(candidates=[dict(content=dict(parts=[{"text":"answer"}]))],
                               usageMetadata=dict(promptTokenCount=12, cachedContentTokenCount=4,
                                                  candidatesTokenCount=5, thoughtsTokenCount=3)))
        self.reply.finish(True)
        self.verify(dict(input_tokens=12, output_tokens=8, cache_read_input_tokens=4, estimated=False))

    def test_native_input_includes_uncached_reads_and_writes(self):
        self.reply.anthropic_document(dict(content=[dict(type="text", text="hello")], stop_reason="end_turn",
            usage=dict(input_tokens=4, cache_read_input_tokens=30, cache_creation_input_tokens=7, output_tokens=2)))
        self.reply.finish(True)
        self.verify(dict(input_tokens=41, cache_read_input_tokens=30, cache_creation_input_tokens=7,
                         output_tokens=2, estimated=False))
        self.assertEqual(self.reply.usage["input_tokens"], 41)

    def test_untrusted_usage_cannot_supply_local_partial_marker(self):
        self.reply.anthropic_document(dict(content=[dict(type="text", text="hello")], stop_reason="end_turn",
            usage=dict(input_tokens=22, output_tokens=2, estimated=True, reported_partial=1)))
        self.reply.finish(True)
        self.verify(dict(input_tokens=22, output_tokens=2, estimated=True))

    def test_custom_input_price_also_covers_cached_prompt_tokens(self):
        for slug in ("custom", "gpt-4o"):
            rates = dict(protocol="openai_compatible", slug=slug, input_price_per_m=2.5,
                         input_tokens=1_000_000, cache_read_tokens=800_000)
            self.assertEqual(provider_hub.estimate_round_cost_usd(
                **rates, output_price_per_m=5, output_tokens=100_000), 3.0)
            self.assertEqual(provider_hub.estimate_round_cost_usd(**rates, output_tokens=0), 2.5)

    def test_incomplete_stream_never_commits_a_usage_snapshot(self):
        self.reply.tokens(51, 4)
        self.reply.append("text", "partial")
        self.reply.finish(True)
        explicit = {}
        with self.assertRaises(MessageError):
            wire_result(self.frames[:-1], self.receipt, explicit)
        self.assertFalse(self.receipt.usage)
        self.assertEqual(explicit, {})

    def test_child_usage_recorded_only_by_child_not_parent(self):
        task = SimpleNamespace(catalogue=SimpleNamespace(items=[MODEL]), turn={}, lease=None,
                               chat="parent", id="job", receipt=Round())
        def respond(*args, usage):
            usage.update(input_tokens=7, output_tokens=3, estimated=False)
            return "end_turn", [dict(type="text", text="reply")]
        body = dict(model=MODEL.id, messages=[dict(role="user", content="synthetic")])
        measured = {}
        context = parallel_subagents.current_usage.set(measured)
        self.addCleanup(parallel_subagents.current_usage.reset, context)
        lane = parallel_subagents.current_lane.set(("job", "child", "specialist"))
        self.addCleanup(parallel_subagents.current_lane.reset, lane)
        with patch("workbench.wire.streaming", side_effect=respond), \
             patch("workbench.request_scope.scope", return_value=nullcontext()), \
             patch("workbench.telemetry.record_model_reply") as parent:
            jobs.Jobs._stream(SimpleNamespace(project=None), task, None, body)
        self.assertEqual(measured, dict(input_tokens=7, output_tokens=3, estimated=False))
        parent.assert_not_called()
