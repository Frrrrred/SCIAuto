"""ProviderHub & HostPair Bridge Regression Suite (aligned with v12 CC Switch unified architecture):
- First-class CC Switch auto-discovery & custom override (0600 masked contract keys);
- Lean local fallback endpoints (`ollama` & single `openai_compatible`), tool-calling SSE, and `/btw` + `Ctrl+I` shared consumers;
- Bare external `A6API` & SSRF hard 403 blocks;
- Dynamic TLS `HostPair` container bridge merging paired host CC Switch & container-local Ollama, reader-lease `403`, and Docker compose mount isolation.
"""
from __future__ import annotations

from contextlib import closing
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
import os
from pathlib import Path
import sqlite3
import sys
import tempfile
from threading import Thread
import unittest
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[2]
for _p in (str(ROOT), str(ROOT / "frontend")):
    if _p not in sys.path:
        sys.path.insert(0, _p)

from local_backend import Library
from release.desktop import local_setup
from sciauto import messages
from sciauto.contracts import DomainError
from workbench import host_pair, models, provider_hub, telemetry
from workbench.project import AccessDenied


class _MockCCSwitchAndFallbackHandler(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"

    def log_message(self, *_args):
        pass

    def _read_json(self) -> dict:
        length = int(self.headers.get("Content-Length") or "0")
        raw = self.rfile.read(length) if length > 0 else b"{}"
        return json.loads(raw.decode("utf-8"))

    def _send_json(self, code: int, payload: dict):
        data = json.dumps(payload, ensure_ascii=False).encode("utf-8")
        self.send_response(code)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(data)))
        self.send_header("Connection", "close")
        self.end_headers()
        self.wfile.write(data)

    def do_GET(self):
        # 1. CC Switch /v1/models
        if self.path == "/v1/models":
            if self.headers.get("x-api-key") != "ccs-contract-secret-token-2026":
                return self._send_json(401, {"error": {"message": "missing or bad cc-switch contract key"}})
            return self._send_json(
                200,
                {
                    "data": [
                        {
                            "type": "model",
                            "id": "ccs-claude-openai--gpt-6.2-sol",
                            "display_name": "GPT-6.2 Sol",
                            "description": "SCIAuto · Codex · gpt-6.2-sol · 272K",
                        },
                        {
                            "type": "model",
                            "id": "ccs-claude-a6api--claude-opus-5-5[1m]",
                            "display_name": "Claude Opus 5.5 (1M)",
                            "description": "A6API · claude-opus-5-5 · 1M",
                        },
                    ],
                    "has_more": False,
                },
            )
        # 2. OpenAI-compatible fallback /v1/models
        if self.path == "/openai/v1/models":
            if self.headers.get("Authorization") != "Bearer sk-live-secret-openai-9876543210":
                return self._send_json(401, {"error": {"message": "bad openai key"}})
            return self._send_json(
                200,
                {
                    "object": "list",
                    "data": [
                        {"id": "deepseek-reasoner", "object": "model", "context_window": 128000},
                        {"id": "gpt-5.6-lab", "object": "model", "context_length": 272000},
                        {"id": "a6api-hidden-relay", "object": "model"},
                    ],
                },
            )
        # 3. Native Ollama /api/tags
        if self.path == "/ollama/api/tags":
            return self._send_json(
                200,
                {
                    "models": [
                        {"name": "qwen2.5-coder:14b", "details": {"parameter_size": "14B"}},
                        {"name": "llama3.3:8b", "details": {"parameter_size": "8B"}},
                    ]
                },
            )
        self._send_json(404, {"error": "not found"})

    def do_POST(self):
        body = self._read_json()
        self.server.recorded_requests.append((self.path, dict(self.headers), body))

        # CC Switch /v1/messages SSE
        if self.path == "/v1/messages":
            if self.headers.get("x-api-key") != "ccs-contract-secret-token-2026":
                return self._send_json(401, {"error": {"message": "bad contract key"}})
            model_id = body.get("model", "ccs-claude-openai--gpt-6.2-sol")
            raw_sse = b"".join(
                models.build_agy_sse_frames(
                    model_id,
                    "Paired host CC Switch unified reply",
                    input_tokens=16,
                    output_tokens=7,
                )
            )
            self.send_response(200)
            self.send_header("Content-Type", "text/event-stream")
            self.send_header("Content-Length", str(len(raw_sse)))
            self.send_header("Connection", "close")
            self.end_headers()
            self.wfile.write(raw_sse)
            return

        # OpenAI & Ollama /v1/chat/completions SSE
        if self.path in ("/openai/v1/chat/completions", "/ollama/v1/chat/completions"):
            msgs = body.get("messages") or []
            tools = body.get("tools") or []
            has_tool_result = any(m.get("role") == "tool" for m in msgs if isinstance(m, dict))
            if tools and not has_tool_result:
                chunks = [
                    {
                        "id": "chatcmpl-1",
                        "model": body.get("model"),
                        "choices": [
                            {
                                "index": 0,
                                "delta": {
                                    "reasoning_content": "Checking workspace tools first.",
                                    "content": "Calling echo tool.",
                                    "tool_calls": [
                                        {
                                            "index": 0,
                                            "id": "call_oa_1",
                                            "type": "function",
                                            "function": {"name": tools[0]["function"]["name"], "arguments": '{"query":'},
                                        }
                                    ],
                                },
                                "finish_reason": None,
                            }
                        ],
                    },
                    {
                        "id": "chatcmpl-1",
                        "model": body.get("model"),
                        "choices": [
                            {
                                "index": 0,
                                "delta": {
                                    "tool_calls": [
                                        {
                                            "index": 0,
                                            "function": {"arguments": '"4D-STEM"}'},
                                        }
                                    ]
                                },
                                "finish_reason": "tool_calls",
                            }
                        ],
                        "usage": {"prompt_tokens": 42, "completion_tokens": 15},
                    },
                ]
            else:
                reply_txt = "Ollama local reply OK" if "ollama" in self.path else "OpenAI compatible final reply OK"
                chunks = [
                    {
                        "id": "chatcmpl-2",
                        "model": body.get("model"),
                        "choices": [{"index": 0, "delta": {"content": reply_txt}, "finish_reason": "stop"}],
                        "usage": {"prompt_tokens": 28, "completion_tokens": 9},
                    }
                ]
            raw_sse = b"".join(f"data: {json.dumps(c)}\n\n".encode("utf-8") for c in chunks) + b"data: [DONE]\n\n"
            self.send_response(200)
            self.send_header("Content-Type", "text/event-stream")
            self.send_header("Content-Length", str(len(raw_sse)))
            self.send_header("Connection", "close")
            self.end_headers()
            self.wfile.write(raw_sse)
            return

        self._send_json(404, {"error": "unknown post path"})


