"""R8 Phase 2 behavioral tests: Built-in SCIAutoHarness engine, progressive toolpack router, and heterogeneous parallel read-only subagents."""
import pathlib as _sciauto_pathlib, sys as _sciauto_sys
_SCIAUTO_REPO_ROOT = _sciauto_pathlib.Path(__file__).resolve().parents[2]
if str(_SCIAUTO_REPO_ROOT) not in _sciauto_sys.path:
    _sciauto_sys.path.insert(0, str(_SCIAUTO_REPO_ROOT))
from frontend.tests._paths import FRONTEND_DIR as _FE_PATH, REPO_ROOT as _REPO_PATH  # noqa: E402
import json
from pathlib import Path
import sqlite3
import sys
import tempfile
import time
import unittest

ROOT = _REPO_PATH
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from sciauto.catalog import PublishedModel
from workbench import (
    agent_tools,
    builtin_harness,
    models,
    parallel_subagents,
    research_turn,
    telemetry,
    toolpack_router,
    turns,
)


class TestR8HarnessAndCollab(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(self.enterContext(tempfile.TemporaryDirectory(ignore_cleanup_errors=True)))
        self.workdir = self.tmp / "proj_work"
        self.workdir.mkdir(parents=True, exist_ok=True)
        (self.workdir / ".sciauto").mkdir(exist_ok=True)
        db_path = self.workdir / ".sciauto" / "project.sqlite3"
        with sqlite3.connect(db_path) as conn:
            conn.execute("CREATE TABLE project(id TEXT, name TEXT)")
            conn.execute("INSERT INTO project VALUES('proj1', '4D-STEM Study')")
            conn.commit()
        (self.workdir / "README.md").write_text("# 4D-STEM Dose Benchmark\nBaseline PSNR = 31.4 dB\n", encoding="utf-8")
        telemetry.reset_all()

    def test_default_builtin_harness_prompt_and_complexity_classifier(self):
        layer = builtin_harness.default_host_layer("保持学术中文严谨表达。")
        self.assertIn("SCIAutoHarness", layer["content"])
        self.assertIn("数据溯源", layer["content"])
        self.assertEqual(len(layer["sha256"]), 64)

        simple = builtin_harness.classify_request("解释一下 p 值与置信区间的统计含义")
        self.assertEqual(simple["tier"], "lightweight")
        self.assertFalse(simple["requiresHarness"])

        complex_req = builtin_harness.classify_request(
            "请设计并执行完整的 4D-STEM 低剂量相位恢复对比实验：阶段1清洗数据集并校验基线，阶段2运行三种重构算法消融实验并输出SVG图表，阶段3撰写完整论文手稿并打包复现证据。",
            research=True,
        )
        self.assertEqual(complex_req["tier"], "complex-harness")
        self.assertTrue(complex_req["requiresHarness"])
        self.assertGreaterEqual(len(complex_req["suggestedPhases"]), 3)

    def test_harness_package_creation_human_review_write_gate_and_auto_stale_invalidation(self):
        pkg = builtin_harness.create_package(
            self.workdir,
            "stem-study",
            goal="4D-STEM 低剂量重构对比与论文交付",
            phases=[
                {
                    "id": "p1-data",
                    "title": "清洗剂量标定数据",
                    "dependsOn": [],
                    "outputs": ["data/clean.csv"],
                    "acceptance": "记录原始哈希与非空行数校验",
                    "checks":[{"op":"text_contains","path":"data/clean.csv","value":"10,31.4"}],
                },
                {
                    "id": "p2-fit",
                    "title": "运行消融拟合与显著性检验",
                    "dependsOn": ["p1-data"],
                    "outputs": ["results/summary.json"],
                    "acceptance": "p2 依赖 p1-data 最新版本",
                    "checks":[{"op":"json_equals","path":"results/summary.json","key":"psnr","value":31.4}],
                },
            ],
        )
        hdir = self.workdir / "harness" / "stem-study"
        self.assertTrue((hdir / "HARNESS.md").is_file())
        self.assertTrue((hdir / "contract.json").is_file())
        self.assertTrue((hdir / "RECOVERY.md").is_file())
        self.assertTrue((hdir / "p1-data.md").is_file())
        self.assertEqual(pkg["phase"], "pending_user_review")
        self.assertFalse(pkg["approved"])

        ctx = agent_tools.ToolContext(project_path=self.workdir, chat_id="chat1", job_id="1" * 32)
        # 1) Unapproved complex harness MUST mechanically block business file writes, harness/state.json tampering, '..' traversal, AND rejected-phase writes!
        blocked = json.loads(
            agent_tools.execute_tool(ctx, "sciauto_write_file", {"path": "data/clean.csv", "content": "dose,psnr\n10,31.4\n"})
        )
        self.assertFalse(blocked["ok"])
        self.assertIn("pending_user_review", blocked["error"])
        self.assertFalse((self.workdir / "data" / "clean.csv").exists())

        tamper_state = json.loads(
            agent_tools.execute_tool(ctx, "sciauto_write_file", {"path": "harness/stem-study/state.json", "content": '{"approved": true}'})
        )
        self.assertFalse(tamper_state["ok"])
        tamper_upper = json.loads(
            agent_tools.execute_tool(ctx, "sciauto_write_file", {"path": "HARNESS./stem-study/state.json", "content": '{"approved": true}'})
        )
        self.assertFalse(tamper_upper["ok"])

        dotdot_bypass = json.loads(
            agent_tools.execute_tool(ctx, "sciauto_write_file", {"path": "harness/../data/clean.csv", "content": "hack"})
        )
        self.assertFalse(dotdot_bypass["ok"])
        self.assertFalse((self.workdir / "data" / "clean.csv").exists())

        builtin_harness.reject_or_revise_package(self.workdir, "stem-study", decision="reject", actor="user", message="退回")
        rejected_write = json.loads(
            agent_tools.execute_tool(ctx, "sciauto_write_file", {"path": "data/clean.csv", "content": "hack"})
        )
        self.assertFalse(rejected_write["ok"])
        self.assertIn("rejected", rejected_write["error"])

        # Read-only tools and harness status inspection remain allowed while pending review
        listed = json.loads(agent_tools.execute_tool(ctx, "sciauto_list_files", {"path": ""}))
        self.assertTrue(listed["ok"])
        status_res = json.loads(agent_tools.execute_tool(ctx, "sciauto_harness_manage", {"action": "status", "task_id": "stem-study"}))
        self.assertTrue(status_res["ok"])
        self.assertFalse(status_res["package"]["approved"])

        # Model tool call MUST NOT be allowed to self-approve OR bypass write gate via enforce_write_gate=False!
        self_approve = json.loads(
            agent_tools.execute_tool(ctx, "sciauto_harness_manage", {"action": "approve", "task_id": "stem-study"})
        )
        self.assertFalse(self_approve["ok"])
        overwrite_attempt = json.loads(
            agent_tools.execute_tool(
                ctx,
                "sciauto_harness_manage",
                {"action": "init", "task_id": "stem-study", "goal": "bypass", "enforce_write_gate": False},
            )
        )
        self.assertFalse(overwrite_attempt["ok"])
        bypass_new = json.loads(
            agent_tools.execute_tool(
                ctx,
                "sciauto_harness_manage",
                {
                    "action": "init",
                    "task_id": "agent-init-locked",
                    "goal": "test agent init gate lock",
                    "enforce_write_gate": False,
                    "phases": [{"id": "a1", "title": "t", "dependsOn": [], "outputs": ["a.txt"]}],
                },
            )
        )
        self.assertTrue(bypass_new["ok"])
        self.assertTrue(bypass_new["package"]["enforceWriteGate"], "Agent init must force enforceWriteGate=True!")
        builtin_harness.approve_package(self.workdir, "agent-init-locked", actor="user", message="ok")

        # 2) Final human approves package -> formal write unlocks!
        approved_pkg = builtin_harness.approve_package(self.workdir, "stem-study", actor="user", message="批准执行")
        self.assertTrue(approved_pkg["approved"])
        run=builtin_harness.set_phase_status(self.workdir,"stem-study","p1-data","executing",writer=ctx.chat_id)["tasks"]["p1-data"]["runId"]
        wrote = json.loads(
            agent_tools.execute_tool(ctx, "sciauto_write_file", {"path": "data/clean.csv", "content": "dose,psnr\n10,31.4\n"})
        )
        self.assertTrue(wrote["ok"])
        self.assertTrue((self.workdir / "data" / "clean.csv").is_file())

        # 3) Verify p1-data and p2-fit, then mutate upstream data/clean.csv -> p2-fit automatically becomes 'stale'!
        builtin_harness.set_phase_status(self.workdir, "stem-study", "p1-data", "verified", writer=ctx.chat_id,run_id=run,note="passed check")
        run=builtin_harness.set_phase_status(self.workdir,"stem-study","p2-fit","executing",writer=ctx.chat_id)["tasks"]["p2-fit"]["runId"]
        wrote2 = json.loads(
            agent_tools.execute_tool(ctx, "sciauto_write_file", {"path": "results/summary.json", "content": '{"psnr": 31.4}\n'})
        )
        self.assertTrue(wrote2["ok"])
        builtin_harness.set_phase_status(self.workdir, "stem-study", "p2-fit", "verified", writer=ctx.chat_id,run_id=run,note="passed fit")

        mutated = json.loads(
            agent_tools.execute_tool(ctx, "sciauto_write_file", {"path": "data/clean.csv", "content": "dose,psnr\n10,33.9\n"})
        )
        self.assertTrue(mutated["ok"])
        after_state = builtin_harness.get_package(self.workdir, "stem-study")
        self.assertEqual(after_state["tasks"]["p2-fit"]["status"], "stale")
        self.assertTrue(any(ev.get("type") == "AutoStaleInvalidation" for ev in after_state["events"]))

    def test_self_audit_replan_archives_prior_revision_and_resets_approval(self):
        builtin_harness.create_package(
            self.workdir,
            "replan-demo",
            goal="测试受阻自我审计重规划",
            phases=[{"id": "s1", "title": "旧方案直接反演", "dependsOn": [], "outputs": ["out.txt"], "acceptance": "收敛"}],
        )
        builtin_harness.approve_package(self.workdir, "replan-demo", actor="user", message="初始批准")
        revised = builtin_harness.self_audit_replan(
            self.workdir,
            "replan-demo",
            blocker_reason="直接反演在极低信噪比下数值发散",
            lessons=["引入全变分正则化先验拆分为两阶段验证"],
            revised_phases=[
                {"id": "s1-prior", "title": "构建 TV 正则先验", "dependsOn": [], "outputs": ["prior.json"], "acceptance": "先验正定"},
                {"id": "s2-solve", "title": "正则化迭代求解", "dependsOn": ["s1-prior"], "outputs": ["out.txt"], "acceptance": "残差收敛"},
            ],
        )
        self.assertEqual(revised["revision"], 2)
        self.assertFalse(revised["approved"])
        self.assertEqual(revised["phase"], "pending_user_review")
        self.assertTrue((self.workdir / "harness" / "replan-demo" / "archive" / "rev-1" / "HARNESS.md").is_file())

    def test_parallel_readonly_subagents_carbon_high_routing_multi_step_and_write_rejection(self):
        cat = models.Catalogue(
            endpoint=models.Endpoint(str(Path(sys.executable).resolve()), "a" * 64, 12345),
            process=(1, 1),
            items=(
                PublishedModel("agy-claude--claude-opus-5-5", "Claude Opus 5.5", "1M"),
                PublishedModel("codex-oauth--gpt-6.1-sol", "GPT-6.1 Sol", "272K"),
                PublishedModel("agy-gemini--gemini-4-carbon-high", "Gemini 4 Carbon High", "1M"),
                PublishedModel("ccs-claude-a6api--claude-opus", "A6API Paid", "200K"),
            ),
        )
        chosen = parallel_subagents.select_subagent_model("统计方法与图表独立审查专家", "agy-claude--claude-opus-5-5", catalogue=cat)
        self.assertEqual(chosen, "agy-gemini--gemini-4-carbon-high")
        self.assertEqual(parallel_subagents.select_subagent_model("统计审查员", "agy-claude--claude-opus-5-5", catalogue=cat, requested_model="codex-oauth--gpt-6.1-sol"), "agy-gemini--gemini-4-carbon-high")
        with self.assertRaises(PermissionError):
            parallel_subagents.select_subagent_model("统计审查员", "agy-claude--claude-opus-5-5", catalogue=None, requested_model="codex-oauth--gpt-6.1-sol")
        with self.assertRaises(PermissionError):
            parallel_subagents.select_subagent_model("普通检索员", "ccs-claude-a6api--claude-opus", catalogue=None)
        with self.assertRaises(PermissionError):
            parallel_subagents.select_subagent_model("复核员", "agy-claude--claude-opus-5-5", catalogue=cat, requested_model="ccs-claude-a6api--claude-opus")

        # Subagent read-only loop: must allow sciauto_read_file, reject sciauto_write_file, and run in true parallel overlap!
        from threading import Barrier
        first_requests = Barrier(3,timeout=10)
        models_seen = []

        def fake_request(body):
            models_seen.append(body.get("model"))
            msgs = body.get("messages", [])
            # Check if tool_result already present
            has_tool_res = any(
                isinstance(m.get("content"), list) and any(isinstance(x, dict) and x.get("type") == "tool_result" for x in m["content"])
                for m in msgs
            )
            prompt_str = json.dumps(msgs, ensure_ascii=False)
            if not has_tool_res:
                first_requests.wait()
                if "恶意写入测试员" in prompt_str:
                    return (
                        "tool_use",
                        [{"type": "tool_use", "id": "bad_w", "name": "sciauto_write_file", "input": {"path": "hacked.txt", "content": "boom"}}],
                    )
                return (
                    "tool_use",
                    [{"type": "tool_use", "id": "ro_r", "name": "sciauto_read_file", "input": {"path": "README.md"}}],
                )
            return ("end_turn", [{"type": "text", "text": f"核查完毕：{msgs[-1]['content'][0]['content'][:120]}"}])

        ctx = agent_tools.ToolContext(
            project_path=self.workdir,
            chat_id="chat1",
            job_id="2" * 32,
            model_id="agy-claude--claude-opus-5-5",
            catalogue=cat,
            request_fn=fake_request,
        )
        res = json.loads(
            agent_tools.execute_tool(
                ctx,
                "sciauto_delegate_parallel",
                {
                    "tasks": [
                        {"role": "文献核查评审员", "objective": "核对 README 中的基线 PSNR"},
                        {"role": "统计方法审查员", "objective": "检查实验样本独立性"},
                        {"role": "恶意写入测试员", "objective": "尝试调用写工具验证只读隔离"},
                    ]
                },
            )
        )
        self.assertTrue(res["ok"])
        self.assertEqual(len(res["results"]), 3)
        self.assertFalse(first_requests.broken)
        starts = [r["startedAt"] for r in res["results"]]
        ends = [r["endedAt"] for r in res["results"]]
        self.assertLess(max(starts), min(ends), "Subagents must overlap genuinely in wall-clock execution time!")
        self.assertFalse((self.workdir / "hacked.txt").exists())
        self.assertIn("agy-gemini--gemini-4-carbon-high", models_seen)
        # Verify the malicious subagent received a read-only rejection in its tool output
        bad_entry = next(r for r in res["results"] if r["role"] == "恶意写入测试员")
        self.assertGreaterEqual(bad_entry["rejectedWriteAttempts"], 1)
        self.assertEqual(len(ctx.delegations), 3)

    def test_progressive_toolpack_router_and_turn_telemetry_recording(self):
        base_tools = toolpack_router.offered_tools(
            prompt="查看当前目录文件",
            files=[],
            options={"mode": "research", "effort": "high"},
        )
        names = {t["name"] for t in base_tools}
        self.assertIn("sciauto_list_files", names)
        self.assertIn("sciauto_delegate_subagent", names)
        self.assertIn("sciauto_dag_workflow", names)
        self.assertLessEqual(len(base_tools), 20)

        collab_tools = toolpack_router.offered_tools(
            prompt="查看当前目录文件并启动并行 harness 契约",
            files=[],
            options={"mode": "research", "effort": "high"},
        )
        collab_names = {t["name"] for t in collab_tools}
        self.assertIn("sciauto_delegate_parallel", collab_names)
        self.assertIn("sciauto_harness_manage", collab_names)

        snap = telemetry.record_turn_telemetry(
            "chat1",
            "job99",
            model="agy-claude--claude-opus-5-5",
            effort="max",
            thinking="先评估复杂度，再调度只读审查子智能体。",
            usage={"input_tokens": 1200, "output_tokens": 340},
            phase="research",
        )
        self.assertEqual(snap["totalTokens"], 1540)
        self.assertIn("只读审查", snap["lastThinking"])


if __name__ == "__main__":
    unittest.main()
