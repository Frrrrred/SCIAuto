"""Stage 1 TDD Suite (`sciauto-v1-ccswitch-unification-and-lean-security-audit-v12`):
- First-class CC Switch discovery, `x-api-key` handshake, stack channel admission (including user-managed `ccs-claude-a6api--*`), and SSE/429 streaming relay (`workbench.cc_switch_client` + `workbench.models`);
- Strict URI `mode=ro` read-only SQLite traffic & package quota ledger with zero secret leakage (`settings_config`, `x-api-key`, `credential`, `email` physically excluded);
- Docker `HostPair` `/v1/cc-switch-status` + `/v1/models` + `/v1/messages` transparent bridge;
- Lean engineering pruning: removal of `agy_acp_client.py`, `codex_gateway.py`, and hardcoded fake preset tiers (`_EXTRA_CATALOG_TIERS` / `BASE_AGY_MODELS`), keeping clean local Ollama / OpenAI-compatible fallback.
"""
from __future__ import annotations

from contextlib import closing
from datetime import datetime, timezone
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
import os
from pathlib import Path
import socket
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
import local_lab_rpc
from sciauto import catalog, messages, route_policy
from sciauto.contracts import DomainError
from workbench import host_pair, models, provider_hub, telemetry, wire


CONTRACT_SECRET = "ccs-contract-super-secret-key-987654321"
UPSTREAM_PROVIDER_SECRET = "sk-upstream-provider-plaintext-secret-do-not-leak"
AGY_OAUTH_SECRET = "ya29.super-secret-agy-oauth-token-do-not-leak"


