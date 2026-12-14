import json
import unittest

from sciauto.catalog import CatalogError, PublishedModel, parse_catalog
from sciauto.messages import MessageError, parse_chunks, parse_reply, qualify_echo


def stream(block, chunks, reason, *, model="gpt-6.1-sol", start_usage=None, end_usage=None):
    frames = [
        {"type": "message_start", "message": {"role": "assistant", "model": model}},
        {"type": "content_block_start", "index": 0, "content_block": block},
        *[{"type": "content_block_delta", "index": 0, "delta": part} for part in chunks],
        {"type": "content_block_stop", "index": 0},
        {"type": "message_delta", "delta": {"stop_reason": reason}},
        {"type": "message_stop"},
    ]
    if start_usage is not None:
        frames[0]["message"]["usage"] = start_usage
    if end_usage is not None:
        frames[-2]["usage"] = end_usage
    return b"".join(("event: " + f["type"] + "\r\ndata: " + json.dumps(f) + "\r\n\r\n").encode() for f in frames)


class EchoService:
    selection = PublishedModel("ccs-claude-openai--gpt-6.1-sol", "gpt-6.1-sol（ClawsGO · ChatGPT）")

    def __init__(self):
        self.sent = 0

    def models(self):
        return (self.selection,)

    def authorize(self):
        return None

    def post(self, body, receipt):
        self.sent += 1
        receipt.write_attempted = receipt.http_complete = True
        if body["model"] != self.selection.id or body["output_config"] != {"effort": "max"}:
            raise AssertionError("selection changed")
        if body["thinking"] != {"type": "adaptive"} or body["stream"] is not True:
            raise AssertionError("selection encoding")
        if self.sent == 1 and len(body["messages"]) == 1:
            return stream({"type": "tool_use", "id": "local1", "name": "sciauto_echo"},
                          [{"type": "input_json_delta", "partial_json": "{"},
                           {"type": "input_json_delta", "partial_json": "}"}], "tool_use")
        if self.sent != 2 or len(body["messages"]) != 3:
            raise AssertionError("unexpected round or history length")
        assistant, user = body["messages"][1:]
        result = user["content"][0]
        if result["tool_use_id"] != assistant["content"][0]["id"]:
            raise AssertionError("tool result broke history linkage")
        return stream({"type": "text", "text": ""},
                      [{"type": "text_delta", "text": result["content"]}], "end_turn")


