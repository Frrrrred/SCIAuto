"""Offline sampling of synthetic wire bodies. No filesystem or provider is involved."""
from contextlib import closing, nullcontext
from copy import deepcopy
import json
import sqlite3
from types import SimpleNamespace
from unittest import TestCase
from unittest.mock import patch

from workbench import request_scope, toolpack_router


class RequestScopeCounts(TestCase):
    def setUp(self):
        self.db = self.enterContext(closing(sqlite3.connect(":memory:")))
        self.project = SimpleNamespace(id="test", path="synthetic",
            transaction=lambda **_: nullcontext(self.db), authorize=lambda *_: None)
        self.lease = SimpleNamespace(sid="account", generation=1)
        self.model = SimpleNamespace(window_label="1K")
        self.memory = "\nSYNTHETIC_MEMORY_ONLY\n" + "m" * 1600

    def sample(self, messages, *, window="1K"):
        self.model.window_label = window
        body = dict(model="synthetic", messages=messages)
        original = deepcopy(body)
        with request_scope.scope(self.project, self.lease, "chat", "job", self.model, memory=self.memory):
            request_scope.sampled(body, wire_bytes=12345)
            stats = request_scope.current_sample("job")
        self.assertEqual(body, original)
        self.assertEqual(stats["wireBodyBytes"], 12345)
        saved, = self.db.execute("SELECT stats FROM context_samples").fetchone()
        self.assertEqual(json.loads(saved), stats)
        self.assertNotIn("SYNTHETIC_MEMORY_ONLY", saved)
        self.assertNotIn("SYNTHETIC_HISTORY_ONLY", saved)
        return stats

    def test_tool_reuse_is_local_to_one_sent_body_and_saves_only_counts(self):
        from workbench import skill_router
        messages = []
        def pair(name, output, *, failed=False, path="private.csv"):
            key = "secret-call-" + str(len(messages))
            call = dict(type="tool_use", id=key, name=name, input=dict(path=path))
            result = dict(type="tool_result", tool_use_id=key, content=output, is_error=failed)
            messages.extend([dict(role="assistant", content=[call]), dict(role="user", content=[result])])

        for tool in ("sciauto_read_file", skill_router.ACTIVATE_SKILL_NAME,
                     "mcp__private__read", skill_router.CALL_TOOL_NAME):
            pair(tool, "数据")
            pair(tool, "ignored", failed=True)
            pair(tool, "数据")
            pair(tool, "modified")
            pair(tool, "modified", path="other.csv")
        pair("sciauto_mcp_summary", "changed-name")
        sample = self.sample(messages)
        summary = sample["toolReuse"]
        self.assertEqual(summary["excluded"], 4)
        self.assertEqual(set(summary["groups"]), {"agent", "skill", "router", "mcp"})
        for group, counts in summary["groups"].items():
            self.assertEqual(counts, dict(successes=4 + int(group=="mcp"), changed=1, repeats=1, repeatedBytes=6))
        for marker in ("secret-call", "private", "数据", "modified", "sciauto", "ignored"):
            self.assertNotIn(marker, json.dumps(sample, ensure_ascii=False))
        self.assertEqual(self.sample(messages[:2])["toolReuse"]["groups"]["agent"]["repeats"], 0)
        self.assertNotIn("toolReuse", self.sample([dict(role="user", content="next")]))

    def test_pairing_excludes_ambiguous_results_and_handles_rewritten_tool_names(self):
        messages = []
        for key, name in (("a", "mcp__source__read"), ("b", "mcp__other__read"),
                          ("c", "sciauto_read_file"), ("c", "sciauto_read_file")):
            messages.extend([dict(role="assistant", content=[dict(type="tool_use", id=key, name=name, input={})]),
                             dict(role="user", content=[dict(type="tool_result", tool_use_id=key, content="same")])])
        self.assertEqual(self.sample(messages)["toolReuse"], dict(excluded=2,
            groups={"mcp":dict(successes=2, repeats=0, changed=0, repeatedBytes=0)}))

    def test_wire_sampling_keeps_payload_and_does_not_accumulate_between_requests(self):
        from workbench import wire
        body = dict(model="synthetic", messages=[])
        for key in ("a", "b"):
            body["messages"].extend([
                dict(role="assistant", content=[dict(type="tool_use", id=key, name="sciauto_read_file", input={})]),
                dict(role="user", content=[dict(type="tool_result", tool_use_id=key, content="量")])])
        sent = []
        def transport(owner, packet, media, send, limit, timeout):
            send(lambda: sent.append(packet.split(b"\r\n\r\n", 1)[1]))
        def transmit():
            wire.exchange(SimpleNamespace(port=12345), body, lambda action: action())
            return request_scope.current_sample("job")
        with patch.object(wire, "gateway_headers", return_value=[]), patch.object(wire, "require_local_gateway"), \
                patch.object(wire, "exchange_packet", side_effect=transport), \
                request_scope.scope(self.project, self.lease, "chat", "job", self.model):
            expected = json.dumps(body, ensure_ascii=False).encode()
            stats = transmit()
            self.assertEqual(stats["toolReuse"]["groups"]["agent"]["repeatedBytes"], 3)
            self.assertEqual(stats["wireBodyBytes"], len(expected))
            self.assertEqual(sent, [expected])
            body["messages"] = body["messages"][:2]
            current = transmit()
            self.assertEqual(current["requestNumber"], 2)
            self.assertEqual(current["toolReuse"]["groups"]["agent"]["repeats"], 0)

    def test_child_and_text_only_samples_skip_tool_comparison(self):
        messages = [dict(role="assistant", content=[dict(type="tool_use", id="a", input={}, name="tool")])]
        with patch("workbench.context_reuse.measure", side_effect=AssertionError("unexpected comparison")):
            self.sample([dict(role="user", content=[dict(type="text", text="hello")])])
            with request_scope.scope(self.project, self.lease, "chat", "child-job", self.model, child="agent"):
                request_scope.sampled(dict(model="synthetic", messages=messages))
                self.assertIsNone(request_scope.current_sample("child-job"))
            self.assertEqual(self.db.execute("SELECT job FROM context_samples").fetchall(), [("job",)])

    def test_repeated_suffix_keeps_previous_history_above_the_existing_compaction_threshold(self):
        history = [{"role":"user", "content":"SYNTHETIC_HISTORY_ONLY" + self.memory},
                   {"role":"assistant", "content":"answer"}]
        stats = self.sample(history + [{"role":"user", "content":"next" + self.memory}])
        expected = toolpack_router.compute_context_anatomy(model_window=1000, memory_text=self.memory,
            messages=history + [{"role":"user", "content":"next"}])
        self.assertEqual(stats["totalEstimatedTokens"], expected["totalEstimatedTokens"])
        self.assertEqual(stats["segments"], expected["segments"])
        self.assertEqual(stats["thresholdPct"], 80.0)
        self.assertTrue(stats["shouldAutoCompact"])

    def test_only_latest_user_suffix_is_separated_even_after_more_tool_messages(self):
        messages = [{"role":"user", "content":"first" + self.memory},
                    {"role":"user", "content":"next" + self.memory},
                    {"role":"assistant", "content":"quotation" + self.memory},
                    {"role":"user", "content":[{"type":"tool_result", "content":"test"}]}]
        expected = deepcopy(messages)
        expected[1]["content"] = "next"
        with patch.object(toolpack_router, "compute_context_anatomy",
                          wraps=toolpack_router.compute_context_anatomy) as compute:
            self.sample(messages)
        self.assertEqual(compute.call_args.kwargs["messages"], expected)
        self.assertEqual(compute.call_args.kwargs["memory_text"], self.memory)

    def test_missing_suffix_and_unknown_window_do_not_infer_memory_or_trigger_compaction(self):
        messages = [{"role":"user", "content":self.memory + " continued"}]
        stats = self.sample(messages, window="")
        self.assertEqual(stats["segments"]["memory"]["tokens"], 0)
        self.assertIsNone(stats["utilizationPct"])
        self.assertIsNone(stats["shouldAutoCompact"])

    def test_single_legacy_message_still_counts_the_suffix_at_index_zero(self):
        stats = self.sample([{"content":"question" + self.memory}])
        expected = toolpack_router.compute_context_anatomy(model_window=1000,
            messages=[{"content":"question"}], memory_text=self.memory)
        self.assertEqual(stats["segments"], expected["segments"])
        self.assertFalse(stats["shouldAutoCompact"])