def _create_mock_ccswitch_home(base_dir: Path, proxy_port: int) -> Path:
    cc_home = base_dir / ".cc-switch"
    cc_home.mkdir(parents=True, exist_ok=True)

    today = datetime.now(timezone.utc).strftime("%Y-%m-%d")
    ym = today[:7]

    (cc_home / "live-state.json").write_text(
        json.dumps(
            {
                "version": 1,
                "apps": {
                    "claude": {
                        "mode": "proxy",
                        "contract": {"version": 1, "key": CONTRACT_SECRET, "exclusive": True},
                        "stack": {
                            "enabled": True,
                            "members": ["prov-a6api", "prov-codex"],
                            "keys": {"prov-a6api": "stk-secret-1", "prov-codex": "stk-secret-2"},
                        },
                    }
                },
            },
            ensure_ascii=False,
        ),
        encoding="utf-8",
    )

    (cc_home / "agy_accounts.json").write_text(
        json.dumps(
            {
                "version": 1,
                "accounts": {
                    "acc-1": {
                        "sub": "1234567890",
                        "email": "private-researcher@example.edu",
                        "name": "Private Researcher",
                        "credential": {"access_token": AGY_OAUTH_SECRET},
                        "last_quota": {
                            "tool": "agy",
                            "success": True,
                            "tiers": [
                                {"name": "agy_gemini_five_hour", "utilization": 18.5, "resetsAt": "2026-12-08T22:00:00Z"},
                                {"name": "agy_gemini_weekly", "utilization": 82.4, "resetsAt": "2026-12-12T22:00:00Z"},
                            ],
                        },
                    }
                },
            },
            ensure_ascii=False,
        ),
        encoding="utf-8",
    )

    (cc_home / "settings.json").write_text(
        json.dumps(
            {
                "enableLocalProxy": True,
                "enableStackMode": True,
                "enableFailoverToggle": True,
                "codexQuotaProtection": {"enabled": True, "fiveHourThreshold": 95, "weeklyThreshold": 98},
            },
            ensure_ascii=False,
        ),
        encoding="utf-8",
    )

    db_path = cc_home / "cc-switch.db"
    with closing(sqlite3.connect(db_path)) as db, db:
        db.executescript(
            """
            CREATE TABLE providers (
                id TEXT, app_type TEXT, name TEXT, settings_config TEXT,
                website_url TEXT, category TEXT, created_at TEXT, sort_index INTEGER,
                notes TEXT, icon TEXT, icon_color TEXT, meta TEXT,
                is_current INTEGER, in_failover_queue INTEGER,
                cost_multiplier TEXT, limit_daily_usd TEXT, limit_monthly_usd TEXT, provider_type TEXT
            );
            CREATE TABLE proxy_config (
                app_type TEXT PRIMARY KEY, proxy_enabled INTEGER, listen_address TEXT, listen_port INTEGER,
                enable_logging INTEGER, enabled INTEGER, auto_failover_enabled INTEGER, max_retries INTEGER
            );
            CREATE TABLE usage_daily_rollups (
                date TEXT, app_type TEXT, provider_id TEXT, model TEXT, request_model TEXT, pricing_model TEXT,
                request_count INTEGER, success_count INTEGER, input_tokens INTEGER, output_tokens INTEGER,
                cache_read_tokens INTEGER, cache_creation_tokens INTEGER, total_cost_usd TEXT, avg_latency_ms REAL,
                input_token_semantics INTEGER
            );
            CREATE TABLE proxy_request_logs (
                id INTEGER PRIMARY KEY AUTOINCREMENT, provider_id TEXT, app_type TEXT, model TEXT,
                status_code INTEGER, input_tokens INTEGER, output_tokens INTEGER, cache_read_tokens INTEGER,
                total_cost_usd TEXT, created_at TEXT
            );
            """
        )
        db.execute(
            "INSERT INTO proxy_config VALUES ('claude', 1, '127.0.0.1', ?, 1, 1, 1, 6)",
            (proxy_port,),
        )
        db.execute(
            "INSERT INTO providers(id, app_type, name, settings_config, is_current, in_failover_queue, cost_multiplier, limit_daily_usd, limit_monthly_usd, provider_type) VALUES (?,?,?,?,?,?,?,?,?,?)",
            (
                "prov-a6api",
                "claude",
                "A6API",
                json.dumps({"apiKey": UPSTREAM_PROVIDER_SECRET}),
                1,
                1,
                "1.0",
                "20.0",
                "200.0",
                "anthropic",
            ),
        )
        db.execute(
            "INSERT INTO providers(id, app_type, name, settings_config, is_current, in_failover_queue, cost_multiplier, limit_daily_usd, limit_monthly_usd, provider_type) VALUES (?,?,?,?,?,?,?,?,?,?)",
            (
                "prov-codex",
                "claude",
                "SCIAuto · Codex",
                json.dumps({"oauthToken": UPSTREAM_PROVIDER_SECRET}),
                0,
                1,
                "1.0",
                "50.0",
                "500.0",
                "openai_responses",
            ),
        )
        db.execute(
            "INSERT INTO usage_daily_rollups VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
            (
                today,
                "claude",
                "prov-a6api",
                "claude-opus-5-5",
                "ccs-claude-a6api--claude-opus-5-5[1m]",
                "claude-opus-5-5",
                42,
                42,
                180000,
                32000,
                640000,
                0,
                "16.50",
                1420.0,
                1,
            ),
        )
        db.execute(
            "INSERT INTO usage_daily_rollups VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
            (
                f"{ym}-01" if today != f"{ym}-01" else today,
                "claude",
                "prov-codex",
                "gpt-6.2-sol",
                "ccs-claude-openai--gpt-6.2-sol",
                "gpt-6.2-sol",
                110,
                108,
                520000,
                95000,
                1200000,
                0,
                "28.25",
                980.0,
                2,
            ),
        )
    return cc_home


