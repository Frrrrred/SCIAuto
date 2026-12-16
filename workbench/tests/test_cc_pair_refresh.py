"""Exercise the desktop gateway with a synthetic late mount, without listeners or real credentials."""
from concurrent.futures import ThreadPoolExecutor
from email.message import Message
import errno
from hashlib import sha256
from io import BytesIO
import json
import os
from pathlib import Path
import sys
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import MagicMock, Mock, patch

from sciauto import route_policy
from sciauto.contracts import DomainError
from workbench import host_pair, models, provider_hub


class PairRefresh(TestCase):
    model = "ccs-claude-lab--sample"
    route = "a" * 64

    def setUp(self):
        root = Path(self.enterContext(TemporaryDirectory()))
        self.mount = root / "pair"
        self.mount.mkdir()
        self.enterContext(patch.dict(os.environ, SCIAUTO_CONTAINER_MODE="1", SCIAUTO_HOST_PAIR=str(self.mount),
                                     SCIAUTO_CC_SWITCH_URL="", SCIAUTO_CC_SWITCH_KEY=""))
        self.enterContext(patch.object(sys, "path", [str(Path(__file__).resolve().parents[2] / "frontend"), *sys.path]))
        import local_backend
        self.provider_rpc = local_backend.Library.model_providers_rpc
        self.hub = provider_hub.ProviderHub(credentials_dir=root / "hub", cc_home=root / "empty")
        self.enterContext(patch.object(provider_hub, "default_hub", return_value=self.hub))
        self.enterContext(patch.object(route_policy, "_GATEWAYS", {}))
        self.enterContext(patch.object(route_policy, "_ADMITTED_CCSWITCH_MODELS", set()))
        self.enterContext(patch.object(models, "_SHARED_GATEWAY", None))
        self.enterContext(patch.object(models, "Thread"))
        self.enterContext(patch.object(models.socketserver.TCPServer, "__init__",
                                      lambda srv, addr, handler: setattr(srv, "server_address", (addr[0], 23456))))
        self.context = self.enterContext(patch.object(host_pair.ssl, "create_default_context"))
        self.http = self.enterContext(patch.object(host_pair, "HTTPSConnection")).return_value
        self.http.sock.getpeercert.return_value = b"synthetic"
        self.http.getresponse.side_effect = self.reply
        self.resolver = self.enterContext(patch.object(models.cc_switch_client, "resolve_cc_switch_connection", return_value=None))
        self.enterContext(patch.object(host_pair, "_observe_reply"))
        self.enterContext(patch.object(models.telemetry, "record_dispatch"))

    def start(self):
        self.lib = MagicMock(endpoint=models.ensure_agy_gateway(), _provider_hub=None, _host_pair=None)
        self.lib.profile_scope.return_value.__enter__.return_value = (Mock(), "lease")
        self.lib.lane_reader.return_value.__enter__.return_value = (Mock(), "lease", None)
        self.server = models.shared_gateway_server()
        self.gateway = object.__new__(models._GatewayHandler)
        self.gateway.server = self.server
        self.gateway.request, self.gateway._send_json = Mock(), Mock()
        self.gateway._proxy_cc_messages = Mock()

    def publish(self, allowed=("*",)):
        (self.mount / "host.pem").write_bytes(b"synthetic")
        (self.mount / "pair.json").write_text(json.dumps(dict(port=34567, expires=10**12, models=allowed,
            sha256=sha256(b"synthetic").hexdigest(), token="b"*64)), encoding="utf8")

    def reply(self):
        _, path, *_ = self.http.request.call_args.args
        data = {
            "/v1/host-providers": {"ccSwitch": {"localProxyStatus": "ready", "localProxyModelCount": 1}},
            "/v1/models": {"data":[dict(id=self.model, type="model", sciautoRouteSha256=self.route)]},
            "/v1/messages": {},
        }[path]
        result = BytesIO(json.dumps(data).encode())
        result.status, result.headers = 200, Message()
        result.headers["Content-Type"] = "text/event-stream" if path == "/v1/messages" else "application/json"
        return result

    def catalogue(self):
        self.gateway._handle_models()
        return self.gateway._send_json.call_args.args

    def submit(self, name=model):
        self.gateway.provider_route = self.route
        self.gateway._handle_messages(json.dumps({"model":name, "messages":[]}).encode())

    def test_pending_mount_never_uses_an_unpaired_proxy_or_saves_its_configuration(self):
        self.start()
        for op in ("status", "status_live"):
            status = self.provider_rpc(self.lib, op=op)
            self.assertTrue(status["hostPairPending"])
            self.assertTrue(status["hostPairReadOnly"])
            self.assertFalse(status["hostPairActive"])
            self.assertEqual(status["hostGateway"]["localProxyStatus"], "pair_pending")
        with patch.object(self.hub, "configure_ccswitch") as save, self.assertRaises(DomainError) as error:
            self.provider_rpc(self.lib, op="configure_ccswitch", args={"baseUrl":"15721"})
        self.assertEqual(error.exception.code, "pair_pending")
        save.assert_not_called()
        self.assertEqual(self.catalogue()[0], 503)
        self.submit()
        self.assertEqual(self.gateway._send_json.call_args.args[0], 503)
        self.gateway._proxy_cc_messages.assert_not_called()
        self.resolver.assert_not_called()
        self.http.request.assert_not_called()

    def assert_problem(self, problem, pending=True):
        status = self.provider_rpc(self.lib, op="status")
        self.assertEqual(status["hostGateway"]["localProxyStatus"], problem)
        self.assertEqual(status["hostPairProblem"], problem)
        self.assertEqual(status["hostPairPending"], pending)
        self.assertFalse(status["hostPairActive"])
        self.assertTrue(status["hostPairReadOnly"])
        self.assertEqual(status["ccSwitch"]["localProxyModels"], [])
        self.assertEqual(status["ccSwitch"]["localProxyModelCount"], 0)
        self.assertNotIn("private-fixture", json.dumps(status))
        self.assertNotIn("b"*64, json.dumps(status))
        self.resolver.assert_not_called()

    def test_pending_mount_does_not_leak_container_proxy_quota_into_settings(self):
        import local_lab_rpc
        self.start()
        self.lib.manager.catalogue.return_value = None
        with patch.object(self.hub, "cc_switch_status") as read_proxy, \
                patch.object(models.telemetry, "quota_ledger_snapshot", return_value={}):
            status = local_lab_rpc.quota_payload(self.lib)
        read_proxy.assert_not_called()
        self.assertEqual(status["gateway"], {})
        self.assertEqual(status["catalogStatus"], "offline")

    def test_configuration_rpc_on_failed_bridge_returns_safe_diagnostic_only(self):
        self.publish()
        self.start()
        self.http.connect.side_effect = ConnectionRefusedError("private-fixture")
        with self.assertRaises(DomainError) as err:
            self.provider_rpc(self.lib, op="configure_ccswitch", args={"baseUrl":"15721"})
        self.assertEqual(err.exception.code, "host_unreachable")
        self.assertNotIn("private-fixture", err.exception.message)
        self.http.request.assert_not_called()
        self.resolver.assert_not_called()

    def test_permission_error_is_actionable_and_recovers_after_mount_repair(self):
        self.publish()
        real_stat = Path.stat

        def inaccessible(path, *args, **kw):
            if path == self.mount / "pair.json":
                raise PermissionError(errno.EACCES, "private-fixture")
            return real_stat(path, *args, **kw)

        with patch.object(Path, "stat", inaccessible):
            self.start()
            self.assert_problem("pair_permission")
            with self.assertRaises(DomainError) as err:
                self.provider_rpc(self.lib, op="configure_ccswitch", args={"baseUrl":"15721"})
            self.assertEqual(err.exception.code, "pair_permission")
            self.assertIn("权限", err.exception.message)
            code, body = self.catalogue()
            self.assertEqual(code, 503)
            self.assertEqual(body["error"]["code"], "pair_permission")
            self.submit()
            self.assertIn("权限", self.gateway._send_json.call_args.args[1]["error"]["message"])
            self.http.request.assert_not_called()
        self.assertTrue(self.provider_rpc(self.lib)["hostPairActive"])
        self.assertEqual(self.catalogue()[0], 200)
        self.resolver.assert_not_called()

    def test_missing_malformed_and_untrusted_mount_have_separate_states(self):
        self.start()
        self.assert_problem("pair_pending")
        self.publish()
        for raw in ("{", "[]", '{"port": "private-fixture"}', "null"):
            with self.subTest(raw=raw):
                (self.mount / "pair.json").write_text(raw, encoding="utf8")
                self.assert_problem("pair_invalid")
        self.publish()
        self.context.side_effect = host_pair.ssl.SSLError("private-fixture")
        self.assert_problem("pair_invalid")
        self.context.side_effect = None
        self.http.sock.getpeercert.return_value = b"untrusted"
        self.assert_problem("pair_untrusted", False)
        self.http.request.assert_not_called()
        self.http.sock.getpeercert.return_value = b"synthetic"
        self.assertTrue(self.provider_rpc(self.lib)["hostPairActive"])

    def test_revoked_mount_stops_using_cached_grant_and_recovers(self):
        self.publish()
        self.start()
        self.assertTrue(self.provider_rpc(self.lib)["hostPairActive"])
        self.http.request.reset_mock()
        record = self.mount / "pair.json"
        record.rename(self.mount / "removed")
        self.assert_problem("pair_pending")
        record.write_text('["private-fixture"]', encoding="utf8")
        self.assert_problem("pair_invalid")
        record.write_text('{"invalid":"private-fixture"}', encoding="utf8")
        self.submit()
        code, response = self.gateway._send_json.call_args.args
        self.assertEqual(code, 503)
        self.assertEqual(response["error"]["code"], "pair_invalid")
        self.assertNotIn("private-fixture", json.dumps(response))
        self.http.request.assert_not_called()
        self.publish()
        self.assertTrue(self.provider_rpc(self.lib)["hostPairActive"])

    def test_bad_reply_from_in_memory_pair_does_not_attempt_a_file_read(self):
        self.start()
        self.lib._host_pair = object.__new__(host_pair.HostPair)
        self.lib._host_pair.host_providers_status = Mock(side_effect=ValueError("private-fixture"))
        self.assert_problem("host_error", False)
        self.http.request.assert_not_called()

    def test_expiry_distinguished_from_lost_bridge_and_empty_catalogue(self):
        self.publish()
        self.start()
        with patch.object(self.server.host_pair, "expires", 1), patch.object(host_pair.time, "time", return_value=1):
            self.assert_problem("pair_expired", False)
        self.http.connect.side_effect = ConnectionRefusedError("private-fixture")
        self.assert_problem("host_unreachable", False)
        self.http.request.assert_not_called()
        self.assertEqual(self.catalogue()[1]["error"]["code"], "host_unreachable")
        self.http.connect.side_effect = None
        empty = {"localProxyStatus":"empty","localProxyModelCount":0,"localProxyModels":[]}
        with patch.object(self.server.host_pair, "host_providers_status", return_value={"ccSwitch":empty}):
            status = self.provider_rpc(self.lib)
        self.assertTrue(status["hostPairActive"])
        self.assertEqual(status["hostGateway"]["localProxyStatus"], "empty")
        self.assertNotIn("hostPairNotice", status)
        self.resolver.assert_not_called()

    def test_loaded_bridge_diagnostics_separate_mount_listener_tls_and_reply_errors(self):
        self.publish()
        self.start()
        for exc, problem in (
            (PermissionError(errno.EACCES, "private-fixture"), "pair_permission"),
            (FileNotFoundError(errno.ENOENT, "private-fixture", "pair.sock"), "host_unreachable"),
            (host_pair.ssl.SSLError("private-fixture"), "pair_untrusted"),
            (ValueError("private-fixture"), "host_error"),
            (RuntimeError("private-fixture"), "host_error"),
        ):
            with self.subTest(problem=problem), patch.object(self.server.host_pair, "_response", side_effect=exc):
                self.assert_problem(problem, pending=problem=="pair_permission")
        self.http.request.assert_not_called()

    def test_late_mount_recovers_settings_and_bound_messages_without_restarting(self):
        (self.mount / "pair.json").write_text("{", encoding="utf8")
        (self.mount / "host.pem").write_bytes(b"synthetic")
        self.start()
        self.assertIsNone(self.server.host_pair)
        self.publish()
        os.environ["SCIAUTO_HOST_PAIR"] = str(self.mount / "different")
        status = self.provider_rpc(self.lib, op="status_live")
        self.assertTrue(status["hostPairActive"])
        self.assertEqual(status["hostGateway"]["localProxyModelCount"], 1)
        self.assertEqual(self.catalogue()[1]["data"][0]["id"], self.model)
        self.submit()
        self.assertEqual(self.http.request.call_args.args[1], "/v1/messages")
        self.assertEqual(self.http.request.call_args.args[3]["X-SCIAuto-Provider-Route"], self.route)
        self.resolver.assert_not_called()
        self.gateway._proxy_cc_messages.assert_not_called()
        self.context.assert_called_once_with(cafile=str(self.mount/"host.pem"))

    def test_concurrent_refresh_shares_one_client_and_respects_limited_grants(self):
        self.start()
        self.publish(["different-model"])
        with ThreadPoolExecutor(max_workers=4) as workers:
            pairs = list(workers.map(lambda _: self.server.host_pair, range(8)))
        self.assertIsNotNone(pairs[0])
        self.assertTrue(all(p is pairs[0] for p in pairs))
        self.context.assert_called_once()
        self.assertEqual(self.catalogue()[1]["data"], [])
        self.submit()
        self.assertEqual(self.gateway._send_json.call_args.args[0],409)
        self.assertTrue(all(c.args[0]=="GET" for c in self.http.request.call_args_list))

    def test_project_status_recovers_when_a_partially_written_certificate_becomes_readable(self):
        self.publish()
        self.context.side_effect = host_pair.ssl.SSLError("partial fixture")
        self.start()
        self.assertTrue(self.provider_rpc(self.lib, project="lab")["hostPairPending"])
        self.http.request.assert_not_called()
        self.context.side_effect = None
        self.assertEqual(self.catalogue()[1]["data"][0]["id"], self.model)
        self.assertTrue(self.provider_rpc(self.lib, project="lab")["hostPairActive"])
        self.resolver.assert_not_called()

    def test_loaded_pair_rejects_a_different_server_certificate_without_falling_back(self):
        self.publish()
        self.start()
        client = self.server.host_pair
        self.assertIsNotNone(client)
        self.http.sock.getpeercert.return_value = b"untrusted"
        self.assertEqual(self.catalogue()[0], 503)
        self.submit()
        self.assertEqual(self.gateway._send_json.call_args.args[0], 403)
        self.assertIs(self.server.host_pair, client)
        self.http.request.assert_not_called()
        self.gateway._proxy_cc_messages.assert_not_called()
        self.resolver.assert_not_called()

    def test_mount_cannot_follow_a_link_in_place_of_the_directory_or_a_pair_file(self):
        self.start()
        self.publish()
        for linked in (self.mount, self.mount / "pair.json", self.mount / "host.pem"):
            with self.subTest(link=linked), patch.object(Path, "is_symlink", lambda path: path == linked):
                self.assertTrue(self.provider_rpc(self.lib)["hostPairPending"])
        self.context.assert_not_called()
        self.resolver.assert_not_called()

    def test_pending_mount_keeps_separate_versioned_local_providers(self):
        self.start()
        row = dict(id="hub-local--custom", display_name="custom", sciautoRouteSha256=self.route)
        with patch.object(self.hub, "catalog_rows", return_value=[row]), patch.object(self.hub, "stream_messages") as send:
            self.assertEqual(self.catalogue()[1]["data"], [row])
            self.submit(row["id"])
            send.assert_called_once()
            self.gateway.provider_route = ""
            self.gateway._handle_messages(json.dumps({"model":row["id"],"messages":[]}).encode())
            self.assertEqual(self.gateway._send_json.call_args.args[0], 503)
            send.assert_called_once()
        self.gateway._proxy_cc_messages.assert_not_called()
        self.resolver.assert_not_called()

    def test_no_mount_keeps_standalone_mode_even_if_environment_changes_later(self):
        self.publish()
        os.environ["SCIAUTO_HOST_PAIR"] = ""
        self.start()
        os.environ["SCIAUTO_HOST_PAIR"] = str(self.mount)
        self.assertEqual(self.catalogue()[0],200)
        self.resolver.assert_called_once()
        self.context.assert_not_called()
        self.assertFalse(self.provider_rpc(self.lib, op="status").get("hostPairPending"))

    def test_native_host_ignores_pair_mount(self):
        self.publish()
        os.environ["SCIAUTO_CONTAINER_MODE"] = "0"
        self.start()
        self.assertIsNone(self.server.host_pair)
        self.context.assert_not_called()

    def test_standalone_settings_without_registered_gateway_are_not_pending(self):
        lib = MagicMock(endpoint=None, _provider_hub=self.hub, _host_pair=None)
        status = self.provider_rpc(lib, op="status")
        self.assertFalse(status.get("hostPairPending"))
        self.resolver.assert_called_once()
