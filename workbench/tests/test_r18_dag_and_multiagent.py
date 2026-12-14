"""R18 Phase 2 TDD behavioral suite:
1) Disjoint writeScope concurrent DAG wave scheduling + dynamic CPU-adaptive concurrency + overlap serialization.
2) Cascading downstream `stale` invalidation + non-destructive historicalSnapshots + incremental stale subgraph recovery.
3) Elastic topological frontier context projection in `goal_plan.model_body` (no hard 64KB crash on deep DAGs).
4) Unified ReAct-to-DAG `sciauto_dag_workflow` tool (`execute`, `rerun_node`, `resume`, `plan_validate`) with persistent checkpoints.
5) Host-verified 4-condition Multi-Agent admission gate + graceful Main-Loop Fold-In when delegation is unjustified.
"""
from __future__ import annotations

import json
import os
from pathlib import Path
import sys
import tempfile
import time
from types import SimpleNamespace
import unittest
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[2]
FRONTEND = ROOT / "frontend"
for _p in (str(ROOT), str(FRONTEND)):
    if _p not in sys.path:
        sys.path.insert(0, _p)

from workbench import agent_tools, goal_plan, parallel_subagents
import local_goal_graph


class R18DagAndMultiagentTests(unittest.TestCase):
    def test_01_disjoint_writescope_parallel_wave_and_overlap_serialization(self):
        state = {
            "id": "g_disjoint",
            "objective": "并行写出独立分片并在重叠写入时自动串行",
            "status": "running",
            "spec": {"workflow": "agent"},
            "done": [],
            "nodeStates": {},
            "tasks": {},
            "pending": [],
            "events": [],
        }
        dag_rows = [
            {"id": "write_a", "title": "写入分片 A", "after": [], "writeScope": ["outputs/branch_a.json"]},
            {"id": "write_b", "title": "写入分片 B", "after": [], "writeScope": ["outputs/branch_b.json"]},
            {"id": "write_a_collision", "title": "追加写入分片 A（与 write_a 冲突）", "after": [], "writeScope": ["outputs/branch_a.json"]},
            {"id": "join_ab", "title": "汇总分片", "after": ["write_a", "write_b", "write_a_collision"]},
        ]
        actions = [
            {"id": "write_a", "tool": "sciauto_write_file", "args": {"path": "outputs/branch_a.json", "content": '{"a":1}'}},
            {"id": "write_b", "tool": "sciauto_write_file", "args": {"path": "outputs/branch_b.json", "content": '{"b":2}'}},
            {"id": "write_a_collision", "tool": "sciauto_write_file", "args": {"path": "outputs/branch_a.json", "content": '{"a":3}'}},
            {"id": "join_ab", "tool": "sciauto_read_file", "args": {"path": "outputs/branch_a.json"}},
        ]
        state["tasks"], state["pending"] = goal_plan.decode({"tasks": dag_rows, "run": actions}, state)

        with patch.dict(os.environ, {"SCIAUTO_DAG_MAX_CONCURRENCY": "4"}, clear=False):
            wave = local_goal_graph.agent_wave(state)
        wave_ids = [s["id"] for s in wave]
        # Disjoint write_a and write_b run together; colliding write_a_collision is held for the next wave!
        self.assertEqual(["write_a", "write_b"], wave_ids)

    def test_02_cascading_stale_invalidation_preserves_history_and_recovers_subgraph(self):
        state = {
            "id": "g_stale",
            "objective": "上游重跑自动级联标记下游 stale 并增量恢复受影响子图",
            "status": "complete",
            "checked": True,
            "spec": {"workflow": "agent"},
            "done": ["prep_a", "prep_b", "fit_a", "summary_all"],
            "nodeStates": {},
            "outputs": {"report": {"path": "old_report.md"}},
            "tasks": {
                "prep_a": {"title": "预处理分支 A", "after": []},
                "prep_b": {"title": "预处理分支 B（独立不受影响）", "after": []},
                "fit_a": {"title": "拟合分支 A", "after": ["prep_a"]},
                "summary_all": {"title": "全局汇总", "after": ["fit_a", "prep_b"]},
            },
            "pending": [],
            "events": [
                {"kind": "工具", "sequence": 1, "detail": {"id": "prep_a", "tool": "sciauto_write_file", "args": {"path": "a.txt", "content": "v1"}, "result": {"ok": True, "sha": "sha_a_v1"}}},
                {"kind": "工具", "sequence": 2, "detail": {"id": "prep_b", "tool": "sciauto_write_file", "args": {"path": "b.txt", "content": "v1"}, "result": {"ok": True, "sha": "sha_b_v1"}}},
                {"kind": "工具", "sequence": 3, "detail": {"id": "fit_a", "tool": "sciauto_read_file", "args": {"path": "a.txt"}, "result": {"ok": True, "sha": "sha_fit_v1"}}},
                {"kind": "工具", "sequence": 4, "detail": {"id": "summary_all", "tool": "sciauto_list_files", "args": {"path": ""}, "result": {"ok": True}}},
            ],
        }

        res = goal_plan.apply_node_action(state, "prep_a", "rerun")
        # prep_b is independent and MUST stay done!
        self.assertIn("prep_b", state["done"])
        self.assertNotIn("prep_a", state["done"])
        self.assertNotIn("fit_a", state["done"])
        self.assertNotIn("summary_all", state["done"])
        # Downstream transitive closure (fit_a, summary_all) marked stale
        self.assertEqual("stale", state["nodeStates"].get("fit_a"))
        self.assertEqual("stale", state["nodeStates"].get("summary_all"))
        self.assertEqual("ready", state["status"])
        self.assertNotIn("report", state["outputs"])
        # Historical receipts preserved non-destructively
        self.assertGreaterEqual(len(state.get("historicalSnapshots", {}).get("prep_a", [])), 1)
        self.assertGreaterEqual(len(state.get("historicalSnapshots", {}).get("fit_a", [])), 1)
        self.assertEqual(4, len(state["events"]))
        # prep_a is queued to re-run immediately
        self.assertEqual(["prep_a"], [p["id"] for p in state["pending"]])

        # Simulate prep_a finishing v2, then recover stale subgraph incrementally
        state["pending"].clear()
        state["done"].append("prep_a")
        rec = goal_plan.apply_node_action(state, "fit_a", "recover_stale")
        pending_ids = [p["id"] for p in state["pending"]]
        self.assertIn("fit_a", pending_ids)
        self.assertIn("summary_all", pending_ids)
        self.assertNotIn("prep_b", pending_ids)

    def test_03_elastic_topological_context_projection_avoids_64kb_crash(self):
        tasks = {}
        done = []
        events = []
        for idx in range(30):
            nid = f"step_{idx:02d}"
            tasks[nid] = {"title": f"阶段计算节点 {idx}", "after": [f"step_{idx-1:02d}"] if idx > 0 else []}
            if idx < 28:
                done.append(nid)
                events.append(
                    {
                        "kind": "工具",
                        "sequence": idx + 1,
                        "detail": {
                            "id": nid,
                            "tool": "sciauto_run_python",
                            "args": {"code": "x = " + ("1234567890" * 240)},
                            "result": {"ok": True, "stdout": "ROW=" + ("ABCDEFGHIJ" * 350), "sha": f"sha_{idx:02d}"},
                        },
                    }
                )
        state = {
            "id": "g_deep",
            "objective": "30 节点长链路科研工作流弹性上下文投影验证",
            "status": "running",
            "spec": {"workflow": "agent"},
            "inputs": [{"path": "dataset.csv", "sha": "abc123"}],
            "tasks": tasks,
            "done": done,
            "nodeStates": {},
            "events": events,
        }
        body = goal_plan.model_body(state, "agy-gemini--gemini-4-hydrogen-high")
        raw_bytes = len(json.dumps(body, ensure_ascii=False).encode("utf-8"))
        self.assertLessEqual(raw_bytes, 65536)
        ctx_obj = json.loads(body["messages"][0]["content"])
        # Active frontier parent step_27 must still be represented so step_28 has full lineage!
        self.assertIn("step_27", json.dumps(ctx_obj, ensure_ascii=False))

    def test_04_react_inline_sciauto_dag_workflow_parallel_and_recoverable(self):
        with tempfile.TemporaryDirectory() as tmp:
            ws = Path(tmp)
            (ws / ".sciauto").mkdir()
            ctx = agent_tools.ToolContext(project_path=ws, chat_id="chat_dag", job_id="4" * 32)

            t0 = time.monotonic()
            raw = agent_tools.execute_tool(
                ctx,
                "sciauto_dag_workflow",
                {
                    "action": "execute",
                    "workflow_id": "wf_raman_01",
                    "objective": "并行生成两组模拟光谱并汇总检验",
                    "nodes": [
                        {
                            "id": "gen_low_temp",
                            "title": "生成低温光谱数据",
                            "after": [],
                            "tool": "sciauto_run_python",
                            "writeScope": ["sim/low_temp.json"],
                            "args": {
                                "code": "import json, pathlib, time; time.sleep(0.15); pathlib.Path('sim').mkdir(exist_ok=True); pathlib.Path('sim/low_temp.json').write_text(json.dumps({'peak': 520.8}))"
                            },
                        },
                        {
                            "id": "gen_high_temp",
                            "title": "生成高温光谱数据",
                            "after": [],
                            "tool": "sciauto_run_python",
                            "writeScope": ["sim/high_temp.json"],
                            "args": {
                                "code": "import json, pathlib, time; time.sleep(0.15); pathlib.Path('sim').mkdir(exist_ok=True); pathlib.Path('sim/high_temp.json').write_text(json.dumps({'peak': 518.2}))"
                            },
                        },
                        {
                            "id": "calc_shift",
                            "title": "计算温度频移",
                            "after": ["gen_low_temp", "gen_high_temp"],
                            "tool": "sciauto_run_python",
                            "writeScope": ["sim/shift_summary.json"],
                            "args": {
                                "code": "import json, pathlib; lo=json.loads(pathlib.Path('sim/low_temp.json').read_text())['peak']; hi=json.loads(pathlib.Path('sim/high_temp.json').read_text())['peak']; pathlib.Path('sim/shift_summary.json').write_text(json.dumps({'delta': round(lo-hi, 3)})); print('DELTA_OK', round(lo-hi, 3))"
                            },
                        },
                    ],
                },
            )
            res = json.loads(raw)
            self.assertTrue(res["ok"], res)
            self.assertEqual("complete", res["status"])
            self.assertEqual(["gen_low_temp", "gen_high_temp", "calc_shift"], res["done"])
            # General host scripts can write outside their declared paths. They run serially.
            self.assertEqual(1, res["waves"][0]["width"])
            self.assertFalse(res["waves"][0]["parallel"])
            summary_data = json.loads((ws / "sim" / "shift_summary.json").read_text(encoding="utf-8"))
            self.assertEqual(2.6, summary_data["delta"])
            self.assertTrue((ws / ".sciauto" / "workflows" / "wf_raman_01.json").is_file())

            # Rerun upstream gen_high_temp -> cascades calc_shift stale and incrementally recomputes
            raw_rerun = agent_tools.execute_tool(
                ctx,
                "sciauto_dag_workflow",
                {
                    "action": "rerun_node",
                    "workflow_id": "wf_raman_01",
                    "node_id": "gen_high_temp",
                    "override_args": {
                        "code": "import json, pathlib; pathlib.Path('sim/high_temp.json').write_text(json.dumps({'peak': 517.8}))"
                    },
                },
            )
            res_rerun = json.loads(raw_rerun)
            self.assertTrue(res_rerun["ok"], res_rerun)
            # gen_low_temp was NOT re-executed; only gen_high_temp and downstream calc_shift ran!
            executed_in_rerun = [nid for w in res_rerun["waves"] for nid in w["nodes"]]
            self.assertNotIn("gen_low_temp", executed_in_rerun)
            self.assertEqual(["gen_high_temp", "calc_shift"], executed_in_rerun)
            updated_summary = json.loads((ws / "sim" / "shift_summary.json").read_text(encoding="utf-8"))
            self.assertEqual(3.0, updated_summary["delta"])

    def test_05_host_verified_multiagent_gate_folds_unjustified_calls_into_main_loop(self):
        with tempfile.TemporaryDirectory() as tmp:
            ws = Path(tmp)
            (ws / ".sciauto").mkdir()
            (ws / "note.md").write_text("short text\n", encoding="utf-8")

            sub_invocations = []

            def fake_req(body):
                sub_invocations.append(body)
                return ("end_turn", [{"type": "text", "text": "独立核验通过：见 note.md:L1"}])

            ctx = agent_tools.ToolContext(
                project_path=ws,
                chat_id="chat_ma",
                job_id="5" * 32,
                catalogue=SimpleNamespace(
                    items=(
                        SimpleNamespace(id="agy-gemini--gemini-4-hydrogen-high"),
                        SimpleNamespace(id="agy-gemini--gemini-4-carbon-high"),
                    )
                ),
                model_id="agy-gemini--gemini-4-hydrogen-high",
                request_fn=fake_req,
            )
            ctx.from_model_turn = True
            ctx.context_utilization = 0.18
            ctx.recent_failures = 0
            ctx.stall_count = 0

            # 1. Single subagent claiming `parallel_speedup` -> folded into main loop (0 subagents spawned!)
            r1 = json.loads(
                agent_tools.execute_tool(
                    ctx,
                    "sciauto_delegate_subagent",
                    {
                        "role": "reader",
                        "objective": "读一个短文件 note.md",
                        "justification_category": "parallel_speedup",
                    },
                )
            )
            self.assertTrue(r1["ok"])
            self.assertTrue(r1.get("foldedIntoMainLoop"))
            self.assertEqual(0, len(sub_invocations))

            # 2. Low context occupancy (18%) claiming `clean_context_window` on tiny file -> folded into main loop!
            r2 = json.loads(
                agent_tools.execute_tool(
                    ctx,
                    "sciauto_delegate_subagent",
                    {
                        "role": "summarizer",
                        "objective": "总结 note.md",
                        "justification_category": "clean_context_window",
                    },
                )
            )
            self.assertTrue(r2["ok"])
            self.assertTrue(r2.get("foldedIntoMainLoop"))
            self.assertEqual(0, len(sub_invocations))

            # 3. Zero failures / zero stalls claiming `deadlock_pivot` -> folded into main loop!
            r3 = json.loads(
                agent_tools.execute_tool(
                    ctx,
                    "sciauto_delegate_subagent",
                    {
                        "role": "explorer",
                        "objective": "随便换个思路看看",
                        "justification_category": "deadlock_pivot",
                    },
                )
            )
            self.assertTrue(r3["ok"])
            self.assertTrue(r3.get("foldedIntoMainLoop"))
            self.assertEqual(0, len(sub_invocations))

            # 4. Real parallel batch of 2 independent tasks -> admitted & executes concurrently!
            r4 = json.loads(
                agent_tools.execute_tool(
                    ctx,
                    "sciauto_delegate_parallel",
                    {
                        "tasks": [
                            {"role": "literature-a", "objective": "核查分支 A 边界条件", "justification_category": "parallel_independent"},
                            {"role": "literature-b", "objective": "核查分支 B 边界条件", "justification_category": "parallel_independent"},
                        ]
                    },
                )
            )
            self.assertTrue(r4["ok"], r4)
            self.assertFalse(r4.get("foldedIntoMainLoop", False))
            self.assertEqual(2, r4["count"])
            self.assertEqual(2, len(sub_invocations))


if __name__ == "__main__":
    unittest.main()