class _MockCCSwitchProxyHandler(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"

    def log_message(self, *_args):
        pass

    def _send_json(self, status: int, doc: dict):
        raw = json.dumps(doc, ensure_ascii=False).encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(raw)))
        self.send_header("Connection", "close")
        self.end_headers()
        self.wfile.write(raw)

    def do_GET(self):
        if self.path == "/health":
            return self._send_json(200, {"status": "healthy"})
        if self.path.startswith("/v1/models"):
            # Must NOT leak SCIAuto internal client header
            if self.headers.get("X-SCIAuto-Client"):
                return self._send_json(400, {"error": {"type": "protocol_leak", "message": "internal header leaked"}})
            # Simulate real CC Switch behavior: missing x-api-key returns {"models": []}
            if self.headers.get("x-api-key") != CONTRACT_SECRET:
                return self._send_json(200, {"models": []})
            return self._send_json(
                200,
                {
                    "data": [
                        {
                            "type": "model",
                            "id": "ccs-claude-a6api--claude-opus-5-5[1m]",
                            "display_name": "claude-opus-5-5（A6API）",
                            "description": "A6API · claude-opus-5-5 · 1M",
                        },
                        {
                            "type": "model",
                            "id": "ccs-claude-openai--gpt-6.2-sol",
                            "display_name": "gpt-6.2-sol（SCIAuto · Codex）",
                            "description": "SCIAuto · Codex · gpt-6.2-sol · 272K",
                        },
                        {
                            "type": "model",
                            "id": "ccs-claude-openai--gpt-6.1-sol",
                            "display_name": "gpt-6.1-sol（SCIAuto · Codex）",
                            "description": "SCIAuto · Codex · gpt-6.1-sol · 272K",
                        },
                    ],
                    "has_more": False,
                },
            )
        self._send_json(404, {"error": "not found"})

    def do_POST(self):
        if self.path == "/v1/messages":
            if self.headers.get("X-SCIAuto-Client"):
                return self._send_json(400, {"error": {"type": "protocol_leak", "message": "internal header leaked"}})
            if self.headers.get("x-api-key") != CONTRACT_SECRET:
                return self._send_json(401, {"type": "error", "error": {"type": "authentication_error", "message": "missing x-api-key"}})
            length = int(self.headers.get("Content-Length") or "0")
            body = json.loads(self.rfile.read(length).decode("utf-8"))
            self.server.recorded_messages.append(body)
            req_model = body.get("model", "")

            if req_model == "ccs-claude-openai--gpt-6.1-sol":
                return self._send_json(
                    429,
                    {
                        "type": "error",
                        "error": {
                            "type": "usage_limit_reached",
                            "message": "The usage limit has been reached",
                            "plan_type": "prolite",
                            "resets_in_seconds": 3600,
                        },
                    },
                )

            upstream_slug = "claude-opus-5-5" if "opus-5-5" in req_model else "gpt-6.2-sol"
            evs = [
                (
                    "message_start",
                    {
                        "type": "message_start",
                        "message": {
                            "id": "msg_ccs_live_1",
                            "role": "assistant",
                            "model": upstream_slug,
                            "content": [],
                            "usage": {"input_tokens": 64, "cache_read_input_tokens": 128},
                        },
                    },
                ),
                ("content_block_start", {"type": "content_block_start", "index": 0, "content_block": {"type": "thinking", "thinking": ""}}),
                ("content_block_delta", {"type": "content_block_delta", "index": 0, "delta": {"type": "thinking_delta", "thinking": "Routing via CC Switch stack."}}),
                ("content_block_stop", {"type": "content_block_stop", "index": 0}),
                ("content_block_start", {"type": "content_block_start", "index": 1, "content_block": {"type": "text", "text": ""}}),
                ("content_block_delta", {"type": "content_block_delta", "index": 1, "delta": {"type": "text_delta", "text": f"CC Switch reply from {upstream_slug}"}}),
                ("content_block_stop", {"type": "content_block_stop", "index": 1}),
                ("message_delta", {"type": "message_delta", "delta": {"stop_reason": "end_turn"}, "usage": {"output_tokens": 18}}),
                ("message_stop", {"type": "message_stop"}),
            ]
            raw_sse = b"".join(f"event: {k}\r\ndata: {json.dumps(v)}\r\n\r\n".encode("utf-8") for k, v in evs)
            self.send_response(200)
            self.send_header("Content-Type", "text/event-stream")
            self.send_header("Content-Length", str(len(raw_sse)))
            self.send_header("Connection", "close")
            self.end_headers()
            self.wfile.write(raw_sse)
            return
        self._send_json(404, {"error": "not found"})


