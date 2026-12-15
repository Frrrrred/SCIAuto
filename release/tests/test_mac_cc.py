"""Portable checks of the Mac installation's isolated CC Switch scenario."""
import json
import os
from pathlib import Path
import socket
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from release.tests import mac_cc


class MacSwitchSmoke(unittest.TestCase):
    def test_real_gateway_mock_proxy_uses_an_isolated_profile(self):
        with TemporaryDirectory() as directory, patch.dict(os.environ, SCIAUTO_CC_SWITCH_URL="127.0.0.1:1"):
            home = Path(directory).resolve()
            existing = home / ".cc-switch"
            existing.mkdir()
            (existing / "live-state.json").write_text("untouched")
            mac_cc.verify(home)
            result = json.loads((home / "cc-switch-test.json").read_bytes())
            self.assertIs(result["mock"], True)
            self.assertEqual(result["externalRequests"], 0)
            self.assertEqual(result["protocols"], ["chat", "gemini", "messages", "responses"])
            self.assertEqual(result["aggregateApps"], ["agy", "claude", "claude-desktop", "codex"])
            self.assertEqual(result["syncedModels"], 4)
            for name in ("bundleDiscovery", "autoDiscovery", "streamed", "restored", "noReplay"):
                self.assertIs(result[name], True, name)
            self.assertNotIn("local-auth", json.dumps(result))
            self.assertEqual((existing / "live-state.json").read_text(), "untouched")
            self.assertEqual(os.environ["SCIAUTO_CC_SWITCH_URL"], "127.0.0.1:1")
            self.assertEqual({p.name for p in home.iterdir()}, {".cc-switch", "cc-switch-test.json"})

    def test_fixture_refuses_non_fixture_addresses_before_dns_or_connect(self):
        with self.assertRaisesRegex(RuntimeError, "Unexpected endpoint"):
            with mac_cc.isolated_network({1234}):
                socket.getaddrinfo("external.invalid", 1234)
        with self.assertRaisesRegex(RuntimeError, "Unexpected endpoint"):
            with mac_cc.isolated_network({1234}), socket.socket() as sock:
                sock.connect(("127.0.0.1", 1235))
