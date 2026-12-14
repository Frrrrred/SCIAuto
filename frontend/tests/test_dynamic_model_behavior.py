import io
import json
import tempfile
import time
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

from sciauto.catalog import parse_catalog
from workbench import host_pair, model_catalog, models, telemetry, turns


class Models(unittest.TestCase):
    def test_default_and_explicit(self):
        model = SimpleNamespace(id="ccs-custom--new-native")
        opts = models.default_turn_options(model.id)
        self.assertEqual(models.validate_turn_options(model.id, opts)["effort"], "default")
        with self.assertRaises(ValueError):
            models.validate_turn_options(model.id, dict(opts, effort="high"))
        known = SimpleNamespace(id="ccs-claude-openai--gpt-6.2-sol")
        body = models.message_body(known, [])
        turns.configure(body, {"mode": "quick", "effort": "default"})
        self.assertNotIn("output_config", body)
        self.assertNotIn("thinking", body)

    def test_window_and_bom(self):
        for label in ("128,000", "10,000,000"):
            item = {"type": "model", "id": "native", "display_name": "Native", "description": label + " tokens"}
            rows = host_pair._rows(parse_catalog(json.dumps({"data": [item]}).encode()), {"native"})
            self.assertEqual(parse_catalog(json.dumps({"data": rows}).encode())[0].window_label, label.replace(",", ""))
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / ".sciauto").mkdir()
            path = root / ".sciauto/routing.json"
            cfg = json.dumps({"phases": {"newphase": {"prefer": ["native"]}}})
            for enc in ("utf-8", "utf-8-sig"):
                path.write_bytes(cfg.encode(enc))
                self.assertEqual(model_catalog.load_project_routing_policy(root)["newphase"]["prefer"], ("native",))
            path.write_bytes(b"{bad")
            with self.assertRaisesRegex(ValueError, "路由配置"):
                model_catalog.load_project_routing_policy(root)

    def test_paired_usage(self):
        telemetry.reset_all()
        self.addCleanup(telemetry.reset_all)
        agy = "agy-claude--claude-opus-5-5"
        gem = "agy-gemini--gemini-4-carbon-high"
        pair = object.__new__(host_pair.HostPair)
        pair.pin = "b" * 64
        pair.expires = int(time.time()) + 120
        pair.catalog = lambda: [{"id": agy}, {"id": gem}]

        def send(model, frames, label):
            raw = b"".join(frames)
            reply = io.BytesIO(raw)
            reply.headers = {"X-SCIAuto-Round": label}
            parts = []
            with patch.object(pair, "_response", return_value=reply):
                pair.messages({"model": model}, SimpleNamespace(sendall=parts.append))
            self.assertEqual(b"".join(parts).split(b"\r\n\r\n", 1)[1], raw)

        a = models.build_agy_sse_frames("claude-opus-5-5", "ok", input_tokens=70000, output_tokens=20)
        g = models.build_agy_sse_frames("gemini-4-carbon-high", "ok", input_tokens=10, output_tokens=4)
        send(agy, a, "1" * 32)
        send(agy, a, "1" * 32)
        send(agy, a[:-1], "2" * 32)
        send(agy, a + [a[-1]], "2" * 32)
        p = telemetry.quota_ledger_snapshot()["pools"]
        self.assertEqual((p["agy_claude"]["rounds"], p["agy_claude"]["usedTokens"]), (1, 70020))
        send(agy, a, "2" * 32)
        send(gem, g, "1" * 32)
        snapshot = telemetry.quota_ledger_snapshot()
        p = snapshot["pools"]
        self.assertEqual((p["agy_claude"]["rounds"], p["agy_claude"]["usedTokens"], p["agy_gemini"]["usedTokens"]), (2, 140040, 14))
        self.assertTrue(telemetry.balance_eligible(gem, "agy-gemini--"))
        self.assertFalse(telemetry.balance_eligible(gem.replace("gemini-4", "gemini-5"), "agy-gemini--"))
