"""Exercise the public hub and real HTTP framing, redirecting only the socket to loopback."""
import http.client
import json
import tempfile
import threading
import unittest
from http.server import BaseHTTPRequestHandler, HTTPServer
from unittest.mock import Mock, patch
from urllib.parse import urlsplit

from workbench import provider_hub as hub


CLOUD_ROOTS = (
    "https://api.deepseek.com",
    "https://api.deepseek.com/v1",
    "https://api.openai.com/v1",
    "https://dashscope.aliyuncs.com/compatible-mode/v1",
    "https://dashscope-intl.aliyuncs.com/compatible-mode/v1",
    "https://dashscope-us.aliyuncs.com/compatible-mode/v1",
    "https://cn-hongkong.dashscope.aliyuncs.com/compatible-mode/v1",
    "https://ark.cn-beijing.volces.com/api/v3",
    "https://api.hunyuan.cloud.tencent.com/v1",
    "https://api.siliconflow.cn/v1",
    "https://openrouter.ai/api/v1",
    "https://api.moonshot.cn/v1",
    "https://open.bigmodel.cn/api/paas/v4",
    "https://api.z.ai/api/paas/v4",
    "https://lab.openai.azure.com/openai/v1",
)


class CloudHandler(BaseHTTPRequestHandler):
    def log_message(self, *args):
        pass

    def respond(self, status, mime, body):
        self.send_response(status)
        self.send_header("Content-Type", mime)
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def do_GET(self):
        self.server.requests.append((self.path, self.headers["Authorization"], None))
        self.respond(self.server.status, "application/json", json.dumps(self.server.listing).encode())

    def do_POST(self):
        payload = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
        self.server.requests.append((self.path, self.headers["Authorization"], payload))
        frame = {"model": self.server.model, "choices": [self.server.choice]}
        frames = [*self.server.prefix, frame, *self.server.suffix]
        if payload.get("stream_options", {}).get("include_usage"):
            frames.append({"model": self.server.model, "choices": [],
                           "usage": {"prompt_tokens": 1500, "completion_tokens": 100}})
        data = "".join("data: " + json.dumps(item) + "\n\n" for item in frames) + "data: [DONE]\n\n"
        self.respond(200, "text/event-stream", data.encode())


