"""TDD tests for v13 Stage 1: Self-contained multi-protocol gateway, native SQLite budget ledger, and de-branding."""
from __future__ import annotations

from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
import os
from pathlib import Path
import socket
import tempfile
import threading
import unittest
from unittest.mock import patch

from sciauto.contracts import DomainError
from workbench import provider_hub, telemetry


class _MockUpstreamHandler(BaseHTTPRequestHandler):
    def log_message(self, fmt, *args):
        return

    def do_GET(self):
        if self.path == "/v1/models":
            # Anthropic or OpenAI compatible models endpoint
            payload = {
                "object": "list",
                "data": [
                    {"id": "claude-sonnet-4-5", "display_name": "Claude Sonnet 4.5", "context_window": 200000},
                ],
                "has_more": False,
            }
            raw = json.dumps(payload).encode("utf-8")
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(raw)))
            self.end_headers()
            self.wfile.write(raw)
            return
        if self.path.startswith("/v1beta/models"):
            assert "key=" not in self.path, "Gemini API key must be in header, not URL query!"
            assert self.headers.get("x-goog-api-key") == "AIzaSyTestGeminiKey123456"
            payload = {
                "models": [
                    {
                        "name": "models/gemini-2.5-pro",
                        "displayName": "Gemini 2.5 Pro",
                        "inputTokenLimit": 1048576,
                        "supportedGenerationMethods": ["generateContent", "countTokens"],
                    }
                ]
            }
            raw = json.dumps(payload).encode("utf-8")
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(raw)))
            self.end_headers()
            self.wfile.write(raw)
            return
        self.send_error(404)

    def do_POST(self):
        length = int(self.headers.get("Content-Length") or 0)
        _body = json.loads(self.rfile.read(length).decode("utf-8") or "{}")
        if self.path == "/v1/messages":
            assert self.headers.get("x-api-key") in ("sk-ant-test1234567890", "sk-ant-backup1234567890")
            is_backup = self.headers.get("x-api-key") == "sk-ant-backup1234567890"
            txt = "Backup reply OK" if is_backup else "Standalone Anthropic OK"
            events = [
                ("message_start", {"type": "message_start", "message": {"id": "msg_1", "type": "message", "role": "assistant", "model": "claude-sonnet-4-5", "content": [], "usage": {"input_tokens": 1000}}}),
                ("content_block_start", {"type": "content_block_start", "index": 0, "content_block": {"type": "text", "text": ""}}),
                ("content_block_delta", {"type": "content_block_delta", "index": 0, "delta": {"type": "text_delta", "text": txt}}),
                ("content_block_stop", {"type": "content_block_stop", "index": 0}),
                ("message_delta", {"type": "message_delta", "delta": {"stop_reason": "end_turn"}, "usage": {"output_tokens": 500}}),
                ("message_stop", {"type": "message_stop"}),
            ]
            chunks = "".join(f"event: {ev}\r\ndata: {json.dumps(d)}\r\n\r\n" for ev, d in events).encode("utf-8")
            self.send_response(200)
            self.send_header("Content-Type", "text/event-stream")
            self.end_headers()
            self.wfile.write(chunks)
            return
        if ":streamGenerateContent" in self.path:
            assert self.headers.get("x-goog-api-key") == "AIzaSyTestGeminiKey123456"
            frame = {
                "candidates": [
                    {
                        "content": {"role": "model", "parts": [{"text": "Standalone Gemini OK"}]},
                        "finishReason": "STOP",
                    }
                ],
                "usageMetadata": {"promptTokenCount": 800, "candidatesTokenCount": 400},
            }
            chunks = f"data: {json.dumps(frame)}\r\n\r\n".encode("utf-8")
            self.send_response(200)
            self.send_header("Content-Type", "text/event-stream")
            self.end_headers()
            self.wfile.write(chunks)
            return
        self.send_error(404)


