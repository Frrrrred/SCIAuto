"""R8 Phase 5 behavioral tests: Dynamic MCP multi-tool bridge + mid-flight revocation, Paper2Agent 3 workflows with live stdio MCP handshake, UB-mode quality gate & on-demand memory, browser takeover gate, and Library/Laboratory R8 routes."""
import pathlib as _sciauto_pathlib, sys as _sciauto_sys
_SCIAUTO_REPO_ROOT = _sciauto_pathlib.Path(__file__).resolve().parents[2]
if str(_SCIAUTO_REPO_ROOT) not in _sciauto_sys.path:
    _sciauto_sys.path.insert(0, str(_SCIAUTO_REPO_ROOT))
from frontend.tests._paths import FRONTEND_DIR as _FE_PATH, REPO_ROOT as _REPO_PATH  # noqa: E402
import json
from pathlib import Path
import sys
import tempfile
from threading import Event
import unittest

ROOT = _REPO_PATH
FRONTEND = _FE_PATH
for _p in (str(ROOT), str(FRONTEND)):
    if _p not in sys.path:
        sys.path.insert(0, _p)

from sciauto.catalog import PublishedModel
from workbench import agent_tools, models, toolpack_router
from local_backend import Library


class TestR8EcosystemAndCluster(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(self.enterContext(tempfile.TemporaryDirectory(ignore_cleanup_errors=True)))
        self.workdir = self.tmp / "eco_proj"
        self.workdir.mkdir(parents=True, exist_ok=True)
        self.ctx = agent_tools.ToolContext(project_path=self.workdir, chat_id="chat_eco", job_id="5" * 32)

    def test_paper2agent_three_workflows_and_live_stdio_mcp_handshake(self):
        (self.workdir / "paper.md").write_text(
            "# Low-Dose 4D-STEM Phase Retrieval\n## Methods\nAlternating Poisson-TV solver with step_size=0.15 and max_iter=30.\n",
            encoding="utf-8",
        )
        src_dir = self.workdir / "stem_lib"
        src_dir.mkdir()
        (src_dir / "solver.py").write_text(
            'def compute_psnr(mse: float, peak: float = 1.0) -> float:\n'
            '    """Compute peak signal-to-noise ratio in dB."""\n'
            '    import math\n'
            '    print("diagnostic log that must NOT corrupt MCP JSON-RPC stdout")\n'
            '    return round(10.0 * math.log10((peak * peak) / max(mse, 1e-12)), 4)\n\n'
            'def estimate_dose(counts_per_px: float, pixel_area_ang2: float = 0.25) -> float:\n'
            '    """Estimate electron dose in e-/Angstrom^2."""\n'
            '    return round(counts_per_px / max(pixel_area_ang2, 1e-9), 3)\n',
            encoding="utf-8",
        )

        # Joint Paper + Code -> Skill + Tested stdio MCP server
        res = json.loads(
            agent_tools.execute_tool(
                self.ctx,
                "sciauto_paper2agent",
                {
                    "workflow": "paper-code-joint",
                    "name": "stem-solver",
                    "paper_path": "paper.md",
                    "code_path": "stem_lib",
                },
            )
        )
        self.assertTrue(res["ok"], res)
        self.assertTrue(res["mcpSelfTestPassed"], res)
        self.assertIn("compute_psnr", res["discoveredTools"])
        self.assertIn("estimate_dose", res["discoveredTools"])
        self.assertTrue((self.workdir / res["skillPath"]).is_file())
        self.assertTrue((self.workdir / res["mcpServerPath"]).is_file())

        # Bridge the generated stdio MCP server into local_mcp_agent_bridge and execute a live tool call + mid-flight revocation!
        import local_mcp_agent_bridge as bridge

        mcp_script = str((self.workdir / res["mcpServerPath"]).resolve())
        conn_cfg = {
            "name": "stem-mcp",
            "type": "stdio",
            "command": sys.executable,
            "args": [mcp_script],
        }
        bridge.register_runtime_connector("stem-mcp", conn_cfg)
        try:
            schemas = bridge.offered_mcp_schemas({"name": "stem-mcp"})
            tool_names = [s["name"] for s in schemas]
            self.assertIn("mcp__stem-mcp__compute_psnr", tool_names)

            call_out = json.loads(
                agent_tools.execute_tool(
                    self.ctx,
                    "mcp__stem-mcp__compute_psnr",
                    {"mse": 0.001, "peak": 1.0},
                )
            )
            self.assertTrue(call_out["ok"], call_out)
            self.assertIn("30.0", json.dumps(call_out))

            # Mid-flight revocation guard MUST abort immediately before/during tool call
            revoked = Event()
            revoked.set()
            revoked_ctx = agent_tools.ToolContext(
                project_path=self.workdir,
                chat_id="chat_eco",
                job_id="6" * 32,
                guard=lambda: (_ for _ in ()).throw(PermissionError("连接器授权已中途撤回")) if revoked.is_set() else None,
            )
            with self.assertRaises(PermissionError):
                agent_tools.execute_tool(revoked_ctx, "mcp__stem-mcp__compute_psnr", {"mse": 0.01})
        finally:
            bridge.unregister_runtime_connector("stem-mcp")

    def test_ub_quality_gate_and_on_demand_memory_plus_handoff(self):
        (self.workdir / "messy.py").write_text(
            "import random\n"
            "def overly_branchy(a, b, c, d, e):\n"
            "    if a:\n"
            "        if b:\n"
            "            if c:\n"
            "                return 1\n"
            "    if d and e or (a and c) or (b and d) or (a and e) or (c and d) or (b and e) or (a and b and c):\n"
            "        return 2\n"
            "    return random.random()\n",
            encoding="utf-8",
        )
        qgate = json.loads(agent_tools.execute_tool(self.ctx, "sciauto_quality_gate", {"path": "messy.py"}))
        self.assertTrue(qgate["ok"], qgate)
        self.assertGreaterEqual(len(qgate["highCrapFunctions"]), 1)
        self.assertGreaterEqual(len(qgate["numericalWarnings"]), 1)

        calibration=self.workdir/"calibration.json"
        calibration.write_text(json.dumps({"dose":500,"unit":"e-/A^2","seed":42}),encoding="utf8")
        stored = json.loads(
            agent_tools.execute_tool(
                self.ctx,
                "sciauto_memory_store",
                {"key": "stem-dose-rule", "content": "低剂量钙钛矿标定须固定 500 e-/A^2 与 seed=42", "tags": ["4d-stem", "calibration"], "provenance":{"file_line":"calibration.json:L1"}},
            )
        )
        self.assertTrue(stored["ok"])
        pre_recall = json.loads(agent_tools.execute_tool(self.ctx, "sciauto_memory_recall", {"query": "钙钛矿 500", "include_ruflo": False}))
        self.assertEqual(len(pre_recall["matches"]), 0)
        self.assertGreaterEqual(len(pre_recall["unreviewedProposals"]), 1)
        from workbench.memory_fabric import MemoryFabric
        MemoryFabric(self.workdir).decide_proposal(stored["fabricId"], action="approve", reviewer="user", edited_claim_type="working_hypothesis")
        recalled = json.loads(agent_tools.execute_tool(self.ctx, "sciauto_memory_recall", {"query": "钙钛矿 500"}))
        self.assertTrue(recalled["ok"])
        self.assertGreaterEqual(len(recalled["matches"]), 1)

        handoff = json.loads(agent_tools.execute_tool(self.ctx, "sciauto_handoff_pack", {"summary": "完成阶段 1-5 验证，待启动整体验收"}))
        self.assertTrue(handoff["ok"])
        self.assertTrue((self.workdir / handoff["handoffPath"]).is_file())

    def test_browser_takeover_and_local_address_guard(self):
        from unittest.mock import patch
        with patch("workbench.agent_tools._http_get_text", return_value="<html><body><div class='cf-turnstile'>Verify you are human</div></body></html>"):
            br = json.loads(agent_tools.execute_tool(self.ctx, "sciauto_browser_research", {"url": "https://example.org/paper"}))
        self.assertFalse(br["ok"])
        self.assertTrue(br["needsHumanTakeover"])

        with patch("workbench.agent_tools._http_get_text", return_value="<html><head><title>Sign In - Publisher</title></head><body><input type='password' name='pw'/></body></html>"):
            br_login = json.loads(agent_tools.execute_tool(self.ctx, "sciauto_browser_research", {"url": "https://example.org/paywall"}))
        self.assertFalse(br_login["ok"])
        self.assertTrue(br_login["needsHumanTakeover"])

        bad_ssrf = json.loads(
            agent_tools.execute_tool(
                self.ctx,
                "sciauto_browser_research",
                {"url": "http://127.0.0.1:56441/local/models"},
            )
        )
        self.assertFalse(bad_ssrf["ok"])
        self.assertIn("安全门禁", bad_ssrf["error"])

    def test_library_and_laboratory_r8_routes_end_to_end(self):
        ep = models.Endpoint(str(Path(sys.executable).resolve()), "d" * 64, 15721)
        lib = Library(self.tmp / "lib_root", [], ep)
        proj = lib.create("R8 全景测试工程")
        pid = proj["id"]
        chat = lib.new_chat(pid)["id"]
        conv = lib.conversation(pid, chat)
        self.assertIn("telemetry", conv)
        self.assertIsNone(conv["reviewerModel"])
        from unittest.mock import patch
        reviewer = "agy-claude--claude-opus-5-5"
        observed = [{"id": reviewer, "label": "Local reviewer", "catalogState": "verified"}]
        with patch("sciauto.route_policy.catalog_observations", return_value=observed):
            self.assertEqual(lib.conversation(pid, chat)["reviewerModel"], reviewer)
        self.assertIsNone(lib.conversation(pid, chat)["reviewerModel"])

        # Test lab-resources harness-init -> harness-list -> harness-approve & export-deliverable
        created = lib.lab_resources(
            pid,
            "harness-init",
            {
                "taskId": "ui-plan",
                "goal": "UI 看板创建并审批复杂科研计划",
                "phases": [{"id": "p1", "title": "阶段一基线", "dependsOn": [], "outputs": ["reports/p1.md"]}],
            },
        )
        self.assertFalse(created["package"]["approved"])
        approved = lib.lab_resources(pid, "harness-approve", {"taskId": "ui-plan", "message": "界面批准","revision":created["package"]["revision"],"digest":created["package"]["reviewDigest"]})
        self.assertTrue(approved["package"]["approved"])

        exp = lib.lab_resources(pid, "export-deliverable", {"kind": "repro-bundle"})
        self.assertTrue(exp["ok"])


if __name__ == "__main__":
    unittest.main()
