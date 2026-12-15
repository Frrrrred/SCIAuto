"""Stage 3 adversarial & regression tests for v12 security fixes, anti-shortcut closures, and RPC deduplication."""
from __future__ import annotations

from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
import os
from pathlib import Path
import socket
import sqlite3
import subprocess
import sys
from tempfile import TemporaryDirectory
import threading
import time
import unittest
from unittest import mock
from uuid import uuid4

REPO_ROOT = Path(__file__).resolve().parents[2]
FRONTEND_DIR = REPO_ROOT / "frontend"
for p in (str(REPO_ROOT), str(FRONTEND_DIR)):
    if p not in sys.path:
        sys.path.insert(0, p)

from sciauto import catalog, route_policy
from sciauto.contracts import DomainError
from workbench import academic_closures, automations, host_pair, provider_hub
from release.desktop import local_setup
import local_backend


class Stage3SecurityAndAntiShortcutTests(unittest.TestCase):
    def test_v1_dns_rebinding_and_redirect_ssrf_blocked(self):
        connect_attempts = []
        orig_create_conn = socket.create_connection

        def _spy_create_conn(address, *args, **kwargs):
            connect_attempts.append(address)
            return orig_create_conn(address, *args, **kwargs)

        # 1. DNS Rebinding returning link-local metadata IP (169.254.169.254) for public hostname
        fake_metadata_dns = [(socket.AF_INET, socket.SOCK_STREAM, socket.IPPROTO_TCP, "", ("169.254.169.254", 443))]
        with mock.patch("socket.getaddrinfo", return_value=fake_metadata_dns), mock.patch(
            "socket.create_connection", side_effect=_spy_create_conn
        ):
            with self.assertRaises(DomainError) as ctx1:
                provider_hub._http_json_get("https://rebind-meta.example.com/v1/models", {})
            self.assertEqual(ctx1.exception.code, "ssrf_blocked")
            self.assertEqual(ctx1.exception.http_status, 403)

            with self.assertRaises(DomainError) as ctx2:
                provider_hub._open_streaming_post("https://rebind-meta.example.com/v1/chat/completions", {}, {"model": "m"})
            self.assertEqual(ctx2.exception.code, "ssrf_blocked")
            self.assertEqual(ctx2.exception.http_status, 403)

        # 2. DNS Rebinding returning RFC1918 private IP (10.20.30.40) for public hostname
        fake_priv_dns = [(socket.AF_INET, socket.SOCK_STREAM, socket.IPPROTO_TCP, "", ("10.20.30.40", 443))]
        with mock.patch("socket.getaddrinfo", return_value=fake_priv_dns), mock.patch(
            "socket.create_connection", side_effect=_spy_create_conn
        ):
            with self.assertRaises(DomainError) as ctx3:
                provider_hub._http_json_get("https://rebind-lan.example.com/v1/models", {})
            self.assertEqual(ctx3.exception.code, "ssrf_blocked")
            self.assertEqual(ctx3.exception.http_status, 403)

        self.assertEqual(connect_attempts, [], "Zero TCP sockets may open when DNS resolves to forbidden/private IPs")

        # 3. 302 Redirect SSRF to cloud metadata endpoint
        class _RedirectHandler(BaseHTTPRequestHandler):
            def log_message(self, *_args):
                return

            def do_GET(self):
                self.send_response(302)
                self.send_header("Location", "http://169.254.169.254/latest/meta-data/iam/security-credentials/")
                self.send_header("Content-Length", "0")
                self.end_headers()

            def do_POST(self):
                _ = self.rfile.read(int(self.headers.get("Content-Length", "0") or 0))
                self.send_response(307)
                self.send_header("Location", "http://169.254.169.254/latest/api/token")
                self.send_header("Content-Length", "0")
                self.end_headers()

        srv = ThreadingHTTPServer(("127.0.0.1", 0), _RedirectHandler)
        t = threading.Thread(target=srv.serve_forever, daemon=True)
        t.start()
        try:
            port = srv.server_address[1]
            with self.assertRaises(DomainError) as r_get:
                provider_hub._http_json_get(f"http://127.0.0.1:{port}/v1/models", {})
            self.assertEqual(r_get.exception.code, "ssrf_redirect_blocked")
            self.assertEqual(r_get.exception.http_status, 403)

            with self.assertRaises(DomainError) as r_post:
                provider_hub._open_streaming_post(f"http://127.0.0.1:{port}/v1/chat/completions", {}, {"model": "x"})
            self.assertEqual(r_post.exception.code, "ssrf_redirect_blocked")
            self.assertEqual(r_post.exception.http_status, 403)
        finally:
            srv.shutdown()
            srv.server_close()

    def test_v2_and_v4_host_pair_cert_hot_rotation_and_429_passthrough(self):
        from workbench import cc_switch_client, models

        class _MockCCSwitchUpstream(BaseHTTPRequestHandler):
            def log_message(self, *_args):
                return

            def do_GET(self):
                if self.path in ("/health", "/v1/models"):
                    payload = json.dumps(
                        {
                            "data": [
                                {
                                    "type": "model",
                                    "id": "ccs-codex--gpt-5.4",
                                    "display_name": "GPT-5.4 (CC Switch)",
                                    "description": "CC Switch · Codex · 272K",
                                }
                            ],
                            "has_more": False,
                        }
                    ).encode("utf-8")
                    self.send_response(200)
                    self.send_header("Content-Type", "application/json")
                    self.send_header("Content-Length", str(len(payload)))
                    self.end_headers()
                    self.wfile.write(payload)
                    return
                self.send_response(404)
                self.end_headers()

            def do_POST(self):
                _ = self.rfile.read(int(self.headers.get("Content-Length", "0") or 0))
                err_body = json.dumps(
                    {
                        "error": {
                            "type": "rate_limit_error",
                            "message": "CC Switch daily quota exceeded ($15.00/$15.00) for key sk-secretleak9988776655443322",
                        }
                    }
                ).encode("utf-8")
                self.send_response(429)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(err_body)))
                self.end_headers()
                self.wfile.write(err_body)

        upstream = ThreadingHTTPServer(("127.0.0.1", 0), _MockCCSwitchUpstream)
        ut = threading.Thread(target=upstream.serve_forever, daemon=True)
        ut.start()
        try:
            with TemporaryDirectory() as tmp:
                tmp_p = Path(tmp)
                cc_home = tmp_p / "cc-home"
                cc_home.mkdir()
                (cc_home / "live-state.json").write_text(
                    json.dumps(
                        {
                            "apps": {
                                "claude": {
                                    "mode": "proxy",
                                    "contract": {"key": "ccs-contract-secret-token-2026"},
                                    "stack": {"enabled": True, "keys": ["ccs-contract-secret-token-2026"]},
                                }
                            }
                        }
                    ),
                    encoding="utf-8",
                )
                db = sqlite3.connect(cc_home / "cc-switch.db")
                try:
                    db.execute(
                        "CREATE TABLE proxy_config (app_type TEXT PRIMARY KEY, proxy_enabled INTEGER, listen_address TEXT, listen_port INTEGER)"
                    )
                    db.execute(
                        "INSERT INTO proxy_config VALUES ('claude', 1, '127.0.0.1', ?)",
                        (upstream.server_port,),
                    )
                    db.commit()
                finally:
                    db.close()

                hub = provider_hub.ProviderHub(credentials_dir=tmp_p / "creds", cc_home=cc_home)
                host_srv, host_ep = models.start_gateway(provider_hub=hub)
                try:
                    pair_dir = tmp_p / "host-pair"
                    with mock.patch.object(host_pair, "HOST", "localhost"), host_pair.managed_pair_server(
                        host_ep, pair_dir, provider_hub=hub, lease_seconds=3600
                    ) as srv:
                        st = threading.Thread(target=srv.serve_forever, daemon=True)
                        st.start()
                        try:
                            client = host_pair.HostPair(pair_dir, host="localhost")
                            models_before = client.catalog()
                            self.assertEqual([m["id"] for m in models_before], ["ccs-codex--gpt-5.4"])

                            pair_json = pair_dir / "pair.json"
                            host_pem = pair_dir / "host.pem"
                            old_doc = json.loads(pair_json.read_text("utf-8"))
                            old_pem = host_pem.read_text("utf-8")

                            # When > 7 days remain, only lease is extended (no unnecessary cert churn)
                            no_rot = local_setup.renew_host_pair_lease_and_cert(
                                srv, pair_dir, lease_sec=7200, now_ts=float(srv.cert_expires_at - 20 * 86400)
                            )
                            self.assertFalse(no_rot["rotatedCert"])

                            # Simulate < 7 days left on the 30-day X.509 cert -> automatic hot rotation!
                            rot = local_setup.renew_host_pair_lease_and_cert(
                                srv, pair_dir, lease_sec=7200, now_ts=float(srv.cert_expires_at - 3 * 86400)
                            )
                            self.assertTrue(rot["rotatedCert"])
                            new_doc = json.loads(pair_json.read_text("utf-8"))
                            new_pem = host_pem.read_text("utf-8")
                            self.assertNotEqual(new_doc["sha256"], old_doc["sha256"])
                            self.assertNotEqual(new_pem, old_pem)

                            # Existing HostPair client seamlessly reloads new host.pem & sha256 pin without restart
                            models_after = client.catalog()
                            self.assertEqual([m["id"] for m in models_after], ["ccs-codex--gpt-5.4"])

                            # Upstream 429 quota error is forwarded as HTTP 429 with secret bytes scrubbed
                            class _CaptureDownstream:
                                def __init__(self):
                                    self.chunks: list[bytes] = []

                                def sendall(self, data: bytes):
                                    self.chunks.append(bytes(data))

                            cap = _CaptureDownstream()
                            client.messages(
                                {"model": "ccs-codex--gpt-5.4", "stream": True, "messages": [{"role": "user", "content": "hi"}]},
                                cap,
                            )
                            raw_err = b"".join(cap.chunks).decode("utf-8", errors="replace")
                            self.assertTrue(raw_err.startswith("HTTP/1.1 429 "), msg=raw_err)
                            self.assertIn("daily quota exceeded", raw_err)
                            self.assertNotIn("sk-secretleak", raw_err)
                            self.assertNotIn("ccs-contract-secret-token", raw_err)
                        finally:
                            srv.shutdown()
                finally:
                    host_srv.shutdown()
                    host_srv.server_close()
        finally:
            upstream.shutdown()
            upstream.server_close()

    def test_v5_local_setup_cli_state_and_runtime_dir_flags(self):
        script = REPO_ROOT / "release/desktop/local_setup.py"
        for subcmd in ("configure", "ensure-docker", "ensure-renderer", "ensure-host-pair"):
            proc = subprocess.run(
                [sys.executable, str(script), subcmd, "--help"],
                capture_output=True,
                text=True,
                timeout=15,
            )
            self.assertEqual(proc.returncode, 0, msg=f"{subcmd} --help failed: {proc.stderr}")
            self.assertIn("--runtime-dir", proc.stdout)
            self.assertIn("--state-dir", proc.stdout)

        with TemporaryDirectory() as tmp:
            proc_stop = subprocess.run(
                [sys.executable, str(script), "stop-host-pair", "--state-dir", tmp],
                capture_output=True,
                text=True,
                timeout=15,
            )
            self.assertEqual(proc_stop.returncode, 0, msg=proc_stop.stderr)

    def test_s2_peer_review_rebuttal_real_evidence_verification(self):
        with TemporaryDirectory() as tmp:
            ws = Path(tmp)
            (ws / "results").mkdir()
            (ws / "results/ablation_table.csv").write_text("method,psnr\nours,38.4\n", encoding="utf-8")

            res = academic_closures.build_peer_review_rebuttal(
                ws,
                comments="Reviewer 1: Provide quantitative ablation evidence.",
                evidence="Verified in results/ablation_table.csv:L2; compare with results/nonexistent_table.csv and ../outside_secret.csv.",
                manuscript_title="4D-STEM Ptychography",
            )
            self.assertTrue(res["ok"])
            self.assertEqual(res["evidenceRefs"], ["results/ablation_table.csv:L2"])
            self.assertIn("results/nonexistent_table.csv", res["missingEvidenceRefs"])
            self.assertIn("../outside_secret.csv", res["missingEvidenceRefs"])
            self.assertIn("实证路径待核实警告", res["markdown"])
            self.assertIn("results/nonexistent_table.csv", res["markdown"])

    def test_s3_notebook_disk_ipynb_discovery_hydration_execution_and_save(self):
        with TemporaryDirectory() as tmp:
            lib = local_backend.Library(Path(tmp), [])
            try:
                proj = lib.create("DiskNotebookLab")
                pid = proj["id"]
                ws = Path(proj["workdir"])
                nb_dir = ws / "notebooks"
                nb_dir.mkdir(parents=True, exist_ok=True)
                alpha_doc = {
                    "nbformat": 4,
                    "nbformat_minor": 5,
                    "metadata": {},
                    "cells": [
                        {"id": "alpha1", "cell_type": "code", "metadata": {}, "outputs": [], "source": ["val = 21 * 2\n", "print(val)"]}
                    ],
                }
                beta_doc = {
                    "nbformat": 4,
                    "nbformat_minor": 5,
                    "metadata": {},
                    "cells": [
                        {"id": "beta1", "cell_type": "markdown", "metadata": {}, "source": ["## Experiment Beta"]},
                        {"id": "beta2", "cell_type": "code", "metadata": {}, "outputs": [], "source": ["print('beta-ok', 7 + 8)"]},
                    ],
                }
                (ws / "alpha.ipynb").write_text(json.dumps(alpha_doc), encoding="utf-8")
                (nb_dir / "beta.ipynb").write_text(json.dumps(beta_doc), encoding="utf-8")

                opened = lib.notebook(pid, "open", {})
                self.assertEqual(opened["ipynbFiles"], ["alpha.ipynb", "notebooks/beta.ipynb"])
                self.assertEqual(opened["activeFile"], "alpha.ipynb")
                self.assertEqual(len(opened["cells"]), 1)
                self.assertIn("val = 21 * 2", opened["cells"][0]["source"])

                loaded = lib.notebook(pid, "load-file", {"path": "notebooks/beta.ipynb"})
                self.assertEqual(loaded["activeFile"], "notebooks/beta.ipynb")
                self.assertEqual(len(loaded["cells"]), 2)
                self.assertTrue(loaded["cells"][0]["source"].startswith("# ## Experiment Beta"))

                code_cell_id = loaded["cells"][1]["id"]
                edited = lib.notebook(
                    pid,
                    "edit",
                    {"revision": loaded["revision"], "cell": code_cell_id, "code": "ans = 19 + 23\nprint('SYNCED_ANS=', ans)"},
                )
                ran = lib.notebook(
                    pid,
                    "run",
                    {"revision": edited["revision"], "cell": code_cell_id, "intent": uuid4().hex},
                )
                out_texts = "".join(
                    o.get("text", "") if isinstance(o.get("text"), str) else "".join(o.get("text") or [])
                    for o in ran["cells"][1]["outputs"]
                )
                self.assertIn("SYNCED_ANS= 42", out_texts)

                saved = lib.notebook(pid, "save", {"revision": ran["revision"]})
                self.assertEqual(saved["file"], "notebooks/beta.ipynb")
                disk_after = json.loads((nb_dir / "beta.ipynb").read_text(encoding="utf-8"))
                self.assertIn("SYNCED_ANS=", "".join(disk_after["cells"][1]["source"]))

                with self.assertRaises(( ValueError, PermissionError, Exception )) as bad_ctx:
                    lib.notebook(pid, "load-file", {"path": "../escape.ipynb"})
                self.assertTrue(bad_ctx.exception is not None)
            finally:
                lib.notebooks.close_all()

    def test_s4_s5_and_r3_inline_edit_model_linkage_automation_watermark_and_rpc_unification(self):
        with TemporaryDirectory() as tmp:
            root = Path(tmp)
            # Prepare read-only mock CC Switch home with >= 80% high-watermark
            cc_home = root / "cc-home"
            cc_home.mkdir()
            db_path = cc_home / "cc-switch.db"
            conn = sqlite3.connect(db_path)
            try:
                conn.execute(
                    """
                    CREATE TABLE providers (
                        id TEXT PRIMARY KEY,
                        app_type TEXT,
                        name TEXT,
                        settings_config TEXT,
                        is_current INTEGER,
                        in_failover_queue INTEGER,
                        cost_multiplier TEXT,
                        limit_daily_usd TEXT,
                        limit_monthly_usd TEXT,
                        provider_type TEXT
                    )
                    """
                )
                conn.execute(
                    "INSERT INTO providers VALUES ('p1','codex','Codex Stack','{\"apiKey\":\"sk-top-secret-never-read\"}',1,1,'1.0','10.0','100.0','codex_oauth')"
                )
                today_str = time.strftime("%Y-%m-%d", time.gmtime())
                conn.execute(
                    """
                    CREATE TABLE usage_daily_rollups (
                        date TEXT, app_type TEXT, provider_id TEXT, model TEXT,
                        request_count INTEGER, success_count INTEGER,
                        input_tokens INTEGER, output_tokens INTEGER,
                        cache_read_tokens INTEGER, cache_creation_tokens INTEGER,
                        total_cost_usd TEXT, avg_latency_ms INTEGER
                    )
                    """
                )
                conn.execute(
                    "INSERT INTO usage_daily_rollups VALUES (?, 'codex', 'p1', 'gpt-5.4', 42, 42, 120000, 35000, 0, 0, '8.80', 420)",
                    (today_str,),
                )
                conn.commit()
            finally:
                conn.close()
            (cc_home / "agy_accounts.json").write_text(
                json.dumps(
                    {
                        "accounts": [
                            {
                                "email": "scientist@lab.org",
                                "disabled": False,
                                "last_quota": {
                                    "tiers": [
                                        {"name": "5h-window", "utilization": 91.0, "resetsAt": "2026-12-08T23:00:00Z"},
                                    ]
                                },
                            }
                        ]
                    }
                ),
                encoding="utf-8",
            )

            lib = local_backend.Library(root / "lib", [])
            try:
                proj = lib.create("LinkageLab")
                pid = proj["id"]
                chat_info = lib.new_chat(pid)
                cid = chat_info["id"]

                # Bind chat to a CC Switch stack model in SQLite
                route_policy.register_ccswitch_models(["ccs-claude-a6api--claude-sonnet-4-6", "ccs-codex--gpt-5.4"])
                with lib.selected(pid) as (project, _lease, _jobs), project.transaction(write=True) as db:
                    db.execute(
                        "UPDATE chats SET model=?, label=? WHERE id=?",
                        ("ccs-claude-a6api--claude-sonnet-4-6", "Claude Sonnet 4.6 (CC Switch)", cid),
                    )

                class _FakeCat:
                    items = (
                        catalog.PublishedModel("ccs-codex--gpt-5.4", "GPT-5.4 (CC Switch)"),
                        catalog.PublishedModel("ccs-claude-a6api--claude-sonnet-4-6", "Claude Sonnet 4.6 (CC Switch)"),
                    )
                    endpoint = ("127.0.0.1", 15721)

                captured_models = []

                def _fake_inline_port(_project, _lease, chosen, _cat, _messages, _system):
                    captured_models.append(chosen.id)
                    return "The probe current was stabilized at 120 pA across scans."

                with mock.patch.object(lib.manager, "catalogue", return_value=_FakeCat()), mock.patch.object(
                    lib, "inline_transform_answer", side_effect=_fake_inline_port
                ):
                    inline_res = lib.lab_resources(
                        pid,
                        "v9-inline-edit",
                        {
                            "chat": cid,
                            "action": "custom",
                            "instruction": "Tighten prose for academic Methods section",
                            "selectedText": "The probe current was kept around 120 pA during the experiment.",
                            "filePath": "paper.tex",
                        },
                    )
                self.assertTrue(inline_res["ok"])
                self.assertEqual(inline_res["executionMode"], "authorized_model")
                self.assertEqual(inline_res["selectedModel"], "ccs-claude-a6api--claude-sonnet-4-6")
                self.assertEqual(captured_models, ["ccs-claude-a6api--claude-sonnet-4-6"])

                # S5: environment_doctor automation links CC Switch >= 80% quota high-watermarks
                with mock.patch.dict(os.environ, {"SCIAUTO_CC_SWITCH_HOME": str(cc_home)}):
                    created = lib.lab_resources(
                        pid,
                        "v9-automations",
                        {"op": "create", "title": "Doctor Watermark Check", "template": "environment_doctor", "scheduleKind": "manual"},
                    )
                    rule_id = created["automation"]["id"]
                    run_out = lib.automations_rpc(pid, "run-now", {"id": rule_id})
                run_rec = run_out["run"]
                self.assertEqual(run_rec["status"], "attention")
                watermarks = run_rec["metrics"]["ccSwitchHighWatermarks"]
                self.assertTrue(any("88.0%" in w for w in watermarks), msg=f"Expected 88.0% daily watermark in {watermarks}")
                self.assertTrue(any("91" in w for w in watermarks), msg=f"Expected 91% 5h watermark in {watermarks}")
                serialized = json.dumps(run_out, ensure_ascii=False)
                self.assertNotIn("sk-top-secret-never-read", serialized)
                self.assertNotIn("scientist@lab.org", serialized)

                # R3: Shared RPC payload normalization table covers both HTTP routes and lab_resources aliases
                http_payload = {"project": pid}
                spec_http = local_backend.normalize_extension_rpc_payload("/local/model-providers", http_payload)
                self.assertEqual(spec_http, ("model_providers_rpc", "status"))
                self.assertEqual(http_payload, {"project": pid, "op": "status", "args": {}})
                spec_mux = local_backend.normalize_extension_rpc_payload("v11-model-providers", {})
                self.assertEqual(spec_mux, ("model_providers_rpc", "status"))
            finally:
                lib.notebooks.close_all()


if __name__ == "__main__":
    unittest.main()
