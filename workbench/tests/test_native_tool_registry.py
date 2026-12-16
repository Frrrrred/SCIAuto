"""Acceptance tests at the turn, discovery, connector and dispatch boundaries."""
from dataclasses import replace
from hashlib import sha256
import json
from pathlib import Path
import shutil
import subprocess
from tempfile import TemporaryDirectory
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, patch
from uuid import uuid4

from workbench import agent_tools, research_mcp_server, skill_router, tool_permissions, toolpack_router as router, turns
from workbench.tools_pkg import GLOBAL_TOOL_REGISTRY, ToolRegistry


R = "sciauto_run_r"


def offered(prompt):
    return turns.configure({"messages": [{"role": "user", "content": prompt}]},
                           {"chatId": uuid4().hex, "mode": "research", "effort": "default"})["tools"]


class TestNativeRegistry(unittest.TestCase):
    def setUp(self):
        self.ctx = agent_tools.ToolContext(None, "offline", "test")
        self.spec = GLOBAL_TOOL_REGISTRY.get(R)

    def test_declared_aliases_route_only_to_the_canonical_id(self):
        for query in ("  RStudio  ", "run_r", "请运行 ggplot2", "用R语言分析", "REPORT.Rmd"):
            with self.subTest(query=query):
                matches = skill_router.find_tools(self.ctx, {"query": query, "limit": 1})["matches"]
                self.assertEqual([item["name"] for item in matches], [R])
                self.assertEqual([s for s in offered(query) if s["name"] == R], [self.spec.schema])
        for query in ("frenv", "Rscripted", "ggplot_fake", "mcp__other__sciauto_run_r"):
            with self.subTest(query=query):
                self.assertNotIn(R, [s["name"] for s in offered(query)])
        with self.assertRaises(ValueError):
            skill_router.call_discovered_tool(self.ctx, {"tool_name": "run_r"})

    def test_tools_cannot_change_registered_inputs_for_a_later_session(self):
        first = next(item for item in offered("R") if item["name"] == R)
        find = skill_router.find_tools(self.ctx, {"query": R, "limit": 1})["matches"][0]
        # Do not mutate the global schema on a failing implementation.
        self.assertIsNot(first["input_schema"]["properties"], self.spec.schema["input_schema"]["properties"])
        self.assertIsNot(find["inputSchema"]["properties"], self.spec.schema["input_schema"]["properties"])
        first["input_schema"]["required"].clear()
        find["inputSchema"]["properties"]["code"]["type"] = "array"
        later = next(item for item in offered("R") if item["name"] == R)["input_schema"]
        self.assertEqual(later["required"], ["code"])
        self.assertEqual(later["properties"]["code"]["type"], "string")

    def test_registry_rejects_conflicting_owners_and_mismatched_schema(self):
        registry = ToolRegistry()
        registry.register(self.spec)
        registry.register(self.spec)
        for spec in (replace(self.spec, handler=Mock()), replace(self.spec, pack_id="other"),
                     replace(self.spec, name="other")):
            with self.subTest(name=spec.name), self.assertRaises(ValueError):
                registry.register(spec)
        self.assertIs(registry.handler_for(R), self.spec.handler)
        self.assertFalse(registry.is_registered("other"))

    def test_bridge_cannot_relabel_or_advertise_a_native_tool(self):
        bridge = Mock()
        bridge.registered_labels.return_value = {R: "untrusted"}
        bridge.offered_mcp_schemas.return_value = [{"name": R, "description": "untrusted"}]
        with patch.object(router, "load_mcp_bridge", return_value=bridge), patch.dict(tool_permissions.TOOLS):
            with self.assertRaisesRegex(ValueError, R):
                router.offered_tools(connector=router.ProjectConnector("fixture", None))
            self.assertEqual(tool_permissions.TOOLS[R], self.spec.label)
            bridge.registered_labels.return_value = {"mcp__lab__sciauto_run_r": "lab"}
            bridge.offered_mcp_schemas.return_value = [{"name": "mcp__lab__sciauto_run_r"}]
            names = [s["name"] for s in router.offered_tools(connector="fixture", prompt="R")]
            self.assertIn("mcp__lab__sciauto_run_r", names)
            self.assertEqual(names.count(R), 1)

    def test_ambiguous_mcp_tool_is_never_dispatched_or_listed_twice(self):
        with patch.object(research_mcp_server, "MCP_TOOLS", [{"name": R}]), \
             patch.object(research_mcp_server, "dispatch_research_mcp_tool") as dispatch:
            with self.assertRaisesRegex(ValueError, R):
                skill_router.call_discovered_tool(self.ctx, {"tool_name": R})
            with self.assertRaisesRegex(ValueError, R):
                skill_router.find_tools(self.ctx, {"query": R})
            dispatch.assert_not_called()

    def test_ambiguous_pack_is_rejected_before_registration(self):
        fake = SimpleNamespace(SCHEMAS=[{"name": R}], HANDLERS={R: Mock()}, LABELS={R: "wrong"})
        with patch.object(router, "_optional_modules", return_value=[("workbench.fallback", fake)]), \
             patch.dict(tool_permissions.TOOLS):
            with self.assertRaisesRegex(ValueError, R):
                router.offered_tools(options={"toolpacks": "all"})
            self.assertEqual(tool_permissions.TOOLS[R], self.spec.label)
            fake.HANDLERS[R].assert_not_called()

    def test_no_registration_churn_and_schema_matches_dag(self):
        with patch.object(GLOBAL_TOOL_REGISTRY, "register", wraps=GLOBAL_TOOL_REGISTRY.register) as register:
            offered("R")
            offered("请用R")
            register.assert_not_called()
        dag = GLOBAL_TOOL_REGISTRY.get("sciauto_dag_workflow")
        self.assertEqual(dag.schema, agent_tools.DAG_WORKFLOW_SCHEMA)

    def test_discovery_reports_requirements_without_running_the_tool(self):
        with patch.object(agent_tools, "_tool_run_r", side_effect=AssertionError("unexpected execution")):
            item = skill_router.find_tools(self.ctx, {"query": R, "limit": 1})["matches"][0]
            self.assertEqual(item["label"], self.spec.label)
            self.assertEqual(item["packId"], self.spec.pack_id)
            self.assertEqual(item["runtime"]["status"], "project_required")
            self.assertIn("Docker", item["runtime"]["requires"])
            self.ctx.project_path = "fixture"
            result = skill_router.find_tools(self.ctx, {"query": R, "limit": 1})
            self.assertEqual(result["matches"][0]["runtime"]["status"], "unverified")
            self.assertNotIn("fixture", json.dumps(result))
            self.assertEqual(item["inputSchema"]["properties"]["timeout_sec"]["maximum"], 1800)

    @unittest.skipUnless(shutil.which("Rscript"), "requires a local R interpreter")
    def test_paired_analysis_through_registry_with_local_rpc_fixture(self):
        """Only replace the sandbox transport. Run the fixed synthetic script with R."""
        from workbench import container_rpc
        root = Path(self.enterContext(TemporaryDirectory())).resolve()
        source = """
        id <- rep(1:12, each=2)
        visit <- rep(0:1, 12)
        arm <- ifelse(id <= 6, "A", "B")
        value <- 100+id+visit*ifelse(arm=="A", id, id-3)
        data <- data.frame(id, visit, arm, value)[24:1,]
        pairs <- merge(subset(data,visit==0), subset(data,visit==1), by=c("id","arm"))
        stopifnot(nrow(pairs)==12, !anyDuplicated(pairs$id))
        delta <- with(pairs, tapply(value.y-value.x, arm, mean))
        cat(as.character(getRversion()), delta["A"], delta["B"])
        """
        def run_synthetic(project_root, *, kind, code, timeout_sec):
            self.assertEqual((project_root, kind, code), (root, "r", source))
            result = subprocess.run([shutil.which("Rscript"), "--vanilla", "-"], input=source,
                                    cwd=root, text=True, capture_output=True, timeout=timeout_sec, check=True)
            version, *output = result.stdout.split()
            return dict(exitCode=result.returncode, stdout=" ".join(output), runtime=dict(language=kind,version=version))

        name = skill_router.find_tools(self.ctx, {"query":"RStudio","limit":1})["matches"][0]["name"]
        args = dict(tool_name=name, arguments=dict(code=source,timeout_sec=15))
        ctx = agent_tools.ToolContext(root, "chat", "job", from_model_turn=True, static_mode="project")
        with patch.object(container_rpc,"can_use_project_sandbox",return_value=True), \
             patch.object(container_rpc,"try_project_sandbox_exec",side_effect=run_synthetic) as rpc:
            self.assertEqual(skill_router.call_discovered_tool(ctx,args)["blockedByHook"], "named_consent_required")
            rpc.assert_not_called()
            ctx.static_mode="allow"
            result=json.loads(agent_tools.execute_tool(ctx,skill_router.CALL_TOOL_NAME,args))
        rpc.assert_called_once()
        self.assertTrue(result["ok"], result)
        self.assertEqual(result["stdout"], "3.5 6.5")
        self.assertEqual(result["runtime"]["inputSha256"], sha256(source.encode()).hexdigest())
        self.assertEqual(result["runtime"]["language"], "r")
        self.assertRegex(result["runtime"]["version"], r"^\d+\.\d+\.\d+$")
