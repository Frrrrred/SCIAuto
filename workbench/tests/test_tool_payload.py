"""Offline comparisons of real menus and receipts, with synthetic inputs only."""
import io
import json
from pathlib import Path
from types import SimpleNamespace
from unittest import TestCase
from unittest.mock import patch

from workbench import agent_tools, context_reuse, process_monitor, research_turn, skill_sources, toolpack_router


class ToolPayload(TestCase):
    def test_empty_pack_projection_needs_no_menu_modules(self):
        original = __import__
        def guard(name, globals=None, locals=None, fromlist=(), level=0):
            if {"interactive_controls", "process_monitor"}.intersection(fromlist or ()):
                raise AssertionError("empty skill loaded menu dependencies")
            return original(name, globals, locals, fromlist, level)
        with patch("builtins.__import__", guard):
            cost = skill_sources.skill_projection("fixture", "", "hello")
        self.assertEqual((cost["packIds"], cost["schemaNames"], cost["schemaTokens"]), ([], [], 0))

    def test_skill_cost_counts_only_new_schemas_in_a_fresh_research_turn(self):
        baseline = research_turn.offered([], options={"cacheStable":True})
        core = {s["name"] for s in baseline}
        for body in ("hello", "DAG", "Slurm", "memory", "Slurm 批量读取"):
            with self.subTest(body=body):
                cost = skill_sources.skill_projection("fixture", "", body)
                menu = research_turn.offered([], options={"cacheStable":True, "toolpacks":cost["packIds"]})
                new = [s for s in menu if s["name"] not in core]
                self.assertEqual(cost["schemaNames"], [s["name"] for s in new])
                expected = toolpack_router.compute_context_anatomy(tools=new)["totalEstimatedTokens"]
                self.assertEqual(cost["schemaTokens"], expected)
                self.assertEqual(cost["onTriggerTokens"], cost["alwaysOnTokens"] + cost["bodyTokens"] + expected)

    def test_projection_tracks_module_availability_without_registering_or_contacting_a_bridge(self):
        module = SimpleNamespace(SCHEMAS=[{"name":"fixture"}])
        def lookup(name):
            return module if name == "workbench.cluster_and_browser_tools" else None
        def names():
            return skill_sources.skill_projection("fixture", "", "slurm")["schemaNames"]
        with patch.object(toolpack_router,"_try_import",side_effect=lookup), \
                patch.object(toolpack_router,"load_mcp_bridge",side_effect=AssertionError("unexpected bridge")):
            self.assertEqual(names(), ["fixture"])
            module.SCHEMAS = [{"name":"changed"}]
            self.assertEqual(names(), ["changed"])
            with patch.object(process_monitor,"project_safe_mode",return_value=True):
                self.assertEqual(names(), [])
            self.assertEqual(names(), ["changed"])

    def test_digest_backed_repeats_require_identical_successful_read_receipts(self):
        messages = []
        def add(receipt, *, tool="sciauto_read_file", path="fixture.csv", error=False):
            key = str(len(messages))
            use = dict(type="tool_use", id=key, name=tool, input=dict(path=path))
            result = dict(type="tool_result", tool_use_id=key, is_error=error,
                          content=json.dumps(receipt,ensure_ascii=False))
            messages.extend([dict(role="assistant",content=[use]), dict(role="user",content=[result])])
        raw = "id,值\n1,2\n".encode()
        receipt = agent_tools._read_member(io.BytesIO(raw),len(raw),Path("fixture.csv"),"fixture.csv",{})
        for _ in range(3):
            add(receipt)
        before = json.dumps(messages)
        with patch.object(context_reuse.json,"loads", wraps=json.loads) as loads:
            summary = context_reuse.measure(messages)
            self.assertEqual(loads.call_count, 1)
        self.assertEqual(before, json.dumps(messages))
        self.assertEqual(summary["digestBackedReadRepeats"], 2)
        self.assertEqual(summary["groups"]["agent"]["repeatedBytes"],
                         2 * len(json.dumps(receipt,ensure_ascii=False).encode()))
        self.assertNotIn(receipt["sourceSha256"],json.dumps(summary))
        for bad in (dict(ok=False),dict(sourceSha256="bad"),dict(dataUsable=False),dict(path="other.csv")):
            add(receipt | bad)
            add(receipt | bad)
        for _ in range(2):
            add(receipt, tool="mcp__fixture__read")
            add(receipt, error=True)
        self.assertEqual(context_reuse.measure(messages)["digestBackedReadRepeats"], 2)
        self.assertNotIn("digestBackedReadRepeats", context_reuse.measure(messages[:2]))
        add(receipt)
        add(receipt | {"sourceSha256":"1"*64})
        self.assertEqual(context_reuse.measure(messages)["digestBackedReadRepeats"], 2)

    def test_task_comparison_matches_direct_menus_including_plan_filter_and_attachment(self):
        from tools.check_context_reuse import task_payload
        for mode in ("plan","research"):
            files = [{"name":"sample.csv","text":"id,y\n1,2\n"}]
            scoped = task_payload("slurm", files=files, mode=mode)
            for key,packs in (("baseline",[]),("selected",["cluster_browser"]),("all","all")):
                menu = research_turn.offered(files,options={"cacheStable":True,"mode":mode,"toolpacks":packs})
                self.assertEqual(scoped[key]["tools"],len(menu))
                self.assertEqual(scoped[key]["schemaBytes"],len(json.dumps(menu,ensure_ascii=False).encode()))
                self.assertEqual(scoped[key]["estimatedSchemaTokens"],
                                 toolpack_router.compute_context_anatomy(tools=menu)["totalEstimatedTokens"])
            self.assertIsNone(scoped["reportedTokens"])
            self.assertEqual(scoped["extraBytes"],scoped["selected"]["schemaBytes"] - scoped["baseline"]["schemaBytes"])
            self.assertNotIn("sample.csv",json.dumps(scoped))

    def test_repeat_reuses_byte_count_only_for_equal_text_and_arguments_in_this_body(self):
        calls = []
        class Counted(str):
            def encode(self, *args, **kwargs):
                calls.append(self)
                return super().encode(*args, **kwargs)
        messages = []
        for i, (value, path) in enumerate([("甲","x"),("甲","x"),("乙","x"),("乙","y"),("乙","y")]):
            use = dict(type="tool_use",id=str(i),name="sciauto_read_file",input=dict(path=path))
            reply = dict(type="tool_result",tool_use_id=str(i),content=Counted(value))
            messages.extend([dict(role="assistant",content=[use]),dict(role="user",content=[reply])])
        self.assertEqual(context_reuse.measure(messages)["groups"]["agent"]["repeatedBytes"], 6)
        self.assertEqual(calls, ["甲","乙","乙"])
        context_reuse.measure(messages[:2])
        self.assertEqual(calls, ["甲","乙","乙","甲"])

    def test_estimates_never_turn_into_reported_usage_after_timeline_rollover(self):
        from workbench import telemetry
        telemetry.reset_all()
        self.addCleanup(telemetry.reset_all)
        telemetry.register_child_chat("fixture","child")
        telemetry.record_turn_telemetry("fixture","job",usage={"input_tokens":1,"output_tokens":0})
        telemetry.record_turn_telemetry("child","job",usage={"input_tokens":300,"output_tokens":100,
                                                             "estimated":True},budget_limit=390)
        first = telemetry.chat_snapshot("child")
        self.assertEqual((first["inputReportedRounds"],first["outputReportedRounds"],first["totalTokens"]), (0,0,0))
        self.assertTrue(first["budgetWarning"])
        for _ in range(49):
            telemetry.record_turn_telemetry("child","job",usage={"input_tokens":2,"output_tokens":0})
        child = telemetry.chat_snapshot("child")
        self.assertEqual((child["inputTokens"],child["outputTokens"],child["totalTokens"]), (98,0,98))
        self.assertEqual((child["estimatedRounds"],child["estimatedTokens"],child["incompleteUsageRounds"]),(1,400,1))
        family = telemetry.context_efficiency_snapshot("fixture")["family"]
        self.assertTrue(family["children"][0]["usageEstimated"])
        self.assertEqual((family["familyTotalTokens"],family["estimatedTokens"]),(499,400))