class ProviderHubAndHostBridgeTests(unittest.TestCase):
    def setUp(self):
        telemetry.reset_all()
        self.addCleanup(telemetry.reset_all)
        self.tmp = Path(self.enterContext(tempfile.TemporaryDirectory(ignore_cleanup_errors=True)))
        self.creds_dir = self.tmp / "credentials"
        self.cc_home = self.tmp / "cc-switch-home"
        self.cc_home.mkdir(parents=True, exist_ok=True)

        self.upstream = ThreadingHTTPServer(("127.0.0.1", 0), _MockCCSwitchAndFallbackHandler)
        self.upstream.recorded_requests = []
        self.upstream_thread = Thread(target=self.upstream.serve_forever, kwargs={"poll_interval": 0.02}, daemon=True)
        self.upstream_thread.start()
        self.addCleanup(lambda: (self.upstream.shutdown(), self.upstream.server_close()))
        self.base_http = f"http://127.0.0.1:{self.upstream.server_port}"
        self._seed_cc_switch_home(self.cc_home, self.upstream.server_port)

    @staticmethod
    def _seed_cc_switch_home(cc_home: Path, port: int) -> None:
        (cc_home / "live-state.json").write_text(
            json.dumps(
                {
                    "apps": {
                        "claude": {
                            "mode": "proxy",
                            "contract": {"key": "ccs-contract-secret-token-2026"},
                            "stack": {"keys": ["ccs-contract-secret-token-2026"]},
                        }
                    }
                }
            ),
            encoding="utf-8",
        )
        db_path = cc_home / "cc-switch.db"
        with closing(sqlite3.connect(db_path)) as db, db:
            db.executescript(
                """
                CREATE TABLE proxy_config (
                    app_type TEXT PRIMARY KEY,
                    proxy_enabled INTEGER,
                    listen_address TEXT,
                    listen_port INTEGER,
                    auto_failover_enabled INTEGER,
                    circuit_failure_threshold INTEGER
                );
                CREATE TABLE providers (
                    id TEXT,
                    app_type TEXT,
                    name TEXT,
                    settings_config TEXT,
                    is_current INTEGER,
                    in_failover_queue INTEGER,
                    cost_multiplier TEXT,
                    limit_daily_usd TEXT,
                    limit_monthly_usd TEXT,
                    provider_type TEXT
                );
                CREATE TABLE usage_daily_rollups (
                    date TEXT,
                    app_type TEXT,
                    provider_id TEXT,
                    model TEXT,
                    request_count INTEGER,
                    success_count INTEGER,
                    input_tokens INTEGER,
                    output_tokens INTEGER,
                    cache_read_tokens INTEGER,
                    cache_creation_tokens INTEGER,
                    total_cost_usd TEXT,
                    avg_latency_ms INTEGER
                );
                """
            )
            db.execute(
                "INSERT INTO proxy_config VALUES ('claude', 1, '127.0.0.1', ?, 1, 4)",
                (port,),
            )
            db.execute(
                "INSERT INTO providers VALUES ('p1', 'claude', 'SCIAuto · Codex', '{\"apiKey\":\"NEVER_READ_THIS_UPSTREAM_KEY\"}', 1, 1, '1.0', '25.0', '200.0', 'codex_oauth')"
            )

    def test_1_ccswitch_first_class_discovery_and_masked_custom_override(self):
        hub = provider_hub.ProviderHub(credentials_dir=self.creds_dir, cc_home=self.cc_home)
        st = hub.status(live_probe=True)
        self.assertTrue(st["ccSwitch"]["running"])
        self.assertEqual(st["ccSwitch"]["modelCount"], 2)
        raw_dump = json.dumps(st, ensure_ascii=False)
        self.assertNotIn("ccs-contract-secret-token-2026", raw_dump)
        self.assertNotIn("NEVER_READ_THIS_UPSTREAM_KEY", raw_dump)

        # Configure custom CC Switch override & ensure contract key is masked on read
        override_res = hub.configure_ccswitch(
            {"baseUrl": self.base_http, "apiKey": "ccs-contract-secret-token-2026", "enabled": True}
        )
        self.assertTrue(override_res["ok"])
        self.assertIn("••••", override_res["ccSwitch"]["customKeyMasked"])
        self.assertNotIn("ccs-contract-secret-token-2026", json.dumps(override_res, ensure_ascii=False))

        srv, ep = models.start_gateway(provider_hub=hub)
        self.addCleanup(lambda: (srv.shutdown(), srv.server_close()))
        published_ids = [m.id for m in models.Manager().catalogue(ep).items]
        self.assertIn("ccs-claude-openai--gpt-6.2-sol", published_ids)
        self.assertIn("ccs-claude-a6api--claude-opus-5-5[1m]", published_ids)

        reset_res = hub.configure_ccswitch({"reset": True})
        self.assertEqual(reset_res["ccSwitch"]["customBaseUrl"], "")

    def test_2_lean_fallback_protocols_masked_persistence_streaming_tools_and_shared_consumers(self):
        empty_cc = self.tmp / "empty-cc"
        empty_cc.mkdir(parents=True, exist_ok=True)
        hub = provider_hub.ProviderHub(credentials_dir=self.creds_dir, cc_home=empty_cc)

        oa_secret = "sk-live-secret-openai-9876543210"
        p_oa = hub.probe_provider(
            {
                "protocol": "openai_compatible",
                "baseUrl": f"{self.base_http}/openai/v1",
                "apiKey": oa_secret,
            }
        )
        self.assertEqual([m["slug"] for m in p_oa["models"]], ["deepseek-reasoner", "gpt-5.6-lab"])

        saved_oa = hub.save_provider(
            {
                "id": "lab-openai",
                "name": "课题组 OpenAI 兼容兜底",
                "protocol": "openai_compatible",
                "baseUrl": f"{self.base_http}/openai/v1",
                "apiKey": oa_secret,
                "models": p_oa["models"],
                "enabled": True,
            }
        )
        saved_ol = hub.save_provider(
            {
                "id": "local-ollama",
                "name": "本机 Ollama",
                "protocol": "ollama",
                "baseUrl": f"{self.base_http}/ollama",
                "apiKey": "",
                "enabled": True,
            }
        )

        # Redundant duplicate vendor protocols rejected cleanly
        with self.assertRaises(DomainError):
            hub.save_provider({"protocol": "gemini", "baseUrl": f"{self.base_http}/gemini", "apiKey": "AIzaTest"})

        status_dump = json.dumps([saved_oa, saved_ol, hub.status()], ensure_ascii=False)
        self.assertNotIn(oa_secret, status_dump)
        providers_by_id = {p["id"]: p for p in hub.status()["customProviders"]}
        self.assertTrue(providers_by_id["lab-openai"]["hasApiKey"])
        self.assertIn("••••", providers_by_id["lab-openai"]["apiKeyMasked"])
        self.assertFalse(providers_by_id["local-ollama"]["hasApiKey"])

        # Updating display name with blank apiKey preserves stored API key
        hub.save_provider(
            {
                "id": "lab-openai",
                "name": "课题组 DeepSeek/OpenAI",
                "protocol": "openai_compatible",
                "baseUrl": f"{self.base_http}/openai/v1",
                "apiKey": "",
                "models": p_oa["models"],
                "enabled": True,
            }
        )

        srv, ep = models.start_gateway(cc_resolver=lambda: None, provider_hub=hub)
        self.addCleanup(lambda: (srv.shutdown(), srv.server_close()))

        cat = models.Manager().catalogue(ep)
        cat_ids = [m.id for m in cat.items]
        self.assertIn("hub-lab-openai--deepseek-reasoner", cat_ids)
        self.assertIn("hub-local-ollama--qwen2.5-coder:14b", cat_ids)
        self.assertTrue(models.supports_effort("hub-lab-openai--deepseek-reasoner"))

        tool_spec = {
            "name": "sciauto_search_workspace",
            "description": "Search workspace text",
            "input_schema": {
                "type": "object",
                "properties": {"query": {"type": "string"}},
                "required": ["query"],
            },
        }

        with models.Manager().connect(ep) as owner:
            svc = messages.LocalMessages(owner, lambda: None)

            raw_oa_1 = svc.post(
                {
                    "model": "hub-lab-openai--deepseek-reasoner",
                    "stream": True,
                    "max_tokens": 512,
                    "messages": [{"role": "user", "content": "Search 4D-STEM"}],
                    "tools": [tool_spec],
                },
                messages.Round(),
            )
            stop_1, blocks_1 = messages.parse_reply(raw_oa_1, "hub-lab-openai--deepseek-reasoner")
            self.assertEqual(stop_1, "tool_use")
            tool_blk = next(b for b in blocks_1 if b["type"] == "tool_use")
            self.assertEqual((tool_blk["name"], tool_blk["input"]), ("sciauto_search_workspace", {"query": "4D-STEM"}))
            self.assertTrue(any(b["type"] == "thinking" and "Checking workspace" in b["thinking"] for b in blocks_1))

            raw_oa_2 = svc.post(
                {
                    "model": "hub-lab-openai--deepseek-reasoner",
                    "stream": True,
                    "max_tokens": 512,
                    "messages": [
                        {"role": "user", "content": "Search 4D-STEM"},
                        {"role": "assistant", "content": blocks_1},
                        {"role": "user", "content": [{"type": "tool_result", "tool_use_id": tool_blk["id"], "content": "hit line 12"}]},
                    ],
                    "tools": [tool_spec],
                },
                messages.Round(),
            )
            stop_2, blocks_2 = messages.parse_reply(raw_oa_2, "hub-lab-openai--deepseek-reasoner")
            self.assertEqual(stop_2, "end_turn")
            self.assertIn("OpenAI compatible final reply OK", "".join(b.get("text", "") for b in blocks_2))

            raw_ol = svc.post(
                {
                    "model": "hub-local-ollama--qwen2.5-coder:14b",
                    "stream": True,
                    "max_tokens": 256,
                    "messages": [{"role": "user", "content": "hello ollama"}],
                },
                messages.Round(),
            )
            stop_ol, blocks_ol = messages.parse_reply(raw_ol, "hub-local-ollama--qwen2.5-coder:14b")
            self.assertEqual(stop_ol, "end_turn")
            self.assertIn("Ollama local reply OK", "".join(b.get("text", "") for b in blocks_ol))

        lib = Library(self.tmp / "projects_lib", [], endpoint=ep)
        proj = lib.create("自定义模型共享工程")
        pid = proj["id"]
        cid = lib.new_chat(pid)["id"]
        ver = lib.models(pid, cid)["version"]
        lib.choose(pid, cid, ver, "hub-local-ollama--qwen2.5-coder:14b")

        btw_res = lib.lab_resources(
            pid,
            "r16-side-chat",
            {"chat": cid, "question": "快速核对参数", "model": "hub-local-ollama--qwen2.5-coder:14b"},
        )
        self.assertTrue(btw_res["available"])
        self.assertIn("Ollama local reply OK", btw_res["answer"])

        ctrli_res = lib.inline_edit_rpc(
            pid,
            {
                "chat": cid,
                "selectedText": "We observe an improvement.",
                "instruction": "Polish concisely",
                "action": "naturalize",
                "model": "hub-local-ollama--qwen2.5-coder:14b",
            },
        )
        self.assertTrue(ctrli_res["ok"])
        self.assertEqual(ctrli_res["executionMode"], "authorized_model")

        hub.toggle_provider("local-ollama", False)
        self.assertNotIn("hub-local-ollama--qwen2.5-coder:14b", [m.id for m in models.Manager().catalogue(ep).items])
        hub.toggle_provider("local-ollama", True)
        self.assertIn("hub-local-ollama--qwen2.5-coder:14b", [m.id for m in models.Manager().catalogue(ep).items])
        hub.delete_provider("local-ollama")
        self.assertNotIn("hub-local-ollama--qwen2.5-coder:14b", [m.id for m in models.Manager().catalogue(ep).items])

    def test_3_container_loopback_rewrite_ssrf_guard_and_bare_a6api_hard_block(self):
        self.assertEqual(
            provider_hub.resolve_outbound_url("http://127.0.0.1:11434/v1", container_mode=True),
            "http://host.docker.internal:11434/v1",
        )
        self.assertEqual(
            provider_hub.resolve_outbound_url("http://localhost:8000", container_mode=True),
            "http://host.docker.internal:8000",
        )
        self.assertEqual(
            provider_hub.resolve_outbound_url("https://api.openai.com/v1", container_mode=True),
            "https://api.openai.com/v1",
        )

        hub = provider_hub.ProviderHub(credentials_dir=self.creds_dir, cc_home=self.cc_home)
        for bad_url in (
            "http://169.254.169.254/latest/meta-data",
            "http://metadata.google.internal/computeMetadata/v1",
            "http://100.100.100.200/latest",
            "http://sciauto-science-runner:8765/v1",
            "http://sciauto-typesetter:8767/v1",
            "http://public-remote-llm.example.com/v1",
        ):
            with self.subTest(bad_url=bad_url), self.assertRaises(DomainError):
                hub.probe_provider({"protocol": "openai_compatible", "baseUrl": bad_url, "apiKey": "sk-test-123456"})

        for bad_payload in (
            {"protocol": "openai_compatible", "baseUrl": "https://api.a6api.com/v1", "apiKey": "sk-test-123456"},
            {"protocol": "openai_compatible", "name": "A6_API Relay", "baseUrl": "https://api.openai.com/v1", "apiKey": "sk-test-123456", "models": [{"slug": "gpt-5"}]},
            {"protocol": "openai_compatible", "name": "Clean", "baseUrl": "https://api.openai.com/v1", "apiKey": "sk-test-123456", "models": [{"slug": "gpt-5-a6api"}]},
        ):
            with self.assertRaises(DomainError) as ctx:
                hub.save_provider(bad_payload)
            self.assertEqual(ctx.exception.http_status, 403)

        snap = telemetry.quota_ledger_snapshot()
        self.assertEqual(snap["a6apiCount"], 0)
        self.assertGreaterEqual(snap["a6apiBlockedCount"], 1)

    def test_4_dynamic_host_pair_container_bridge_reader_lease_and_compose_mount(self):
        host_hub = provider_hub.ProviderHub(credentials_dir=self.tmp / "host_creds", cc_home=self.cc_home)
        host_srv, host_ep = models.start_gateway(provider_hub=host_hub)
        self.addCleanup(lambda: (host_srv.shutdown(), host_srv.server_close()))

        pair_dir = self.tmp / "pair_mount"
        with patch.object(host_pair, "HOST", "localhost"), host_pair.managed_pair_server(
            host_ep,
            pair_dir,
            provider_hub=host_hub,
        ) as pair_srv:
            pair_thread = Thread(target=pair_srv.serve_forever, kwargs={"poll_interval": 0.02}, daemon=True)
            pair_thread.start()
            try:
                empty_cc = self.tmp / "container_empty_cc"
                empty_cc.mkdir(parents=True, exist_ok=True)
                container_hub = provider_hub.ProviderHub(
                    credentials_dir=self.tmp / "container_creds",
                    cc_home=empty_cc,
                )
                container_hub.save_provider(
                    {
                        "id": "container-ollama",
                        "name": "容器连接宿主机 Ollama",
                        "protocol": "ollama",
                        "baseUrl": f"{self.base_http}/ollama",
                        "enabled": True,
                    }
                )
                pair_client = host_pair.HostPair(pair_dir)
                cont_srv, cont_ep = models.start_gateway(
                    cc_resolver=lambda: None,
                    host_pair=pair_client,
                    provider_hub=container_hub,
                )
                self.addCleanup(lambda: (cont_srv.shutdown(), cont_srv.server_close()))

                cont_lib = Library(self.tmp / "container_projects", [], endpoint=cont_ep)
                cont_lib._provider_hub = container_hub
                cont_lib._host_pair = pair_client
                proj = cont_lib.create("容器配对工程")
                pid = proj["id"]

                import dataclasses

                with cont_lib.selected(pid) as (project_obj, lease_obj, _):
                    reader_lease = dataclasses.replace(lease_obj, role="reader")
                    with self.assertRaises(AccessDenied):
                        project_obj.check(reader_lease, "write")
                with patch.object(
                    cont_lib,
                    "selected",
                    side_effect=lambda k: self._yield_reader_scope(cont_lib, k),
                ):
                    with self.assertRaises(AccessDenied):
                        cont_lib.model_providers_rpc(pid, "delete", {"id": "container-ollama"})

                st0 = cont_lib.model_providers_rpc(pid, "status", {})
                self.assertTrue(st0["hostPairActive"])
                self.assertTrue(st0["ccSwitch"]["running"])
                self.assertNotIn("ccs-contract-secret-token-2026", json.dumps(st0, ensure_ascii=False))

                merged_cat = models.Manager().catalogue(cont_ep)
                merged_ids = [m.id for m in merged_cat.items]
                self.assertIn("ccs-claude-openai--gpt-6.2-sol", merged_ids)
                self.assertIn("ccs-claude-a6api--claude-opus-5-5[1m]", merged_ids)
                self.assertIn("hub-container-ollama--qwen2.5-coder:14b", merged_ids)

                with models.Manager().connect(cont_ep) as owner:
                    svc = messages.LocalMessages(owner, lambda: None)
                    raw_host = svc.post(
                        {
                            "model": "ccs-claude-openai--gpt-6.2-sol",
                            "stream": True,
                            "max_tokens": 128,
                            "messages": [{"role": "user", "content": "hi host"}],
                        },
                        messages.Round(),
                    )
                    _, b_host = messages.parse_reply(raw_host, "ccs-claude-openai--gpt-6.2-sol")
                    self.assertIn("Paired host CC Switch unified reply", "".join(x.get("text", "") for x in b_host))

                    raw_cont = svc.post(
                        {
                            "model": "hub-container-ollama--qwen2.5-coder:14b",
                            "stream": True,
                            "max_tokens": 128,
                            "messages": [{"role": "user", "content": "hi ollama"}],
                        },
                        messages.Round(),
                    )
                    _, b_cont = messages.parse_reply(raw_cont, "hub-container-ollama--qwen2.5-coder:14b")
                    self.assertIn("Ollama local reply OK", "".join(x.get("text", "") for x in b_cont))
            finally:
                pair_srv.shutdown()
                pair_thread.join(3)

        fake_pair_mount = self.tmp / "compose_pair_dir"
        fake_pair_mount.mkdir(parents=True, exist_ok=True)
        (fake_pair_mount / "pair.json").write_text("{}", encoding="utf-8")
        (fake_pair_mount / "host.pem").write_text("CERT", encoding="utf-8")
        compose_cfg = local_setup.generate_local_compose(
            ["workbench", "paper", "science", "typesetter"],
            port=57043,
            host_pair_dir=fake_pair_mount,
        )
        web_svc = compose_cfg["services"]["sciauto-web"]
        self.assertEqual(web_svc["environment"]["SCIAUTO_HOST_PAIR"], "/run/sciauto-host-pair")
        self.assertTrue(any(":/run/sciauto-host-pair:ro" in v for v in web_svc["volumes"]))
        for sandbox_name in ("sciauto-science-runner", "sciauto-typesetter", "sciauto-paper-mcp"):
            svc = compose_cfg["services"][sandbox_name]
            self.assertNotIn("SCIAUTO_HOST_PAIR", svc.get("environment", {}))
            self.assertFalse(any("sciauto-host-pair" in v for v in svc.get("volumes", [])))

    @staticmethod
    def _yield_reader_scope(lib, key):
        from contextlib import contextmanager

        orig_selected = Library.selected

        @contextmanager
        def _cm():
            import dataclasses

            with orig_selected(lib, key) as (proj, lease, jobs):
                reader = dataclasses.replace(lease, role="reader")
                yield proj, reader, jobs

        return _cm()


if __name__ == "__main__":
    unittest.main()
