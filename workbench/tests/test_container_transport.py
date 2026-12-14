"""Exercise the wire protocol of both internal HTTP servers on loopback."""
from email.message import Message
from http.client import HTTPConnection
from io import BytesIO
from urllib.error import HTTPError
import json
import os
from pathlib import Path
from tempfile import TemporaryDirectory
from threading import Thread
import unittest
from unittest.mock import Mock, patch

from docker.rpc_http import RpcHandler
from docker.sandbox_runner import create_sandbox_server
from workbench import container_rpc
from workbench.research_mcp_server import build_http_server


class EarlyRejectionTests(unittest.TestCase):
    def handler(self, *lengths, path="/mcp", transfer=False):
        handler = object.__new__(RpcHandler)
        handler.path = path
        handler.secret = "fixture"
        handler.limits = {"/mcp": 2**21}
        handler.headers = Message()
        if path != "/mcp":
            handler.headers["X-SCIAuto-Internal-Secret"] = handler.secret
        for length in lengths:
            handler.headers["Content-Length"] = length
        if transfer:
            handler.headers["Transfer-Encoding"] = "chunked"
        handler.connection = Mock()
        handler.connection.gettimeout.return_value = 30
        handler._send_json = Mock()
        handler.dispatch = Mock()
        handler.rfile = BytesIO(b"x" * 65537)
        return handler

    def test_rejects_before_discarding_only_the_declared_bytes(self):
        for size, path, code, reason in [(2, "/mcp", 403, "forbidden"), (65536, "/missing", 404, "not_found")]:
            with self.subTest(size=size):
                h = self.handler(str(size), path=path)
                h._send_json.side_effect = lambda *_: self.assertEqual(h.rfile.tell(), 0)
                h.do_POST()
                h._send_json.assert_called_once_with(code, {"ok": False, "error": reason})
                self.assertEqual(h.rfile.tell(), size)
                h.dispatch.assert_not_called()

    def test_untrusted_or_large_lengths_never_trigger_a_read(self):
        for lengths in [(), ("0",), ("-1",), ("+2",), ("unknown",), ("1", "2"), ("65537",), ("9" * 5000,)]:
            with self.subTest(lengths=lengths):
                h = self.handler(*lengths)
                h.do_POST()
                h._send_json.assert_called_once_with(403, {"ok": False, "error": "forbidden"})
                self.assertEqual(h.rfile.tell(), 0)
        h = self.handler("2", transfer=True)
        h.do_POST()
        self.assertEqual(h.rfile.tell(), 0)

    def test_fragments_share_one_deadline_and_disconnects_do_not_replace_the_error(self):
        for last in (b"", TimeoutError(), ConnectionResetError(), b"y"):
            with self.subTest(last=last):
                h = self.handler("4")
                h.rfile = Mock()
                h.rfile.read1.side_effect = [b"x", last]
                with patch("docker.rpc_http.monotonic", side_effect=[0, .001, .021, .025]):
                    h.do_POST()
                h._send_json.assert_called_once_with(403, {"ok": False, "error": "forbidden"})
                self.assertEqual(h.rfile.read1.call_count, 2)
                first, second, restored = h.connection.settimeout.call_args_list
                self.assertAlmostEqual(first.args[0], .024)
                self.assertAlmostEqual(second.args[0], .004)
                self.assertEqual(restored.args[0], 30)

    def test_accepted_route_never_discards_or_dispatches_a_bad_frame(self):
        for lengths, body, consumed, reason in [
            (("2", "2"), b"{}", 0, "invalid_content_length"),
            (("2097153",), b"{}", 0, "invalid_content_length"),
            (("8",), b"{}", 2, "incomplete_body"),
            (("1",), b"{extra", 1, "invalid_json"),
        ]:
            with self.subTest(lengths=lengths, reason=reason):
                h = self.handler(*lengths)
                h.headers["X-SCIAuto-Internal-Secret"] = h.secret
                h.rfile = BytesIO(body)
                h.do_POST()
                h._send_json.assert_called_once_with(400, {"ok": False, "error": reason})
                self.assertEqual(h.rfile.tell(), consumed)
                h.dispatch.assert_not_called()


class ContainerTransportTests(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(self.enterContext(TemporaryDirectory()))
        self.secret = 'local-transport-test-' * 2
        self.enterContext(patch.dict(os.environ, SCIAUTO_INTERNAL_RPC_SECRET=self.secret))

    def start(self, server):
        self.addCleanup(server.server_close)
        server.handle_error = Mock()
        worker = Thread(target=server.serve_forever, args=(0.02,))
        worker.start()
        self.addCleanup(worker.join, 2)
        self.addCleanup(server.shutdown)
        return server

    def post(self, server, path, data, status, **headers):
        client = HTTPConnection(*server.server_address, timeout=3)
        try:
            headers.setdefault("X-SCIAuto-Internal-Secret", self.secret)
            client.request("POST", path, data, headers)
            response = client.getresponse()
            result = json.loads(response.read())
            self.assertEqual(response.status, status, result)
            server.handle_error.assert_not_called()
            return result
        finally:
            client.close()

    def test_bad_frames_return_errors_and_do_not_break_subsequent_calls(self):
        paper = self.start(build_http_server("127.0.0.1", 0))
        science = self.start(create_sandbox_server("127.0.0.1", 0, "science", self.tmp, self.secret))
        for server, path in ((paper, "/mcp"), (science, "/exec")):
            for data, headers in [(b"{", {}), (b"\xff", {}), (b"", {"Content-Length": "unknown"})]:
                with self.subTest(path=path, data=data):
                    self.post(server, path, data, 400, **headers)
            self.post(server, path, b"{}", 403, **{"X-SCIAuto-Internal-Secret": ""})
        self.post(science, "/exec", b'{"timeout_sec": "bad"}', 400)
        result = self.post(paper, "/mcp", b'{"jsonrpc":"2.0","id":9,"method":"ping"}', 200)
        self.assertEqual(result, {"jsonrpc": "2.0", "id": 9, "result": {}})

    def test_early_response_arrives_even_if_the_body_is_missing(self):
        server = self.start(build_http_server("127.0.0.1", 0))
        for path, code, reason, key in [("/mcp", 403, "forbidden", ""), ("/absent", 404, "not_found", self.secret)]:
            with self.subTest(path=path):
                result = self.post(server, path, b"", code, **{
                    "Content-Length": "512", "X-SCIAuto-Internal-Secret": key,
                })
                self.assertEqual(result, {"ok": False, "error": reason})

    def test_error_responses_are_closed_and_not_mistaken_for_success(self):
        for code in (403, 500):
            body = BytesIO(b'{"ok": true}')
            failure = HTTPError("http://127.0.0.1", code, "failed", {}, body)
            with patch.object(container_rpc._NO_PROXY_OPENER, "open", side_effect=failure):
                if code == 403:
                    with self.assertRaises(PermissionError):
                        container_rpc.invoke_sandbox_exec(failure.url, kind="python", project_rel="demo")
                else:
                    answer = container_rpc.invoke_sandbox_exec(failure.url, kind="python", project_rel="demo")
                    self.assertFalse(answer["ok"])
                    self.assertEqual(answer["httpStatus"], 500)
            self.assertTrue(body.closed)

    def test_unavailable_configured_secret_cannot_silently_disable_authentication(self):
        with patch.dict(os.environ, SCIAUTO_INTERNAL_RPC_SECRET="",
                        SCIAUTO_INTERNAL_RPC_SECRET_FILE=str(self.tmp / "unmounted")):
            with self.assertRaisesRegex(ValueError, "secret"):
                with build_http_server("127.0.0.1", 0):
                    pass
