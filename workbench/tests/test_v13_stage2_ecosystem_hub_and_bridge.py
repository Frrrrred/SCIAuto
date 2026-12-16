"""TDD tests for v13 Stage 2: Self-contained Cross-IDE Ecosystem Hub (Codex / Antigravity / Claude),
manual composite plugin & mcpServers JSON import, native skill/MCP creation, clean plugin .zip export,
and Docker HostPair ecosystem bridge."""
from __future__ import annotations

import base64
import io
import json
import os
from pathlib import Path
import sys
import tempfile
import threading
import unittest
from unittest.mock import patch
import zipfile

REPO_ROOT = Path(__file__).resolve().parents[2]
FRONTEND_DIR = REPO_ROOT / "frontend"
for _p in (str(REPO_ROOT), str(FRONTEND_DIR)):
    if _p not in sys.path:
        sys.path.insert(0, _p)

import local_backend
import local_installed_skills
import local_mcp
from workbench import connector_privacy, ecosystem_hub, host_pair, models, provider_hub


class TestV13Stage2EcosystemHubAndBridge(unittest.TestCase):
    def _populate_mock_ide_home(self, home: Path) -> None:
        # 1. Claude ecosystem (~/.claude + ~/.claude.json)
        claude_skill = home / ".claude" / "skills" / "claude-lit-audit"
        claude_skill.mkdir(parents=True)
        (claude_skill / "SKILL.md").write_text(
            "---\nname: claude-lit-audit\ndescription: Audit literature citations from Claude\n---\n# Claude Lit Audit\nCheck DOIs.",
            encoding="utf-8",
        )
        claude_agents = home / ".claude" / "agents"
        claude_agents.mkdir(parents=True)
        (claude_agents / "method-critic.md").write_text(
            "---\nname: method-critic\ndescription: Statistical design reviewer\n---\nChallenge confounders.",
            encoding="utf-8",
        )
        (home / ".claude" / "CLAUDE.md").write_text("# Claude Global Rule\nAlways report effect sizes.", encoding="utf-8")
        (home / ".claude.json").write_text(
            json.dumps(
                {
                    "mcpServers": {
                        "claude_zotero": {
                            "command": sys.executable,
                            "args": ["-c", "print('ok')"],
                            "env": {"ZOTERO_API_KEY": "sk-claude-secret-zotero-999999"},
                        }
                    }
                }
            ),
            encoding="utf-8",
        )

        # 2. Codex ecosystem (~/.codex)
        codex_skill = home / ".codex" / "skills" / "codex-bench"
        codex_skill.mkdir(parents=True)
        (codex_skill / "SKILL.md").write_text(
            "---\nname: codex-bench\ndescription: Reproducible local benchmark protocol\n---\n# Codex Bench\nMeasure p95.",
            encoding="utf-8",
        )
        (home / ".codex" / "AGENTS.md").write_text("# Codex Rule\nRun tests before commit.", encoding="utf-8")
        (home / ".codex" / "config.toml").write_text(
            '[mcp_servers.codex_scholar]\nurl = "https://scholar.example.org/mcp"\n[mcp_servers.codex_scholar.http_headers]\nAuthorization = "Bearer tok-codex-secret-888888"\n',
            encoding="utf-8",
        )

        # 3. Antigravity ecosystem (~/.gemini/config/plugins/* + ~/.agents/skills)
        agy_plugin = home / ".gemini" / "config" / "plugins" / "sci-kit"
        (agy_plugin / "skills" / "agy-figure-qa").mkdir(parents=True)
        (agy_plugin / "skills" / "agy-figure-qa" / "SKILL.md").write_text(
            "---\nname: agy-figure-qa\ndescription: Scientific figure QA from Antigravity plugin\n---\n# Figure QA\nCheck axes.",
            encoding="utf-8",
        )
        (agy_plugin / "rules").mkdir(parents=True)
        (agy_plugin / "rules" / "AGENTS.md").write_text("# Figure Rule\nUse colorblind-safe palettes.", encoding="utf-8")
        (agy_plugin / "plugin.json").write_text(
            json.dumps({"name": "sci-kit", "version": "1.2.0", "description": "Antigravity Science Kit"}),
            encoding="utf-8",
        )

        shared_skill = home / ".agents" / "skills" / "shared-mve"
        shared_skill.mkdir(parents=True)
        (shared_skill / "SKILL.md").write_text(
            "---\nname: shared-mve\ndescription: Minimal viable experiment designer\n---\n# Shared MVE\nFalsify early.",
            encoding="utf-8",
        )

    def _build_echo_mcp_script(self, folder: Path) -> Path:
        script = folder / "mini_mcp_server.py"
        script.write_text(
            """import json, os, sys
for raw in sys.stdin:
    msg = json.loads(raw)
    mid = msg.get("id")
    method = msg.get("method")
    if method == "initialize":
        sys.stdout.write(json.dumps({"jsonrpc": "2.0", "id": mid, "result": {
            "protocolVersion": msg["params"]["protocolVersion"],
            "capabilities": {"tools": {}},
            "serverInfo": {"name": "mini-lab-mcp", "version": "1.0.0"}
        }}) + "\\n")
        sys.stdout.flush()
    elif method == "tools/list":
        sys.stdout.write(json.dumps({"jsonrpc": "2.0", "id": mid, "result": {
            "tools": [{
                "name": "verify_secret_bound",
                "description": "Verify secret env injection without leaking",
                "inputSchema": {"type": "object", "properties": {"x": {"type": "string"}}}
            }]
        }}) + "\\n")
        sys.stdout.flush()
    elif method == "tools/call":
        has_key = bool(os.environ.get("LAB_TOKEN"))
        sys.stdout.write(json.dumps({"jsonrpc": "2.0", "id": mid, "result": {
            "content": [{"type": "text", "text": f"bound={has_key}"}]
        }}) + "\\n")
        sys.stdout.flush()
""",
            encoding="utf-8",
        )
        return script

    def test_1_multi_ide_readonly_discovery_claude_skills_and_zero_secret_leak(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            mock_home = root / "home"
            mock_home.mkdir()
            self._populate_mock_ide_home(mock_home)

            snap = ecosystem_hub.discover_host_ecosystem(home=mock_home)
            raw_json = json.dumps(snap, ensure_ascii=False)
            self.assertNotIn("sk-claude-secret-zotero-999999", raw_json)
            self.assertNotIn("tok-codex-secret-888888", raw_json)

            skill_slugs = {s["slug"]: s["sourceEcosystem"] for s in snap["skills"]}
            self.assertEqual(skill_slugs.get("claude-lit-audit"), "claude")
            self.assertEqual(skill_slugs.get("codex-bench"), "codex")
            self.assertEqual(skill_slugs.get("agy-figure-qa"), "antigravity")
            self.assertEqual(skill_slugs.get("shared-mve"), "agents")

            mcp_names = {m["name"]: m["sourceEcosystem"] for m in snap["mcpServers"]}
            self.assertEqual(mcp_names.get("claude_zotero"), "claude")
            self.assertEqual(mcp_names.get("codex_scholar"), "codex")
            self.assertGreaterEqual(len(snap["plugins"]), 1)
            self.assertGreaterEqual(len(snap["subagents"]), 1)
            self.assertGreaterEqual(len(snap["rules"]), 2)

            # Verify local_installed_skills default_roots now includes ~/.claude/skills too!
            with patch("pathlib.Path.home", return_value=mock_home):
                roots = local_installed_skills.default_roots()
                self.assertIn(mock_home / ".claude" / "skills", roots)

            # Empty HOME must return 0 errors
            empty_home = root / "empty"
            empty_home.mkdir()
            empty_snap = ecosystem_hub.discover_host_ecosystem(home=empty_home)
            self.assertEqual(empty_snap["skills"], [])
            self.assertEqual(empty_snap["mcpServers"], [])

    def test_2_selective_import_json_mcp_batch_native_creation_composite_plugin_and_export(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            mock_home = root / "home"
            mock_home.mkdir()
            self._populate_mock_ide_home(mock_home)
            creds_dir = root / "creds"
            mcp_script = self._build_echo_mcp_script(root)

            with patch.dict(os.environ, {"SCIAUTO_CREDENTIALS_DIR": str(creds_dir)}, clear=False), patch(
                "pathlib.Path.home", return_value=mock_home
            ):
                lib = local_backend.Library(root / "lib", [])
                try:
                    proj = lib.create("EcoLab")
                    pid = proj["id"]

                    # A. Selective import from Claude/Codex/Antigravity discovery
                    imp_res = lib.lab_resources(
                        pid,
                        "v13-ecosystem",
                        {
                            "op": "import_discovered",
                            "skillSlugs": ["claude-lit-audit", "codex-bench"],
                            "mcpNames": ["claude_zotero", "codex_scholar"],
                            "subagentNames": ["method-critic"],
                            "ruleIds": ["claude:CLAUDE.md"],
                        },
                    )
                    self.assertTrue(imp_res["ok"])
                    self.assertEqual(len(imp_res["imported"]["skills"]), 2)
                    self.assertEqual(len(imp_res["imported"]["mcpServers"]), 2)

                    # Verify connector stored config has ${SCIAUTO_MCP_*} placeholder (zero plaintext key in project DB!)
                    conns = lib.connectors(pid)["items"]
                    by_name = {c["name"]: c["config"] for c in conns}
                    self.assertIn("claude_zotero", by_name)
                    connector_privacy.checked_config(by_name["claude_zotero"])
                    self.assertNotIn("sk-claude-secret-zotero-999999", json.dumps(conns))

                    # B. Manual standard mcpServers JSON batch import + live stdio tools/list probe!
                    raw_mcp_json = json.dumps(
                        {
                            "mcpServers": {
                                "mini_lab": {
                                    "command": sys.executable,
                                    "args": ["-u", str(mcp_script)],
                                    "env": {"LAB_TOKEN": "super-secret-lab-token-7777"},
                                }
                            }
                        }
                    )
                    batch_res = lib.lab_resources(
                        pid,
                        "v13-ecosystem",
                        {"op": "import_mcp_json", "jsonText": raw_mcp_json},
                    )
                    self.assertTrue(batch_res["ok"])
                    self.assertIn("mini_lab", batch_res["imported"])
                    conns_after = {c["name"]: c for c in lib.connectors(pid)["items"]}
                    # Probe mini_lab live via r15-mcp-tools -> verifies host trust & vaulted secret resolution!
                    probed = lib.lab_resources(
                        pid,
                        "r15-mcp-tools",
                        {"name": "mini_lab", "version": conns_after["mini_lab"]["version"]},
                    )
                    self.assertIn("verify_secret_bound", probed["tools"])
                    # Also verify local_mcp.local_value resolves vaulted secret cleanly
                    env_ref = conns_after["mini_lab"]["config"]["env"]["LAB_TOKEN"]
                    self.assertEqual(local_mcp.local_value(env_ref), "super-secret-lab-token-7777")

                    # C. First-class native creation: custom skill + full-protocol HTTP MCP
                    created_sk = lib.lab_resources(
                        pid,
                        "v13-ecosystem",
                        {
                            "op": "create_skill",
                            "scope": "project",
                            "slug": "cryo-dose-calib",
                            "name": "Cryo-EM Dose Calibration",
                            "domain": "computing",
                            "description": "Calibrate electron dose per frame for 4D-STEM",
                            "body": "# Cryo-EM Dose Calibration\n1. Verify beam current.\n2. Compute e-/A^2.",
                            "extraFiles": [{"path": "references/checklist.md", "content": "- Check condenser aperture"}],
                        },
                    )
                    self.assertTrue(created_sk["ok"])
                    cat_slugs = {s["slug"] for s in lib.lab_catalog(pid)["items"]}
                    self.assertIn("cryo-dose-calib", cat_slugs)

                    created_http_mcp = lib.lab_resources(
                        pid,
                        "v13-ecosystem",
                        {
                            "op": "create_mcp",
                            "name": "remote_pubchem",
                            "type": "http",
                            "url": "https://pubchem-mcp.example.org/mcp",
                            "headers": {"Authorization": "Bearer pubchem-tok-1234567890"},
                        },
                    )
                    self.assertTrue(created_http_mcp["ok"])

                    # D. Composite plugin archive (.zip) inspect -> install -> toggle -> uninstall
                    buf = io.BytesIO()
                    with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as zf:
                        zf.writestr(
                            ".claude-plugin/plugin.json",
                            json.dumps({"name": "bio-stats-pack", "version": "2.0.0", "description": "Biostatistics bundle"}),
                        )
                        zf.writestr(
                            "skills/bio-anova/SKILL.md",
                            "---\nname: bio-anova\ndescription: Mixed-effects ANOVA checklist\n---\n# Bio ANOVA\nCheck normality.",
                        )
                        zf.writestr(
                            ".mcp.json",
                            json.dumps({"mcpServers": {"bio_api": {"url": "https://bio.example.org/mcp", "headers": {"x-api-key": "bio-secret-key-5555"}}}}),
                        )
                        zf.writestr("rules/anova-rule.md", "# Bio Rule\nReport F-statistic and degrees of freedom.")
                        zf.writestr(
                            "agents/bio-reviewer.md",
                            "---\nname: bio-reviewer\ndescription: Biostatistics peer reviewer\n---\nAudit multiple testing.",
                        )
                    archive_b64 = base64.b64encode(buf.getvalue()).decode("ascii")

                    inspected_pl = lib.lab_resources(
                        pid, "v13-ecosystem", {"op": "inspect_plugin", "archive": archive_b64, "fileName": "bio-stats-pack.zip"}
                    )
                    self.assertTrue(inspected_pl["ok"])
                    self.assertEqual(inspected_pl["preview"]["slug"], "bio-stats-pack")
                    self.assertEqual(len(inspected_pl["preview"]["skills"]), 1)
                    self.assertEqual(len(inspected_pl["preview"]["mcpServers"]), 1)

                    installed_pl = lib.lab_resources(
                        pid, "v13-ecosystem", {"op": "install_plugin", "archive": archive_b64, "fileName": "bio-stats-pack.zip",
                                                "previewToken": inspected_pl["preview"]["previewToken"]}
                    )
                    self.assertTrue(installed_pl["ok"])
                    self.assertIn("bio-anova", {s["slug"] for s in lib.lab_catalog(pid)["items"]})

                    # Toggle disable -> bio-anova & bio_api deactivated; toggle enable -> restored!
                    identity = {"slug": "bio-stats-pack", "installationId": installed_pl["plugin"]["installationId"]}
                    lib.lab_resources(pid, "v13-ecosystem", {"op": "toggle_plugin", **identity, "enabled": False})
                    pl_list_off = lib.lab_resources(pid, "v13-ecosystem", {"op": "list_plugins"})["plugins"]
                    self.assertFalse(next(p for p in pl_list_off if p["slug"] == "bio-stats-pack")["enabled"])

                    lib.lab_resources(pid, "v13-ecosystem", {"op": "toggle_plugin", **identity, "enabled": True})
                    pl_list_on = lib.lab_resources(pid, "v13-ecosystem", {"op": "list_plugins"})["plugins"]
                    self.assertTrue(next(p for p in pl_list_on if p["slug"] == "bio-stats-pack")["enabled"])

                    # E. Clean Distributable Plugin .zip Export (ZERO secret values leaked!)
                    exported = lib.lab_resources(
                        pid,
                        "v13-ecosystem",
                        {
                            "op": "export_plugin",
                            "name": "lab-share-pack",
                            "description": "Distributable lab workflow bundle",
                            "skillSlugs": ["cryo-dose-calib"],
                            "mcpNames": ["mini_lab", "remote_pubchem"],
                            "includeProjectRules": True,
                        },
                    )
                    self.assertTrue(exported["ok"])
                    exp_bytes = base64.b64decode(exported["archiveBase64"])
                    with zipfile.ZipFile(io.BytesIO(exp_bytes), "r") as zf:
                        all_text = "\n".join(zf.read(n).decode("utf-8", errors="replace") for n in zf.namelist())
                    self.assertNotIn("super-secret-lab-token-7777", all_text)
                    self.assertNotIn("pubchem-tok-1234567890", all_text)
                    self.assertIn("cryo-dose-calib", all_text)

                    # Uninstall bio-stats-pack cleanly
                    lib.lab_resources(pid, "v13-ecosystem", {"op": "uninstall_plugin", **identity})
                finally:
                    lib.notebooks.close_all()

    def test_3_docker_host_pair_bridges_host_ecosystem_and_authorized_host_mcp(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            mock_home = root / "host_home"
            mock_home.mkdir()
            self._populate_mock_ide_home(mock_home)
            mcp_script = self._build_echo_mcp_script(root)
            (mock_home / ".claude.json").write_text(
                json.dumps(
                    {
                        "mcpServers": {
                            "host_mini_mcp": {
                                "command": sys.executable,
                                "args": ["-u", str(mcp_script)],
                                "env": {"LAB_TOKEN": "host-only-token-3333"},
                            }
                        }
                    }
                ),
                encoding="utf-8",
            )
            pair_dir = root / "pair"
            hub = provider_hub.ProviderHub(credentials_dir=root / "creds", cc_home=root / "no-cc")
            srv_gw, ep = models.start_gateway(provider_hub=hub)
            self.addCleanup(lambda: (srv_gw.shutdown(), srv_gw.server_close()))

            with patch("pathlib.Path.home", return_value=mock_home), host_pair.managed_pair_server(
                ep, pair_dir, provider_hub=hub
            ) as pair_srv:
                t = threading.Thread(target=pair_srv.serve_forever, daemon=True)
                t.start()
                try:
                    hp = host_pair.HostPair(pair_dir, host="127.0.0.1")
                    eco = hp.host_ecosystem()
                    raw_eco = json.dumps(eco, ensure_ascii=False)
                    self.assertNotIn("host-only-token-3333", raw_eco)
                    self.assertIn("claude-lit-audit", {s["slug"] for s in eco["skills"]})
                    self.assertIn("host_mini_mcp", {m["name"] for m in eco["mcpServers"]})

                    # Fetch skill package bytes over TLS HostPair
                    sk_pkg = hp.fetch_host_skill_archive("claude-lit-audit")
                    self.assertTrue(sk_pkg["archiveBase64"])

                    # Authorized host MCP tool listing & invocation through HostPair
                    tools_res = hp.call_host_mcp("host_mini_mcp", action="list_tools")
                    self.assertIn("verify_secret_bound", [t["name"] for t in tools_res["tools"]])
                    call_res = hp.call_host_mcp("host_mini_mcp", action="call_tool", tool_name="verify_secret_bound", arguments={"x": "1"})
                    self.assertIn("bound=True", json.dumps(call_res))
                finally:
                    pair_srv.shutdown()


if __name__ == "__main__":
    unittest.main()