class TestV12Stage1CCSwitchUnifiedGateway(unittest.TestCase):
    def setUp(self):
        telemetry.reset_all()
        self.tmp = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.cc_srv = ThreadingHTTPServer(("127.0.0.1", 0), _MockCCSwitchProxyHandler)
        self.cc_srv.recorded_messages = []
        self.cc_thread = Thread(target=self.cc_srv.serve_forever, daemon=True)
        self.cc_thread.start()
        self.addCleanup(self.cc_srv.server_close)
        self.addCleanup(self.cc_srv.shutdown)

        self.cc_port = self.cc_srv.server_address[1]
        self.cc_home = _create_mock_ccswitch_home(self.tmp, self.cc_port)

        self.env_patch = patch.dict(
            os.environ,
            {
                "SCIAUTO_CC_SWITCH_HOME": str(self.cc_home),
                "SCIAUTO_CREDENTIALS_DIR": str(self.tmp / "creds"),
            },
            clear=False,
        )
        self.env_patch.start()
        self.addCleanup(self.env_patch.stop)

    def test_1_lean_pruning_removes_redundant_cli_wrappers_and_fake_presets(self):
        self.assertFalse((ROOT / "workbench" / "agy_acp_client.py").exists(), "agy_acp_client.py must be retired")
        self.assertFalse((ROOT / "workbench" / "codex_gateway.py").exists(), "codex_gateway.py must be retired")
        self.assertFalse(hasattr(local_lab_rpc, "_EXTRA_CATALOG_TIERS"), "_EXTRA_CATALOG_TIERS fake presets must be removed")

    def test_2_readonly_ccswitch_ledger_aggregates_packages_and_leaks_zero_secrets(self):
        from workbench import cc_switch_client

        db_file = self.cc_home / "cc-switch.db"
        snap = cc_switch_client.read_traffic_and_quota_snapshot(cc_home=self.cc_home)
        serialized = json.dumps(snap, ensure_ascii=False)

        # Zero secret or PII leakage!
        self.assertNotIn(CONTRACT_SECRET, serialized)
        self.assertNotIn(UPSTREAM_PROVIDER_SECRET, serialized)
        self.assertNotIn(AGY_OAUTH_SECRET, serialized)
        self.assertNotIn("private-researcher@example.edu", serialized)
        self.assertTrue(db_file.is_file())

        # Accurate package & traffic rollup
        self.assertTrue(snap["configured"])
        self.assertEqual(snap["listenPort"], self.cc_port)
        self.assertGreaterEqual(snap["today"]["costUsd"], 16.5)
        self.assertGreaterEqual(snap["month"]["costUsd"], 44.75)

        prov_by_id = {p["id"]: p for p in snap["providers"]}
        self.assertIn("prov-a6api", prov_by_id)
        a6 = prov_by_id["prov-a6api"]
        self.assertEqual(a6["limitDailyUsd"], 20.0)
        self.assertAlmostEqual(a6["dailyUtilizationPct"], 82.5, places=1)
        self.assertEqual(a6["budgetState"], "warn")  # >= 80% warning

        # 5h & weekly quota tiers + Codex quota protection
        tiers = {t["name"]: t for t in snap["quotaTiers"]}
        self.assertAlmostEqual(tiers["agy_gemini_five_hour"]["utilizationPct"], 18.5, places=1)
        self.assertAlmostEqual(tiers["agy_gemini_weekly"]["utilizationPct"], 82.4, places=1)
        self.assertTrue(snap["codexQuotaProtection"]["enabled"])
        self.assertEqual(snap["codexQuotaProtection"]["fiveHourThreshold"], 95)

    def test_3_gateway_handshakes_ccswitch_admits_managed_stack_models_and_blocks_unverified_relays(self):
        hub = provider_hub.ProviderHub(credentials_dir=self.tmp / "creds")
        srv, ep = models.start_gateway(provider_hub=hub)
        self.addCleanup(srv.server_close)
        self.addCleanup(srv.shutdown)

        cat = models.Manager().catalogue(ep)
        ids = [m.id for m in cat.items]
        self.assertIn("ccs-claude-a6api--claude-opus-5-5[1m]", ids)
        self.assertIn("ccs-claude-openai--gpt-6.2-sol", ids)

        # User-enabled CC Switch model (including ccs-claude-a6api--*) streams end-to-end!
        opus_model = next(m for m in cat.items if m.id == "ccs-claude-a6api--claude-opus-5-5[1m]")
        receipt = messages.Round()
        usage = {}
        chunks = []
        with models.Manager().connect(ep) as owner:
            body = models.message_body(opus_model, [{"role": "user", "content": "Hello CC Switch"}])
            reason, blocks = wire.streaming(
                owner,
                body,
                opus_model,
                lambda w: w(),
                receipt,
                lambda _i, txt: chunks.append(txt),
                lambda: None,
                usage=usage,
            )
        self.assertEqual(reason, "end_turn")
        self.assertEqual("".join(chunks), "CC Switch reply from claude-opus-5-5")
        self.assertEqual(usage.get("input_tokens"), 64 + 128)
        self.assertEqual(usage.get("cache_read_input_tokens"), 128)
        self.assertEqual(usage.get("output_tokens"), 18)

        # Unverified / spoofed external A6API relay NOT published by CC Switch is STILL blocked!
        with self.assertRaises(DomainError) as ctx:
            hub.probe_provider(
                {
                    "name": "Bare External A6API",
                    "protocol": "openai_compatible",
                    "baseUrl": "https://api.a6api.com/v1",
                    "apiKey": "sk-bare-123456",
                }
            )
        self.assertEqual(ctx.exception.http_status, 403)

    def test_model_grant_without_provider_management_allows_selection_but_no_host_ledger(self):
        allowed = "ccs-claude-openai--gpt-6.2-sol"
        host = provider_hub.ProviderHub(credentials_dir=self.tmp / "creds")
        server, endpoint = models.start_gateway(provider_hub=host)
        self.addCleanup(server.server_close)
        self.addCleanup(server.shutdown)
        folder = self.tmp / "restricted"
        with host_pair.paired_server(endpoint, folder, [allowed]) as pair:
            thread = Thread(target=pair.serve_forever, kwargs={"poll_interval": 0.02})
            thread.start()
            try:
                client = host_pair.HostPair(folder, host="127.0.0.1")
                local = provider_hub.ProviderHub(credentials_dir=self.tmp / "local", cc_home=self.tmp / "empty")
                bridge, target = models.start_gateway(host_pair=client, provider_hub=local, cc_resolver=lambda: None)
                self.addCleanup(bridge.server_close)
                self.addCleanup(bridge.shutdown)
                lib = Library(self.tmp / "projects", (), endpoint=target)
                self.addCleanup(lib.notebooks.close_all)
                pid = lib.create("配对测试")["id"]
                cid = lib.new_chat(pid)["id"]
                for op in ("status", "status_live"):
                    result = lib.model_providers_rpc(pid, op, {})
                    self.assertTrue(result["hostPairActive"])
                    self.assertTrue(result["hostPairReadOnly"])
                    self.assertEqual([m["id"] for m in result["hostGateway"]["models"]], [allowed])
                catalog = lib.models(pid, cid)
                self.assertEqual([m["id"] for m in catalog["items"]], [allowed])
                self.assertEqual(lib.choose(pid, cid, catalog["version"], allowed)["model"], allowed)
                with client._response("/v1/cc-switch-status", expect_json=True) as reply:
                    snapshot = json.loads(reply.read())["ccSwitch"]
                self.assertNotIn("providers", snapshot)
                self.assertNotIn("today", snapshot)
                self.assertEqual(local_lab_rpc.quota_payload(lib)["observationScope"], "local-process-egress")
                pair.expires = 0
                self.assertFalse(lib.model_providers_rpc(pid, "status", {})["hostPairActive"])
                self.assertFalse(self.cc_srv.recorded_messages)
            finally:
                pair.shutdown()
                thread.join(5)

    def test_4_host_pair_bridges_ccswitch_models_quota_and_429_errors_into_container(self):
        hub = provider_hub.ProviderHub(credentials_dir=self.tmp / "creds")
        host_srv, host_ep = models.start_gateway(provider_hub=hub)
        self.addCleanup(host_srv.server_close)
        self.addCleanup(host_srv.shutdown)

        pair_dir = self.tmp / "pair-mount"
        with patch.object(host_pair, "HOST", "127.0.0.1"), host_pair.managed_pair_server(
            host_ep, pair_dir, provider_hub=hub
        ) as pair_srv:
            t_pair = Thread(target=pair_srv.serve_forever, daemon=True)
            t_pair.start()
            try:
                client = host_pair.HostPair(pair_dir)
                container_hub = provider_hub.ProviderHub(credentials_dir=self.tmp / "container-creds")
                cont_srv, cont_ep = models.start_gateway(
                    host_pair=client,
                    provider_hub=container_hub,
                    cc_resolver=lambda: None,
                )
                self.addCleanup(cont_srv.server_close)
                self.addCleanup(cont_srv.shutdown)

                # Container sees host CC Switch models including ccs-claude-a6api--*
                cont_cat = models.Manager().catalogue(cont_ep)
                cont_ids = [m.id for m in cont_cat.items]
                self.assertIn("ccs-claude-a6api--claude-opus-5-5[1m]", cont_ids)
                self.assertIn("ccs-claude-openai--gpt-6.1-sol", cont_ids)

                # Container Library RPC & quota_payload receive host CC Switch traffic/package ledger with 0 secrets
                lib_root = self.tmp / "lib-root"
                lib_root.mkdir(parents=True, exist_ok=True)
                lib = Library(lib_root, (), endpoint=cont_ep)
                self.addCleanup(lib.notebooks.close_all)
                lib._provider_hub = container_hub
                lib._host_pair = client
                prov_status = lib.model_providers_rpc("", "status", {})
                self.assertTrue(prov_status["hostPairActive"])
                self.assertTrue(prov_status["ccSwitch"]["running"])
                self.assertGreaterEqual(prov_status["ccSwitch"]["today"]["costUsd"], 16.5)
                self.assertNotIn(CONTRACT_SECRET, json.dumps(prov_status))
                self.assertNotIn(UPSTREAM_PROVIDER_SECRET, json.dumps(prov_status))

                quota = local_lab_rpc.quota_payload(lib)
                self.assertTrue(quota.get("ccSwitch", {}).get("configured"))
                self.assertEqual(len([r for r in quota["catalog"] if r.get("catalogState") == "preset"]), 0)

                # Upstream 429 quota limit error from CC Switch propagates cleanly through HostPair as HTTP 429 ServiceResponseError!
                limited_model = next(m for m in cont_cat.items if m.id == "ccs-claude-openai--gpt-6.1-sol")
                with self.assertRaises(catalog.ServiceResponseError) as err_ctx, models.Manager().connect(cont_ep) as owner:
                    body = models.message_body(limited_model, [{"role": "user", "content": "Test 429"}])
                    wire.streaming(owner, body, limited_model, lambda w: w(), messages.Round(), lambda *_: None, lambda: None)
                self.assertEqual(err_ctx.exception.status, 429)
            finally:
                pair_srv.shutdown()
                t_pair.join(5)


if __name__ == "__main__":
    unittest.main()
