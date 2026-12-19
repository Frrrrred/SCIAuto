"""No real user profile, credentials, model inference or network."""
from contextlib import contextmanager
import json
import os
from pathlib import Path
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, patch

from workbench import cc_native, cc_official, codex_locator, codex_stdio, models, telemetry
from workbench.provider_hub import ProviderHub, DomainError


class NativeTest(unittest.TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory())).resolve()
        home = {k: str(self.root) for k in ("CODEX_HOME", "HOME", "USERPROFILE", "LOCALAPPDATA", "APPDATA")}
        self.enterContext(patch.dict(os.environ, home, clear=True))
        self.binary = self.root / "codex.exe"
        self.binary.write_bytes(b"fixture")
        self.hub = ProviderHub(credentials_dir=self.root / "hub", cc_home=self.root / "cc")
        self.locate = self.enterContext(patch.object(codex_locator, "locate",
                                                    return_value=(str(self.binary), "standalone")))
        self.session = self.enterContext(patch.object(codex_stdio, "session", side_effect=self.fake_session))
        self.client = Mock(cwd=str(self.root))
        self.client.call.side_effect = self.call
        self.account = {"type": "chatgpt", "email": "first@example.test", "planType": "plus"}
        self.hook = lambda: None
        self.methods = []
        self.handler = object.__new__(models._GatewayHandler)
        self.handler.server = SimpleNamespace(provider_hub=self.hub, _use_cc_switch_client=True)
        self.handler._send_json = Mock()

    @contextmanager
    def fake_session(self, command, env, url, *args):
        self.assertIsNone(url)
        self.assertEqual(command[:4], [str(self.binary), "app-server", "--listen", "stdio://"])
        self.assertFalse(any("base_url" in x for x in command))
        self.assertNotIn("OPENAI_API_KEY", env)
        self.assertEqual(env["CODEX_HOME"], str(self.root))
        yield self.client

    def call(self, method, params, deadline):
        self.methods.append(method)
        if method == "account/read":
            self.assertEqual(params, {"refreshToken": False})
            return {"account": self.account, "requiresOpenaiAuth": True}
        if method == "model/list":
            return {"data": [{"model": "gpt-test"}, {"model": "hidden", "hidden": True}]}
        if method == "thread/start":
            self.assertFalse(params["allowProviderModelFallback"])
            self.hook()
            return {"model": "gpt-test", "modelProvider": "openai", "instructionSources": [],
                    "thread": {"id": "t", "ephemeral": True}, "approvalPolicy": "never",
                    "sandbox": {"type": "readOnly"}}
        if method == "turn/start":
            self.assertEqual(params["model"], "gpt-test")
            return {"turn": {"id": "r"}}
        self.fail(method)

    def toggle(self, enabled=True):
        return self.hub.configure_ccswitch({"nativeCodex": enabled})["gateway"]

    def route(self):
        self.toggle()
        _, routes = cc_native.discover(self.hub)
        self.assertEqual(len(routes), 1)
        return next(iter(routes.values()))

    def send(self, route):
        with patch.object(cc_official, "_output", return_value=None):
            cc_official.stream(route, {"messages": [{"role": "user", "content": "test"}]}, Mock(), lambda: False)

    def test_opt_in_preserves_proxy_and_account_privacy(self):
        before = self.hub.configure_ccswitch({"enabled": False})["gateway"]
        self.assertFalse(before["nativeCodex"]["enabled"])
        self.locate.assert_not_called()
        with patch.dict(os.environ, {"OPENAI_API_KEY": "not forwarded"}):
            gw = self.toggle()
        native = gw["nativeCodex"]
        self.assertTrue(native["enabled"])
        self.assertEqual((native["status"], native["count"]), ("ready", 1))
        self.assertRegex(gw["models"][0]["id"], r"^ccs-via-official--~native~[0-9a-f]{16}~gpt-test$")
        self.assertEqual(gw["models"][0]["label"], "gpt-test · 本机 Codex")
        self.assertTrue(gw["running"])
        self.assertFalse(gw["localProxyRunning"])
        self.assertFalse(gw["localProxyEnabled"])
        self.assertNotIn("@example.test", json.dumps(gw))
        self.assertNotIn("@example.test", self.hub.providers_file.read_text(encoding="utf-8"))
        self.assertTrue(self.hub.configure_ccswitch({"reset": True})["gateway"]["nativeCodex"]["enabled"])
        self.assertFalse(self.toggle(False)["nativeCodex"]["enabled"])
        self.assertFalse(set(self.methods) - {"account/read", "model/list"})
        for bad in [{"nativeCodex": "true"}, {"nativeCodex": True, "enabled": False}]:
            with self.assertRaises(DomainError):
                self.hub.configure_ccswitch(bad)

    def test_diagnostics_without_implicit_inference(self):
        self.locate.side_effect = codex_stdio.Unavailable("cli_missing")
        self.assertEqual(self.toggle()["nativeCodex"]["status"], "cli_missing")
        self.locate.side_effect = None
        for account in (None, {}, {"type": "apiKey"}, {"type": "chatgpt"}):
            self.account = account
            self.assertEqual(self.toggle()["nativeCodex"]["status"], "login_required")
        self.assertFalse(set(self.methods) - {"account/read"})

    def test_unpaired_container_requires_host_even_before_enabling(self):
        with patch.dict(os.environ, {"SCIAUTO_CONTAINER_MODE": "1"}):
            snapshot = self.hub.gateway_status()["nativeCodex"]
            self.assertEqual(snapshot["status"], "host_required")
            self.assertFalse(snapshot["enabled"])
            with self.assertRaises(DomainError):
                self.toggle()
            self.assertFalse(self.hub.providers_file.exists())
            self.locate.assert_not_called()

    def test_override_fails_closed_before_launch(self):
        with patch.dict(os.environ, {"OPENAI_BASE_URL": "http://localhost"}):
            self.assertEqual(self.toggle()["nativeCodex"]["status"], "route_mismatch")
        for text in ('model_provider = "proxy"', 'profile = "custom"', 'openai_base_url = "http://localhost"',
                     'chatgpt_base_url = "https://localhost"', 'model_catalog_json = "alternative.json"',
                     '[model_providers.openai]\nname = "replacement"'):
            (self.root / "config.toml").write_text(text)
            self.assertEqual(self.toggle()["nativeCodex"]["status"], "route_mismatch")
        self.session.assert_not_called()

    def test_verified_route_uses_selected_model(self):
        route = self.route()
        self.handler._resolve_cc_switch_conn = Mock(return_value=None)
        self.handler._handle_models()
        rows = self.handler._send_json.call_args.args[1]["data"]
        self.assertEqual(rows, [route.row])
        mid, stamp = route.row["id"], route.row["sciautoRouteSha256"]
        self.assertIsNone(self.handler._current_cc_route(mid, ""))
        active = self.handler._current_cc_route(mid, stamp)
        self.send(active)
        self.assertEqual(self.methods.count("turn/start"), 1)
        self.account["email"] = "other@example.test"
        self.assertIsNone(self.handler._current_cc_route(mid, stamp))
        other = self.route().row["id"]
        self.assertNotEqual(mid, other)
        self.account["workspaceName"] = "Other workspace"
        self.assertNotEqual(other, self.route().row["id"])
        self.assertNotIn("@example.test", str(route))

    def test_nonempty_broken_store_is_never_replaced(self):
        path = self.hub.providers_file
        path.parent.mkdir()
        for raw in (b"{", b"\xff", b"null", b'{"providers":{},"localProxy":{}}', b'{"localProxy":42}',
                    b'{"providers":[],"providers":[]}', b'{"providers":[false]}'):
            path.write_bytes(raw)
            with self.subTest(raw=raw):
                with self.assertRaises(DomainError):
                    self.toggle()
                self.assertEqual(path.read_bytes(), raw)
        path.write_bytes(b'{"providers":[],"localProxy":{"enabled":false}}')
        before = path.read_bytes()
        with patch.object(type(path), "read_text", side_effect=PermissionError()):
            with self.assertRaises(DomainError):
                self.toggle()
        self.assertEqual(path.read_bytes(), before)

    def test_unix_npm_link_is_resolved_and_change_detected(self):
        entry, other = self.root / "npm-bin", self.root / "new-cli"
        other.write_bytes(b"changed")
        self.locate.return_value = str(entry), "path"
        posix = Mock(wraps=os)
        posix.name = "posix"
        resolve = Path.resolve
        target = self.binary

        def resolver(path, *args, **kwargs):
            return target if path == entry else resolve(path, *args, **kwargs)

        with patch.object(cc_native, "os", posix), patch.object(Path, "resolve", resolver):
            route = self.route()
            self.assertEqual(cc_native.runtime(route.connection)[0][0], str(self.binary))
            target = other
            with self.assertRaisesRegex(codex_stdio.Unavailable, "route_mismatch"):
                self.send(route)
        self.assertNotIn("turn/start", self.methods)

    def test_changed_account_binary_or_disabled_before_dispatch(self):
        route = self.route()
        self.hook = lambda: self.account.update(email="other@example.test")
        with self.assertRaisesRegex(codex_stdio.Unavailable, "route_mismatch"):
            self.send(route)
        route = self.route()
        self.binary.write_bytes(b"updated binary")
        with self.assertRaisesRegex(codex_stdio.Unavailable, "route_mismatch"):
            self.send(route)
        route = self.route()
        self.toggle(False)
        with self.assertRaisesRegex(codex_stdio.Unavailable, "route_mismatch"):
            self.send(route)
        self.assertNotIn("turn/start", self.methods)

    def test_explicit_builtin_provider_only(self):
        client = Mock()
        provider = {"id": "openai", "settings": {"type": "openai"}, "baseUrl": None, "canEdit": False}
        for row in ({}, {"id": "openai"}, dict(provider, baseUrl="http://localhost"),
                    dict(provider, settings={"type": "custom"}), dict(provider, canEdit=True), provider):
            client.call.side_effect = [{}, {"data": [row], "defaultProviderId": "openai"},
                                       {"authMethod": "chatgpt"}]
            if row == provider:
                codex_stdio.Client.verify(client, None, 100)
                client.call.assert_called_with("getAuthStatus", {"includeToken": False, "refreshToken": False}, 100)
            else:
                with self.assertRaisesRegex(codex_stdio.Unavailable, "route_mismatch"):
                    codex_stdio.Client.verify(client, None, 100)

    def test_no_automatic_selection_in_bare_or_mixed_catalogue(self):
        chosen = SimpleNamespace(id=cc_native.PREFIX+"gpt-6.2", display_name="ChatGPT Official")
        catalogue = SimpleNamespace(items=(chosen,))
        self.assertIsNone(models.recommend_model(catalogue, automatic=True))
        self.assertIsNone(models.recommend_model(catalogue))
        self.assertIsNone(models.recommend_reviewer_model(catalogue))
        self.assertTrue(all(not pick["model"] for pick in
                            models.routing_recommendations(catalogue, quota_snapshot={}).values()))
        catalogue.items += (SimpleNamespace(id="local-test", display_name="Local"),)
        self.assertEqual(models.recommend_model(catalogue), "local-test")

    def test_gateway_stream_and_usage_belong_to_native_account(self):
        route = self.route()
        mid = route.row["id"]
        self.handler.provider_route = route.row["sciautoRouteSha256"]
        self.handler.request = Mock()
        self.handler._socket_closed = Mock(return_value=False)
        item = {"type": "agentMessage", "id": "i", "text": "fixture reply", "phase": "final_answer"}
        self.client.notification.side_effect = [
            {"method": "item/completed", "params": {"threadId": "t", "turnId": "r", "item": item}},
            {"method": "turn/completed", "params": {"threadId": "t", "turn": {"id": "r", "status": "completed"}}},
        ]
        body = {"model": mid, "messages": [{"role": "user", "content": "fixture"}]}
        with patch.object(telemetry, "record_dispatch") as dispatch, \
                patch.object(telemetry, "record_gateway_round") as observed:
            self.handler._handle_messages(json.dumps(body).encode())
        self.handler._send_json.assert_not_called()
        raw = b"".join(c.args[0] for c in self.handler.request.sendall.call_args_list)
        self.assertIn(b"fixture reply", raw)
        self.assertIn(b"message_stop", raw)
        self.assertNotIn(b"@example.test", raw)
        dispatch.assert_called_once_with("codex", mid)
        self.assertEqual(observed.call_args.kwargs["host"], "codex")
        self.assertEqual(telemetry._classify_quota_pool("paired_host", mid), "codex_oauth")