class AdapterTests(unittest.TestCase):
    def test_usage_receipt_merges_only_nonnegative_integer_provider_counts(self):
        raw = stream({"type":"text"}, [{"type":"text_delta","text":"ok"}], "end_turn",
                     start_usage={"input_tokens":11,"output_tokens":0,"flag":True},
                     end_usage={"output_tokens":3,"negative":-1,"text":"4"})
        usage = {}
        reason, _ = parse_chunks([raw], "gpt-6.1-sol", lambda index, text: None, usage)
        self.assertEqual("end_turn", reason)
        self.assertEqual({"input_tokens":11,"output_tokens":3}, usage)

    def test_echo_and_history(self):
        service = EchoService()
        receipts = []
        result = qualify_echo(service, receipts)
        self.assertTrue(result["answer_matched"])
        self.assertEqual(2, service.sent)
        self.assertTrue(all(r.message_complete for r in receipts))
        with self.assertRaises(MessageError):
            qualify_echo(service, receipts)
        self.assertEqual(2, service.sent)

    def test_end_and_model(self):
        data = stream({"type": "text"}, [{"type": "text_delta", "text": "result"}], "end_turn")
        self.assertEqual(("end_turn", [{"type": "text", "text": "result"}]), parse_reply(data, "gpt-6.1-sol"))
        for broken in [data[:data.rfind(b"event:")], data.rstrip(b"\r\n") + b"\n", data + data, data.replace(b'"index": 0', b'"index": 2', 1),
                       data.replace(b'gpt-6.1-sol', b'another-model')]:
            with self.subTest(), self.assertRaises(MessageError):
                parse_reply(broken, "gpt-6.1-sol")

    def test_selection_drift_stops_before_send(self):
        service = EchoService()
        service.models = lambda: (service.selection,) if not service.sent else ()
        receipts = []
        with self.assertRaises(MessageError):
            qualify_echo(service, receipts)
        self.assertEqual(1, service.sent)

    def test_initial_profile_mismatch_never_sends(self):
        service = EchoService()
        service.selection = PublishedModel(service.selection.id, "different published profile")
        with self.assertRaises(MessageError):
            qualify_echo(service, [])
        self.assertEqual(0, service.sent)

    def test_unconfirmed_stream_never_sends_again(self):
        service = EchoService()
        def partial(body, receipt):
            receipt.write_attempted = True
            service.sent += 1
            raise ConnectionError("fixture")
        service.post = partial
        receipts = []
        with self.assertRaises(ConnectionError):
            qualify_echo(service, receipts)
        self.assertEqual(1, service.sent)
        self.assertFalse(receipts[0].message_complete)

    def test_terminal_sse_error_is_a_closed_failure(self):
        for kind, complete, extra in [("invalid_request_error", True, b""), ("proxy_error", False, b""),
                                      ("invalid_request_error", False, b'data: {"type":"message_stop"}\n\n')]:
            service = EchoService()
            def reject(body, receipt):
                receipt.write_attempted = receipt.http_complete = True
                return b"data: " + json.dumps({"type": "error", "error": {"type": kind}}).encode() + b"\n\n" + extra
            service.post = reject
            receipts = []
            with self.subTest(kind=kind, extra=bool(extra)), self.assertRaises(MessageError):
                qualify_echo(service, receipts)
            self.assertEqual(complete, receipts[0].message_complete)

    def test_provider_failure_before_or_during_a_block(self):
        from sciauto.messages import ProviderTerminalError
        sample = stream({"type": "text"}, [], "end_turn")
        before_stop = sample.split(b"event: content_block_stop")[0]
        for kind in ("authentication_error", "permission_error", "rate_limit_error", "overloaded_error"):
            error = b"data: " + json.dumps({"type": "error", "error": {"type": kind}}).encode() + b"\n\n"
            for prefix in (b"", before_stop, sample.split(b"event: message_stop")[0]):
                with self.subTest(kind=kind, prefix_length=len(prefix)), self.assertRaises(ProviderTerminalError):
                    parse_reply(prefix + error + b'data: {"type":"ping"}\n\n', "gpt-6.1-sol")

    def test_wrong_model_can_have_a_complete_terminal(self):
        service = EchoService()
        def wrong(body, receipt):
            receipt.write_attempted = receipt.http_complete = True
            return stream({"type": "text"}, [], "end_turn", model="different")
        service.post = wrong
        receipts = []
        with self.assertRaises(MessageError):
            qualify_echo(service, receipts)
        self.assertTrue(receipts[0].message_complete)
        self.assertEqual(1, len(receipts))

    def test_interleaved_blocks_follow_their_wire_indexes(self):
        frames = [
            {"type": "message_start", "message": {"role": "assistant", "model": "m"}},
            {"type": "content_block_start", "index": 1, "content_block": {"type": "tool_use", "name": "echo", "id": "x"}},
            {"type": "content_block_start", "index": 0, "content_block": {"type": "thinking"}},
            {"type": "content_block_delta", "index": 1, "delta": {"type": "input_json_delta", "partial_json": "{}"}},
            {"type": "content_block_delta", "index": 0, "delta": {"type": "thinking_delta", "thinking": "fixture"}},
            {"type": "content_block_delta", "index": 0, "delta": {"type": "signature_delta", "signature": "signed"}},
            {"type": "content_block_stop", "index": 1}, {"type": "content_block_stop", "index": 0},
            {"type": "message_delta", "delta": {"stop_reason": "tool_use"}}, {"type": "message_stop"}]
        def raw(sequence):
            return b"".join(b"data: " + json.dumps(f).encode() + b"\n\n" for f in sequence)
        reason, blocks = parse_reply(raw(frames), "m")
        self.assertEqual("tool_use", reason)
        self.assertEqual(["thinking", "tool_use"], [b["type"] for b in blocks])
        self.assertEqual(("fixture", "signed", {}), (blocks[0]["thinking"], blocks[0]["signature"], blocks[1]["input"]))
        for broken in (frames[:2] + frames[1:], frames[:6] + frames[7:], frames[:7] + frames[3:]):
            with self.assertRaises(MessageError):
                parse_reply(raw(broken), "m")

    def test_revoked_before_start_and_after_first_response(self):
        for stop_at in (0, 1):
            service = EchoService()
            def check():
                if service.sent >= stop_at:
                    raise PermissionError("revoked")
            service.authorize = check
            receipts = []
            with self.subTest(stop_at=stop_at), self.assertRaises(PermissionError):
                qualify_echo(service, receipts)
            self.assertEqual(stop_at, service.sent)
            self.assertTrue(all(r.http_complete and r.message_complete for r in receipts))

    def test_catalogue_projection(self):
        raw = b'{"data":[{"type":"model","id":"a","display_name":"A","extra":"discard"}],"has_more":false}'
        self.assertEqual((PublishedModel("a","A"),), parse_catalog(raw))
        for broken in [raw.replace(b"false", b"true"), raw.replace(b'"id":"a"', b'"id":"a","id":"b"'),
                       b'{"data":[{"type":"model","id":"a"},{"type":"model","id":"a"}]}', b'\xff']:
            with self.subTest(), self.assertRaises(CatalogError):
                parse_catalog(broken)

    def test_public_names_have_a_real_length_and_character_boundary(self):
        def row(name):
            return json.dumps({"data": [{"type": "model", "id": "id", "display_name": name}]}).encode()
        self.assertEqual("a" * 512, parse_catalog(row("a" * 512))[0].display_name)
        for name in ("a" * 513, "x\ny", 42):
            with self.subTest(name_type=type(name)), self.assertRaises(CatalogError):
                parse_catalog(row(name))
