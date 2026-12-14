import hashlib
import json
import sqlite3
import tempfile
from pathlib import Path
from types import SimpleNamespace
import unittest

from workbench import agent_tools, builtin_harness, memory_fabric, research_turn, toolpack_router, turns
from workbench.project import AccessDenied, Busy, Project


class TestR14LivePlanAndMemory(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(prefix="r14-p1-")
        self.root = Path(self.tmp.name)
        self.ws = self.root / "proj"
        with Project.create(self.ws):
            pass
        self.project = Project(self.ws)
        self.lease = self.project.enter()
        with self.project.transaction(write=True) as db:
            db.execute("CREATE TABLE IF NOT EXISTS chats(id TEXT PRIMARY KEY, actor TEXT, model TEXT, label TEXT)")
            db.execute("INSERT INTO chats VALUES('chat_a', ?, 'codex-oauth--gpt-6.2-sol', 'GPT-6.2 Sol')", (self.lease.sid,))
            db.execute("INSERT INTO chats VALUES('chat_b', ?, 'codex-oauth--gpt-6.2-sol', 'GPT-6.2 Sol')", (self.lease.sid,))
            db.execute("INSERT INTO chats VALUES('chat_other', 'other-sid', 'codex-oauth--gpt-6.2-sol', 'GPT-6.2 Sol')")

    def tearDown(self):
        self.project.close()
        self.tmp.cleanup()

    def test_offered_tools_include_plan_and_memory_within_20_tool_budget(self):
        offered = toolpack_router.offered_tools(
            prompt="分析这组电催化实验数据并规划步骤",
            files=[],
            options={"mode": "research", "effort": "high"},
        )
        names = {t["name"] for t in offered}
        self.assertIn("sciauto_plan_update", names)
        self.assertIn("sciauto_memory_store", names)
        self.assertIn("sciauto_memory_recall", names)
        self.assertLessEqual(len(offered), 20)

    def test_live_plan_crud_optimistic_lock_session_isolation_and_gate_protection(self):
        from workbench import session_plan

        with self.project.transaction(write=True) as db:
            initial = session_plan.get_plan(db, self.lease, "chat_a", self.ws)
            self.assertEqual(initial["revision"], 0)
            self.assertEqual(initial["steps"], [])

            updated = session_plan.update_plan_from_agent(
                db,
                self.lease,
                "chat_a",
                {
                    "title": "电镜剂量率显著性检验方案",
                    "steps": [
                        {"id": "s1", "title": "清洗异常帧并校验样本量", "status": "completed"},
                        {"id": "s2", "title": "双样本非参数检验与效应量计算", "status": "in_progress"},
                        {"id": "s3", "title": "输出统计图表与结论段落", "status": "todo"},
                    ],
                },
            )
            self.assertEqual(updated["revision"], 1)
            self.assertEqual(updated["summary"]["completed"], 1)
            self.assertEqual(updated["summary"]["total"], 3)

            # Session B remains completely isolated
            plan_b = session_plan.get_plan(db, self.lease, "chat_b", self.ws)
            self.assertEqual(plan_b["steps"], [])

            # Cross-actor chat rejected
            with self.assertRaises((AccessDenied, PermissionError)):
                session_plan.get_plan(db, self.lease, "chat_other", self.ws)

            # Human toggles gate=True on s2 and inserts a step s_human
            h1 = session_plan.save_plan_from_human(
                db,
                self.lease,
                "chat_a",
                expected_revision=1,
                op="toggle_gate",
                step_id="s2",
            )
            self.assertEqual(h1["revision"], 2)
            s2_step = next(s for s in h1["steps"] if s["id"] == "s2")
            self.assertTrue(s2_step["gate"])

            # Stale expected_revision raises Busy
            with self.assertRaises(Busy):
                session_plan.save_plan_from_human(
                    db,
                    self.lease,
                    "chat_a",
                    expected_revision=1,
                    op="add_step",
                    step={"title": "旧版本冲突写入"},
                )

            # Agent tries to mark gated step s2 completed and omit it -> preserved & becomes pending_review!
            after_agent = session_plan.update_plan_from_agent(
                db,
                self.lease,
                "chat_a",
                {
                    "steps": [
                        {"id": "s1", "title": "清洗异常帧并校验样本量", "status": "completed"},
                        {"id": "s2", "title": "双样本非参数检验与效应量计算", "status": "completed"},
                    ]
                },
            )
            s2_after = next(s for s in after_agent["steps"] if s["id"] == "s2")
            self.assertEqual(s2_after["status"], "pending_review")
            self.assertTrue(s2_after["gate"])

            # Human explicitly approves/completes gated step s2
            h2 = session_plan.save_plan_from_human(
                db,
                self.lease,
                "chat_a",
                expected_revision=after_agent["revision"],
                op="set_status",
                step_id="s2",
                status="completed",
            )
            self.assertEqual(next(s for s in h2["steps"] if s["id"] == "s2")["status"], "completed")

            ctx_prompt = session_plan.render_plan_system_context(db, self.lease, "chat_a")
            self.assertIn("电镜剂量率显著性检验方案", ctx_prompt)
            self.assertIn("双样本非参数检验与效应量计算", ctx_prompt)

    def test_trajectory_auto_sync_and_one_click_promote_to_harness(self):
        from workbench import session_plan

        exchanges = [
            [
                {"role": "assistant", "content": [{"type": "tool_use", "id": "c1", "name": "sciauto_read_file", "input": {"path": "data.csv"}}]},
                {"role": "user", "content": [{"type": "tool_result", "tool_use_id": "c1", "content": "rows=40"}]},
            ],
            [
                {"role": "assistant", "content": [{"type": "tool_use", "id": "c2", "name": "sciauto_run_python", "input": {"code": "print(1)"}}]},
                {"role": "user", "content": [{"type": "tool_result", "tool_use_id": "c2", "content": '{"ok": true}'}]},
            ],
        ]
        with self.project.transaction(write=True) as db:
            synced = session_plan.sync_trajectory_steps(db, self.lease, "chat_a", exchanges, "job_traj_01")
            self.assertGreaterEqual(len(synced["steps"]), 2)
            self.assertTrue(all(s["source"] == "trajectory" for s in synced["steps"]))

            promoted = session_plan.promote_to_harness(
                db,
                self.lease,
                "chat_a",
                self.ws,
                expected_revision=synced["revision"],
                task_id="exp-dose-plan",
            )
            self.assertEqual(promoted["plan"]["harnessTaskId"], "exp-dose-plan")
            pkg = builtin_harness.get_package(self.ws, "exp-dose-plan")
            self.assertEqual(pkg["taskId"], "exp-dose-plan")
            self.assertGreaterEqual(len(pkg["tasks"]), 2)

    def test_dual_track_supervised_memory_evolution_and_instruction_suggestions(self):
        from workbench import session_plan

        data_file = self.ws / "results_summary.csv"
        data_bytes = b"group,p_value\nanneal_high,0.412\n"
        data_file.write_bytes(data_bytes)
        data_sha = hashlib.sha256(data_bytes).hexdigest()

        with self.project.transaction(write=True) as db:
            for jid, ans in (("job_turn_101", "已记录格式要求并准备分析。"), ("job_turn_102", "阴性结论：高温退火组与对照组差异未达到统计显著（p = 0.412 > 0.05），零假设未能拒绝。")):
                db.execute(
                    "INSERT INTO jobs(id, chat, actor, generation, model, label, status, stopped, owner_pid, owner_birth) VALUES(?, 'chat_a', ?, ?, 'codex-oauth--gpt-6.2-sol', 'GPT-6.2 Sol', 'done', 0, 0, 0)",
                    (jid, self.lease.sid, self.lease.generation),
                )
                db.execute("INSERT INTO messages(job, role, text) VALUES(?, 'assistant', ?)", (jid, ans))

        with self.project.transaction(write=True) as db:
            # 1. Default policy: preference is proposed; instruction suggestion is recorded
            ev1 = session_plan.evolve_from_turn(
                db,
                self.lease,
                "chat_a",
                "job_turn_101",
                self.ws,
                prompt="后续所有统计汇报请一律采用 APA 第 7 版格式并附精确 P 值；另外我的图表偏好统一使用 Nature 双栏无衬线 8pt 字号。",
                final_text="已记录格式要求并准备分析。",
                exchanges=[],
                file_changes=[],
            )
            self.assertGreaterEqual(len(ev1["instructionSuggestions"]), 1)
            fab = memory_fabric.MemoryFabric(self.ws)
            proposed = fab.list_entries(review_state="proposed")
            self.assertTrue(any(p["claim_type"] == "preference" for p in proposed))

            # 2. Enable opt-in autoAdoptPreferences -> preference auto-approves, BUT scientific negative_result stays proposed!
            session_plan.set_auto_adopt_preferences(db, self.lease, True)
            self.assertTrue(session_plan.get_auto_adopt_preferences(db, self.lease))

            ev2 = session_plan.evolve_from_turn(
                db,
                self.lease,
                "chat_a",
                "job_turn_102",
                self.ws,
                prompt="我的配色偏好统一使用色盲友好 Okabe-Ito 调色盘。请汇报退火实验统计结论。",
                final_text="阴性结论：高温退火组与对照组差异未达到统计显著（p = 0.412 > 0.05），零假设未能拒绝。",
                exchanges=[],
                file_changes=[{"path": "results_summary.csv", "newsha": data_sha}],
            )
            approved = fab.list_entries(review_state="approved")
            proposed_after = fab.list_entries(review_state="proposed")
            self.assertTrue(any(a["claim_type"] == "preference" and "Okabe-Ito" in a["body"] for a in approved))
            neg_items = [p for p in proposed_after if p["claim_type"] == "negative_result"]
            self.assertGreaterEqual(len(neg_items), 1)
            self.assertEqual(neg_items[0]["provenance"].get("data_sha256"), {"results_summary.csv": data_sha})

    def test_r14_context_rail_backend_snapshot_and_subagent_transcript_isolation(self):
        import sys
        repo_root = Path(__file__).resolve().parents[2]
        if str(repo_root / "frontend") not in sys.path:
            sys.path.insert(0, str(repo_root / "frontend"))
        from local_backend import Library

        # Seed a delegated child subagent on chat_a before handing project to Library
        proj_id = self.project.id
        with self.project.transaction(write=True) as db:
            agent_tools.apply_artifacts(
                db,
                "chat_a",
                "job_parent_1",
                self.lease,
                delegations=[
                    {
                        "child": "child_stat_01",
                        "role": "统计复核专家",
                        "prompt": "严格核查方差齐性与多重检验校正",
                        "objective": "复核退火组非参数检验口径",
                        "summary": "已复核：Mann-Whitney U 双侧 p=0.412 准确无误。",
                        "model": "codex-oauth--gpt-6.2-sol",
                        "modelLabel": "GPT-6.2 Sol",
                    }
                ],
            )

        home_dir = self.root / "home_state"
        home_dir.mkdir()
        backend = Library(home_dir, [self.ws], endpoint=None)

        snap = backend.lab_resources(proj_id, "r14-context-rail", {"action": "snapshot", "chat": "chat_a"})
        self.assertIn("plan", snap)
        self.assertIn("persona", snap)
        self.assertIn("memory", snap)
        self.assertIn("agents", snap)
        self.assertEqual(len(snap["agents"]["delegatedHistory"]), 1)
        self.assertEqual(snap["agents"]["delegatedHistory"][0]["child"], "child_stat_01")

        # Read subagent transcript from owning chat_a -> succeeds
        tr = backend.lab_resources(
            proj_id,
            "r14-context-rail",
            {"action": "subagent-transcript", "chat": "chat_a", "childId": "child_stat_01"},
        )
        self.assertEqual(tr["role"], "统计复核专家")
        self.assertTrue(any("Mann-Whitney" in m["content"] for m in tr["messages"]))

        # Read child_stat_01 transcript from chat_b -> strictly rejected!
        with self.assertRaises((PermissionError, AccessDenied, ValueError)):
            backend.lab_resources(
                proj_id,
                "r14-context-rail",
                {"action": "subagent-transcript", "chat": "chat_b", "childId": "child_stat_01"},
            )

        # Exercise rail mutations: plan-save step ops, persona preset & suggestion adoption, memory toggle, and promote
        s1 = backend.lab_resources(
            proj_id,
            "r14-context-rail",
            {"action": "plan-save", "chat": "chat_a", "expectedRevision": 0, "op": "add_step", "step": {"id": "step_a", "title": "收集基线数据"}},
        )["plan"]
        s2 = backend.lab_resources(
            proj_id,
            "r14-context-rail",
            {"action": "plan-save", "chat": "chat_a", "expectedRevision": s1["revision"], "op": "add_step", "step": {"id": "step_b", "title": "统计功效核验", "gate": True}},
        )["plan"]
        s3 = backend.lab_resources(
            proj_id,
            "r14-context-rail",
            {"action": "plan-save", "chat": "chat_a", "expectedRevision": s2["revision"], "op": "reorder_step", "stepId": "step_b", "direction": "up"},
        )["plan"]
        self.assertEqual([x["id"] for x in s3["steps"]], ["step_b", "step_a"])
        s4 = backend.lab_resources(
            proj_id,
            "r14-context-rail",
            {"action": "plan-save", "chat": "chat_a", "expectedRevision": s3["revision"], "op": "rename_step", "stepId": "step_a", "stepTitle": "收集并校核基线原始谱图", "note": "保留 SHA256"},
        )["plan"]
        s5 = backend.lab_resources(
            proj_id,
            "r14-context-rail",
            {"action": "plan-save", "chat": "chat_a", "expectedRevision": s4["revision"], "op": "set_status", "stepId": "step_b", "status": "completed"},
        )["plan"]
        self.assertEqual(s5["steps"][0]["status"], "completed")
        prom = backend.lab_resources(
            proj_id,
            "r14-context-rail",
            {"action": "plan-promote", "chat": "chat_a", "expectedRevision": s5["revision"], "taskId": "rail-promoted"},
        )
        self.assertEqual(prom["plan"]["harnessTaskId"], "rail-promoted")

        # Persona preset + suggestion adoption + auto-adopt toggle + tool_plan_update
        preset_res = backend.lab_resources(
            proj_id,
            "r14-context-rail",
            {"action": "persona-apply-preset", "chat": "chat_a", "scope": "chat", "presetId": "rigorous_reviewer"},
        )
        self.assertIn("严谨方法学", preset_res["chatInstruction"]["content"])
        with backend.selected(proj_id) as (proj, lease_b, _), proj.transaction(write=True) as db:
            from workbench import session_plan
            ev = session_plan.evolve_from_turn(db, lease_b, "chat_a", "job_sug_1", proj.path, prompt="后续一律使用双侧非参数检验并汇报效应量。")
            sug_id = ev["instructionSuggestions"][0]["id"]
            ctx = type("Ctx", (), {"project_path": proj.path, "chat_id": "chat_a", "lease": lease_b, "bound_db": db})()
            tu = session_plan.tool_plan_update(ctx, {"title": "更新标题", "steps": [{"id": "step_b", "title": "统计功效核验", "status": "completed"}]})
            self.assertTrue(tu["ok"])
        dec = backend.lab_resources(
            proj_id,
            "r14-context-rail",
            {"action": "persona-decide-suggestion", "chat": "chat_a", "suggestionId": sug_id, "decision": "adopt_chat"},
        )
        self.assertTrue(dec["ok"])
        tog = backend.lab_resources(
            proj_id,
            "r14-context-rail",
            {"action": "memory-toggle-pref-auto", "chat": "chat_a", "enabled": True},
        )
        self.assertTrue(tog["enabled"])
        snap2 = backend.lab_resources(proj_id, "r14-context-rail", {"action": "snapshot", "chat": "chat_a"})
        self.assertTrue(snap2["memory"]["autoAdoptPreferences"])
        with backend.selected(proj_id) as (proj, lease_b, _):
            from workbench import session_plan
            ctx2 = type("Ctx", (), {"project_path": proj.path, "chat_id": "chat_a", "lease": lease_b, "bound_db": None})()
            tu2 = session_plan.tool_plan_update(ctx2, {"title": "独立连接更新", "steps": [{"id": "step_b", "title": "统计功效核验", "status": "completed"}]})
            self.assertTrue(tu2["ok"])


if __name__ == "__main__":
    unittest.main()
