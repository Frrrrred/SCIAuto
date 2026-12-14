"""Admission of local protocol clients before body, route, and usage handling."""
from contextlib import ExitStack
from pathlib import Path
from tempfile import TemporaryDirectory
from threading import Thread
import io
import json
import socket
import unittest
from unittest.mock import MagicMock, Mock, patch

from sciauto import catalog
from workbench import host_pair, models, wire


class GatewayClientAuthority(unittest.TestCase):
    def gateway(self):
        server, endpoint = models.start_gateway(agy_finder=lambda: None, codex_finder=lambda: None,
                                                cc_resolver=lambda: None)
        self.addCleanup(server.server_close)
        self.addCleanup(server.shutdown)
        return server, endpoint

    def test_rejected_requests_have_no_application_side_effects(self):
        server, ep = self.gateway()
        other, _ = self.gateway()
        for values in ([], [b"wrong"], [other._client_capability], [server._client_capability] * 2):
            with self.subTest(count=len(values)), ExitStack() as stack:
                request = Mock()
                fields = b"".join(b"X-SCIAuto-Client: " + v + b"\r\n" for v in values)
                request.makefile.return_value = io.BytesIO(
                    f"POST /v1/messages HTTP/1.1\r\nHost: 127.0.0.1:{ep.port}\r\n".encode() + fields +
                    b"Content-Type: application/json\r\nContent-Length: 2\r\n\r\n{}")
                request.recv_into.side_effect = request.makefile.return_value.readinto
                body = stack.enter_context(patch.object(models._GatewayHandler, "_read_request_body"))
                dispatch = stack.enter_context(patch.object(models._GatewayHandler, "_handle_messages"))
                usage = stack.enter_context(patch.object(models.telemetry, "record_gateway_round"))
                forward = stack.enter_context(patch("workbench.host_pair.HostPair.messages"))
                listing = stack.enter_context(patch.object(models._GatewayHandler, "_handle_models"))
                models._GatewayHandler(request, ("127.0.0.1", 1), server)
                self.assertIn(b" 403 ", request.sendall.call_args.args[0].splitlines()[0])
                body.assert_not_called()
                dispatch.assert_not_called()
                listing.assert_not_called()
                request.recv.assert_not_called()
                usage.assert_not_called()
                forward.assert_not_called()

    def test_catalogue_without_client_is_denied_before_discovery(self):
        server, ep = self.gateway()
        request = Mock()
        request.makefile.return_value = io.BytesIO(f"GET /v1/models HTTP/1.1\r\nHost: 127.0.0.1:{ep.port}\r\n\r\n".encode())
        request.recv_into.side_effect = request.makefile.return_value.readinto
        with patch.object(models._GatewayHandler, "_handle_models") as listing:
            models._GatewayHandler(request, ("127.0.0.1", 1), server)
        listing.assert_not_called()
        self.assertIn(b" 403 ", request.sendall.call_args.args[0].splitlines()[0])

    def test_catalogue_continuation_carries_the_same_client_identity(self):
        server, ep = self.gateway()
        seen = []
        def receive(_owner, packet, *_args):
            self.assertIn(server._client_capability, packet.split(b"\r\n\r\n", 1)[0])
            seen.append(packet.split(b" ", 2)[1])
            name = "a" if len(seen) == 1 else "b"
            return json.dumps({"data": [{"type": "model", "id": name}], "has_more": name == "a"}).encode()
        with models.Manager().connect(ep) as owner, patch.object(wire, "exchange_packet", side_effect=receive):
            self.assertEqual([m.id for m in wire.published(owner, lambda send: send())], ["a", "b"])
        self.assertEqual(seen, [b"/v1/models", b"/v1/models?after_id=a"])

    def test_paired_tls_inner_request_and_expiry(self):
        server, ep = self.gateway()
        model = "local-fixture"
        def listing(handler):
            handler._send_json(200, {"data": [{"type": "model", "id": model}], "has_more": False})
        def reply(handler, body):
            self.assertEqual(json.loads(body)["model"], model)
            self.assertNotIn(server._client_capability, body)
            handler.request.sendall(b"HTTP/1.1 200 OK\r\nContent-Type: text/event-stream\r\nContent-Length: 8\r\n\r\ndata: {}")
        with TemporaryDirectory() as tmp, patch.object(host_pair, "HOST", "localhost"), \
             patch.object(models._GatewayHandler, "_handle_models", listing), \
             patch.object(models._GatewayHandler, "_handle_messages", autospec=True, side_effect=reply) as calls, \
             host_pair.paired_server(ep, Path(tmp) / "grant", [model]) as pair:
            thread = Thread(target=pair.serve_forever)
            thread.start()
            try:
                folder = Path(tmp) / "grant"
                self.assertNotIn(server._client_capability, (folder / "pair.json").read_bytes())
                client = host_pair.HostPair(folder)
                body = json.dumps({"model": model}).encode()
                with client._response("/v1/messages", body) as result:
                    self.assertEqual(result.read(), b"data: {}")
                calls.assert_called_once()
                pair.expires = 0
                with self.assertRaises(PermissionError), client._response("/v1/messages", body):
                    self.fail("expired pair admitted")
                calls.assert_called_once()
            finally:
                pair.shutdown()
                thread.join(5)

    def test_upstream_relay_never_receives_internal_header(self):
        server, ep = self.gateway()
        handler = models._GatewayHandler.__new__(models._GatewayHandler)
        handler.server, handler.request = server, Mock()
        server.cc_resolver = lambda: ep
        sock = MagicMock()
        sock.__enter__.return_value = sock
        manager = MagicMock()
        manager.__enter__.return_value.port = ep.port
        with patch.object(models, "WindowsManager", return_value=manager), \
             patch.object(models, "fetch_catalog", return_value=[catalog.PublishedModel("local", "Fixture", "")]), \
             patch.object(models.route_policy, "admit_catalogue_item", return_value=True), \
             patch.object(models.socket, "create_connection", return_value=sock), \
             patch("workbench.cc_usage.ForwardedReply"), patch("workbench.cc_usage.relay"):
            handler._proxy_cc_messages(b'{"model":"local"}', model_id="local")
        sock.sendall.assert_called_once()
        request = sock.sendall.call_args.args[0]
        self.assertNotIn(b"x-sciauto-client:", request.lower())
        self.assertNotIn(server._client_capability, request)
        self.assertTrue(request.endswith(b'{"model":"local"}'))

    def test_shutdown_revokes_client_on_an_already_accepted_connection(self):
        server, endpoint = self.gateway()
        with models.Manager().connect(endpoint) as owner, socket.create_connection(("127.0.0.1", endpoint.port), timeout=5) as sock:
            owner.check_peer(sock.getsockname()[1])
            packet, _ = wire.packet_for(owner.port, {"model": "local"}, owner=owner)
            server.shutdown()
            with patch.object(models._GatewayHandler, "_read_request_body") as body, \
                 patch.object(models._GatewayHandler, "_handle_messages") as dispatch:
                sock.sendall(packet)
                self.assertIn(b" 403 ", sock.recv(4096).splitlines()[0])
                body.assert_not_called()
                dispatch.assert_not_called()

    def test_instance_scoping_and_external_packet(self):
        first, ep = self.gateway()
        second, next_ep = self.gateway()
        self.assertNotEqual(first._client_capability, second._client_capability)
        self.assertNotIn(first._client_capability.decode(), repr(ep))
        with models.Manager().connect(ep) as owner:
            self.assertIn(first._client_capability, wire.packet_for(owner.port, None, owner=owner)[0])
            self.assertNotIn(first._client_capability, wire.packet_for(next_ep.port, None)[0])
            with self.assertRaises(ValueError):
                wire.packet_for(next_ep.port, None, owner=owner)
            with patch.object(models._GatewayHandler, "_handle_models",
                              lambda handler: handler._send_json(200, {"data": [], "has_more": False})):
                payload = catalog.request_bytes(owner, "GET", "/v1/models", None, accept="application/json", timeout=5, limit=4096)
            self.assertEqual(json.loads(payload)["data"], [])
            self.assertNotIn(first._client_capability, payload)
            first.shutdown()
            first.server_close()
            with self.assertRaises(models.ManagerIdentityError):
                wire.packet_for(owner.port, None, owner=owner)
