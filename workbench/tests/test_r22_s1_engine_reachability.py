"""R22 Stage 1: scientific engines must be reachable by the live model, not only by unit tests or UI RPC."""
from __future__ import annotations

import json
from pathlib import Path
import re
import sys
import tempfile
import unittest
from unittest.mock import Mock, patch

REPO = Path(__file__).resolve().parents[2]
if str(REPO) not in sys.path:
    sys.path.insert(0, str(REPO))

from workbench import agent_tools, skill_router, toolpack_router, turns  # noqa: E402

INTENT_CASES = [
    ("帮我做一个关于钙钛矿稳定性的文献综述", "scientific_engines"),
    ("对这批 RIS 导出记录做系统综述筛选", "scientific_engines"),
    ("把这个调参过程变成可回滚的迭代实验", "scientific_engines"),
    ("投稿前帮我检查定稿里的主张有没有证据", "scientific_engines"),
    ("把这几个研究假设整理成可证伪的树", "scientific_engines"),
    ("NeurIPS 截稿还有六周，帮我排一下投稿计划", "research_planning"),
    ("这篇论文能不能投，帮我从审稿人角度评估一下", "research_planning"),
    ("我想自建一个评测集，看看设计是否合理", "research_planning"),
    ("把上次失败的会话做成可复现的 benchmark 用例", "research_planning"),
    ("记录这次只改学习率的实验结果，决定保留还是回滚", "research_planning"),
    ("把 DAG 工作流拆成并行波次", "dag_orchestrator"),
    ("在浏览器里阅读这个网页", "browser"),
]

NEW_TOOLS = (
    "sciauto_submission_planner",
    "sciauto_scholar_evaluate",
    "sciauto_benchmark_design_audit",
    "sciauto_trajectory_bench",
    "sciauto_experiment_ledger",
)


def _reset_sessions():
    with toolpack_router._PACK_LOCK:
        toolpack_router._SESSION_STICKY_PACKS.clear()
        toolpack_router._SESSION_PACK_TTL.clear()
        toolpack_router._SESSION_PACK_BASE_TTL.clear()
        toolpack_router._SESSION_LAST_TOUCH_TS.clear()


def _configure(ws: Path, chat: str, prompt: str) -> dict:
    body = {"messages": [{"role": "user", "content": prompt}], "max_tokens": 8192}
    opts = {"effort": "default", "mode": "research", "chatId": chat, "projectId": "p22", "workspacePath": str(ws)}
    return turns.configure(body, opts)


