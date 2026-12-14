"""Exercise CC Switch Responses translation without opening a network connection."""
import io
import json
import unittest
from copy import deepcopy

from sciauto.messages import parse_chunks
from workbench.cc_responses import build_payload, read_reply
from workbench.provider_hub import _ModelReply, _sse_bytes


SLUG = "ccs-key/vendor/name"
PICKER = "ccs-codex--" + SLUG


class Response(io.BytesIO):
    content_type = "text/event-stream"

    def getheader(self, name):
        return self.content_type

    def read1(self, size):
        return self.read(min(7, size))


def stream(*frames):
    return Response(b"".join(_sse_bytes(f["type"], f) for f in frames))


def completed(**fields):
    return {"type": "response.completed", "response": {"status": "completed", **fields}}


class ResponsesTest(unittest.TestCase):
    def setUp(self):
        self.sent = []
        self.reply = _ModelReply(PICKER, self.sent.append)

    def consume(self, response):
        read_reply(response, self.reply, lambda: False, SLUG)
        return parse_chunks(self.sent, PICKER, lambda *_: None, strict_model=True)

    def test_input_text_image_tools_and_results(self):
        body = {
            "system": [{"type": "text", "text": "Review"}],
            "messages": [
                {"role": "user", "content": [
                    {"type": "text", "text": "plot"},
                    {"type": "image", "source": {"data": "YWJj", "media_type": "image/png"}},
                ]},
                {"role": "assistant", "content": [
                    {"type": "text", "text": "checking"},
                    {"type": "tool_use", "id": "c1", "name": "read", "input": {"n": 1}},
                ]},
                {"role": "user", "content": [{"type": "tool_result", "tool_use_id": "c1", "content": "ok"}]},
            ],
            "tools": [{"name": "read", "input_schema": {"type": "object"}}],
            "tool_choice": {"type": "tool", "name": "read", "disable_parallel_tool_use": True},
        }
        original = deepcopy(body)
        payload = build_payload(SLUG, body)
        self.assertEqual(body, original)
        self.assertEqual(payload["model"], SLUG)
        self.assertEqual(payload["instructions"], "Review")
        self.assertIs(payload["stream"], True)
        self.assertIs(payload["store"], False)
        self.assertNotIn("messages", payload)
        self.assertNotIn("max_tokens", payload)
        user, previous, call, result = payload["input"]
        self.assertEqual(user["content"], [
            {"type": "input_text", "text": "plot"},
            {"type": "input_image", "image_url": "data:image/png;base64,YWJj"},
        ])
        self.assertEqual(previous["content"][0], {"type": "output_text", "text": "checking"})
        self.assertEqual(call["type"], "function_call")
        self.assertEqual(json.loads(call["arguments"]), {"n": 1})
        self.assertEqual(call["call_id"], result["call_id"])
        self.assertEqual(result, {"type": "function_call_output", "call_id": "c1", "output": "ok"})
        self.assertEqual(payload["tools"][0]["name"], "read")
        self.assertFalse(payload["parallel_tool_calls"])
        self.assertEqual(payload["tool_choice"], {"type": "function", "name": "read"})
        for original, mapped in [("any", "required"), ("auto", "auto"), ("none", "none")]:
            body["tool_choice"] = {"type": original}
            self.assertEqual(build_payload(SLUG, body)["tool_choice"], mapped)

    def test_streaming_text_never_repeats_final_snapshot(self):
        final = {"type": "message", "content": [{"type": "output_text", "text": "你好"}]}
        reason, blocks = self.consume(stream(
            {"type": "response.created", "response": {"model": SLUG, "id": "r1"}},
            {"type": "response.output_text.delta", "delta": "你"},
            {"type": "response.output_text.delta", "delta": "好"},
            {"type": "response.output_text.done", "text": "你好"},
            {"type": "response.output_item.done", "item": final, "output_index": 0},
            completed(model="name", output=[final], usage={"input_tokens": 8, "output_tokens": 2,
                                                         "input_tokens_details": {"cached_tokens": 4}}),
        ))
        self.assertEqual((reason, blocks), ("end_turn", [{"type": "text", "text": "你好"}]))
        self.assertEqual(self.reply.usage["output_tokens"], 2)
        self.assertEqual(self.reply.usage["input_tokens"], 8)
        self.assertEqual(self.reply.cache, 4)

    def test_tool_arguments_stream_and_complete_only_items(self):
        item = {"type": "function_call", "name": "read", "call_id": "c1", "arguments": ""}
        final = dict(item, arguments='{"x":1}')
        second = dict(item, call_id="c2", arguments="{}")
        reason, blocks = self.consume(stream(
            {"type": "response.output_item.added", "output_index": 0, "item": item},
            {"type": "response.function_call_arguments.delta", "output_index": 0, "delta": '{"x":'},
            {"type": "response.function_call_arguments.delta", "output_index": 0, "delta": "1}"},
            {"type": "response.function_call_arguments.done", "output_index": 0, "arguments": '{"x":1}'},
            {"type": "response.output_item.done", "output_index": 0, "item": final},
            completed(output=[final, second]),
        ))
        self.assertEqual(reason, "tool_use")
        self.assertEqual([(b["id"], b["name"], b["input"]) for b in blocks], [("c1", "read", {"x": 1}), ("c2", "read", {})])

    def test_arguments_from_deltas_only(self):
        reason, blocks = self.consume(stream(
            {"type": "response.output_item.added", "output_index": 1,
             "item": {"type": "function_call", "call_id": "c3", "name": "f"}},
            {"type": "response.function_call_arguments.delta", "output_index": 1, "delta": '{"n":5}'},
            completed(),
        ))
        self.assertEqual((reason, blocks[0]["input"]), ("tool_use", {"n": 5}))

    def test_complete_json_response(self):
        response = Response(json.dumps({"status": "completed", "model": "name", "output": [
            {"type": "message", "content": [{"type": "output_text", "text": "ready"}]},
        ]}).encode())
        response.content_type = "application/json; charset=utf-8"
        self.assertEqual(self.consume(response)[1][0]["text"], "ready")

    def test_responses_event_stream_with_non_message_output(self):
        reason, blocks = self.consume(stream(completed(output=[
            {"type": "reasoning", "status": None, "summary": []},
            {"type": "message", "status": "completed", "content": [{"type": "output_text", "text": "ok"}]},
        ])))
        self.assertEqual((reason, blocks), ("end_turn", [{"type": "text", "text": "ok"}]))

    def test_reject_failed_mismatched_or_truncated_turns(self):
        for frame in [b"", b"data: [DONE]\n\n", b"data: not-json\n\n",
                      _sse_bytes("response.failed", completed()),
                      *[stream(f).getvalue() for f in [
                          {"type": "response.failed"}, {"type": "response.incomplete"}, {"type": "error"},
                          completed(model="other"), completed(status="failed"), completed(error={"message": "failure"}),
                          completed(output=[{"type": "function_call", "call_id": "c", "name": "f", "arguments": "{"}]),
                      ]]]:
            with self.subTest(frame=frame):
                sent = []
                resp = stream({"type": "response.output_text.delta", "delta": "partial"})
                with self.assertRaises(ValueError):
                    read_reply(Response(resp.getvalue() + frame), _ModelReply(PICKER, sent.append), lambda: False, SLUG)
                self.assertNotIn(b"message_stop", b"".join(sent))

    def test_model_guard_checks_every_frame_including_same_vendor(self):
        for frame in [
            {"type": "response.output_text.delta", "model": "gpt-5", "delta": "wrong"},
            {"type": "response.created", "response": {"model": "gpt-5"}},
        ]:
            with self.subTest(frame=frame), self.assertRaises(ValueError):
                read_reply(stream(frame, completed(model="gpt-4o")), self.reply, lambda: False, "ccs-x/a/gpt-4o")
            self.assertFalse(self.sent)

    def test_invalid_call_history_cannot_be_executed(self):
        call = {"type": "function_call", "call_id": "c1", "name": "read", "arguments": "{}"}
        for bad in [dict(call, name="other"), dict(call, call_id="c2"), dict(call, status="incomplete"),
                    dict(call, arguments='{"n":5}')]:
            with self.subTest(bad=bad), self.assertRaises(ValueError):
                self.consume(stream({"type": "response.output_item.done", "item": call}, completed(output=[bad])))
            self.assertFalse(self.sent)

    def test_cancel(self):
        with self.assertRaises(ConnectionAbortedError):
            read_reply(stream(completed()), self.reply, lambda: True, SLUG)
        self.assertFalse(self.sent)

    def test_named_namespaces_do_not_collapse_to_the_same_leaf(self):
        with self.assertRaisesRegex(ValueError, "不匹配"):
            self.consume(stream({"type":"response.output_text.delta", "model":"different/name", "delta":"wrong"},
                                completed()))
        self.assertFalse(self.sent)