class TestV13Stage1StandaloneGatewayAndDebranding(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.httpd = ThreadingHTTPServer(("127.0.0.1", 0), _MockUpstreamHandler)
        cls.port = cls.httpd.server_address[1]
        cls.thread = threading.Thread(target=cls.httpd.serve_forever, daemon=True)
        cls.thread.start()

    @classmethod
    def tearDownClass(cls):
        cls.httpd.shutdown()
        cls.httpd.server_close()

    def test_empty_home_four_protocols_and_native_sqlite_budget_ledger(self):
        telemetry.reset_all()
        with tempfile.TemporaryDirectory() as tmp:
            empty_home = Path(tmp) / "empty_home"
            empty_home.mkdir()
            creds = Path(tmp) / "creds"
            with patch.dict(
                os.environ,
                {"HOME": str(empty_home), "USERPROFILE": str(empty_home), "SCIAUTO_CC_SWITCH_HOME": str(empty_home / ".nonexistent")},
                clear=False,
            ):
                hub = provider_hub.ProviderHub(credentials_dir=creds, cc_home=empty_home / ".nonexistent")
                self.assertEqual(
                    set(provider_hub.SUPPORTED_PROTOCOLS),
                    {"ollama", "openai_compatible", "openai_responses", "anthropic_compatible", "gemini", "deepseek_harness"},
                )

                # 1. Probe & save Anthropic-compatible channel with daily/monthly USD budget cap
                saved_ant = hub.save_provider(
                    {
                        "id": "lab-anthropic",
                        "name": "课题组 Anthropic 直连",
                        "protocol": "anthropic_compatible",
                        "baseUrl": f"http://127.0.0.1:{self.port}",
                        "apiKey": "sk-ant-test1234567890",
                        "limitDailyUsd": 0.01,
                        "limitMonthlyUsd": 50.0,
                        "costMultiplier": 1.0,
                        "priority": 10,
                        "inFailoverQueue": True,
                    }
                )
                self.assertTrue(saved_ant["ok"])
                self.assertNotIn("sk-ant-test1234567890", json.dumps(saved_ant))
                self.assertEqual(saved_ant["provider"]["limitDailyUsd"], 0.01)

                # 2. Probe & save Gemini channel
                saved_gem = hub.save_provider(
                    {
                        "id": "lab-gemini",
                        "name": "课题组 Gemini 直连",
                        "protocol": "gemini",
                        "baseUrl": f"http://127.0.0.1:{self.port}",
                        "apiKey": "AIzaSyTestGeminiKey123456",
                        "limitDailyUsd": 20.0,
                        "limitMonthlyUsd": 200.0,
                    }
                )
                self.assertTrue(saved_gem["ok"])
                self.assertEqual(saved_gem["provider"]["models"][0]["slug"], "gemini-2.5-pro")

                # 3. Stream Anthropic round -> native SQLite rollup records usage & cost
                c1, s1 = socket.socketpair()
                try:
                    hub.stream_messages(
                        {
                            "model": "hub-lab-anthropic--claude-sonnet-4-5",
                            "max_tokens": 256,
                            "messages": [{"role": "user", "content": "Hello"}],
                        },
                        s1,
                    )
                    s1.close()
                    out1 = c1.recv(65536).decode("utf-8")
                finally:
                    c1.close()
                self.assertIn("Standalone Anthropic OK", out1)

                # 4. Stream Gemini round -> native SQLite rollup records usage & cost
                c2, s2 = socket.socketpair()
                try:
                    hub.stream_messages(
                        {
                            "model": "hub-lab-gemini--gemini-2.5-pro",
                            "max_tokens": 256,
                            "messages": [{"role": "user", "content": "Hello Gemini"}],
                        },
                        s2,
                    )
                    s2.close()
                    out2 = c2.recv(65536).decode("utf-8")
                finally:
                    c2.close()
                self.assertIn("Standalone Gemini OK", out2)

                # 5. Check standalone status: zero "CC Switch" strings, native SQLite rollups populated!
                st = hub.status(live_probe=False)
                raw_st = json.dumps(st, ensure_ascii=False)
                self.assertNotIn("CC Switch", raw_st)
                gw = st["gateway"]
                self.assertTrue(gw["configured"])
                self.assertEqual(gw["mode"], "standalone")
                self.assertEqual(gw["today"]["requests"], 2)
                self.assertGreater(gw["today"]["costUsd"], 0.0)
                self.assertGreaterEqual(len(gw["topModels"]), 2)

                # 6. Budget cap enforcement & automatic failover to backup provider when primary hits 100% daily cap!
                # Primary had limitDailyUsd=0.01; 1000 in + 500 out on sonnet (~$0.003 + $0.0075 = $0.0105) exceeded $0.01!
                hub.save_provider(
                    {
                        "id": "backup-anthropic",
                        "name": "备用 Anthropic 渠道",
                        "protocol": "anthropic_compatible",
                        "baseUrl": f"http://127.0.0.1:{self.port}",
                        "apiKey": "sk-ant-backup1234567890",
                        "limitDailyUsd": 10.0,
                        "priority": 20,
                        "inFailoverQueue": True,
                    }
                )
                c3, s3 = socket.socketpair()
                try:
                    hub.stream_messages(
                        {
                            "model": "hub-lab-anthropic--claude-sonnet-4-5",
                            "max_tokens": 256,
                            "messages": [{"role": "user", "content": "Failover test"}],
                        },
                        s3,
                    )
                    s3.close()
                    out3 = c3.recv(65536).decode("utf-8")
                finally:
                    c3.close()
                self.assertIn("Backup reply OK", out3)

    def test_readme_explains_optional_cc_switch_without_requiring_it_in_the_backend(self):
        repo_root = Path(__file__).resolve().parents[2]
        readme = (repo_root / "README.md").read_text(encoding="utf-8")
        self.assertIn("不会自动安装 CC Switch", readme)
        self.assertIn("检测并同步", readme)
        self.assertIn("保存并检测", readme)

        for rel in (
            "frontend/local_server.py",
            "frontend/local_images.py",
            "workbench/automations.py",
            "workbench/academic_closures.py",
        ):
            content = (repo_root / rel).read_text(encoding="utf-8")
            self.assertNotIn("CC Switch", content, f"{rel} still contains explicit 'CC Switch' user-facing text")


if __name__ == "__main__":
    unittest.main()