class R22EngineReachabilityTests(unittest.TestCase):
    def setUp(self):
        _reset_sessions()

    def test_menu_registers_optional_labels_once_and_refreshes_on_next_request(self):
        from workbench import tool_permissions
        bridge = Mock()
        bridge.registered_labels.side_effect = [{"mcp__fixture": "first"}, {"mcp__fixture": "second"}]
        with patch.object(toolpack_router, "load_mcp_bridge", return_value=bridge), \
             patch.dict(tool_permissions.TOOLS):
            first = toolpack_router.offered_tools(options={"toolpacks": "all"})
            self.assertEqual(tool_permissions.TOOLS["mcp__fixture"], "first")
            second = toolpack_router.offered_tools(options={"toolpacks": ["all"]})
            self.assertEqual(tool_permissions.TOOLS["mcp__fixture"], "second")
            self.assertEqual(bridge.registered_labels.call_count, 2)
            self.assertEqual(first, second)
            self.assertEqual(len(first), len({s["name"] for s in first}))
            self.assertIn("sciauto_run_r", [s["name"] for s in first])
            bridge.offered_mcp_schemas.assert_not_called()

    def test_idle_turn_skips_pack_module_lookups_without_changing_ttl(self):
        router = toolpack_router
        router.activate_session_packs("fixture", ["fast_tools"], ttl_turns=2)
        with patch.object(router, "_try_import", wraps=router._try_import) as load:
            protected = router.advance_session_pack_window("fixture", used_tools=[], respect_cache_window=True)
            self.assertTrue(protected["cacheProtected"])
            router.advance_session_pack_window("fixture", used_tools=iter(()))
            self.assertEqual(router.get_session_pack_state("fixture")["ttlByPack"], {"fast_tools":1})
            load.assert_not_called()
            router.advance_session_pack_window("fixture", used_tools=["sciauto_batch_search"])
            self.assertEqual(router.get_session_pack_state("fixture")["ttlByPack"], {"fast_tools":2})
            self.assertEqual([args.args[0] for args in load.call_args_list], ["workbench.tools_pkg.fast_tools"])
        router.advance_session_pack_window("fixture", used_tools=["sciauto_read_file"])
        self.assertEqual(router.advance_session_pack_window("fixture")["evictedPacks"], ["fast_tools"])

    def test_active_pack_lookup_assumes_unique_tool_ownership(self):
        mapping = {}
        for pack in toolpack_router.OPTIONAL_PACKS:
            for module in pack["modules"]:
                for schema in getattr(toolpack_router._try_import(module), "SCHEMAS", ()):
                    self.assertEqual(mapping.setdefault(schema["name"], pack["id"]), pack["id"])
        self.assertIn("sciauto_batch_search", mapping)

    def test_goal_menu_registers_once_and_uses_only_the_current_handler_set(self):
        from workbench import goal_plan, tool_permissions
        from types import SimpleNamespace
        router = toolpack_router
        lookup = router._try_import
        bridge = Mock()
        bridge.registered_labels.return_value = {}
        handler = Mock(side_effect=AssertionError("menu invoked a handler"))
        fake = SimpleNamespace(SCHEMAS=[{"name":"sciauto_synthetic_route"}], HANDLERS={})
        def load(name):
            return fake if name == "workbench.research_planning_pack" else lookup(name)
        with patch.object(router, "load_mcp_bridge", return_value=bridge), patch.dict(tool_permissions.TOOLS), \
                patch.object(router, "_try_import", side_effect=load) as imports:
            for active in (False, True, False):
                fake.HANDLERS = {"sciauto_synthetic_route":handler} if active else {}
                bridge.reset_mock()
                imports.reset_mock()
                menu = goal_plan._agent_schemas()
                self.assertEqual("sciauto_synthetic_route" in menu, active)
                self.assertIn("sciauto_read_file", menu)
                self.assertIn("sciauto_call_tool", menu)
                self.assertEqual(bridge.registered_labels.call_count, 1)
                calls = [args.args[0] for args in imports.call_args_list]
                self.assertEqual(len(calls), len(set(calls)))
            handler.assert_not_called()
            bridge.offered_mcp_schemas.assert_not_called()

    def test_module_initialization_still_sees_labels_registered_by_previous_packs(self):
        from types import SimpleNamespace
        from workbench import tool_permissions
        router = toolpack_router
        seen = []
        def load(name):
            if name == "workbench.science_precision":
                return SimpleNamespace(LABELS={"synthetic_first":"visible"})
            if name == "workbench.research_contracts":
                seen.append(tool_permissions.TOOLS.get("synthetic_first"))
            return None
        with patch.dict(tool_permissions.TOOLS), patch.object(router, "_try_import", side_effect=load), \
                patch.object(router, "load_mcp_bridge", return_value=None):
            router.offered_tools(options={"toolpacks":"all"})
            self.assertEqual(seen, ["visible"])

    def test_unavailable_pack_retries_next_menu_and_never_reuses_connector_schemas(self):
        from workbench import tool_permissions
        router = toolpack_router
        original = router._try_import
        available = False
        def load(name):
            if name == "workbench.research_planning_pack" and not available:
                return None
            return original(name)
        bridge = Mock()
        bridge.registered_labels.return_value = {"mcp__a":"first","mcp__b":"second"}
        bridge.offered_mcp_schemas.side_effect = [[{"name":"mcp__a"}], [{"name":"mcp__b"}], PermissionError("denied")]
        with patch.object(router,"_try_import",side_effect=load), patch.dict(tool_permissions.TOOLS), \
                patch.object(router,"load_mcp_bridge",return_value=bridge):
            connector = router.ProjectConnector("synthetic", None)
            def menu():
                return {s["name"] for s in router.offered_tools(options={"toolpacks":"all"}, connector=connector)}
            first = menu()
            available = True
            second = menu()
            self.assertIn("mcp__a", first)
            self.assertNotIn("mcp__a", second)
            self.assertIn("mcp__b", second)
            self.assertNotIn("sciauto_submission_planner", first)
            self.assertIn("sciauto_submission_planner", second)
            with self.assertRaises(PermissionError):
                menu()
            self.assertEqual(bridge.offered_mcp_schemas.call_count, 3)

    def test_attachment_iterator_reaches_both_optional_and_core_tools(self):
        files = [{"name":"analysis.R"}, {"name":"references.bib"}]
        options = {"cacheStable": True, "toolpacks": ["fast_tools"]}
        expected = toolpack_router.offered_tools(files=files, options=options)
        names = {s["name"] for s in expected}
        self.assertTrue({"sciauto_run_r", "sciauto_search_attachment_chunks", "sciauto_batch_search"} <= names)
        self.assertNotIn("sciauto_delegate_parallel", names)
        self.assertIn("sciauto_search_attachment_chunks", [s["name"] for s in toolpack_router.offered_tools(prompt="附件")])
        self.assertEqual(toolpack_router.offered_tools(files=iter(files), options=options), expected)
        self.assertEqual(toolpack_router.offered_tools(files=iter(()), options=options),
                         toolpack_router.offered_tools(files=(), options=options))

    def test_safe_mode_does_not_register_or_offer_optional_tools(self):
        from workbench import tool_permissions
        with patch("workbench.process_monitor.project_safe_mode", return_value=True), \
             patch.object(toolpack_router, "load_mcp_bridge", side_effect=AssertionError("unexpected bridge")):
            reply = toolpack_router.offered_tools(files=["analysis.R"], options={"toolpacks":"all"},
                                                 extra_schemas=[{"name":"mcp__fixture"}])
            self.assertEqual(reply, [s for s in agent_tools.SCHEMAS if s["name"] in tool_permissions.READ_ONLY_SAFE_TOOLS])

    def test_01_intent_routing_covers_everyday_research_phrasing(self):
        misses = []
        for prompt, expected in INTENT_CASES:
            got = toolpack_router.match_intent_packs(prompt)
            if expected not in got:
                misses.append((prompt, expected, got))
        self.assertEqual([], misses)

    def test_02_live_configure_mounts_intent_pack_once_and_keeps_tools_cache_stable(self):
        with tempfile.TemporaryDirectory() as tmp:
            ws = Path(tmp)
            first = _configure(ws, "c-stable", "帮我做一个关于钙钛矿稳定性的文献综述")
            names_1 = [t["name"] for t in first["tools"]]
            self.assertIn("sciauto_deep_research", names_1, "live cache-stable turn must mount the matched engine pack")
            for follow_up in ("继续", "解释一下第二段", "好的"):
                nxt = _configure(ws, "c-stable", follow_up)
                self.assertEqual(names_1, [t["name"] for t in nxt["tools"]], "tools must stay byte-stable across turns")

    def test_03_unrelated_prompt_keeps_core_lean(self):
        with tempfile.TemporaryDirectory() as tmp:
            body = _configure(Path(tmp), "c-lean", "你好，今天天气怎么样")
            names = {t["name"] for t in body["tools"]}
            self.assertNotIn("sciauto_deep_research", names)
            core = toolpack_router.offered_tools(prompt="")
            self.assertLessEqual(len(core), 20)

    def test_04_system_prefix_advertises_every_toolpack_within_budget(self):
        idx = skill_router.build_compact_skill_index(REPO)
        self.assertLessEqual(len(idx), 1500)
        for pack in toolpack_router.OPTIONAL_PACKS:
            self.assertIn(f"`{pack['id']}`", idx)
        self.assertIn("sciauto_activate_toolpack", idx)
        desc = toolpack_router.ACTIVATE_TOOL_SCHEMA["description"]
        for pack in toolpack_router.OPTIONAL_PACKS:
            self.assertIn(pack["id"], desc)
        # The compact discovery prompt must not freeze a changing source count.
        self.assertNotRegex(skill_router.FIND_TOOLS_SCHEMA["description"], r"\b\d+-source\b")

    def test_live_search_discovery_describes_the_registered_sources(self):
        from workbench import research_mcp_server as mcp

        with tempfile.TemporaryDirectory() as tmp:
            ctx = agent_tools.ToolContext(Path(tmp), "discovery", "b" * 32)
            result = json.loads(agent_tools.execute_tool(
                ctx, "sciauto_find_tools", {"query": "paper_search", "limit": 1}
            ))
        self.assertTrue(result["ok"])
        match, = result["matches"]
        self.assertEqual((match["kind"], match["name"]), ("research_mcp", "paper_search"))
        self.assertIn("sources", match["inputSchema"]["properties"])
        sources = mcp._parse_sources("all")
        self.assertTrue(sources)
        self.assertCountEqual(sources, mcp.SUPPORTED_ACADEMIC_SOURCES)
        for source in sources:
            self.assertRegex(match["description"], rf"(?<!\w){re.escape(source)}(?!\w)")

    def test_05_five_new_agent_tools_execute_through_real_dispatch(self):
        with tempfile.TemporaryDirectory() as tmp:
            ws = Path(tmp)
            ctx = agent_tools.ToolContext(project_path=ws, chat_id="c-tools", job_id="5" * 32, static_mode="allow")
            for name in NEW_TOOLS:
                self.assertTrue(agent_tools.is_known_tool(name), name)

            plan = json.loads(
                agent_tools.execute_tool(
                    ctx, "sciauto_submission_planner", {"deadline": "2099-05-15", "gpu_hours": 64, "team_size": 2, "current_stage": "experiments"}
                )
            )
            self.assertTrue(plan["ok"])
            self.assertIn("threeClocks", plan)

            card = json.loads(
                agent_tools.execute_tool(
                    ctx,
                    "sciauto_scholar_evaluate",
                    {
                        "papers": [
                            {"title": "A", "notes": "Unlike prior work we prove convergence (p = 0.01) with seed 42 and report failure on thick samples."},
                            {"title": "B", "notes": "We propose a method."},
                        ],
                        "mode": "comparative",
                    },
                )
            )
            self.assertTrue(card["ok"])
            self.assertEqual(2, len(card["papers"]))
            self.assertEqual("A", card["ranking"][0]["title"])

            bench = json.loads(
                agent_tools.execute_tool(
                    ctx,
                    "sciauto_benchmark_design_audit",
                    {"real_distribution": True, "deterministic_verifier": True, "anti_gaming_holdout": False, "completed_steps": ["source_harvest"]},
                )
            )
            self.assertFalse(bench["passed"])
            self.assertIn("decontaminate_leakage", bench["missingSteps"])

            case = json.loads(
                agent_tools.execute_tool(
                    ctx,
                    "sciauto_trajectory_bench",
                    {
                        "case_id": "add_fix",
                        "prompt": "fix add",
                        "initial_files": {"calc.py": "def add(a, b):\n    return a - b\n"},
                        "oracle_files": {"calc.py": "def add(a, b):\n    return a + b\n"},
                        "verifier_code": "from calc import add\nassert add(2, 3) == 5\n",
                    },
                )
            )
            self.assertTrue(case["discriminatingVerified"])

            rec = json.loads(
                agent_tools.execute_tool(
                    ctx,
                    "sciauto_experiment_ledger",
                    {
                        "action": "record",
                        "hypothesis": "Lower learning rate reduces validation loss",
                        "variable": "learning_rate",
                        "metric_name": "val_loss",
                        "direction": "lower_better",
                        "before": 0.52,
                        "after": 0.47,
                    },
                )
            )
            self.assertEqual("keep", rec["decision"])
            worse = json.loads(
                agent_tools.execute_tool(
                    ctx,
                    "sciauto_experiment_ledger",
                    {
                        "action": "record",
                        "hypothesis": "Bigger batch helps",
                        "variable": "batch_size",
                        "metric_name": "val_loss",
                        "direction": "lower_better",
                        "before": 0.47,
                        "after": 0.55,
                    },
                )
            )
            self.assertEqual("revert", worse["decision"])
            multi = json.loads(
                agent_tools.execute_tool(
                    ctx,
                    "sciauto_experiment_ledger",
                    {"action": "record", "hypothesis": "x", "variable": "lr, batch_size", "metric_name": "m", "before": 1, "after": 2},
                )
            )
            self.assertFalse(multi["ok"])
            summary = json.loads(agent_tools.execute_tool(ctx, "sciauto_experiment_ledger", {"action": "summary"}))
            self.assertEqual(2, summary["total"])
            self.assertTrue((ws / ".sciauto" / "experiment_ledger.jsonl").is_file())

    def test_06_every_optional_pack_tool_passes_host_capability_check(self):
        from workbench import tool_capabilities

        with tempfile.TemporaryDirectory() as tmp:
            rejected = []
            for mod in toolpack_router.iter_loaded_optional_modules():
                for schema in getattr(mod, "SCHEMAS", ()):
                    try:
                        tool_capabilities.check(schema["name"], Path(tmp))
                    except PermissionError as exc:
                        rejected.append((mod.__name__, schema["name"], str(exc)))
            # Core and router tools offered on every live turn must be executable too.
            for schema in toolpack_router.offered_tools(options={"toolpacks": "all"}):
                try:
                    tool_capabilities.check(schema["name"], Path(tmp))
                except PermissionError as exc:
                    rejected.append(("offered", schema["name"], str(exc)))
            self.assertEqual([], rejected, "every mounted tool must be executable through real dispatch")

    def test_07_scientific_engine_tools_execute_through_real_dispatch(self):
        with tempfile.TemporaryDirectory() as tmp:
            ws = Path(tmp)
            ctx = agent_tools.ToolContext(project_path=ws, chat_id="c-eng", job_id="7" * 32, static_mode="allow")
            gate = json.loads(
                agent_tools.execute_tool(
                    ctx,
                    "sciauto_release_gate",
                    {
                        "manuscript_text": "## Abstract\nOur simulator proves clinical survival.\n",
                        "claim_inventory": [{"id": "c1", "tier": "simulator", "text": "survival", "inAbstract": True}],
                    },
                )
            )
            self.assertFalse(gate.get("passed", True), gate)
            tree = json.loads(agent_tools.execute_tool(ctx, "sciauto_hypothesis_tree", {"action": "add", "title": "H1"}))
            self.assertTrue(tree["ok"], tree)


if __name__ == "__main__":
    unittest.main()
