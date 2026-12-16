"""Opt-in Antigravity catalogue tests, exclusively synthetic files and bindings."""
from dataclasses import replace
import json
import os
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from workbench import cc_agy, cc_routes, cc_switch_client as cc


class AntigravityProjection(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.path = Path(tmp.name).resolve() / "config.json"
        self.conn = cc._connection_for_app("agy", 15721, {
            "mode": "proxy", "stack": {"enabled": True, "members": ["lab-provider"],
                                         "keys": {"lab": "lab-provider", "old": "gone"}}})
        self.gateway = {"enabled": True, "wireProtocol": "openai", "url": "http://127.0.0.1:15721/agy",
                        "apiKey": "SYNTHETIC-PRIVATE"}
        self.rows = [{"modelId": "ccs-lab--research/v2", "displayName": "论文",
                      "description": "SYNTHETIC-PRIVATE"}]
        self.enterContext(patch.dict(os.environ, {"SCIAUTO_AGY_CONFIG": str(self.path)}))
        self.enterContext(patch("socket.socket", side_effect=AssertionError("No network")))

    def save(self):
        self.path.write_text(json.dumps({"gateway": self.gateway, "models": {"list": self.rows},
                                        "tokens": ["SYNTHETIC-PRIVATE"]}), encoding="utf-8")
        if os.name == "posix":
            self.path.chmod(0o600)

    def invalid(self, conn=None):
        with self.assertRaisesRegex(ValueError, "^Antigravity 聚合目录无效$"):
            cc_agy.projection(conn or self.conn)

    def test_disabled_and_detached_never_open_a_file(self):
        with patch.object(cc_agy, "_read", side_effect=AssertionError("Unexpected read")):
            for override in ({"stack_enabled": False}, {"mode": "direct"}, {"host": "host.docker.internal"},
                             {"host": "192.0.2.1"}, {"port": 0}):
                self.invalid(replace(self.conn, **override))
            self.assertIsNone(cc_agy.projection(replace(self.conn, app_type="codex")))
            del os.environ["SCIAUTO_AGY_CONFIG"]
            self.assertIsNone(cc_agy.projection(self.conn))

    def test_live_bound_minimum_metadata_and_empty(self):
        self.rows.extend([{"modelId": "normal"}, {"modelId": "x", "hidden": True},
                          {"modelId": "y", "visibility": "hidden"}, {"modelId": "z", "visible": False}])
        self.save()
        protocol, body = cc_agy.projection(self.conn)
        self.assertEqual(protocol, "openai")
        self.assertEqual(json.loads(body), {"data": [{"id": "ccs-lab--research/v2", "display_name": "论文"},
                                                     {"id": "normal"}]})
        self.rows.clear()
        self.save()
        self.assertEqual(json.loads(cc_agy.projection(self.conn)[1]), {"data": []})
        self.gateway["wireProtocol"] = "genai"
        self.save()
        self.assertEqual(cc_agy.projection(self.conn), ("genai", None))

    def test_invalid_gateway_or_ambiguous_model_is_never_reused(self):
        for change in ({"enabled": 1}, {"wireProtocol": "unknown"}, {"wireProtocol": None}):
            with patch.dict(self.gateway, change):
                self.save()
                self.invalid()
        url = self.gateway["url"]
        for value in (url + "/", url + "?token=SYNTHETIC-PRIVATE", url + "#", url.replace("15721", "1234"),
                      url.replace("127.0.0.1", "example.invalid@127.0.0.1"), url.replace("agy", "agy/v1")):
            with patch.dict(self.gateway, url=value):
                self.save()
                self.invalid()
        for item in (self.rows[0], None, {"modelId": "ccs-old--foo"}, {"modelId": "models/ccs-old--foo"},
                     {"modelId": "ccs-unknown"}, {"modelId": "bad\n"}, {"modelId": "x" * 513}):
            self.rows.append(item)
            self.save()
            self.invalid()
            self.rows.pop()

    def test_dispatch_catalogue_cannot_probe_another_wire(self):
        self.save()
        with patch.object(cc, "_http_get_models_page", return_value=b'{"models":[]}') as fetch:
            status, routes = cc_routes._channel(self.conn, 1, set())
            self.assertEqual(status, "ready")
            self.assertEqual([(r.protocol, r.upstream) for r in routes], [("chat", "ccs-lab--research/v2")])
            self.rows.clear()
            self.save()
            self.assertEqual(cc_routes._channel(self.conn, 1, set()), ("empty", []))
            self.gateway["wireProtocol"] = "invalid"
            self.save()
            self.assertEqual(cc_routes._channel(self.conn, 1, set()), ("invalid_catalog", []))
            fetch.assert_not_called()
            self.gateway["wireProtocol"] = "genai"
            self.save()
            self.assertEqual(cc_routes._channel(self.conn, 1, set()), ("empty", []))
            fetch.assert_called_once()
            self.assertEqual(fetch.call_args.args[1], "/agy/v1beta/models")

    def test_unbound_members_and_malformed_json(self):
        self.save()
        self.invalid(replace(self.conn, stack_members=()))
        self.invalid(replace(self.conn, member_revisions=()))
        self.path.write_bytes(b'{"n":NaN,' + self.path.read_bytes()[1:])
        self.invalid()

    def test_only_single_explicit_local_regular_file(self):
        self.invalid()
        self.save()
        for other in ("config.json", str(self.path) + os.pathsep + str(self.path),
                      str(self.path.parent / ".." / self.path.parent.name / self.path.name),
                      "//example.invalid/share/config.json", str(self.path.with_name("other.json"))):
            with patch.dict(os.environ, SCIAUTO_AGY_CONFIG=other):
                self.invalid()
        for bad in (b'{"gateway":{},' + self.path.read_bytes()[1:], b"{}{}", b"{}", b"\xff",
                    self.path.read_bytes() + b" " * 2_097_152):
            self.path.write_bytes(bad)
            self.invalid()
        self.save()
        os.link(self.path, self.path.with_name("duplicate.json"))
        self.invalid()

    @unittest.skipIf(os.name == "nt", "POSIX special files")
    def test_refuse_symlinks_and_pipes(self):
        self.save()
        for kind in ("link", "pipe"):
            other = self.path.parent / kind / "config.json"
            other.parent.mkdir()
            if kind == "link":
                other.symlink_to(self.path)
            else:
                os.mkfifo(other)
            with patch.dict(os.environ, SCIAUTO_AGY_CONFIG=str(other)):
                self.invalid()
