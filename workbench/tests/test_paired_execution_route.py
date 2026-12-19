"""Offline container / paired-host gateway checks. No real listeners or credentials."""
from contextlib import nullcontext
from email.message import Message
from hashlib import sha256
from io import BytesIO
import json
from types import SimpleNamespace
from unittest import TestCase
from unittest.mock import Mock, patch

from sciauto.catalog import parse_catalog
from workbench import host_pair, models, telemetry


class PairedRoute(TestCase):
    def setUp(self):
        self.mid = "hub-primary--experiment"
        self.row = {"id":self.mid, "type":"model", "display_name":"Experiment", "sciautoRouteSha256":"a"*64}
        self.host = object.__new__(host_pair._PairHandler)
        self.host.server = SimpleNamespace(authorization=b"Bearer synthetic", expires=10**12,
                                           endpoint=Mock(), allowed={self.mid})
        self.manager = self.enterContext(patch.object(models, "Manager")).return_value
        self.manager.catalogue.side_effect = lambda _: SimpleNamespace(items=self.parse([self.row]))
        self.enterContext(patch.object(host_pair.route_policy, "catalog_observations", return_value=[]))
        self.enterContext(patch.object(telemetry, "record_dispatch"))
        pair = object.__new__(host_pair.HostPair)
        pair.allowed = self.host.server.allowed
        pair.pin, pair._token, pair.expires = sha256(b"fake").hexdigest(), "synthetic", 10**12
        pair.port, pair.ctx = 1234, None
        self.connection = self.enterContext(patch.object(host_pair, "HTTPSConnection")).return_value
        self.connection.sock.getpeercert.return_value = b"fake"
        self.connection.getresponse.side_effect = self.reply
        self.enterContext(patch.object(host_pair, "_observe_reply"))
        self.hub = Mock()
        self.hub.catalog_rows.return_value = [dict(self.row,display_name="Local")]
        self.hub.owns_model.return_value = True
        self.gateway = object.__new__(models._GatewayHandler)
        self.gateway.request, self.gateway._send_json = Mock(), Mock()
        self.gateway.server = SimpleNamespace(provider_hub=self.hub, host_pair=pair)
        self.posts = []

    @staticmethod
    def parse(rows):
        return parse_catalog(json.dumps({"data":rows}).encode())

    def reply(self):
        method, path, data, headers = self.connection.request.call_args.args
        response = BytesIO()
        response.status, response.headers = 200, Message()
        if method == "GET":
            response.headers["Content-Type"] = "application/json"
            response.write(json.dumps({"data":self.host._catalog()}).encode())
            response.seek(0)
        else:
            self.posts.append((data,headers))
            response.headers["Content-Type"] = "text/event-stream"
        return response

    def pick(self):
        self.gateway._handle_models()
        rows = self.gateway._send_json.call_args.args[1]["data"]
        self.gateway._send_json.reset_mock()
        self.assertEqual(len(rows),1)
        chosen = self.parse(rows)[0]
        self.gateway.provider_route = chosen.route_sha256
        return chosen

    def submit(self):
        self.gateway._handle_messages(json.dumps({"model":self.mid, "messages":[]}).encode())

    def test_paired_cc_switch_binds_remote_revision_and_rejects_stale_ticket(self):
        self.mid = "ccs-via-chat--experiment"
        self.host.server.allowed.add(self.mid)
        self.row["id"] = self.mid
        self.hub.owns_model.return_value = False
        self.hub.catalog_rows.return_value = []
        chosen = self.pick()
        self.assertNotEqual(chosen.route_sha256,"a"*64)
        self.assertRegex(chosen.route_sha256,"^[0-9a-f]{64}$")
        self.submit()
        self.assertEqual(len(self.posts),1)
        self.assertEqual(self.posts[0][1]["X-SCIAuto-Provider-Route"], chosen.route_sha256)
        self.row["sciautoRouteSha256"] = "b"*64
        self.forward().sendall.assert_not_called()
        self.host.send_response.assert_called_once_with(409)
        self.hub.stream_messages.assert_not_called()

    def test_same_id_and_even_same_endpoint_choose_published_host(self):
        chosen = self.pick()
        self.assertEqual(chosen.display_name,"Experiment")
        self.submit()
        self.hub.stream_messages.assert_not_called()
        self.assertEqual(len(self.posts),1)
        data, headers = self.posts[0]
        self.assertEqual(json.loads(data),{"model":self.mid,"messages":[]})
        self.assertNotEqual(chosen.route_sha256,"a"*64)
        self.assertEqual(headers["X-SCIAuto-Provider-Route"],chosen.route_sha256)
        self.assertNotIn("a"*64, str(headers))

    def test_host_change_after_selection_blocks_both_destinations(self):
        self.pick()
        self.row["sciautoRouteSha256"] = "b"*64
        self.submit()
        self.hub.stream_messages.assert_not_called()
        self.assertEqual(self.posts,[])
        self.assertEqual(self.gateway._send_json.call_args.args[0],409)

    def test_pair_transport_errors_do_not_disclose_connection_details(self):
        selected = self.pick()
        self.connection.getresponse.side_effect = OSError("https://example.invalid/" + selected.route_sha256)
        self.submit()
        self.gateway._send_json.assert_called_once()
        self.assertEqual(self.gateway._send_json.call_args.args[0],503)
        self.assertNotIn("example.invalid",str(self.gateway._send_json.call_args))
        self.assertNotIn(selected.route_sha256,str(self.gateway._send_json.call_args))

    def forward(self):
        data, headers = self.posts[0]
        self.host.path = "/v1/messages"
        self.host.headers = Message()
        for key,value in headers.items():
            self.host.headers[key] = value
        self.host.headers["Content-Length"] = str(len(data))
        self.host.rfile, self.host.wfile = BytesIO(data), BytesIO()
        self.host.inbound, self.host.send_response = Mock(), Mock()
        self.host.send_header, self.host.end_headers, self.host.send_error = Mock(), Mock(), Mock()
        self.manager.connect.return_value = nullcontext(Mock(port=1234))
        upstream = Mock()
        upstream.getsockname.return_value = ("127.0.0.1", 1234)
        with patch.object(host_pair, "socket") as transport, patch.object(host_pair,"HTTPResponse") as response, \
             patch.object(host_pair.route_policy, "require_local_gateway"), patch.object(host_pair,"_copy_reply"):
            transport.create_connection.return_value = nullcontext(upstream)
            reply = response.return_value.__enter__.return_value
            reply.status = 200
            reply.headers.get_content_type.return_value = "text/event-stream"
            self.host.do_POST()
        return upstream

    def test_host_rechecks_after_the_client_verified_its_selection(self):
        self.pick()
        self.submit()
        self.row["sciautoRouteSha256"] = "b"*64
        self.forward().sendall.assert_not_called()
        self.host.send_response.assert_called_once_with(409)
        self.assertNotIn(b"b"*64, self.host.wfile.getvalue())

    def test_native_requires_pair_scoped_selection_even_on_legacy_requests(self):
        self.mid = "ccs-via-official--~native~gpt-test"
        self.host.server.allowed.add(self.mid)
        self.row["id"] = self.mid
        self.hub.owns_model.return_value = False
        self.hub.catalog_rows.return_value = []
        self.pick()
        self.submit()
        self.posts[0][1].pop("X-SCIAuto-Provider-Route")
        self.forward().sendall.assert_not_called()
        self.host.send_response.assert_called_once_with(409)

    def test_host_forwards_its_local_revision_only_to_its_gateway(self):
        chosen = self.pick()
        self.submit()
        packet = self.forward().sendall.call_args.args[0]
        head, body = packet.split(b"\r\n\r\n",1)
        self.assertIn(b"X-SCIAuto-Provider-Route: " + b"a"*64, head)
        self.assertNotIn(chosen.route_sha256.encode(), packet)
        self.assertNotIn(b"synthetic", packet)
        self.assertEqual(json.loads(body), {"model":self.mid, "messages":[]})
        self.host.send_response.assert_called_once_with(200)

    def test_legacy_host_collision_requires_a_new_selection(self):
        self.row.pop("sciautoRouteSha256")
        self.pick()
        self.submit()
        self.hub.stream_messages.assert_not_called()
        self.assertEqual(self.posts,[])
        self.assertEqual(self.gateway._send_json.call_args.args[0],409)

    def test_legacy_host_without_local_conflict_still_works(self):
        self.row.pop("sciautoRouteSha256")
        self.gateway.server.provider_hub = None
        self.pick()
        self.submit()
        self.assertNotIn("X-SCIAuto-Provider-Route", self.posts[0][1])

    def test_legacy_selection_rejects_new_host_revision_at_dispatch(self):
        self.row.pop("sciautoRouteSha256")
        self.gateway.server.provider_hub = None
        self.pick()
        self.row["sciautoRouteSha256"] = "b"*64
        self.submit()
        self.assertEqual(self.posts,[])
        self.assertEqual(self.gateway._send_json.call_args.args[0],409)

    def test_local_fallback_keeps_its_route_if_host_regains_access(self):
        self.host.server.allowed.clear()
        self.assertEqual(self.pick().display_name, "Local")
        self.host.server.allowed.add(self.mid)
        self.submit()
        self.assertEqual(self.posts,[])
        self.hub.stream_messages.assert_called_once()
        self.assertEqual(self.hub.stream_messages.call_args.kwargs["expected_route"],"a"*64)
