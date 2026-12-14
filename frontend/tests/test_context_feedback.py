from io import BytesIO
import json
import unittest
from unittest.mock import Mock, patch

import local_home
import local_server
import test_session_turns
from workbench import wire
from workbench.jobs import Jobs


class ContextFeedback(unittest.TestCase):
    def setUp(self):
        self.turns = test_session_turns.ConversationTurns()
        self.turns.setUp()
        self.addCleanup(self.turns.doCleanups)

    def submit_rejection(self, status, media, payload):
        raw = payload.encode("utf8")
        headers = f"HTTP/1.1 {status} Test\r\nContent-Type: {media}\r\nContent-Length: {len(raw)}\r\n\r\n".encode()

        def reject(task, stack):
            task.receipt.write_attempted = True
            return wire.read_reply(BytesIO(headers + raw), Mock(), task.model, task.receipt, lambda *args: None)

        with patch.object(Jobs, "_request", side_effect=reject) as transport:
            result = self.turns.send()
            self.assertEqual(result, self.turns.send())
            self.assertEqual(1, transport.call_count)
        self.assertEqual([], self.turns.lib.conversation(*self.turns.scope)["messages"])
        return result

    def test_explicit_http_context_error_preserves_draft_and_decision(self):
        error = {"error":{"type":"invalid_request_error","code":"context_length_exceeded","message":"private details"}}
        result = self.submit_rejection(400, "application/json", json.dumps(error))
        self.assertEqual("failed", result["status"])
        self.assertIn("上下文窗口", result["notice"])
        self.assertNotIn("private", result["notice"])

    def test_explicit_terminal_stream_error_has_same_diagnosis(self):
        error = {"type":"error","error":{"type":"context_window_exceeded"}}
        result = self.submit_rejection(200, "text/event-stream", "event: error\ndata: "+json.dumps(error)+"\n\n")
        self.assertIn("上下文窗口", result["notice"])

    def test_generic_payload_too_large_is_not_a_model_context_receipt(self):
        result = self.submit_rejection(413, "application/json", '{"error":{"type":"invalid_request_error","message":"input too large"}}')
        self.assertEqual({"status":"failed"}, result)

    def test_routed_context_rejection_without_a_code_shows_the_context_notice(self):
        error={"type":"error","error":{"type":"invalid_request_error","message":
            "Your input exceeds the context window of this model. Please adjust your input and try again."}}
        result=self.submit_rejection(200,"text/event-stream","event: error\ndata: "+json.dumps(error)+"\n\n")
        self.assertIn("上下文窗口",result.get("notice",""))

    def test_unrelated_error_with_the_same_words_keeps_its_own_category(self):
        error={"error":{"type":"authentication_error","message":
            "Your input exceeds the context window of this model. Please adjust your input and try again."}}
        self.assertEqual({"status":"failed"},self.submit_rejection(400,"application/json",json.dumps(error)))

    def test_proxy_error_does_not_claim_a_confirmed_context_rejection(self):
        error = {"error":{"type":"proxy_error","code":"context_length_exceeded"}}
        result = self.submit_rejection(400, "application/json", json.dumps(error))
        self.assertEqual({"status":"unknown"}, result)

    def test_server_failure_does_not_claim_an_input_limit(self):
        error = {"error":{"type":"invalid_request_error","code":"context_length_exceeded"}}
        result = self.submit_rejection(500, "application/json", json.dumps(error))
        self.assertEqual({"status":"failed"}, result)

    def test_local_packet_limit_is_distinguished_from_provider_rejection(self):
        def too_large(*args):
            wire.packet_for(1, {"messages":"x"*(1<<20)})
        with patch.object(Jobs, "_request", side_effect=too_large):
            result = self.turns.send()
        self.assertIn("1 MiB", result["notice"])

    def test_single_draft_limit_reaches_desktop(self):
        local_home.validate_draft("x"*65536, [])
        with self.assertRaises(ValueError) as error:
            local_home.validate_draft("x"*65537, [])
        status, body = local_server.error_reply(error.exception)
        self.assertEqual(413, status)
        self.assertIn("64 KiB", body["error"])
