"""Exercise the public hub and real HTTP framing, redirecting only the socket to loopback."""
import http.client
import json
import os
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
        self.server.requests.append((self.path, self.headers["Authorization"] or self.headers["x-api-key"], None))
        self.respond(self.server.status, "application/json", json.dumps(self.server.listing).encode())

    def do_POST(self):
        payload = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
        self.server.requests.append((self.path, self.headers["Authorization"] or self.headers["x-api-key"], payload))
        if self.server.document:
            return self.respond(200, "application/json", json.dumps(self.server.document).encode())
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
        srv.document = None
        srv.choice = {"delta": {"content": "lab-answer"}, "finish_reason": "stop"}
        worker = threading.Thread(target=srv.serve_forever, args=(0.01,))
        worker.start()
        self.addCleanup(worker.join)
        self.addCleanup(srv.shutdown)
        self.enterContext(patch.dict(os.environ, SCIAUTO_CONTAINER_MODE="0"))
        self.real_connection = hub._open_pinned_connection
        self.enterContext(patch.object(hub, "_open_pinned_connection", self.local_connection))
        self.enterContext(patch.object(hub, "telemetry", Mock()))

    def local_connection(self, scheme, host, port, **kwargs):
        if scheme == "http" and host in ("localhost", "127.0.0.1") and port == self.server.server_port:
            return self.real_connection(scheme, host, port, **kwargs)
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

    def test_local_openai_paths_ids_and_response_mapping_round_trip(self):
        model = "@org/generation/group/Model+1@q4--test"
        mapped = "@family/models/Model+1"
        response = dict(status="completed", model=mapped, output=[
            {"type":"message", "content":[{"type":"output_text", "text":"lab-answer"}]}])
        for protocol, host, prefix, suffix, document in (
            ("openai_compatible", "localhost", "/inference/v1", "/chat/completions", None),
            ("openai_compatible", "127.0.0.1", "/custom", "/chat/completions", None),
            ("openai_responses", "127.0.0.1", "/proxy/v2", "/responses", response),
        ):
            with self.subTest(protocol=protocol, prefix=prefix):
                url = f"http://{host}:{self.server.server_port}{prefix}{suffix}"
                cfg = dict(id="local", protocol=protocol, baseUrl=url+"/")
                self.server.listing = {"data": [{"id":model}]}
                self.server.document = document
                self.server.model = model
                self.server.requests.clear()
                probed = self.hub.probe_provider(cfg)
                self.assertEqual(probed["baseUrl"], url)
                self.assertEqual(probed["models"][0]["slug"], model)
                if document:
                    probed["models"][0]["responseModel"] = mapped
                saved = self.hub.save_provider(dict(cfg,models=probed["models"]))["provider"]
                self.assertFalse(saved["hasApiKey"])
                self.assertEqual(saved["models"],probed["models"])
                row, = self.hub.catalog_rows()
                self.assertEqual(row["id"],"hub-local--"+model)
                self.assertIn("lab-answer",self.stream(row))
                get, post = self.server.requests
                self.assertEqual(get[:2],(prefix+"/models",None))
                self.assertEqual(post[:2],(prefix+suffix,None))
                self.assertEqual(post[2]["model"],model)
                if document:
                    for limit in (1, 0, True):
                        self.assertIn("lab-answer",self.stream(row,max_tokens=limit))
                        sent = self.server.requests[-1][2]
                        if type(limit) is int and limit == 1:
                            self.assertEqual(sent["max_output_tokens"],1)
                        else:
                            self.assertNotIn("max_output_tokens",sent)
                    self.server.document = {**document,"model":"other-model"}
                    self.assertNotIn("lab-answer",self.stream(row))

    def test_full_messages_endpoint_retains_credential_and_base(self):
        self.server.document = {"content":[{"type":"text","text":"lab-answer"}],"model":"lab-chat"}
        url = "https://lab.invalid/nested/v1/messages"
        cfg = dict(self.config(url),protocol="anthropic_compatible")
        saved = self.hub.save_provider(cfg)["provider"]
        self.assertEqual(saved["baseUrl"],url)
        self.assertIn("lab-answer",self.stream(self.hub.catalog_rows()[0]))
        get, post = self.server.requests
        self.assertEqual(get[:2],("/nested/v1/models",cfg["apiKey"]))
        self.assertEqual(post[:2],("/nested/v1/messages",cfg["apiKey"]))
        self.assertTrue(post[2]["stream"])

    def test_standard_native_endpoints_send_one_request_under_existing_prefix(self):
        native = {"candidates":[{"content":{"parts":[{"text":"lab-answer"}]}}]}
        for protocol, base, expected, document in (
            ("gemini","/group/v1beta","/group/v1beta/models/lab-chat:streamGenerateContent?alt=sse",native),
            ("ollama","/group","/group/v1/chat/completions",None),
        ):
            cfg = dict(self.config("https://lab.invalid"+base,["lab-chat"]),protocol=protocol)
            self.hub.save_provider(cfg)
            self.server.requests.clear()
            self.server.document = document
            self.assertIn("lab-answer",self.stream(self.hub.catalog_rows()[0]))
            post, = self.server.requests
            self.assertEqual(post[0],expected)

    def test_unsupported_routes_are_rejected_before_using_any_key(self):
        cfg = self.config("https://lab.invalid/v1", ["lab-chat"])
        for protocol, path in (("openai_compatible","/messages"),("anthropic_compatible","/chat/completions"),
                               ("openai_responses","/chat/completions"),("gemini","/responses"),
                               ("openai_compatible","/chat/completions?key=invalid"),
                               ("openai_compatible","/chat/completions#fragment")):
            with self.subTest(protocol=protocol, path=path):
                form = dict(cfg,protocol=protocol,baseUrl=cfg["baseUrl"]+path)
                for method in (self.hub.probe_provider,self.hub.save_provider):
                    with self.assertRaises(hub.DomainError):
                        method(form)
        self.assertFalse(self.server.requests)

    def test_only_loopback_may_omit_key_and_no_secret_crosses_routes(self):
        local = f"http://127.0.0.1:{self.server.server_port}/v1"
        prior = self.config(local,["lab-chat"])
        self.hub.save_provider(prior)
        for protocol in ("openai_compatible","openai_responses"):
            for url in ("https://lab.invalid", "http://192.168.1.3", "http://host.docker.internal",
                        "https://localhost.example.com", "https://127.0.0.1.example.com"):
                with self.subTest(protocol=protocol, url=url):
                    cfg = dict(prior,protocol=protocol,baseUrl=url,apiKey="")
                    for method in (self.hub.probe_provider,self.hub.save_provider):
                        with self.assertRaises(hub.DomainError) as raised:
                            method(cfg)
                        self.assertEqual(raised.exception.code,"missing_api_key")
            ipv6 = dict(prior,id="ipv6",protocol=protocol,baseUrl="http://[::1]:8000/v1",apiKey="")
            self.assertFalse(self.hub.save_provider(ipv6)["provider"]["hasApiKey"])
        with self.assertRaises(hub.DomainError) as raised:
            self.hub.probe_provider(dict(prior,protocol="anthropic_compatible",apiKey=""))
        self.assertEqual(raised.exception.code,"missing_api_key")
        self.assertFalse(self.server.requests)
        for protocol, url, key in (("openai_compatible",local,"Bearer "+prior["apiKey"]),
                                   ("openai_responses",local,None),("openai_compatible",local+"/v2",None)):
            self.hub.probe_provider(dict(prior,protocol=protocol,baseUrl=url,apiKey=""))
            self.assertEqual(self.server.requests[-1][1],key)

    def test_bad_address_and_reserved_networks_fail_before_save(self):
        longest = "https://lab.invalid/".ljust(1024, "a")
        self.assertEqual(hub.validate_provider_url(longest,protocol="openai_compatible"),longest)
        for url in (longest+"a","https://lab.invalid:0", "https://lab.invalid:65536", "https://[::1",
                    "https://224.0.0.1", "https://[fe80::1]", "http://0.0.0.0",
                    "http://lab.invalid", "https://user:pw@lab.invalid", "ftp://lab.invalid"):
            cfg = dict(id="lab", protocol="openai_compatible", baseUrl=url,
                       apiKey="synthetic-test-key", models=["lab-chat"])
            with self.subTest(url=url), self.assertRaises(hub.DomainError):
                self.hub.save_provider(cfg)
        self.assertFalse(self.server.requests)

    def test_missing_external_key_in_an_old_record_never_sends_a_prompt(self):
        self.hub.save_provider(self.config("https://lab.invalid",["lab-chat"]))
        store = self.hub._load_store()
        store["providers"][0].pop("apiKey")
        with patch.object(self.hub, "_load_store", return_value=store), self.assertRaises(hub.DomainError) as raised:
            self.stream(self.hub.catalog_rows()[0])
        self.assertEqual(raised.exception.code,"missing_api_key")
        self.assertFalse(self.server.requests)

    def test_protocol_options_exclude_legacy_cli_without_losing_saved_records(self):
        from workbench import dsh_channel
        legacy = dict(id="scidsh-"+"d"*32, name="Saved CLI", protocol=dsh_channel.PROTOCOL,
                      baseUrl=dsh_channel.URL, models=[{"slug":"deepseek-v4-flash"}],apiKey="old-test-key")
        with self.assertRaises(hub.DomainError):
            hub.validate_provider_url("https://other.invalid",protocol=dsh_channel.PROTOCOL)
        self.hub._save_store([legacy])
        empty = dict(executable="", running=False, listenPort=None, modelCount=0, models=[])
        with patch.object(self.hub, "gateway_status", return_value=empty):
            state = self.hub.status()
        self.assertEqual([r["id"] for r in state["supportedProtocols"]], [
            "openai_compatible", "openai_responses", "anthropic_compatible", "gemini", "ollama"])
        self.assertEqual(state["customProviders"][0]["id"], legacy["id"])
        self.assertNotIn(legacy["apiKey"],str(state))
        with patch.object(dsh_channel,"available",return_value=True):
            edit = dsh_channel.manage(self.hub,"save",dict(legacy,apiKey="", name="Updated CLI"))
        self.assertEqual(edit["provider"]["name"],"Updated CLI")
        self.assertTrue(edit["provider"]["hasApiKey"])

    def test_openai_namespaces_do_not_allow_empty_or_traversal_segments(self):
        self.server.listing = {"data":[{"id":v} for v in
                              ("a/b+9","x//y","x/./y","x/../y","x/","x/..","@","https://lab.invalid")]}
        for protocol in ("openai_compatible","openai_responses"):
            cfg = dict(self.config("https://lab.invalid/v1"),protocol=protocol)
            self.assertEqual([m["slug"] for m in self.hub.probe_provider(cfg)["models"]],["a/b+9"])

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
