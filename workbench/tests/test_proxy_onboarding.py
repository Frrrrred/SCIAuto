"""Offline CC Switch discovery, model catalogue and paired-host contracts."""
from contextlib import closing
from io import BytesIO
import json
import os
from pathlib import Path
import sqlite3
from tempfile import TemporaryDirectory
from types import SimpleNamespace
import unittest
from unittest.mock import MagicMock, patch

from sciauto import route_policy
from sciauto.catalog import parse_catalog
from sciauto.contracts import DomainError
from workbench import cc_switch_client as cc
from workbench.provider_hub import ProviderHub


class GatewayAccess(unittest.TestCase):
    def setUp(self):
        root = Path(self.enterContext(TemporaryDirectory()))
        self.home = root / "模型 #1"
        self.home.mkdir()
        self.hub = ProviderHub(credentials_dir=root / "creds", cc_home=self.home)
        self.enterContext(patch.dict(os.environ, SCIAUTO_CC_SWITCH_URL="", SCIAUTO_CC_SWITCH_KEY="",
                                     SCIAUTO_CC_SWITCH_HOME=str(self.home), SCIAUTO_CONTAINER_MODE="0"))
        self.enterContext(patch.object(cc, "detect_cc_switch_binary", return_value=""))
        self.http = self.enterContext(patch.object(cc.http.client, "HTTPConnection"))
        self.reply = self.http.return_value.getresponse.return_value
        self.reply.status = 200
        self.reply.read.return_value = b'{"data":[{"id":"demo","object":"model","description":"raw detail"}]}'

    def proxy(self):
        return self.hub.status(live_probe=True)["gateway"]

    def direct_apps(self):
        apps = {app: {"mode": "direct"} for app in ("claude", "claude-desktop", "codex")}
        apps["codex"]["stack"] = {"enabled": True, "keys": {"saved": "stale-key"}}
        (self.home / "live-state.json").write_text(json.dumps({"apps": apps}), encoding="utf-8")
        with closing(sqlite3.connect(self.home / "cc-switch.db")) as db:
            db.executescript("""
                CREATE TABLE proxy_config(app_type,proxy_enabled,enabled,listen_address,listen_port);
                INSERT INTO proxy_config VALUES ('claude',0,0,'127.0.0.1',15721),('codex',0,0,'127.0.0.1',15721);
                CREATE TABLE providers(app_type,category,is_current,settings_config);
                INSERT INTO providers VALUES ('claude','aggregator',1,'private-data'),
                    ('codex','official',1,'private-data'),('codex','official',0,'private-data'),
                    ('dsh','cn_official',0,'private-data'),('unknown@private','official',1,'private-data');
            """)

    def test_direct_is_visible_without_inventing_a_listener_or_models(self):
        self.direct_apps()
        state = self.proxy()
        self.assertEqual(state["localProxyStatus"], "direct")
        self.assertTrue(state["localProxyDetected"])
        self.assertFalse(state["localProxyRunning"])
        self.assertFalse(state["listenPort"] or state["localProxyUrl"] or state["baseUrl"])
        profiles = {row["profile"]: row for row in state["localProxyProfiles"]}
        self.assertEqual(set(profiles), {"claude", "claude-desktop", "codex", "dsh"})
        self.assertEqual(profiles["codex"], dict(profile="codex", label="Codex", mode="direct",
                                                providerCount=2, official=True, officialCount=2, aggregatorCount=0))
        self.assertEqual(profiles["claude"]["aggregatorCount"], 1)
        self.assertEqual(profiles["claude"]["mode"], "direct")
        self.assertFalse(profiles["claude"]["official"])
        self.assertEqual(profiles["claude-desktop"], dict(profile="claude-desktop", label="Claude Desktop",
                         mode="direct", providerCount=0, official=False, officialCount=0, aggregatorCount=0))
        self.assertEqual(profiles["dsh"]["mode"], "client")
        self.assertNotRegex(json.dumps(profiles), "private|stale-key")
        self.assertFalse(state["localProxyModels"] or state["models"] or state["suggestedModels"])
        self.assertFalse(self.hub.catalog_rows())
        self.http.assert_not_called()

    def test_only_whitelisted_model_ids_are_returned_without_opening_any_account_fields(self):
        from workbench.cc_profiles import model_hints
        with closing(sqlite3.connect(":memory:")) as db:
            db.execute("CREATE TABLE providers(app_type,meta,settings_config)")
            db.execute("INSERT INTO providers VALUES ('claude-desktop',?,'do-not-open')", (json.dumps({
                "claudeDesktopModelRoutes":{"a":{"model":"test-a"},"b":{"model":"a6api"}},
                "other":{"model":"unrelated"}}),))
            db.set_authorizer(lambda op, table, col, *_: sqlite3.SQLITE_DENY
                              if op == sqlite3.SQLITE_READ and col=="settings_config" else sqlite3.SQLITE_OK)
            with patch.object(route_policy, "_ADMITTED_CCSWITCH_MODELS", {"a6api"}):
                self.assertEqual(model_hints(db, {"app_type","meta"}), [{"profile":"claude-desktop","id":"test-a"}])

    def test_direct_profiles_do_not_shadow_a_route_or_make_an_inactive_route_look_live(self):
        self.direct_apps()
        path = self.home / "live-state.json"
        path.write_text(json.dumps({"apps": {"claude": {"mode": "proxy"}, "codex": {"mode": "direct"}}}))
        inactive = self.proxy()
        self.assertEqual(next(p["mode"] for p in inactive["localProxyProfiles"] if p["profile"]=="claude"), "inactive")
        self.http.assert_not_called()
        with closing(sqlite3.connect(self.home / "cc-switch.db")) as db, db:
            db.execute("UPDATE proxy_config SET enabled=1,proxy_enabled=1 WHERE app_type='claude'")
        mixed = self.proxy()
        self.assertEqual(mixed["localProxyStatus"], "ready")
        self.assertEqual(mixed["localProxyModelCount"], 1)
        self.assertEqual([(p["profile"], p["mode"]) for p in mixed["localProxyProfiles"]],
                         [("claude","proxy"), ("codex","direct"), ("dsh","client")])
        self.http.assert_called_once()
        self.assertNotIn("x-api-key", self.http.return_value.request.call_args.kwargs["headers"])

    def test_direct_status_respects_explicit_endpoints_disabled_and_model_only_grants(self):
        from workbench.host_pair import paired_catalogue_view
        self.direct_apps()
        view = self.proxy()
        self.assertTrue(paired_catalogue_view(view, {"*"})["localProxyProfiles"])
        self.assertNotIn("localProxyProfiles", paired_catalogue_view(view, {"demo"}))
        self.assertEqual(self.hub.configure_ccswitch({"enabled":False})["gateway"]["localProxyStatus"], "disabled")
        self.http.assert_not_called()
        self.hub.configure_ccswitch({"enabled":True, "baseUrl":"19001"})
        self.assertEqual(self.proxy()["localProxyStatus"], "ready")
        self.assertEqual(self.http.call_args.args[:2], ("127.0.0.1",19001))
        self.assertNotIn("x-api-key", self.http.return_value.request.call_args.kwargs["headers"])

    def test_client_configs_cannot_become_proxy_routes_or_login_credentials(self):
        from workbench.cc_profiles import PROTOCOLS
        from workbench.host_pair import paired_catalogue_view
        self.direct_apps()
        clients = {"dsh","opencode","openclaw","hermes","pi","mcode","kimi","omp","copilot",
                   "workbuddy","codebuddy","zcode","qoder"}
        with closing(sqlite3.connect(self.home / "cc-switch.db")) as db, db:
            db.executemany("INSERT INTO providers VALUES (?, 'custom', 0, 'private-data')",
                           [(name,) for name in clients - {"dsh"}])
            db.execute("ALTER TABLE providers ADD COLUMN meta")
            db.execute("UPDATE providers SET meta='invalid'")
            meta = {"stackModels":[{"model":v} for v in ["Lab/alpha", "Lab/alpha", "sk-hidden", "a@b.test", "bad id"]],
                    "apiKey":"private-data"}
            db.execute("UPDATE providers SET meta=? WHERE app_type='claude'", (json.dumps(meta),))
        state = self.proxy()
        rows = state["localProxyProfiles"]
        self.assertEqual({p["profile"] for p in rows if p["mode"]=="client"}, clients)
        self.assertFalse(clients.intersection(PROTOCOLS))
        self.assertEqual(state["localModelHints"], [{"profile":"claude", "id":"Lab/alpha"}])
        self.assertNotIn("localModelHints", paired_catalogue_view(state, {"demo"}))
        self.assertEqual(state["models"], [])
        self.http.assert_not_called()

    def test_inactive_proxy_is_distinct_from_uninstalled_and_direct(self):
        self.write_endpoint(18181)
        with closing(sqlite3.connect(self.home / "cc-switch.db")) as db, db:
            db.execute("UPDATE proxy_config SET enabled=0")
        self.assertEqual(self.proxy()["localProxyStatus"], "inactive")
        self.http.assert_not_called()

    def test_no_live_state_uses_binary_and_only_checks_catalogue_once(self):
        self.hub = ProviderHub(credentials_dir=self.hub.credentials_dir)
        cc.detect_cc_switch_binary.return_value = "cc-switch.exe"
        gateway = self.proxy()
        self.assertEqual(gateway["localProxyStatus"], "ready")
        self.assertEqual(gateway["localProxyModels"], [{"id":"demo","label":"demo"}])
        self.assertEqual(gateway["localProxyModelCount"], 1)
        self.assertEqual(gateway["localProxyUrl"], "http://127.0.0.1:15721")
        self.http.assert_called_once()
        self.assertEqual(self.http.return_value.request.call_args.args, ("GET","/v1/models"))

    def test_absent_direct_and_disabled_are_distinct(self):
        self.assertEqual(self.proxy()["localProxyStatus"], "not_found")
        self.hub._save_store([{"id":"other","protocol":"ollama","enabled":True,"models":[{"slug":"a"}]}])
        view = self.hub.configure_ccswitch({"enabled":False})["gateway"]
        self.assertTrue(view["running"])
        self.assertEqual(view["localProxyStatus"], "disabled")
        self.assertFalse(view["localProxyEnabled"])
        self.assertEqual(view["localProxyModels"], [])
        self.http.assert_not_called()

    def test_status_matches_host_bridge_and_checks_only_model_catalogue(self):
        self.hub._save_store([], {"baseUrl":"http://localhost:8000","enabled":True})
        status = self.hub.status()["gateway"]
        self.assertEqual(status["localProxyStatus"], "ready")
        self.assertEqual(status["localProxySource"], "custom")
        self.http.assert_called_once()
        self.assertEqual(self.http.return_value.request.call_args.args, ("GET","/v1/models"))

    def test_catalogue_does_not_publish_sensitive_or_duplicate_fields(self):
        self.hub._save_store([], {"baseUrl":"http://localhost:8000", "apiKey":"test-contract-123"})
        for raw in [b'{"data":[{"id":"one","id":"two","object":"model"}]}',
                    b'{"data":[{"id":" padded ","type":"model"}]}',
                    b'{"data":[{"id":"one","display_name":"test-contract-123","type":"model"}]}']:
            with self.subTest(raw=raw):
                self.reply.read.return_value=raw
                view=self.proxy()
                self.assertEqual(view["localProxyStatus"],"invalid_catalog")
                self.assertNotIn("test-contract-123",json.dumps(view))

    def test_paged_catalogue_preserves_labels_and_encoded_cursor(self):
        self.write_endpoint(18700)
        self.reply.read.side_effect = [
            b'{"data":[{"object":"model","id":"first/a","description":"provider A"}],"has_more":true}',
            b'{"models":[{"type":"model","id":"second","display_name":"B","description":"provider B"}]}',
        ]
        view = self.proxy()
        self.assertEqual(view["localProxyModels"], [{"id":"first/a","label":"first/a"}, {"id":"second","label":"B"}])
        self.assertEqual([m["description"] for m in view["models"]], ["provider A", "provider B"])
        self.assertEqual(self.http.return_value.request.call_args.args, ("GET", "/v1/models?after_id=first%2Fa"))

    def test_explicit_key_removal_and_invalid_key_do_not_update_the_wrong_endpoint(self):
        self.hub.configure_ccswitch({"baseUrl": "65535", "apiKey": "demo-hidden"})
        with self.assertRaises(DomainError):
            self.hub.configure_ccswitch({"baseUrl": "12222", "apiKey": "bad key"})
        self.assertEqual(self.hub.cc_switch_override()["baseUrl"], "http://127.0.0.1:65535")
        self.assertFalse(self.hub.configure_ccswitch({"clearKey": True})["gateway"]["customKeyMasked"])
        self.assertNotIn("x-api-key", self.http.return_value.request.call_args.kwargs["headers"])

    def test_disable_and_reenable_preserve_endpoint_without_sending_while_disabled(self):
        self.hub.configure_ccswitch({"baseUrl":"18999","apiKey":"test-contract-123"})
        self.http.reset_mock()
        disabled=self.hub.configure_ccswitch({"enabled":False})["gateway"]
        self.assertEqual(disabled["localProxyUrl"],"http://127.0.0.1:18999")
        self.http.assert_not_called()
        enabled=self.hub.configure_ccswitch({"enabled":True})["gateway"]
        self.assertEqual(enabled["localProxyStatus"],"ready")
        self.assertEqual(self.http.return_value.request.call_args.kwargs["headers"]["x-api-key"],"test-contract-123")

    def test_sqlite_discovery_is_consistent_across_the_snapshot(self):
        self.hub._save_store([], {"baseUrl":"http://localhost:8000"})
        with patch.object(cc,"resolve_cc_switch_connection",wraps=cc.resolve_cc_switch_connection) as resolve:
            self.proxy()
            resolve.assert_called_once()

    def test_ledger_uses_only_public_columns_and_keeps_valid_limits(self):
        with closing(sqlite3.connect(self.home / "cc-switch.db")) as db:
            db.executescript("""
                CREATE TABLE providers(id, app_type, name, is_current, in_failover_queue,
                    cost_multiplier, limit_daily_usd, limit_monthly_usd, provider_type, settings_config);
                INSERT INTO providers VALUES('a', 'codex', 'Demo', 1, 0, 1, '1.25', 'inf', 'example', 'private-data');
                INSERT INTO providers VALUES('b', 'codex', 'Other', 0, 1, 1, 'invalid', '-12', 'example', 'private-data');
            """)
        view = self.proxy()
        self.assertNotIn("private-data", json.dumps(view))
        providers = {p["id"]: p for p in view["providers"]}
        self.assertEqual(providers["a"]["limitDailyUsd"], 1.25)
        self.assertIsNone(providers["a"]["limitMonthlyUsd"])
        self.assertIsNone(providers["b"]["limitDailyUsd"])
        self.assertIsNone(providers["b"]["limitMonthlyUsd"])
        self.assertEqual(view["today"]["limitUsd"], 1.25)

    def test_bare_port_and_version_suffix_are_valid_and_secrets_do_not_follow_port_changes(self):
        first = self.hub.configure_ccswitch({"baseUrl":"19001","apiKey":"test-secret"})["gateway"]
        self.assertEqual(first["customBaseUrl"], "http://127.0.0.1:19001")
        self.assertNotIn("test-secret", json.dumps(first))
        self.hub.configure_ccswitch({"baseUrl":"localhost:19001/v1/models"})
        self.assertEqual(self.hub.cc_switch_override()["apiKey"],"test-secret")
        self.hub.configure_ccswitch({"baseUrl":"http://127.0.0.1:19002/v1/"})
        self.assertEqual(self.hub.cc_switch_override()["apiKey"],"")
        self.assertNotIn("x-api-key",self.http.return_value.request.call_args.kwargs["headers"])
        self.assertEqual(self.hub.configure_ccswitch({"reset":True})["gateway"]["localProxyStatus"],"not_found")

    def test_invalid_endpoints_never_reach_disk_or_network(self):
        for value in ["https://127.0.0.1:15721","https://proxy.invalid","user:key@127.0.0.1:10",
                      "localhost:99999","127.0.0.1:0","127.0.0.1:bad","localhost:1234/x",
                      "localhost:1234/?token=secret","localhost:1234#token","host.docker.internal:10"]:
            with self.subTest(url=value), self.assertRaises(DomainError):
                self.hub.configure_ccswitch({"baseUrl":value})
        self.assertFalse(self.hub.providers_file.exists())
        self.http.assert_not_called()

    def write_endpoint(self, port, app="claude"):
        with closing(sqlite3.connect(self.home / "cc-switch.db")) as db, db:
            db.execute("CREATE TABLE IF NOT EXISTS proxy_config(app_type,enabled,listen_address,listen_port)")
            db.execute("DELETE FROM proxy_config")
            db.execute("INSERT INTO proxy_config VALUES (?,1,'127.0.0.1',?)", (app,port))

    def test_key_saved_with_auto_discovery_is_bound_to_the_original_endpoint(self):
        self.write_endpoint(18181)
        self.hub.configure_ccswitch({"apiKey": "test-original"})
        def headers():
            return self.http.return_value.request.call_args.kwargs["headers"]

        self.assertEqual(headers()["x-api-key"], "test-original")
        self.write_endpoint(18282)
        view = self.proxy()
        self.assertEqual(view["localProxyUrl"], "http://127.0.0.1:18282")
        self.assertNotIn("x-api-key", headers())
        self.assertFalse(view["customKeyMasked"])
        self.hub.configure_ccswitch({"enabled": False})
        self.hub.configure_ccswitch({"enabled": True})
        self.assertNotIn("x-api-key", headers())
        self.hub.configure_ccswitch({"apiKey": "test-new"})
        self.assertEqual(headers()["x-api-key"], "test-new")

    def test_unbound_key_never_follows_a_discovered_port(self):
        self.write_endpoint(18282)
        self.hub._save_store([], {"apiKey": "legacy-unbound"})
        self.proxy()
        self.assertNotIn("x-api-key", self.http.return_value.request.call_args.kwargs["headers"])
        os.environ["SCIAUTO_CC_SWITCH_KEY"] = "env-fixture"
        self.hub.configure_ccswitch({"reset": True})
        self.assertNotIn("x-api-key", self.http.return_value.request.call_args.kwargs["headers"])
        os.environ["SCIAUTO_CC_SWITCH_URL"] = "localhost:18282"
        self.proxy()
        self.assertEqual(self.http.return_value.request.call_args.kwargs["headers"]["x-api-key"], "env-fixture")

    def test_active_application_uses_its_own_contract_only(self):
        self.write_endpoint(18282, "codex")
        apps = {"claude": {"mode": "proxy", "contract": {"key": "other-app"}},
                "codex": {"mode": "proxy", "stack": {"keys": ["active-contract"]}}}
        (self.home / "live-state.json").write_text(json.dumps({"apps": apps}), encoding="utf-8")
        view = self.proxy()
        self.assertEqual(view["appType"], "codex")
        self.assertEqual(self.http.return_value.request.call_args.kwargs["headers"]["x-api-key"], "active-contract")
        apps.pop("codex")
        (self.home / "live-state.json").write_text(json.dumps({"apps": apps}), encoding="utf-8")
        self.http.reset_mock()
        state = self.proxy()
        self.assertEqual(state["localProxyStatus"], "inactive")
        self.assertFalse(state["localProxyUrl"])
        self.assertEqual([p["mode"] for p in state["localProxyProfiles"]], ["inactive"])
        self.http.assert_not_called()

    def test_picker_ids_match_the_real_gateway_and_paired_catalogues(self):
        from workbench import host_pair, models
        self.enterContext(patch.object(route_policy, "_ADMITTED_CCSWITCH_MODELS", set()))
        selected = "ccs-claude-a6api--claude-opus-5-5[1m]"
        self.reply.read.return_value = json.dumps({"data": [
            {"type": "model", "id": selected, "display_name": "Same name"},
            {"object": "model", "id": "second", "display_name": "Same name"},
        ]}).encode()
        self.write_endpoint(18282)
        view = self.proxy()
        handler = object.__new__(models._GatewayHandler)
        handler.server = SimpleNamespace(provider_hub=self.hub, _use_cc_switch_client=True)
        handler._send_json = MagicMock()
        handler._handle_models()
        status, doc = handler._send_json.call_args.args
        self.assertEqual(status, 200)
        payload = json.dumps(doc).encode()
        catalogue = parse_catalog(payload)
        self.assertEqual([m["id"] for m in view["localProxyModels"]], [m.id for m in catalogue])
        self.assertEqual([m.id for m in catalogue], [selected, "second"])
        pair = object.__new__(host_pair.HostPair)
        pair.allowed = {selected}
        with patch.object(pair, "_response", return_value=BytesIO(payload)):
            self.assertEqual([m["id"] for m in pair.catalog()], [selected])

    def test_use_port_for_active_app_and_do_not_forward_its_key_to_other_endpoints(self):
        (self.home / "live-state.json").write_text(json.dumps({"apps":{"codex":{
            "mode":"proxy","contract":{"key":"fixture-contract"}}}}), encoding="utf-8")
        with closing(sqlite3.connect(self.home/"cc-switch.db")) as db:
            db.executescript("""CREATE TABLE proxy_config(app_type,enabled,listen_address,listen_port);
              INSERT INTO proxy_config VALUES('claude',0,'127.0.0.1',1234),('codex',1,'0.0.0.0',5678);""")
        view = self.proxy()
        self.assertEqual(view["localProxyUrl"],"http://127.0.0.1:5678")
        self.assertNotIn("fixture-contract",json.dumps(view))
        self.assertEqual(self.http.return_value.request.call_args.kwargs["headers"]["x-api-key"],"fixture-contract")
        self.hub.configure_ccswitch({"baseUrl":"127.0.0.1:6789"})
        self.assertNotIn("x-api-key",self.http.return_value.request.call_args.kwargs["headers"])

    def test_container_address_cannot_change_automatically_to_a_remote_service(self):
        os.environ["SCIAUTO_CONTAINER_MODE"]="1"
        view=self.hub.configure_ccswitch({"baseUrl":"127.0.0.1:19999"})["gateway"]
        self.assertEqual(view["localProxyUrl"],"http://host.docker.internal:19999")
        self.assertEqual(self.http.call_args.args[:2],("host.docker.internal",19999))
        self.hub._save_store([],{"baseUrl":"http://private:secret@bad.invalid:5000"})
        view=self.proxy()
        self.assertEqual(view["localProxyStatus"],"invalid_url")
        self.assertNotIn("secret",json.dumps(view))
        self.assertEqual(self.http.call_count,1)

    def test_catalogue_failures_are_actionable_without_echoing_gateway_errors(self):
        self.hub._save_store([],{"baseUrl":"127.0.0.1:18888","enabled":True})
        for code,body,status in [(401,b"secret","auth_required"),(403,b"secret","auth_required"),
                                 (200,b'{"models":[]}',"empty"),(200,b"secret","invalid_catalog"),
                                 (500,b"secret","unreachable")]:
            with self.subTest(code=code):
                self.reply.status=code
                self.reply.read.return_value=body
                view=self.proxy()
                self.assertEqual(view["localProxyStatus"],status)
                self.assertNotIn("secret",json.dumps(view))
        self.http.return_value.request.side_effect=TimeoutError("secret")
        self.assertEqual(self.proxy()["localProxyStatus"],"unreachable")

    def test_paired_host_not_local_proxy_wins_and_respects_allowed_models(self):
        import sys
        self.enterContext(patch.object(sys, "path", [str(Path(__file__).resolve().parents[2] / "frontend"), *sys.path]))
        import local_backend
        pair=MagicMock(allowed={"ok", "hub-direct--allowed"})
        published = [{"id":"ok","label":"Good"},{"id":"hidden","label":"Other"}]
        gateway = {"localProxyStatus":"ready", "localProxyModelCount":2, "localProxyModels":published,
                   "models":published, "modelCount":2, "topModels":[{"model":"hidden"}],
                   "providers":[{"name":"hidden"}]}
        host = {"ok":True, "ccSwitch":gateway, "gateway":gateway,
                "nativeHosts":[{"models":published, "modelCount":2}],
                "customProviders":[{"id":"hidden", "models":[{"slug":"allowed"}]},
                                   {"id":"direct", "baseUrl":"hidden", "modelCount":2,
                                    "models":[{"slug":"allowed"}, {"slug":"hidden"}]}]}
        pair.host_providers_action.return_value=host
        pair.host_providers_status.return_value=host
        lib=MagicMock(endpoint=None,_provider_hub=self.hub,_host_pair=pair)
        writer = MagicMock()
        lib.selected.return_value.__enter__.return_value=(writer,"lease",None)
        lib.lane_reader.return_value.__enter__.return_value=(MagicMock(),"lease",None)
        for op in ("status","status_live"):
            result=local_backend.Library.model_providers_rpc(lib,"p",op,{})
            self.assertEqual(result["hostGateway"]["localProxyModels"],[{"id":"ok","label":"Good"}])
            self.assertEqual(result["hostGateway"]["localProxyModelCount"],1)
            for entry in (result["ccSwitch"], result["hostGateway"], result["nativeHosts"][0]):
                self.assertEqual(entry["modelCount"], 1)
                self.assertEqual([m["id"] for m in entry["models"]], ["ok"])
            self.assertEqual(result["hostCustomProviders"], [
                {"id": "direct", "models": [{"slug":"allowed"}], "modelCount":1}
            ])
            self.assertNotIn("hidden", json.dumps(result))
            self.assertEqual(result["gateway"]["modelCount"], 0)
            self.assertTrue(result["hostPairReadOnly"])
        pair.host_providers_action.reset_mock()
        with self.assertRaises(DomainError) as denied:
            local_backend.Library.model_providers_rpc(lib, "p", "configure_ccswitch", {})
        self.assertEqual(denied.exception.http_status, 403)
        pair.host_providers_action.assert_not_called()
        pair.allowed = {"*"}
        writer.check.assert_called_once_with("lease", "write")
        writer.check.side_effect = PermissionError("revoked")
        with self.assertRaises(PermissionError):
            local_backend.Library.model_providers_rpc(lib, "p", "configure_ccswitch", {})
        pair.host_providers_action.assert_not_called()
        writer.check.side_effect = None
        updated = local_backend.Library.model_providers_rpc(lib, "p", "configure_ccswitch", {})
        self.assertEqual(updated["gateway"]["modelCount"], 2)
        self.assertFalse(updated["hostPairReadOnly"])
        pair.host_providers_action.assert_called_once_with("configure_ccswitch", {})
        result = local_backend.Library.model_providers_rpc(lib, "p", "status", {})
        self.assertEqual(result["hostGateway"]["modelCount"], 2)
        self.assertEqual(result["hostCustomProviders"], host["customProviders"])
        pair.host_providers_status.return_value = {"ok": True, "gateway": gateway}
        result = local_backend.Library.model_providers_rpc(lib, "p", "status", {})
        self.assertTrue(result["hostPairActive"])
        pair.host_providers_status.return_value = {"ok": False, "error": "private-error"}
        result = local_backend.Library.model_providers_rpc(lib, "p", "status", {})
        self.assertFalse(result["hostPairActive"])
        self.assertIn("hostPairNotice", result)
        self.assertNotIn("private-error", json.dumps(result))
        self.http.assert_not_called()

    def test_catalogue_only_pair_is_connected_unless_the_catalogue_fails(self):
        import sys
        self.enterContext(patch.object(sys, "path", [str(Path(__file__).resolve().parents[2] / "frontend"), *sys.path]))
        import local_backend
        pair = MagicMock(allowed={"ok"})
        pair.host_providers_status.side_effect = pair.host_providers_action.side_effect = PermissionError()
        pair.catalog.return_value = [{"id":"ok","display_name":"Good"}, {"id":"hidden","display_name":"Other"}]
        lib = MagicMock(endpoint=None, _provider_hub=self.hub, _host_pair=pair)
        for op in ("status", "status_live"):
            status = local_backend.Library.model_providers_rpc(lib, "", op, {})
            self.assertTrue(status["hostPairActive"])
            self.assertTrue(status["hostPairReadOnly"])
            self.assertTrue(status["hostGateway"]["catalogOnly"])
            self.assertEqual(status["hostGateway"]["models"], [{"id":"ok", "label":"Good"}])
            self.assertNotIn("hidden", json.dumps(status))
        pair.catalog.return_value = []
        status = local_backend.Library.model_providers_rpc(lib, "default", "status", {})
        self.assertTrue(status["hostPairActive"])
        self.assertEqual(status["hostGateway"]["modelCount"], 0)
        lib.lane_reader.assert_not_called()
        lib.selected.assert_not_called()
        pair.catalog.side_effect = PermissionError("expired host grant")
        status = local_backend.Library.model_providers_rpc(lib, "", "status_live", {})
        self.assertFalse(status["hostPairActive"])
        self.assertNotIn("expired host grant", json.dumps(status))
        self.http.assert_not_called()

    def test_read_only_client_skips_host_management_requests(self):
        from workbench import host_pair
        pair = object.__new__(host_pair.HostPair)
        pair.allowed, pair.expires, pair.port, pair.ctx = {"ok"}, 2**40, 1234, None
        with patch.object(host_pair, "HTTPSConnection", side_effect=PermissionError()) as connection:
            with self.assertRaises(PermissionError):
                pair.host_providers_status()
            with self.assertRaises(PermissionError):
                pair.host_providers_action("configure_ccswitch", {"baseUrl": "1234"})
            connection.assert_not_called()

    def test_only_granted_models_cross_old_and_new_quota_boundaries(self):
        import sys
        self.enterContext(patch.object(sys, "path", [str(Path(__file__).resolve().parents[2] / "frontend"), *sys.path]))
        import local_lab_rpc
        from workbench import host_pair
        raw = {"configured":True,"localProxyStatus":"ready", "customKeyMasked":"hidden",
               "models":[{"id":"ok","label":"Good","providerId":"hidden"},{"id":"hidden"}],
               "localProxyModels":[{"id":"ok"},{"id":"hidden"}],"today":{"costUsd":998},
               "providers":[{"id":"hidden"}],"byModel":[{"id":"hidden"}],
               "quotaTiers":[{"name":"codex","utilizationPct":99}]}
        def check(snapshot):
            self.assertNotIn("hidden", json.dumps(snapshot))
            self.assertEqual(snapshot["modelCount"], 1)
            self.assertEqual(snapshot["localProxyModels"], [{"id":"ok"}])
            for key in ("today", "quotaTiers", "providers", "configured"):
                self.assertNotIn(key, snapshot)

        handler = object.__new__(host_pair._PairHandler)
        handler.server = SimpleNamespace(allowed={"ok"}, provider_hub=None)
        handler.path = "/v1/cc-switch-status"
        handler.inbound = MagicMock()
        handler._authorized = MagicMock(return_value=True)
        handler._send_json_bytes = MagicMock()
        with patch.object(cc, "read_traffic_and_quota_snapshot", return_value=raw):
            handler.do_GET()
        check(handler._send_json_bytes.call_args.args[1]["ccSwitch"])
        pair = object.__new__(host_pair.HostPair)
        pair.allowed = {"ok"}
        legacy = json.dumps({"ok": True, "ccSwitch": raw}).encode()
        pair._response = MagicMock(side_effect=lambda *a, **kw: BytesIO(legacy))
        check(pair.cc_switch_status()["ccSwitch"])
        lib = SimpleNamespace(endpoint=None, _provider_hub=self.hub, _host_pair=pair)
        quota = local_lab_rpc.quota_payload(lib)
        check(quota["gateway"])
        self.assertEqual(quota["observationScope"], "local-process-egress")
        with patch.object(pair, "cc_switch_status", return_value={"ccSwitch": raw}):
            check(local_lab_rpc.quota_payload(lib)["gateway"])
        pair.allowed = {"*"}
        self.assertEqual(local_lab_rpc.quota_payload(lib)["gateway"], raw)
        pair._response.side_effect = PermissionError()
        with patch.object(self.hub, "cc_switch_status", return_value=raw) as local:
            self.assertEqual(local_lab_rpc.quota_payload(lib)["gateway"], {})
            local.assert_not_called()
