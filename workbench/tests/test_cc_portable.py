"""Different host layouts, real loopback catalogues, no user credentials."""
from contextlib import closing
import json
import os
import sqlite3
from pathlib import Path
from unittest import TestCase
from unittest.mock import patch

from workbench import cc_switch_client as cc
from workbench.tests.test_cc_published_channels import AggregationFixture


class InstallLocations(TestCase):
    def test_fallback_paths_belong_to_the_current_profile(self):
        profile = Path.home().resolve()
        with patch.dict(os.environ, {"LOCALAPPDATA": str(profile / "Apps"),
                                     "ProgramFiles": str(profile / "Software")}, clear=True):
            self.assertEqual(list(cc._windows_install_candidates()), [
                profile / "Apps/Programs/CC Switch/cc-switch.exe",
                profile / "Software/CC Switch/cc-switch.exe",
            ])


class PortableDiscovery(AggregationFixture):
    def detached(self, **settings):
        self.hub._cc_home = self.home / "no-shared-files"
        return self.hub.configure_ccswitch({"baseUrl": str(self.proxy.server_port), **settings})["gateway"]

    def test_no_metadata_single_antigravity_uses_its_own_protocol_and_port(self):
        self.proxy.no_listing = {"claude", "codex", "claude-desktop"}
        view = self.detached()
        self.assertEqual(view["localProxyModelCount"], 1)
        self.assertIn({"id":"agy", "label":"Antigravity"}, view["localProxyProfiles"])
        self.assertEqual(view["localProxyDefaultPort"], cc.DEFAULT_CC_SWITCH_PORT)
        model, = self.choices()
        self.proxy.reads.clear()
        self.assertEqual(self.send(model)[0], "/agy/v1beta/models/ccs-lab--custom:streamGenerateContent?alt=sse")
        self.assertEqual({p for _, p, _ in self.proxy.reads}, {"/agy/v1beta/models"})
        self.assertEqual(len(self.proxy.sent), 1)

    def test_detached_desktop_and_codex_are_not_suppressed_by_empty_messages(self):
        self.proxy.catalogues["claude"] = {"data":[]}
        self.proxy.catalogues["agy"] = {"models":[]}
        view = self.detached(apiKey="codex-only", apiKeyProfile="codex")
        self.assertEqual(view["localProxyModelCount"], 2)
        for app, _, headers in self.proxy.reads:
            self.assertEqual("codex-only" in str(headers), app == "codex")
        desktop = next(m for m in self.choices() if "desktop" in m.id)
        self.assertEqual(self.send(desktop)[0], "/claude-desktop/v1/messages")

    def test_same_list_echoed_under_unrelated_paths_does_not_create_fake_routes(self):
        echo = {"data":[{"id":"ccs-claude-lab--team/model"}, {"id":"unrelated"}]}
        for key in ("claude", "codex", "agy", "agy-chat", "claude-desktop"):
            self.proxy.catalogues[key] = echo
        view = self.detached()
        self.assertEqual([m["id"] for m in view["localProxyModels"]], ["ccs-claude-lab--team/model"])

    def test_real_state_with_only_one_global_listener_row(self):
        self.apps = {"agy": self.apps["agy"], "codex": self.apps["codex"]}
        self.save()
        with closing(sqlite3.connect(self.home/"cc-switch.db")) as db, db:
            db.execute("DELETE FROM proxy_config WHERE app_type != 'codex'")
            db.execute("ALTER TABLE proxy_config ADD COLUMN proxy_enabled INTEGER DEFAULT 1")
            db.execute("UPDATE proxy_config SET enabled=0")
        self.assertEqual(len(self.choices()), 2)
        self.assertEqual({app for app, _, _ in self.proxy.reads}, {"agy", "codex"})

    def test_health_fallback_is_application_scoped(self):
        conn = cc.CCSwitchConnection("127.0.0.1", 23333, "sample", app_type="agy")
        with patch.object(cc.http.client, "HTTPConnection") as client:
            response = client.return_value.getresponse.return_value
            response.status = 404
            response.read.return_value = b""
            self.assertFalse(cc.probe_health(conn))
        for call in client.return_value.request.call_args_list:
            self.assertNotIn("sample", str(call))

    def test_openai_antigravity_published_list_binds_the_exact_member_and_stops_after_change(self):
        self.apps = {"agy":{"mode":"proxy","stack":{"enabled":True, "members":["a"], "keys":{"lab":"a"}}}}
        self.save()
        path = self.home / "config.json"
        mid = "ccs-lab--nimbus/variant@effort-high"
        config = {"gateway":{"url":f"http://127.0.0.1:{self.proxy.server_port}/agy","enabled":True,
                             "wireProtocol":"openai", "apiKey":"not-a-proxy-credential"},
                  "models":{"list":[{"modelId":mid}]}}
        path.write_text(json.dumps(config), "utf8")
        path.chmod(0o600)
        with patch.dict(os.environ, SCIAUTO_AGY_CONFIG=str(path)):
            model, = self.choices()
            endpoint, body, headers = self.send(model)
            self.assertEqual((endpoint,body["model"]), ("/agy/v1/chat/completions",mid))
            self.assertNotIn("not-a-proxy-credential", str(headers))
            self.apps["agy"]["stack"]["members"] = []
            self.save()
            self.assertFalse(self.choices())
            with self.assertRaises((ValueError, PermissionError)):
                self.send(model)
            self.assertEqual(len(self.proxy.sent),1)
            self.assertFalse(self.proxy.reads)

    def test_explicit_port_never_rebinds_an_auto_detected_key(self):
        self.apps = {"codex": self.apps["codex"]}
        self.save()
        with closing(sqlite3.connect(self.home/"cc-switch.db")) as db, db:
            db.execute("UPDATE proxy_config SET listen_port=?", (self.proxy.server_port % 65534 + 1,))
        view = self.hub.configure_ccswitch({"baseUrl":str(self.proxy.server_port)})["gateway"]
        self.assertIn("agy", {c["profile"] for c in view["localProxyChannels"]})
        self.assertTrue(all("local-auth" not in str(h) for _, _, h in self.proxy.reads))
