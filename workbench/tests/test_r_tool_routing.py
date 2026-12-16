"""Offline turn-level coverage for the native R specialist tool."""
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import Mock, patch
from uuid import uuid4

from workbench import agent_tools, skill_router, tool_permissions, toolpack_router, turns
from workbench.tools_pkg import GLOBAL_TOOL_REGISTRY


R = "sciauto_run_r"


def menu(chat, prompt, *, mode="research", **overrides):
    body = {"messages": [{"role": "user", "content": prompt}]}
    options = dict(chatId=chat, projectId="fixture", mode=mode, effort="default")
    return turns.configure(body, options | overrides)["tools"]


class RToolRoutingTests(unittest.TestCase):
    def test_mcp_route_cannot_change_bound_project_or_revive_hidden_tools(self):
        from workbench import research_mcp_server, process_monitor
        with tempfile.TemporaryDirectory() as folder, patch.object(research_mcp_server,
                "dispatch_research_mcp_tool", return_value={"ok":True}) as dispatch:
            ctx = agent_tools.ToolContext(Path(folder), "fixture", "job")
            args = {"tool_name":"paper_search","arguments":{"query":"study"}}
            with self.assertRaises(PermissionError):
                skill_router.call_discovered_tool(ctx,dict(args,arguments={"project_path":"other"}))
            with patch.object(process_monitor,"project_safe_mode",return_value=True):
                with self.assertRaises(tool_permissions.ToolDenied):
                    skill_router.call_discovered_tool(ctx,args)
            ctx.plan_mode = True
            self.assertFalse(any(x["kind"]=="research_mcp" for x in
                                 skill_router.find_tools(ctx, {"query":"paper_search"})["matches"]))
            with self.assertRaises(PermissionError):
                skill_router.call_discovered_tool(ctx,dict(args,tool_name="academic_search"))
            dispatch.assert_not_called()
            ctx.plan_mode=False
            self.assertTrue(skill_router.call_discovered_tool(ctx,args)["ok"])
            dispatch.assert_called_once_with("paper_search",{"query":"study","project_path":folder})
            self.assertNotIn("project_path",args["arguments"])

    def test_live_turn_mounts_once_without_changing_other_sessions(self):
        chat = uuid4().hex
        plain = menu(chat, "Review the results for errors.")
        self.assertNotIn(R, [s["name"] for s in plain])
        first = menu(chat, "请用 R 和 ggplot2 画分组图")
        self.assertEqual([s["name"] for s in first].count(R), 1)
        self.assertEqual(menu(chat, "换成蓝色"), first)
        self.assertEqual(menu(chat, "继续", projectId="other"), plain)
        self.assertEqual(menu(uuid4().hex, "继续"), plain)

    def test_explicit_r_requests_reach_the_same_tool_with_or_without_cache(self):
        for text in ("R", "用R做回归", "用 R 语言", "Run Rscript", "ggplot2", "renv", "Bioconductor", "分析 study.Rmd",
                     "用 tidyverse 和 dplyr 处理数据"):
            with self.subTest(text=text):
                self.assertIn(R, [s["name"] for s in menu(uuid4().hex, [{"type": "text", "text": text}])])
                self.assertIn(R, [s["name"] for s in menu(uuid4().hex, text, cacheStable=False)])

    def test_statistics_and_ordinary_words_do_not_trigger_r(self):
        for text in ("Review Pearson r = 0.8 and R², including R&D costs", "继续\r\n第二行"):
            prompt = [{"type": "text", "text": text}]
            self.assertNotIn(R, [s["name"] for s in menu(uuid4().hex, prompt)])

    def test_discovery_returns_live_schema_without_mounting_the_tool(self):
        chat = uuid4().hex
        ctx = agent_tools.ToolContext(None, chat, "job", project_id="fixture")
        before = menu(chat, "你好")
        for q in ("R", "R语言", "ggplot2", "Rscript", "Bioconductor", R):
            with self.subTest(query=q):
                matches = skill_router.find_tools(ctx, {"query": q, "limit": 1})["matches"]
                self.assertEqual([m["name"] for m in matches], [R])
                self.assertEqual(matches[0]["inputSchema"], GLOBAL_TOOL_REGISTRY.get(R).schema["input_schema"])
        self.assertEqual(menu(chat, "继续"), before)

    def test_registry_pack_activation_and_native_tool_renewal(self):
        chat = uuid4().hex
        spec = GLOBAL_TOOL_REGISTRY.get(R)
        self.assertFalse(spec.core)
        self.assertFalse(spec.read_only)
        self.assertNotIn(R, tool_permissions.READ_ONLY_SAFE_TOOLS)
        result = toolpack_router.activate_session_packs(chat, [spec.pack_id], ttl_turns=1)
        self.assertEqual(result["mountedTools"], [R])
        self.assertEqual(toolpack_router.additional_pack_schemas([spec.pack_id]), (spec.schema,))
        self.assertEqual(toolpack_router.advance_session_pack_window(chat, used_tools=[R])["activePacks"], [spec.pack_id])
        self.assertEqual(toolpack_router.advance_session_pack_window(chat)["evictedPacks"], [spec.pack_id])

    def test_plan_and_safe_modes_never_expose_or_execute_r(self):
        chat = uuid4().hex
        ctx = agent_tools.ToolContext(None, chat, "job", plan_mode=True)
        args = {"tool_name": R, "arguments": {"code": "print(42)"}}
        self.assertNotIn(R, [s["name"] for s in menu(chat, "ggplot2", mode="plan")])
        self.assertFalse(skill_router.find_tools(ctx, {"query": "ggplot2"})["matches"])
        blocked = skill_router.call_discovered_tool(ctx, args)
        self.assertEqual(blocked["code"], "PLAN_MODE_READONLY")
        ctx.plan_mode = False
        with patch("workbench.process_monitor.project_safe_mode", return_value=True):
            self.assertNotIn(R, [s["name"] for s in menu(chat, "ggplot2")])
            self.assertFalse(skill_router.find_tools(ctx, {"query": "ggplot2"})["matches"])
            with self.assertRaises(tool_permissions.ToolDenied):
                skill_router.call_discovered_tool(ctx, args)
        self.assertNotIn(R, [s["name"] for s in menu(chat, "你好")])

    def test_discovered_target_enforces_consent_and_returns_one_json_object(self):
        args = {"tool_name": R, "arguments": {"code": "print(42)"}}
        runner = Mock(return_value={"ok": True, "stdout": "42"})
        self.addCleanup(agent_tools.ensure_registered)
        with tempfile.TemporaryDirectory() as folder, patch.dict(agent_tools._HANDLERS, {R: runner}):
            ctx = agent_tools.ToolContext(Path(folder), "fixture", "job", from_model_turn=True, static_mode="project")
            denied = skill_router.call_discovered_tool(ctx, args)
            self.assertEqual(denied["blockedByHook"], "named_consent_required")
            runner.assert_not_called()
            ctx.static_mode = "allow"
            outcome = json.loads(agent_tools.execute_tool(ctx, skill_router.CALL_TOOL_NAME, args))
            self.assertTrue(outcome["ok"], outcome)
            self.assertEqual(outcome["stdout"], "42")
            runner.assert_called_once_with(ctx, args["arguments"])

    def test_discovery_is_limited_to_specialists_and_builtin_research_mcp(self):
        ctx = agent_tools.ToolContext(None, "fixture", "job")
        with patch.object(agent_tools, "execute_tool", return_value='{"ok": true}') as dispatch:
            for name in (skill_router.CALL_TOOL_NAME, "sciauto_run_command", "mcp__unselected__tool"):
                with self.subTest(name=name), self.assertRaises(ValueError):
                    skill_router.call_discovered_tool(ctx, {"tool_name": name})
            dispatch.assert_not_called()
            result = skill_router.call_discovered_tool(ctx, {"tool_name": "sciauto_batch_search"})
            self.assertTrue(result["ok"])
            dispatch.assert_called_once_with(ctx, "sciauto_batch_search", {})
        for name in ("sciauto_batch_search", "paper_search"):
            hits = skill_router.find_tools(ctx, {"query": name})["matches"]
            self.assertIn(name, [hit["name"] for hit in hits])

    def test_bound_cli_still_uses_the_checked_dispatcher(self):
        ctx = agent_tools.ToolContext(None, "fixture", "job", plan_mode=True)
        args = {"tool_name": "bound_scientific_cli"}
        with patch.object(agent_tools, "execute_tool", return_value='{"ok": true}') as dispatch:
            with self.assertRaises(ValueError):
                skill_router.call_discovered_tool(ctx, args | {"arguments": {"action": "build"}})
            with self.assertRaises(PermissionError):
                skill_router.call_discovered_tool(ctx, args | {"arguments": {"action": "execute"}})
            dispatch.assert_not_called()
            ctx.plan_mode = False
            result = skill_router.call_discovered_tool(ctx, args)
            self.assertTrue(result["ok"])
            dispatch.assert_called_once_with(ctx, "sciauto_cli_factory", {"action": "schemas"})
