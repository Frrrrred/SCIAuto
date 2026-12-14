import http.server
import json
import threading
import unittest
from contextlib import contextmanager
from unittest.mock import patch

from sciauto.catalog import CatalogError, fetch_catalog
from sciauto.messages import LocalMessages, qualify_echo
from test_messages import EchoService


class TestPeer:
    def __init__(self, port):
        import os
        self.pid = os.getpid()
        self.port = port
        self.checks = []

    def check_listener(self):
        self.checks.append("listener")

    def check_peer(self, client_port):
        if not 0 < client_port < 65536:
            raise ValueError("invalid peer port")
        self.checks.append("peer")


@contextmanager
def local_service(fault=None):
    paths = []
    simulator = EchoService()

    class Handler(http.server.BaseHTTPRequestHandler):
        def log_message(self, *args):
            pass

        def do_GET(self):
            paths.append((self.command, self.path))
            if fault == "redirect":
                self.send_response(302)
                self.send_header("Location", "/unexpected")
                self.end_headers()
                return
            selection = simulator.selection
            data = json.dumps({"data": [{"type": "model", "id": selection.id,
                                        "display_name": selection.display_name}]}).encode()
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(data) + int(fault == "truncate")))
            self.end_headers()
            self.wfile.write(data)

        def do_POST(self):
            paths.append((self.command, self.path))
            body = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
            if fault in ("typed-error", "proxy-error", "truncated-error"):
                kind = "proxy_error" if fault == "proxy-error" else "invalid_request_error"
                data = json.dumps({"type": "error", "error": {"type": kind, "message": "fixture"}}).encode()
                self.send_response(400)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(data) + int(fault == "truncated-error")))
                self.end_headers()
                self.wfile.write(data)
                return
            from sciauto.messages import Round
            data = simulator.post(body, Round())
            self.send_response(200)
            self.send_header("Content-Type", "text/event-stream; charset=utf-8")
            self.send_header("Transfer-Encoding", "chunked")
            self.end_headers()
            for offset in range(0, len(data), 17):
                chunk = data[offset:offset + 17]
                self.wfile.write(("%x\r\n" % len(chunk)).encode() + chunk + b"\r\n")
            self.wfile.write(b"0\r\n\r\n")

    with http.server.HTTPServer(("127.0.0.1", 0), Handler) as server:
        worker = threading.Thread(target=server.serve_forever, kwargs={"poll_interval": 0.01})
        worker.start()
        from sciauto import route_policy
        route_policy.register_gateway(server)
        try:
            yield TestPeer(server.server_port), paths
        finally:
            route_policy.unregister_gateway(server)
            server.shutdown()
            worker.join()


class TransportTests(unittest.TestCase):
    def test_wire_round_trip(self):
        with local_service() as (owner, paths):
            result = qualify_echo(LocalMessages(owner, lambda: None), [])
            self.assertEqual([1, 0], result["round_tool_counts"])
            self.assertEqual([("GET", "/v1/models"), ("POST", "/v1/messages"),
                              ("GET", "/v1/models"), ("POST", "/v1/messages")], paths)
            self.assertEqual(len(paths), owner.checks.count("peer"))

    def test_redirect_and_truncation(self):
        for fault in ("truncate", "redirect"):
            with self.subTest(fault=fault), local_service(fault) as (owner, paths):
                with self.assertRaises(CatalogError):
                    fetch_catalog(owner)
                self.assertEqual([("GET", "/v1/models")], paths)

    def test_wrong_peer_stops_before_http(self):
        with local_service() as (owner, paths), patch.object(owner, "check_peer", side_effect=ValueError("peer")):
            with self.assertRaises(ValueError):
                fetch_catalog(owner)
            self.assertEqual([], paths)

    def test_chunk_trailer_and_entity_end(self):
        from io import BytesIO
        from sciauto.catalog import _body
        for data in [b"1\r\nx\r\n0\r\n", b"1\r\nx\r\n0\r\n\r\ny"]:
            with self.subTest(data=data), self.assertRaises(CatalogError):
                _body(BytesIO(data), {b"transfer-encoding": [b"chunked"]}, 1024)
        with self.assertRaises(CatalogError):
            _body(BytesIO(b"xy"), {b"content-length": [b"1"]}, 1024)

    def test_provider_error_terminal_requires_complete_typed_response(self):
        for fault, complete, closed in [("typed-error", True, True), ("proxy-error", True, False),
                                         ("truncated-error", False, False)]:
            with self.subTest(fault=fault), local_service(fault) as (owner, paths):
                receipts = []
                with self.assertRaises(ValueError):
                    qualify_echo(LocalMessages(owner, lambda: None), receipts)
                self.assertEqual(1, sum(method == "POST" for method, _ in paths))
                self.assertEqual(complete, receipts[0].http_complete)
                self.assertEqual(closed, receipts[0].message_complete)