class CloudContract(unittest.TestCase):
    def setUp(self):
        tmp = self.enterContext(tempfile.TemporaryDirectory())
        self.hub = hub.ProviderHub(credentials_dir=tmp, cc_home=tmp)
        self.server = srv = self.enterContext(HTTPServer(("127.0.0.1", 0), CloudHandler))
        srv.requests = []
        srv.status = 200
        srv.prefix = []
        srv.suffix = []
        srv.listing = {"data": [{"id": "lab-chat"}]}
        srv.model = "lab-chat"
        srv.choice = {"delta": {"content": "lab-answer"}, "finish_reason": "stop"}
        worker = threading.Thread(target=srv.serve_forever, args=(0.01,))
        worker.start()
        self.addCleanup(worker.join)
        self.addCleanup(srv.shutdown)
        self.enterContext(patch.object(hub, "_open_pinned_connection", self.local_connection))
        self.enterContext(patch.object(hub, "telemetry", Mock()))

    def local_connection(self, scheme, host, port, **kwargs):
        self.assertEqual((scheme, host, port, kwargs["allow_private"]), ("https", self.host, 443, False))
        conn = http.client.HTTPConnection("127.0.0.1", self.server.server_port, timeout=3)
        conn.connect()
        return conn

    def config(self, root, models=()):
        self.host = urlsplit(root).hostname
        return dict(id="lab", name="Lab", protocol="openai_compatible", baseUrl=root,
                    apiKey="synthetic-test-key", models=models)

    def stream(self, row, **kwargs):
        output = bytearray()
        sock = Mock(sendall=output.extend)
        req = dict(model=row["id"], max_tokens=64, messages=[{"role": "user", "content": "hello"}])
        self.hub.stream_messages({**req, **kwargs}, sock, expected_route=row["sciautoRouteSha256"])
        return output.decode()

    def test_catalogue_and_stream_keep_cloud_api_roots(self):
        for root in CLOUD_ROOTS:
            with self.subTest(root=root):
                cfg = self.config(root + "/")
                probe = self.hub.probe_provider(cfg)
                self.hub.save_provider({**cfg, "models": probe["models"]})
                out = self.stream(self.hub.catalog_rows()[0])
                self.assertIn("lab-answer", out)
                self.assertIn("message_stop", out)
                listing, chat = self.server.requests[-2:]
                prefix = urlsplit(root).path
                self.assertEqual(listing[:2], (prefix + "/models", "Bearer synthetic-test-key"))
                self.assertEqual(chat[:2], (prefix + "/chat/completions", "Bearer synthetic-test-key"))
                self.assertEqual(chat[2]["model"], "lab-chat")
                self.assertTrue(chat[2]["stream"])
                self.assertNotIn("thinking", chat[2])
                if self.host.endswith(".openai.azure.com") or self.host == "api.openai.com":
                    self.assertEqual(chat[2]["max_completion_tokens"], 64)
                    self.assertNotIn("max_tokens", chat[2])
                if root in (*CLOUD_ROOTS[:7], CLOUD_ROOTS[-1]):
                    self.assertIn('"input_tokens": 1500', out)
                    self.assertIn('"output_tokens": 100', out)
                else:
                    self.assertNotIn("stream_options", chat[2])

    def test_deployments_without_catalogue_have_explicit_manual_status(self):
        for root, status in ((CLOUD_ROOTS[3], 404), (CLOUD_ROOTS[7], 405)):
            with self.subTest(status=status):
                self.server.status = status
                cfg = self.config(root, ["lab-chat"])
                probe = self.hub.probe_provider(cfg)
                self.assertTrue(probe["manualOnly"])
                saved = self.hub.save_provider({**cfg, "models": probe["models"]})
                self.assertFalse(saved["provider"]["verifiedAt"])
                self.assertIn("lab-answer", self.stream(self.hub.catalog_rows()[0]))
                with self.assertRaises(hub.DomainError):
                    self.hub.probe_provider({**cfg, "models": []})
        self.server.listing = {"error": "account disabled"}
        for self.server.status in (200, 401, 403, 429, 500):
            with self.subTest(status=self.server.status), self.assertRaises(hub.DomainError):
                self.hub.probe_provider(cfg)
        self.server.status = 200
        self.server.listing = {"data": []}
        self.assertTrue(self.hub.probe_provider(cfg)["manualOnly"])
        self.server.listing = {"data": [{"id": "lab-chat"}]}
        self.assertTrue(self.hub.save_provider({**cfg, "models": []})["provider"]["verifiedAt"])

    def test_deployment_sends_slug_checks_response_and_invalidates_stale_route(self):
        mapping = {"slug": "lab-chat", "label": "lab-chat -> gpt-4.1", "responseModel": "gpt-4.1"}
        cfg = self.config(CLOUD_ROOTS[-1], [mapping])
        self.server.listing = {"data": [{"id": "lab-chat", "responseModel": "ignored"}]}
        self.assertNotIn("responseModel", self.hub.probe_provider({**cfg, "models": []})["models"][0])
        self.assertEqual(self.hub.probe_provider(cfg)["models"], [mapping])
        self.hub.save_provider(cfg)
        row = self.hub.catalog_rows()[0]
        self.server.model = "gpt-4.1-2025-04-14"
        self.assertIn("lab-answer", self.stream(row))
        self.assertEqual(self.server.requests[-1][2]["model"], "lab-chat")
        self.server.model = "unexpected-model"
        out = self.stream(row)
        self.assertIn("error", out)
        self.assertNotIn("lab-answer", out)
        self.assertIn("部署名", out)
        self.hub.save_provider({**cfg, "models": [{**mapping, "responseModel": "gpt-4o"}]})
        before = len(self.server.requests)
        with self.assertRaises(hub.DomainError) as raised:
            self.stream(row)
        self.assertEqual(raised.exception.http_status, 409)
        self.assertEqual(len(self.server.requests), before)

    def test_deployment_mapping_cannot_bypass_route_limits(self):
        for invalid in ("bad id", "not\nvalid", "https://example.com?a=b", "a6-api", ""):
            with self.subTest(invalid=invalid), self.assertRaises(hub.DomainError):
                self.hub.save_provider(self.config(CLOUD_ROOTS[-1], [{"slug": "lab-chat", "responseModel": invalid}]))
        cfg = self.config(CLOUD_ROOTS[-1], [{"slug": "lab-chat", "responseModel": "gpt-4o"}])
        with self.assertRaises(hub.DomainError):
            self.hub.save_provider({**cfg, "protocol": "anthropic_compatible"})
        with self.assertRaises(hub.DomainError):
            self.hub.save_provider({**cfg, "models": [{"slug": "bad id", "responseModel": "gpt-4o"}]})
        self.assertFalse(self.server.requests)
        self.hub.save_provider(cfg)
        self.hub.save_provider({**cfg, "id": "other", "models": ["lab-chat"], "inFailoverQueue": True})
        self.assertEqual(len(self.hub._resolve_provider_candidates("hub-lab--lab-chat")), 1)

    def test_two_deployments_route_to_their_own_models_and_do_not_infer_azure_from_path(self):
        models = [
            {"slug": "first", "responseModel": "gpt-4o", "contextWindow": 1024},
            {"slug": "second", "responseModel": "qwen-chat", "contextWindow": 20_000_000},
        ]
        cfg = self.config("https://lab.invalid/openai/v1", models)
        saved = self.hub.save_provider(cfg)["provider"]
        self.assertEqual([m["contextWindow"] for m in saved["models"]], [1024, 20_000_000])
        by_id = {row["id"]: row for row in self.hub.catalog_rows()}
        for item in models:
            self.server.model = item["responseModel"]
            self.assertIn("lab-answer", self.stream(by_id["hub-lab--" + item["slug"]]))
            payload = self.server.requests[-1][2]
            self.assertEqual(payload["model"], item["slug"])
            self.assertEqual(payload["max_tokens"], 64)
            self.assertNotIn("stream_options", payload)

    def test_azure_filter_metadata_and_stream_usage_for_custom_deployment(self):
        cfg = self.config(CLOUD_ROOTS[-1], [{"slug": "lab-chat", "responseModel": "gpt-4o"}])
        self.hub.save_provider(cfg)
        row = self.hub.catalog_rows()[0]
        self.server.prefix = [{"model": "", "choices": [], "prompt_filter_results": [{"prompt_index": 0}]}]
        annotation = {"index": 0, "finish_reason": None, "content_filter_results": {}, "content_filter_offsets": {}}
        self.server.suffix = [{"model": "", "choices": [annotation]}]
        self.server.model = "gpt-4o"
        out = self.stream(row)
        self.assertIn("lab-answer", out)
        self.assertIn("message_stop", out)
        stats = self.hub._query_native_rollups()["today"]
        self.assertEqual(stats["totalTokens"], 1600)
        expected = hub.estimate_round_cost_usd(protocol="openai_compatible", slug="gpt-4o",
                                               input_tokens=1500, output_tokens=100)
        self.assertAlmostEqual(stats["costUsd"], expected)
        for bad in ({"delta": {"content": "unverified"}}, {"finish_reason": "content_filter"}):
            self.server.suffix = [{"model": "", "choices": [{**annotation, **bad}]}]
            out = self.stream(row)
            self.assertIn("error", out)
            self.assertNotIn("unverified", out)
            self.assertNotIn("message_stop", out)

    def test_deepseek_tool_and_followup_keep_private_thinking_out_of_chat(self):
        self.hub.save_provider(self.config(CLOUD_ROOTS[0], ["lab-chat"]))
        row = self.hub.catalog_rows()[0]
        tool = {"name": "lookup", "input_schema": {"type": "object", "properties": {}}}
        fn = {"id": "call_1", "index": 0, "function": {"name": "lookup", "arguments": "{}"}}
        self.server.choice = {
            "delta": {"reasoning_content": "private-note", "tool_calls": [fn]}, "finish_reason": "tool_calls"
        }
        out = self.stream(row, tools=[tool])
        self.assertIn("tool_use", out)
        self.assertNotIn("private-note", out)
        self.assertEqual(self.server.requests[-1][2]["thinking"], {"type": "disabled"})
        self.server.choice = {"delta": {"content": "lab-answer"}, "finish_reason": "stop"}
        history = [
            {"role": "user", "content": "look up"},
            {"role": "assistant", "content": [{"type": "tool_use", "name": "lookup", "id": "call_1"}]},
            {"role": "user", "content": [{"type": "tool_result", "tool_use_id": "call_1", "content": "42"}]},
        ]
        self.assertIn("lab-answer", self.stream(row, messages=history))
        followup = self.server.requests[-1][2]
        self.assertEqual(followup["thinking"], {"type": "disabled"})
        self.assertEqual(followup["messages"][-1], {"role": "tool", "tool_call_id": "call_1", "content": "42"})
        self.assertNotIn("reasoning_content", json.dumps(followup))
        self.assertNotIn("private-note", str(hub.telemetry.mock_calls))
