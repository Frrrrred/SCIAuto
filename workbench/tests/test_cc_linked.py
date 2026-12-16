"""Aggregation signals, catalogue repair and revocation on the real loopback gateway."""
from contextlib import closing
import json
import unittest
import sqlite3
from unittest.mock import patch

from sciauto.contracts import DomainError
from workbench.tests import test_cc_published_channels as fixture


class AggregateOnly(fixture.AggregationFixture):
    def setUp(self):
        super().setUp()
        self.apps = {app: {"mode":"proxy", "stack":{"enabled":True, "members":[app+"-provider"]}}
                     for app in ("claude", "codex")}
        self.save()
        self.claude = "ccs-claude-lab--study[1m]"
        self.codex = "ccs-orbit/Lab-B/next:free"
        self.proxy.catalogues["claude"] = {"data":[{"id":self.claude}], "has_more":False}

    def test_direct_and_regular_route_do_not_probe_or_accept_stale_config(self):
        self.apps["claude"]["mode"] = "direct"  # CC Switch retains stack on exit
        self.apps["codex"]["stack"]["enabled"] = False
        self.save()
        for address in ("", str(self.proxy.server_port), "12345"):
            with self.subTest(address=address), patch("workbench.cc_switch_client._http_get_models_page") as get:
                self.hub._save_store([], {"baseUrl":address, "manualModels":[{"profile":"codex",
                    "protocol":"responses","id":"obsolete"}]})
                view = self.hub.gateway_status()
                self.assertEqual(view["localProxyStatus"], "aggregation_required")
                self.assertFalse(view["localProxyModels"])
                self.assertNotIn("obsolete", json.dumps(view))
                self.assertFalse(self.choices())
                get.assert_not_called()

    def test_legacy_manual_settings_cannot_reintroduce_unpublished_models(self):
        with self.assertRaises(DomainError):
            self.hub.configure_ccswitch({"manualModels":[{"profile":"codex","protocol":"responses","id":"guess"}]})
        self.assertFalse(self.proxy.reads)

    def test_large_codex_catalogue_is_compacted_before_shared_gateway_and_dispatch(self):
        self.proxy.catalogues["codex"]["models"][0]["base_instructions"] = "x" * 1100000
        view = self.hub.gateway_status()
        expected = [self.claude, "ccs-via-responses--"+self.codex]
        self.assertEqual([r["id"] for r in view["localProxyModels"]], expected)
        self.assertNotIn("xxxxxxxxxx", json.dumps(view))
        self.assertEqual(view["stackMemberCount"], 2)
        items = self.choices()
        self.assertEqual([m.id for m in items], expected)
        self.assertEqual(self.send(items[1])[1]["model"], self.codex)

    def test_bad_labels_blank_ids_and_exact_repeats_do_not_erase_valid_rows(self):
        self.proxy.catalogues["claude"]["data"] += [
            {"id":self.claude}, {"id":" "}, {"id":"ccs-claude-two--b","display_name":None},
            {"id":"ccs-claude-third--c", "display_name":"line\nbreak"}]
        view = self.hub.gateway_status()
        self.assertEqual([r["label"] for r in view["localProxyModels"][:3]],
                         [self.claude,"ccs-claude-two--b","ccs-claude-third--c"])
        self.assertTrue(view["localProxyIssues"])
        self.assertEqual(self.send(self.choices()[0])[1]["model"], self.claude)

    def test_global_listener_without_per_app_enabled_rows(self):
        self.apps["claude"]["mode"] = "direct"
        self.save()
        with closing(sqlite3.connect(self.home/"cc-switch.db")) as db, db:
            db.execute("ALTER TABLE proxy_config ADD COLUMN proxy_enabled DEFAULT 1")
            db.execute("UPDATE proxy_config SET enabled=0")
        view = self.hub.gateway_status()
        self.assertEqual([r["id"] for r in view["localProxyModels"]], ["ccs-via-responses--"+self.codex])
        self.assertEqual([r[0] for r in self.proxy.reads], ["codex"])

    def test_mixed_route_rechecks_stack_before_any_post(self):
        self.apps["claude"]["stack"]["enabled"] = "false"
        self.save()
        selected, = self.choices()
        self.assertEqual(selected.id, "ccs-via-responses--"+self.codex)
        self.apps["codex"]["stack"]["enabled"] = False
        self.save()
        with self.assertRaises((ValueError,PermissionError)):
            self.send(selected)
        self.assertFalse(self.proxy.sent)

    def test_no_host_files_require_stack_ids_per_application(self):
        home = self.home / "isolated"
        from workbench.provider_hub import ProviderHub
        hub = ProviderHub(cc_home=home, credentials_dir=home / "creds")
        self.proxy.no_listing = {"agy", "claude-desktop"}
        self.proxy.catalogues["claude"] = {"data":[{"id":"plain-only"}],"has_more":False}
        view = hub.configure_ccswitch({"baseUrl":str(self.proxy.server_port)})["gateway"]
        self.assertEqual([r["id"] for r in view["localProxyModels"]], ["ccs-via-responses--"+self.codex])
        self.assertTrue(view["stackEnabled"])
        self.proxy.catalogues["codex"] = {"models":[{"slug":"regular"}]}
        self.assertEqual(hub.gateway_status()["localProxyStatus"], "aggregation_required")

    def test_contradictory_protocols_cannot_take_over_an_aggregate_id(self):
        self.proxy.catalogues["codex"]["models"].extend([
            {"slug":"ccs-demo/same","wire_api":"chat"},
            {"slug":"ccs-demo/same","wire_api":"responses"},
        ])
        view = self.hub.gateway_status()
        self.assertNotIn("ccs-demo/same", json.dumps(view))
        self.assertTrue(view["localProxyIssues"])
        self.assertEqual(view["localProxyModelCount"], 2)

    def test_bad_metadata_does_not_fall_back_to_a_listener(self):
        (self.home/"live-state.json").write_bytes(b'{')
        self.assertEqual(self.hub.gateway_status()["localProxyStatus"], "aggregation_required")
        self.assertFalse(self.choices())
        self.assertFalse(self.proxy.reads)

    def test_empty_official_codex_and_orphaned_members_report_the_cause_not_cached_choices(self):
        from workbench.host_pair import paired_catalogue_view
        self.apps = {"codex":{"mode":"proxy","proxy_route":"current-official",
                             "stack":{"enabled":True,"members":["old-alpha","old-beta"]}}}
        self.save()
        self.proxy.catalogues["codex"] = {"models":[]}
        with closing(sqlite3.connect(self.home/"cc-switch.db")) as db, db:
            db.execute("CREATE TABLE providers (id,app_type,category,settings_config)")
            db.executemany("INSERT INTO providers VALUES (?,?,?,?)",[
                ("current-official","codex","official","private-never-show"),
                ("old-alpha","claude","custom","private-never-show")])
        cache = self.home / "codex-official-models.json"
        cache.write_text(json.dumps({"private-account":{"models":[{"slug":"cached-only"}]}}))
        view = self.hub.gateway_status()
        self.assertEqual(view["localProxyStatus"],"empty")
        reason = " ".join(view["localProxyIssues"])
        self.assertIn("Codex",reason)
        self.assertIn("2 个",reason)
        self.assertIn("官方",reason)
        self.assertIn("重新添加",reason)
        self.assertNotRegex(json.dumps(view),"private-|old-alpha|old-beta|current-official|cached-only")
        self.assertFalse(self.choices())
        self.assertFalse(self.proxy.sent)
        self.assertEqual(paired_catalogue_view(view, {"*"})["localProxyIssues"], view["localProxyIssues"])
        self.assertNotIn("localProxyIssues", paired_catalogue_view(view, {"allowed-only"}))
        with closing(sqlite3.connect(self.home/"cc-switch.db")) as db, db:
            db.execute("INSERT INTO providers VALUES ('old-alpha','codex','custom','private-never-show')")
        self.proxy.catalogues["codex"] = {"models":[{"slug":self.codex}]}
        restored = self.hub.gateway_status()
        self.assertEqual(restored["localProxyStatus"], "ready")
        self.assertFalse(restored["localProxyIssues"])
        self.assertEqual(self.send(self.choices()[0])[1]["model"],self.codex)

    def test_active_member_with_empty_catalog_is_not_misreported_as_deleted(self):
        self.apps = {"codex":{"mode":"proxy","proxy_route":"default",
                             "stack":{"enabled":True,"members":["existing"]}}}
        self.save()
        with closing(sqlite3.connect(self.home/"cc-switch.db")) as db, db:
            db.execute("CREATE TABLE providers (id,app_type,category)")
            db.execute("INSERT INTO providers VALUES ('existing','codex','custom')")
        self.proxy.catalogues["codex"] = {"models":[]}
        view = self.hub.gateway_status()
        self.assertEqual(view["localProxyStatus"],"empty")
        self.assertIn("发布"," ".join(view["localProxyIssues"]))
        self.assertNotRegex(str(view["localProxyIssues"]),"官方|重新添加")
        self.assertFalse(self.proxy.sent)

    def test_bom_live_state_preserves_enabled_aggregation(self):
        path = self.home/"live-state.json"
        path.write_text(json.dumps({"apps":self.apps}), encoding="utf-8-sig")
        self.assertEqual(self.hub.gateway_status()["localProxyModelCount"],2)
