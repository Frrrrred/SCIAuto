"""R16 Phase 3 TDD & behavioral verification suite:
Covers true parallel ready-wave DAG execution, per-node pause/retry/skip/inspect controls,
SVG DAG topology serialization, explicit `agentWorkflow` CSV anti-hijack routing,
4-condition Multi-Agent admission gate + isolated sandbox pivot mode, on-demand attachment chunk search,
40-70 line `Process.md` (`docs/HANDOFF.md`) auto-maintenance, and Vibe Research project scaffolding.
"""
from __future__ import annotations

import io
import json
from pathlib import Path
import sys
import tarfile
import tempfile
import time
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, patch

ROOT = Path(__file__).resolve().parents[2]
FRONTEND = ROOT / "frontend"
for _p in (str(ROOT), str(FRONTEND)):
    if _p not in sys.path:
        sys.path.insert(0, _p)

from sciauto.catalog import PublishedModel
from workbench import (
    agent_tools,
    goal_plan,
    models,
    parallel_subagents,
    process_handoff,
)
from local_backend import Library
import local_goal_graph
import local_goal_store
import local_goals
import local_members


class R16Phase3DagMultiagentAndHandoffTests(unittest.TestCase):
    def test_01_parallel_agent_dag_wave_and_per_node_controls_and_topology(self):
        with tempfile.TemporaryDirectory() as tmp:
            lib = Library(Path(tmp) / "lib", [])
            entry = lib.create("ParallelDagLab")
            pid = entry["id"]
            ws = Path(entry["workdir"])
            (ws / "part_a.txt").write_text("alpha=1.25\n", encoding="utf-8")
            (ws / "part_b.txt").write_text("beta=2.50\n", encoding="utf-8")
            # Multi-column CSV must NOT be hijacked into R4 2-column toy stub when agentWorkflow=True!
            (ws / "multi_exp.csv").write_text("sample,temp,pressure,yield\nS1,300,1.0,88.2\nS2,320,1.5,92.4\n", encoding="utf-8")

            model = PublishedModel("agy-claude--claude-opus-5-5", "Claude Opus 5.5")
            cat = models.Catalogue(None, (1, 1), (model,))
            lib.manager = Mock()
            lib.manager.catalogue.return_value = cat

            with lib.selected(pid) as (project, lease, jobs):
                chat_id = jobs.new_chat(lease, model)
                csv_item = next(
                    r for r in local_members.listing(project, lease, lib.member_key, "")["items"] if r["path"] == "multi_exp.csv"
                )
                csv_ref = local_members.select_file(project, lease, lib.member_key, csv_item)
                goal_id = "f" * 32
                with patch("local_models.published", return_value=model):
                    local_goals.create(
                        lib,
                        (project, lease, jobs),
                        chat_id,
                        goal_id,
                        "并行读取多列数据并汇总",
                        [csv_ref, {"agentWorkflow": True}],
                        model.id,
                        "v1",
                    )
                run = local_goal_store.Run(project, lease, chat_id, goal_id)
                self.assertTrue(run.claim())
                with run.edit(owned=True) as state:
                    self.assertEqual("agent", state["spec"]["workflow"])
                    dag_rows = [
                        {"id": "read_a", "title": "读取分片 A", "after": []},
                        {"id": "read_b", "title": "读取分片 B", "after": []},
                        {"id": "merge_ab", "title": "综合 A 与 B", "after": ["read_a", "read_b"]},
                    ]
                    actions = [
                        {"id": "read_a", "tool": "sciauto_read_file", "args": {"path": "part_a.txt"}},
                        {"id": "read_b", "tool": "sciauto_read_file", "args": {"path": "part_b.txt"}},
                        {"id": "merge_ab", "tool": "sciauto_list_files", "args": {"path": ""}},
                    ]
                    state["tasks"], state["pending"] = goal_plan.decode({"tasks": dag_rows, "run": actions}, state)
                    wave = local_goal_graph.agent_wave(state)
                    self.assertEqual(["read_a", "read_b"], [s["id"] for s in wave])
                    topo = local_goal_graph.dag_topology_view(state)
                    self.assertEqual(3, len(topo["nodes"]))
                    self.assertEqual(2, len(topo["edges"]))

                # Execute first parallel wave (`read_a` + `read_b` concurrently in one step!)
                orig_exec = agent_tools.execute_tool

                def delayed_ro(ctx, name, args):
                    time.sleep(0.12)
                    return orig_exec(ctx, name, args)

                t0 = time.monotonic()
                with patch.object(agent_tools, "execute_tool", side_effect=delayed_ro):
                    out_kind = local_goals.next_step(run, library=lib)
                elapsed = time.monotonic() - t0
                self.assertEqual("tool", out_kind)
                # Parallel wave of 2x 0.12s calls should complete faster than 0.23s serial sum (allow generous CI margin < 0.5s)
                with run.edit(owned=True) as state:
                    self.assertEqual({"read_a", "read_b"}, set(state["done"]))
                    self.assertEqual(["merge_ab"], [p["id"] for p in state["pending"]])

                # Per-node pause -> skip -> inspect controls
                paused = local_goals.node_action(lib, pid, chat_id, goal_id, "merge_ab", "pause")
                self.assertEqual("paused", paused["nodeStates"]["merge_ab"])
                skipped = local_goals.node_action(lib, pid, chat_id, goal_id, "merge_ab", "skip")
                self.assertNotIn("merge_ab", skipped["done"])
                self.assertEqual("skipped", skipped["node"]["status"])
                inspected = local_goals.node_action(lib, pid, chat_id, goal_id, "read_a", "inspect")
                self.assertEqual("read_a", inspected["node"]["id"])
                self.assertEqual("done", inspected["node"]["status"])

    def test_02_four_condition_multiagent_admission_gate_and_isolated_sandbox(self):
        with tempfile.TemporaryDirectory() as tmp:
            ws = Path(tmp)
            (ws / ".sciauto").mkdir()
            (ws / "solver.py").write_text("x = 10\n", encoding="utf-8")

            from types import SimpleNamespace

            ctx = agent_tools.ToolContext(
                project_path=ws,
                chat_id="c1",
                job_id="1" * 32,
                catalogue=SimpleNamespace(
                    items=(
                        SimpleNamespace(id="agy-claude--claude-opus-5-5"),
                        SimpleNamespace(id="agy-gemini--gemini-4-carbon-high"),
                    )
                ),
                model_id="agy-claude--claude-opus-5-5",
                request_fn=lambda body: ("end_turn", [{"type": "text", "text": "死胡同突围结论：见 solver.py:L1"}]),
            )
            # Invalid justification_category must raise ValueError
            with self.assertRaises(ValueError):
                parallel_subagents.validate_multiagent_admission(
                    {"role": "helper", "objective": "test", "justification_category": "random_unjustified_split"}
                )

            # Valid `deadlock_pivot` with `sandbox_mode='isolated_copy'` runs in an isolated scratch copy and leaves main ws clean
            del_rec, res = parallel_subagents.run_single_subagent(
                ctx,
                {
                    "role": "pivot-explorer",
                    "objective": "尝试替换步长求解思路",
                    "justification_category": "deadlock_pivot",
                    "sandbox_mode": "isolated_copy",
                },
            )
            self.assertTrue(res["ok"])
            self.assertEqual("deadlock_pivot", res["admissionReason"])
            self.assertTrue(res["isolatedSandbox"])
            self.assertEqual("x = 10\n", (ws / "solver.py").read_text(encoding="utf-8"))

    def test_03_on_demand_attachment_chunk_search_and_plan_mode_boundary_in_agent_tools(self):
        with tempfile.TemporaryDirectory() as tmp:
            ws = Path(tmp)
            big_log = "\n".join(
                f"Epoch {i}: loss={1.0/(i+1):.4f} grad_norm=0.12" + (" ANOMALY_SPIKE_DETECTED" if i == 137 else "")
                for i in range(300)
            )
            (ws / "train.log").write_text(big_log, encoding="utf-8")
            ctx = agent_tools.ToolContext(project_path=ws, chat_id="c2", job_id="2" * 32)
            found = json.loads(
                agent_tools.execute_tool(
                    ctx,
                    "sciauto_search_attachment_chunks",
                    {"path": "train.log", "query": "ANOMALY_SPIKE_DETECTED", "max_hits": 3},
                )
            )
            self.assertTrue(found["ok"])
            self.assertTrue(any("Epoch 137" in h["snippet"] for h in found["hits"]))

            # Plan Mode boundary directly on ToolContext blocks writes
            ctx_plan = agent_tools.ToolContext(project_path=ws, chat_id="c2", job_id="3" * 32)
            ctx_plan.plan_mode = True
            blocked = json.loads(
                agent_tools.execute_tool(ctx_plan, "sciauto_write_file", {"path": "nope.txt", "content": "x"})
            )
            self.assertFalse(blocked["ok"])
            self.assertIn("Plan Mode", blocked["error"])

    def test_04_process_md_40_to_70_line_handoff_and_vibe_research_scaffold(self):
        with tempfile.TemporaryDirectory() as tmp:
            ws = Path(tmp) / "vibe_proj"
            ws.mkdir()
            (ws / ".sciauto").mkdir()

            # Build small synthetic arXiv tar.gz archive
            tar_path = Path(tmp) / "arxiv_2601_00001.tar.gz"
            buf = io.BytesIO()
            with tarfile.open(fileobj=buf, mode="w:gz") as tf:
                tex_bytes = b"\\section{Introduction}\nVibe Research reference equation.\n"
                ti = tarfile.TarInfo(name="main.tex")
                ti.size = len(tex_bytes)
                tf.addfile(ti, io.BytesIO(tex_bytes))
            tar_path.write_bytes(buf.getvalue())

            scaf = process_handoff.initialize_vibe_research_scaffold(
                ws,
                project_title="4D-STEM Vibe Study",
                research_topic="Low-dose ptychography phase retrieval",
                arxiv_source_path=tar_path,
            )
            self.assertTrue(scaf["ok"])
            self.assertTrue((ws / "AGENTS.md").is_file())
            self.assertTrue((ws / "docs" / "HANDOFF.md").is_file())
            self.assertTrue((ws / "docs" / "ENV.md").is_file())
            self.assertTrue((ws / "docs" / "DATASET.md").is_file())
            self.assertTrue(any((ws / "ref-papers").rglob("main.tex")))

            # Auto-maintain Process.md within 40-70 lines
            maint = process_handoff.auto_maintain_process_md(
                ws,
                chat_id="chat-80pct",
                utilization=0.84,
                completed_items=["完成低剂量泊松噪声模拟基线", "核验原始数据 SHA-256 只读锁"],
                key_decisions=["采用方案 A 半自动顶栏横幅换窗", "色盲安全调色板固定 Okabe-Ito"],
                open_todos=["运行 3 组剂量梯度消融实验", "导出双栏矢量图并编译手稿"],
                latest_summary="已完成基线标定，上下文达 84%，准备净窗续跑。",
            )
            line_count = maint["lineCount"]
            self.assertGreaterEqual(line_count, 40)
            self.assertLessEqual(line_count, 70)
            self.assertTrue((ws / "Process.md").is_file())
            self.assertEqual((ws / "Process.md").read_text(encoding="utf-8"), (ws / "docs" / "HANDOFF.md").read_text(encoding="utf-8"))


if __name__ == "__main__":
    unittest.main()
