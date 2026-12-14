"""R22 Stage 1: scientific engines must be reachable by the live model, not only by unit tests or UI RPC."""
from __future__ import annotations

import json
from pathlib import Path
import sys
import tempfile
import unittest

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
    ("在 Slurm 集群上提交这个作业", "cluster_browser"),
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
        self.assertNotIn("14-source", skill_router.FIND_TOOLS_SCHEMA["description"])
        self.assertIn("20-source", skill_router.FIND_TOOLS_SCHEMA["description"])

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
