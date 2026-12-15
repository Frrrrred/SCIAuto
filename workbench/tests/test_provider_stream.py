"""Local, deterministic frames for the shared model response lifecycle."""
from io import BytesIO
import json
import tempfile
import unittest
from unittest.mock import Mock, patch

from workbench import provider_hub as hub


class ProviderStreams(unittest.TestCase):
    def setUp(self):
        root = self.enterContext(tempfile.TemporaryDirectory())
        self.hub = hub.ProviderHub(credentials_dir=root)
        self.record = self.enterContext(patch.object(self.hub, "record_provider_usage"))
        self.metrics = self.enterContext(patch.object(hub.telemetry, "record_gateway_round"))
        self.enterContext(patch.object(hub.telemetry, "record_dispatch"))
        self.enterContext(patch.object(self.hub, "_query_native_rollups", return_value={"byProvider": {}}))

    def deliver(self, frames, protocol="openai_compatible", *, document=False):
        provider = dict(protocol=protocol, id="fixture", baseUrl="http://127.0.0.1:18111", apiKey="synthetic-only")
        if document:
            resp = BytesIO(json.dumps(frames).encode())
        else:
            resp = BytesIO(b"".join(b"data: " + (f.encode() if isinstance(f, str)
                           else json.dumps(f, ensure_ascii=False).encode()) + b"\r\n\r\n" for f in frames))
        resp.status = 200
        resp.getheader = lambda _: "application/json" if document else "text/event-stream"
        conn, output = Mock(), Mock()
        with patch.object(self.hub, "_resolve_provider_candidates", return_value=[(provider, "model")]), \
             patch.object(hub, "_open_streaming_post", return_value=(conn, resp)):
            self.hub.stream_messages({"model":"hub-fixture--model", "messages":[{"role":"user","content":"hello"}]}, output)
        conn.close.assert_called_once()
        raw = b"".join(c.args[0] for c in output.sendall.call_args_list)
        return [json.loads(line[6:]) for line in raw.splitlines() if line.startswith(b"data: ")]

    def test_interrupted_and_invalid_streams_never_report_a_completed_turn(self):
        partial = {"choices":[{"delta":{"content":"partial"}}]}
        for frames in ([partial], [partial, {"error":{"message":"private diagnostic"}}],
                       ["{", "[DONE]"], [], [{"choices":[]}, "[DONE]"]):
            with self.subTest(frames=frames):
                events = self.deliver(frames)
                self.assertEqual(events[-1]["type"], "error")
                self.assertNotIn("message_stop", [e["type"] for e in events])
                self.assertNotIn("private diagnostic", str(events))
        self.record.assert_not_called()

    def test_alternating_output_and_fragmented_tool_arguments_are_ordered(self):
        deltas = [{"reasoning_content":"思路"}, {"content":"第一段"}, {"reasoning_content":"核对"},
                  {"tool_calls":[{"index":0, "id":"t1","function":{"name":"sample","arguments":'{"a":'}}]},
                  {"tool_calls":[{"index":0,"function":{"arguments":"2}"}}]}]
        frames = [{"choices":[{"delta":d}]} for d in deltas]
        frames += [{"choices":[], "usage":{"prompt_tokens":7,"completion_tokens":11}}, "[DONE]"]
        events = self.deliver(frames)
        self.assertEqual([e["content_block"]["type"] for e in events if e["type"] == "content_block_start"],
                         ["thinking","text","thinking","tool_use"])
        self.assertEqual([e["index"] for e in events if e["type"] == "content_block_stop"], list(range(4)))
        self.assertEqual(json.loads(events[-4]["delta"]["partial_json"]), {"a":2})
        self.assertEqual(events[-2]["delta"]["stop_reason"], "tool_use")
        self.assertEqual(events[-2]["usage"], {"input_tokens":7,"output_tokens":11})
        self.record.assert_called_once()

    def test_json_and_gemini_share_stop_and_usage_semantics(self):
        doc = {"choices":[{"message":{"content":"hello"},"finish_reason":"length"}],
               "usage":{"prompt_tokens":8,"completion_tokens":2}}
        frame = {"candidates":[{"content":{"parts":[{"text":"hello"}]},"finishReason":"MAX_TOKENS"}],
                 "usageMetadata":{"promptTokenCount":8,"candidatesTokenCount":2}}
        for events in (self.deliver(doc, "ollama", document=True), self.deliver([frame], "gemini")):
            self.assertEqual(events[-2]["delta"]["stop_reason"], "max_tokens")
            self.assertEqual(events[-2]["usage"], {"input_tokens":8,"output_tokens":2})
            self.assertEqual(events[-1]["type"], "message_stop")

    def test_first_event_is_delivered_without_waiting_to_fill_a_large_read(self):
        source = Mock()
        source.read.side_effect = AssertionError("blocking full read")
        source.read1.side_effect = [b"data: x\r\n", b""]
        lines = hub._iter_sse_lines(source, lambda: False)
        self.assertEqual(next(lines), "data: x")
        self.assertEqual(source.read1.call_count, 1)

    def test_native_stream_requires_stop_and_never_forwards_private_error_data(self):
        start = {"type":"message_start", "message":{"model":"model", "usage":{"input_tokens":7}}}
        for frames in ([start], [start, {"type":"error","error":{"message":"private diagnostic"}}]):
            events = self.deliver(frames, "anthropic_compatible")
            self.assertEqual(events[0]["message"]["model"], "hub-fixture--model")
            self.assertNotIn("private diagnostic", str(events))
            self.assertEqual(events[-1]["type"], "error")
        self.record.assert_not_called()

    def test_native_document_preserves_tool_order_and_cache_usage(self):
        doc = {"id":"a1","stop_reason":"tool_use",
               "usage":{"input_tokens":6,"output_tokens":8,"cache_read_input_tokens":3},
               "content":[{"type":"text","text":"one"},
                          {"type":"tool_use","input":{"key":"value"},"id":"k1","name":"sample"},
                          {"type":"text","text":"two"}]}
        events = self.deliver(doc, "anthropic_compatible", document=True)
        self.assertEqual(events[0]["message"]["id"], "a1")
        self.assertEqual([e["content_block"]["type"] for e in events if e["type"] == "content_block_start"],
                         ["text","tool_use","text"])
        self.assertEqual(events[-2]["delta"]["stop_reason"], "tool_use")
        self.assertEqual(self.record.call_args.kwargs["cache_read_tokens"], 3)

    def test_estimated_usage_is_marked_in_both_local_ledgers(self):
        self.deliver([{"choices":[{"delta":{"content":"done"}}],
                       "usage":{"prompt_tokens":19,"completion_tokens":4,"estimated":True}}, "[DONE]"])
        self.assertTrue(self.record.call_args.kwargs["estimated"])
        self.assertTrue(self.metrics.call_args.kwargs["estimated"])

    def test_only_final_error_status_survives_failover(self):
        candidates = [(dict(protocol="openai_compatible", id=name, baseUrl="http://127.0.0.1:18111"), "fixture")
                      for name in ("first", "second")]
        output = Mock()
        errors = [hub._UpstreamBudgetOrStatusError(code, "private upstream text") for code in (429,403)]
        with patch.object(self.hub, "_resolve_provider_candidates", return_value=candidates), \
             patch.object(self.hub, "_stream_provider", side_effect=errors):
            self.hub.stream_messages({"model":"hub-first--fixture", "messages":[]}, output)
        raw = b"".join(c.args[0] for c in output.sendall.call_args_list)
        event, = [json.loads(line[6:]) for line in raw.splitlines() if line.startswith(b"data: ")]
        self.assertEqual(event["error"]["http_status"], 403)
        self.assertNotIn("private", str(event))

    def test_declared_model_must_match_before_label_rewriting(self):
        doc = {"model":"other","choices":[{"message":{"content":"hi"},"finish_reason":"stop"}]}
        native = {"model":"other","stop_reason":"end_turn","content":[{"type":"text","text":"hi"}]}
        gemini = {"modelVersion":"other","candidates":[{"content":{"parts":[{"text":"hello"}]},"finishReason":"STOP"}]}
        for frames, protocol, document in (
            (doc, "openai_compatible", True),
            ([gemini], "gemini", False),
            (native, "anthropic_compatible", True),
            ([{"type":"message_start","message":native}], "anthropic_compatible", False),
        ):
            with self.subTest(protocol=protocol, document=document):
                events = self.deliver(frames, protocol, document=document)
                self.assertEqual([e["type"] for e in events], ["error"])
        self.record.assert_not_called()

    def test_budget_switch_records_actual_provider_and_keeps_client_alias(self):
        providers = [dict(protocol="openai_compatible", id=pid, baseUrl="http://127.0.0.1:18111",
                          models=[{"slug":"model"}], inFailoverQueue=True)
                     for pid in ("fixture", "backup")]
        providers[0]["limitDailyUsd"] = 1
        self.hub._query_native_rollups.return_value = {"byProvider":{"fixture":{"todayCostUsd":2}}}
        body = {"model":"hub-fixture--model","messages":[{"role":"user","content":"hi"}]}
        doc = {"model":"model","choices":[{"message":{"content":"hi"},"finish_reason":"stop"}]}
        response = BytesIO(json.dumps(doc).encode())
        response.status = 200
        response.getheader = lambda _: "application/json"
        output = Mock()
        with patch.object(self.hub, "_load_store", return_value={"providers":providers}), \
             patch.object(hub, "_open_streaming_post", return_value=(Mock(), response)) as post:
            self.hub.stream_messages(body, output)
        post.assert_called_once()
        self.assertIn(b"hub-fixture--model", b"".join(call.args[0] for call in output.sendall.call_args_list))
        self.assertEqual(self.metrics.call_args.kwargs["model"], "hub-backup--model")
        self.assertEqual(self.metrics.call_args.kwargs["requested_model"], "hub-fixture--model")

    def test_no_replay_on_invalid_response_but_capacity_failover_is_preserved(self):
        choices = [(dict(protocol="openai_compatible", id=pid, baseUrl="http://127.0.0.1:18111"), "model")
                   for pid in ("fixture", "backup")]
        body = {"model":"hub-fixture--model","messages":[{"role":"user","content":"hi"}]}
        for error, calls in ((ValueError("invalid"), 1), (TimeoutError(), 1),
                             (hub._UpstreamBudgetOrStatusError(403, "denied"), 1),
                             (hub._UpstreamBudgetOrStatusError(429, "capacity"), 2)):
            with self.subTest(error=error), patch.object(self.hub, "_resolve_provider_candidates", return_value=choices), \
                 patch.object(self.hub, "_stream_provider", side_effect=[error, None]) as post:
                self.hub.stream_messages(body, Mock())
                self.assertEqual(post.call_count, calls)

    def test_invalid_tool_arguments_cannot_turn_into_an_empty_object(self):
        frames = [{"candidates":[{"content":{"parts":[{"functionCall":{"name":"sample","args":[]}}]},
                                   "finishReason":"STOP"}]}]
        events = self.deliver(frames, "gemini")
        self.assertEqual([e["type"] for e in events], ["error"])
        self.record.assert_not_called()
