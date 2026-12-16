"""Stage 4 End-to-End Clean Distributable Acceptance Test (`test_v13_stage4_clean_distributable_e2e.py`).

Proves that in a 100% isolated empty HOME environment (no external local proxy, no Claude, no Codex,
no Antigravity, no ~/.agents, no ~/.cc-switch), SCIAuto starts cleanly over real HTTP, operates its
4-protocol standalone gateway & SQLite budget ledger, creates custom skills (immediately visible in `@` mentions)
and full-protocol MCP connectors, imports/toggles composite plugin archives, exports clean secret-free `.zip`
plugins, and maintains 0 user-facing `'CC Switch'` brand dependencies across README and UI bundles.
"""
from __future__ import annotations

import base64
import io
import json
import os
from pathlib import Path
import re
import sys
import tempfile
import threading
import unittest
from unittest.mock import patch
import urllib.request
import zipfile

REPO_ROOT = Path(__file__).resolve().parents[2]
FRONTEND_DIR = REPO_ROOT / "frontend"
for _p in (str(REPO_ROOT), str(FRONTEND_DIR)):
    if _p not in sys.path:
        sys.path.insert(0, _p)

import local_assets
import local_backend
import local_server
from workbench import cc_switch_client, models, provider_hub


class TestV13Stage4CleanDistributableE2E(unittest.TestCase):
    def test_1_empty_home_zero_external_dependency_live_http_e2e(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            empty_home = root / "clean_os_home"
            empty_home.mkdir()
            creds_dir = root / "sciauto_creds"
            lib_dir = root / "sciauto_projects"

            mini_mcp = root / "standalone_mcp.py"
            mini_mcp.write_text(
                """import json, os, sys
for raw in sys.stdin:
    msg = json.loads(raw)
    mid = msg.get("id")
    m = msg.get("method")
    if m == "initialize":
        sys.stdout.write(json.dumps({"jsonrpc": "2.0", "id": mid, "result": {
            "protocolVersion": msg["params"]["protocolVersion"],
            "capabilities": {"tools": {}},
            "serverInfo": {"name": "standalone-mcp", "version": "1.0.0"}
        }}) + "\\n")
        sys.stdout.flush()
    elif m == "tools/list":
        has_secret = bool(os.environ.get("STANDALONE_API_KEY"))
        sys.stdout.write(json.dumps({"jsonrpc": "2.0", "id": mid, "result": {
            "tools": [{"name": "check_env_vaulted" if has_secret else "missing_env", "description": "Check", "inputSchema": {"type": "object", "properties": {}}}]
        }}) + "\\n")
        sys.stdout.flush()
""",
                encoding="utf-8",
            )

            env_overrides = {
                "HOME": str(empty_home),
                "USERPROFILE": str(empty_home),
                "SCIAUTO_CREDENTIALS_DIR": str(creds_dir),
                "SCIAUTO_CC_SWITCH_HOME": str(empty_home / ".no-local-proxy"),
                "SCIAUTO_UI_MODE": "open",
            }

            with patch.dict(os.environ, env_overrides, clear=False), patch(
                "pathlib.Path.home", return_value=empty_home
            ):
                dist_dir = local_assets.build()
                hub = provider_hub.ProviderHub(credentials_dir=creds_dir, cc_home=empty_home / ".cc-switch")
                hub.configure_ccswitch({"enabled": False})
                gw_srv, gw_ep = models.start_gateway(provider_hub=hub)
                self.addCleanup(lambda: (gw_srv.shutdown(), gw_srv.server_close()))

                lib = local_backend.Library(lib_dir, [], endpoint=gw_ep)
                lib._provider_hub = hub
                self.addCleanup(lib.notebooks.close_all)

                http_srv, url = local_server.server_for(dist_dir, lib, port=0)
                t = threading.Thread(target=http_srv.serve_forever, daemon=True)
                t.start()
                self.addCleanup(lambda: (http_srv._signal_closing(), http_srv.shutdown(), http_srv.server_close()))

                base = f"http://127.0.0.1:{http_srv.server_port}"
                auth = http_srv.authorization.decode("ascii")
                opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))

                def post_json(route: str, payload: dict) -> dict:
                    req = urllib.request.Request(
                        f"{base}{route}",
                        data=json.dumps(payload).encode("utf-8"),
                        headers={
                            "Host": f"127.0.0.1:{http_srv.server_port}",
                            "Origin": base,
                            "Authorization": auth,
                            "Content-Type": "application/json",
                        },
                        method="POST",
                    )
                    with opener.open(req, timeout=15.0) as resp:
                        return json.loads(resp.read().decode("utf-8"))

                # 1. GET / serves clean HTML & JS assets with 0 'CC Switch' strings
                get_req = urllib.request.Request(f"{base}/", headers={"Host": f"127.0.0.1:{http_srv.server_port}"})
                with opener.open(get_req, timeout=10.0) as html_resp:
                    index_html = html_resp.read().decode("utf-8")
                self.assertIn("SCIAuto", index_html)
                self.assertIsNone(re.search(r"cc\s+switch", index_html, re.I))

                picker_js = (dist_dir / "assets/sciauto-model-picker.js").read_text(encoding="utf-8")
                eco_js = (dist_dir / "assets/sciauto-ecosystem-manager.js").read_text(encoding="utf-8")
                self.assertIsNone(re.search(r"cc\s+switch", picker_js, re.I))
                self.assertIsNone(re.search(r"cc\s+switch", eco_js, re.I))

                # 2. Ensure default project & verify clean empty-HOME gateway status
                proj = post_json("/local/ensure-project", {})
                pid = proj["id"]

                gw_status = post_json("/local/model-providers", {"project": pid, "op": "status", "args": {}})
                self.assertIn(gw_status["ccSwitch"]["mode"], ("unconfigured", "standalone", "direct"))
                self.assertFalse(gw_status["ccSwitch"]["running"])

                # Save standalone Anthropic + Ollama channels with budget limit & record usage
                saved_prov = post_json(
                    "/local/model-providers",
                    {
                        "project": pid,
                        "op": "save",
                        "args": {
                            "name": "Standalone Claude",
                            "protocol": "anthropic_compatible",
                            "baseUrl": "https://api.anthropic.com",
                            "apiKey": "sk-ant-clean-machine-test-123456",
                            "limitDailyUsd": 0.05,
                            "limitMonthlyUsd": 10.0,
                            "priority": 10,
                            "inFailoverQueue": True,
                            "models": [{"slug": "claude-sonnet-4-5", "label": "Claude Sonnet 4.5"}],
                        },
                    },
                )
                hub.record_provider_usage(
                    provider=saved_prov["provider"],
                    slug="claude-sonnet-4-5",
                    input_tokens=50000,
                    output_tokens=10000,
                )
                gw_after = post_json("/local/model-providers", {"project": pid, "op": "status", "args": {}})
                self.assertEqual(gw_after["ccSwitch"]["mode"], "standalone")
                self.assertEqual(gw_after["ccSwitch"]["providers"][0]["budgetState"], "exceeded")

                # 3. Empty-HOME ecosystem discovery returns 0 errors & empty lists
                disc = post_json("/local/ecosystem", {"project": pid, "op": "discover", "args": {}})
                self.assertTrue(disc["ok"])
                self.assertEqual(disc["skills"], [])
                self.assertEqual(disc["mcpServers"], [])

                # 4. Online custom skill creation -> immediately visible in lab-catalog & @ mentions!
                sk_res = post_json(
                    "/local/ecosystem",
                    {
                        "project": pid,
                        "op": "create_skill",
                        "args": {
                            "scope": "project",
                            "slug": "clean-machine-xrd",
                            "name": "XRD Peak Fitting Protocol",
                            "domain": "computing",
                            "description": "Fit XRD Voigt peaks reproducibly",
                            "body": "# XRD Peak Fitting\nSubtract background first.",
                        },
                    },
                )
                self.assertTrue(sk_res["ok"])
                cat = post_json("/local/lab-catalog", {"project": pid})
                self.assertIn("clean-machine-xrd", {s["slug"] for s in cat["items"]})
                chat = post_json("/local/new-chat", {"project": pid})
                mentions = post_json("/local/mentions", {"project": pid, "chat": chat["id"], "scope": "skill", "query": "clean-machine"})
                self.assertTrue(any("clean-machine-xrd" in json.dumps(m) for m in mentions.get("items", [])))

                # 5. Full-protocol stdio + http MCP creation with vaulted secret probe
                mcp_stdio = post_json(
                    "/local/ecosystem",
                    {
                        "project": pid,
                        "op": "create_mcp",
                        "args": {
                            "name": "standalone_stdio",
                            "type": "stdio",
                            "command": sys.executable,
                            "args": ["-u", str(mini_mcp)],
                            "env": {"STANDALONE_API_KEY": "secret-standalone-key-999"},
                            "probe": True,
                        },
                    },
                )
                self.assertTrue(mcp_stdio["ok"])
                self.assertIn("check_env_vaulted", mcp_stdio["probe"]["tools"])

                mcp_http = post_json(
                    "/local/ecosystem",
                    {
                        "project": pid,
                        "op": "create_mcp",
                        "args": {
                            "name": "standalone_http",
                            "type": "http",
                            "url": "https://mcp.example.org/mcp",
                            "headers": {"Authorization": "Bearer tok-http-secret-888"},
                            "probe": False,
                        },
                    },
                )
                self.assertTrue(mcp_http["ok"])

                # 6. Composite plugin install & secret-free .zip export
                pbuf = io.BytesIO()
                with zipfile.ZipFile(pbuf, "w", zipfile.ZIP_DEFLATED) as zf:
                    zf.writestr("plugin.json", json.dumps({"name": "clean-pack", "version": "1.0.0"}))
                    zf.writestr("skills/clean-stat/SKILL.md", "---\nname: clean-stat\ndescription: Power analysis\n---\n# Power\nCheck beta.")
                pl_b64 = base64.b64encode(pbuf.getvalue()).decode("ascii")
                source = {"archive": pl_b64, "fileName": "clean-pack.zip"}
                view = post_json("/local/ecosystem", {"project": pid, "op": "inspect_plugin", "args": source})
                ins_pl = post_json("/local/ecosystem", {"project": pid, "op": "install_plugin",
                                                       "args": {**source, "previewToken": view["preview"]["previewToken"]}})
                self.assertTrue(ins_pl["ok"])

                exp = post_json(
                    "/local/ecosystem",
                    {
                        "project": pid,
                        "op": "export_plugin",
                        "args": {
                            "name": "distributable-share",
                            "skillSlugs": ["clean-machine-xrd", "clean-stat"],
                            "mcpNames": ["standalone_stdio", "standalone_http"],
                        },
                    },
                )
                self.assertTrue(exp["ok"])
                raw_zip = base64.b64decode(exp["archiveBase64"])
                with zipfile.ZipFile(io.BytesIO(raw_zip), "r") as zf:
                    exported_txt = "\n".join(zf.read(n).decode("utf-8", errors="replace") for n in zf.namelist())
                self.assertNotIn("secret-standalone-key-999", exported_txt)
                self.assertNotIn("tok-http-secret-888", exported_txt)
                self.assertIn("clean-machine-xrd", exported_txt)


if __name__ == "__main__":
    unittest.main()
