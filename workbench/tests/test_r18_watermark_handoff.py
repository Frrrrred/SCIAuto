"""R18 Phase 3 TDD behavioral suite:
1) Rich `Process.md` (`docs/HANDOFF.md`) extraction of decisions, negative/falsified findings, and active DAG handles within 40-70 lines.
2) Soft watermark (`75%`) silent in-place `Process.md` refresh at clean tool-step boundaries without interrupting the turn.
3) Hard watermark (`82%`) safe step-boundary settlement + automatic claim-once clean continuation session creation pre-seeded with `AGENTS.md + Process.md + active DAG` + SSE `handoff` event.
4) Dynamic configurable `softWatermarkPct` / `hardWatermarkPct` in `desktop_preferences` preserving `autoHandoff` backward compatibility.
"""
from __future__ import annotations

import json
from pathlib import Path
import sys
import tempfile
from types import SimpleNamespace
import unittest

ROOT = Path(__file__).resolve().parents[2]
FRONTEND = ROOT / "frontend"
for _p in (str(ROOT), str(FRONTEND)):
    if _p not in sys.path:
        sys.path.insert(0, _p)

from sciauto.catalog import PublishedModel
from workbench import agent_tools, commit_queue, dag_executor, memory_fabric, models, process_handoff, research_turn
from local_backend import Library
import local_host_desktop
import local_memory
import local_turns


class R18WatermarkHandoffTests(unittest.TestCase):
    def test_01_process_md_populates_decisions_negative_findings_and_dag_nodes(self):
        with tempfile.TemporaryDirectory() as tmp:
            lib = Library(Path(tmp) / "lib", [])
            proj_entry = lib.create("RamanRelayLab")
            pid = proj_entry["id"]
            ws = Path(proj_entry["workdir"])

            with lib.selected(pid) as (project, lease, jobs):
                chat = lib.new_chat(pid)["id"]
                # Save a method decision in project_memory
                local_memory.save(
                    project,
                    lease,
                    None,
                    None,
                    {
                        "type": "project",
                        "title": "采用 Voigt 线型替代纯高斯拟合",
                        "description": "室温拉曼峰存在洛伦兹展宽分量",
                        "body": "决策：固定高斯仪器展宽 1.1 cm^-1，仅拟合洛伦兹宽度。",
                    },
                )
                # Save an approved negative/falsified finding in MemoryFabric grounded to a real workspace file
                (ws / "exp_snr_note.md").write_text("SNR < 5 induces 4th-order polynomial false valley at 480 cm^-1.\n", encoding="utf-8")
                fab = memory_fabric.MemoryFabric(ws)
                fab.propose_memory(
                    claim_type="negative_result",
                    title="阴性结论：四阶多项式基线在低信噪比区诱发伪峰",
                    body="SNR < 5 时四阶多项式在 480 cm^-1 处产生伪吸收谷，严禁使用。",
                    provenance={"file_line": "exp_snr_note.md:L1"},
                    created_by="user",
                    auto_approve=True,
                    origin_chat=chat,
                )

                # Persist an active partially completed DAG workflow checkpoint
                dag_executor.save_workflow_state(
                    ws,
                    {
                        "id": "wf_voigt_batch",
                        "chatId": chat,
                        "objective": "多温度 Voigt 批量拟合",
                        "status": "ready",
                        "tasks": {
                            "calib": {"title": "硅峰波长标定", "after": []},
                            "fit_300k": {"title": "300K 光谱拟合", "after": ["calib"]},
                        },
                        "done": ["calib"],
                        "nodeStates": {},
                        "pending": [{"id": "fit_300k", "tool": "sciauto_run_python", "args": {"code": "print(1)"}}],
                        "events": [],
                    },
                )

            maint = process_handoff.auto_maintain_process_md(ws, chat_id=chat, utilization=0.76)
            self.assertTrue(maint["ok"])
            self.assertGreaterEqual(maint["lineCount"], 40)
            self.assertLessEqual(maint["lineCount"], 70)
            body = (ws / "Process.md").read_text(encoding="utf-8")
            self.assertIn("采用 Voigt 线型替代纯高斯拟合", body)
            self.assertIn("阴性结论", body)
            self.assertIn("wf_voigt_batch", body)
            self.assertIn("fit_300k", body)

    def test_02_soft_75pct_watermark_silently_maintains_process_md_mid_turn(self):
        from unittest.mock import patch
        self.enterContext(patch("workbench.request_scope.current_sample", return_value={"utilizationPct":77}))
        with tempfile.TemporaryDirectory() as tmp:
            ws = Path(tmp) / "soft_ws"
            ws.mkdir()
            (ws / ".sciauto").mkdir()
            (ws / "sample.txt").write_text("alpha=42\n", encoding="utf-8")

            step_counter = [0]

            def fake_request(body):
                step_counter[0] += 1
                if step_counter[0] == 1:
                    return (
                        "tool_use",
                        [{"type": "tool_use", "id": "call_1", "name": "sciauto_read_file", "input": {"path": "sample.txt"}}],
                    )
                return ("end_turn", [{"type": "text", "text": "已完成读取与分析：alpha=42。"}])

            task = SimpleNamespace(
                id="a" * 32,
                chat="",
                project_path=ws,
                model=SimpleNamespace(id="agy-gemini--gemini-4-hydrogen-high", window_label="10K"),
                turn={
                    "options": {
                        "mode": "research",
                        "autoHandoff": True,
                    },
                    "files": [],
                },
            )
            agent_tools._TASK_BINDINGS[task.id] = {"project_path": ws, "chat_id": "", "lease": None}
            try:
                reply = research_turn.run(
                    task,
                    {"model": task.model.id, "system": "sys", "messages": [{"role": "user", "content": "读取 sample.txt"}]},
                    fake_request,
                    guard=lambda: None,
                )
            finally:
                agent_tools._TASK_BINDINGS.pop(task.id, None)

            # Soft watermark (77% >= 75%, < 82%) refreshes Process.md silently AND lets the turn finish step 2 normally!
            self.assertEqual(2, step_counter[0])
            self.assertTrue((ws / "Process.md").is_file())
            self.assertFalse(getattr(reply, "auto_spawn_clean_window", False))
            self.assertIn("alpha=42", reply.final[0]["text"])

    def test_03_hard_82pct_watermark_settles_at_step_boundary_and_spawns_claim_once_clean_session(self):
        from unittest.mock import patch
        self.enterContext(patch("workbench.request_scope.current_sample", return_value={"utilizationPct":85}))
        with tempfile.TemporaryDirectory() as tmp:
            lib = Library(Path(tmp) / "lib", [])
            prefs0 = lib.preferences()
            lib.set_preference("autoHandoff", True, prefs0["version"])

            proj_entry = lib.create("HardWatermarkLab")
            pid = proj_entry["id"]
            ws = Path(proj_entry["workdir"])
            (ws / "AGENTS.md").write_text("# HardWatermarkLab Guardrails\n- Keep raw data immutable.\n", encoding="utf-8")
            (ws / "obs.txt").write_text("signal=9.81\n", encoding="utf-8")

            model = PublishedModel("agy-gemini--gemini-4-hydrogen-high", "Gemini 4 Hydrogen High")
            cat = models.Catalogue(None, (1, 1), (model,))
            lib.manager = SimpleNamespace(catalogue=lambda _ep: cat)

            with lib.selected(pid) as (project, lease, jobs):
                source_chat = jobs.new_chat(lease, model)
                dag_executor.save_workflow_state(
                    ws,
                    {
                        "id": "wf_continue_me",
                        "chatId": source_chat,
                        "objective": "跨窗口续跑 DAG",
                        "status": "ready",
                        "tasks": {
                            "n1": {"title": "步骤 1", "after": []},
                            "n2": {"title": "步骤 2", "after": ["n1"]},
                        },
                        "done": ["n1"],
                        "nodeStates": {},
                        "pending": [{"id": "n2", "tool": "sciauto_read_file", "args": {"path": "obs.txt"}}],
                        "events": [],
                    },
                )

                calls_made = [0]

                def fake_req(body):
                    calls_made[0] += 1
                    if calls_made[0] == 1:
                        return (
                            "tool_use",
                            [{"type": "tool_use", "id": "c_step1", "name": "sciauto_read_file", "input": {"path": "obs.txt"}}],
                        )
                    return ("end_turn", [{"type": "text", "text": "不应进入第 2 轮"}])

                job_id = "b" * 32
                with project.transaction(write=True) as db:
                    db.execute(
                        "INSERT INTO jobs(id,chat,actor,generation,model,label,status,owner_pid,owner_birth) VALUES(?,?,?,?,?,?,'sent',0,0)",
                        (job_id, source_chat, lease.sid, lease.generation, model.id, model.display_name),
                    )
                    db.execute("CREATE TABLE IF NOT EXISTS conversation_turns(job TEXT PRIMARY KEY, draft TEXT, blocks TEXT, result TEXT, finished INTEGER)")
                    db.execute("INSERT INTO conversation_turns VALUES(?, '分析 obs.txt 并续跑', '[]', '[]', 1)", (job_id,))

                task = SimpleNamespace(
                    id=job_id,
                    chat=source_chat,
                    lease=lease,
                    project_path=ws,
                    model=SimpleNamespace(id=model.id, window_label="10K"),
                    turn={
                        "options": {
                            "mode": "research",
                            "autoHandoff": True,
                            },
                        "files": [],
                    },
                )
                agent_tools._TASK_BINDINGS[job_id] = {"project_path": ws, "chat_id": source_chat, "lease": lease, "prompt": "分析 obs.txt 并续跑"}
                try:
                    reply = research_turn.run(
                        task,
                        {"model": model.id, "system": "sys", "messages": [{"role": "user", "content": "分析 obs.txt 并续跑"}]},
                        fake_req,
                        guard=lambda: None,
                    )
                    self.assertEqual(1, calls_made[0], "Hard watermark must settle cleanly after step 1 without calling model a 2nd time")
                    self.assertTrue(reply.handoff_ready)
                    self.assertTrue(getattr(reply, "auto_spawn_clean_window", False))
                    with project.transaction(write=True) as db:
                        commit_queue.deliver(db, job_id, "分析 obs.txt 并续跑", reply, "HardWatermarkLab")
                    commit_queue.publish_handoffs(project, lease, job_id)
                finally:
                    agent_tools._TASK_BINDINGS.pop(job_id, None)

            # Auto-relay creates claim-once clean session pre-seeded with AGENTS.md + Process.md + wf_continue_me
            relay1 = local_turns.auto_relay_clean_chat(lib, pid, source_chat, job=job_id)
            relay2 = local_turns.auto_relay_clean_chat(lib, pid, source_chat, job=job_id)
            self.assertEqual(relay1["id"], relay2["id"], "Claim-once relay must be idempotent and never double-spawn")
            self.assertNotEqual(source_chat, relay1["id"])
            self.assertIn("AGENTS.md", relay1["bootstrapPrompt"])
            self.assertIn("Process.md", relay1["bootstrapPrompt"])
            self.assertIn("wf_continue_me", relay1["bootstrapPrompt"])
            wf_after = dag_executor.load_workflow_state(ws, "wf_continue_me")
            self.assertEqual(relay1["id"], wf_after.get("relayedToChat"))

            # Verify SSE event_bus received the `handoff` event with targetChat
            _, sse_events = lib.event_bus.wait_since(0, timeout_sec=0.05)
            handoff_evs = [e for e in sse_events if e.get("topic") == "handoff"]
            self.assertGreaterEqual(len(handoff_evs), 1)
            self.assertEqual(relay1["id"], handoff_evs[-1]["payload"]["targetChat"])

    def test_04_configurable_watermarks_in_desktop_preferences(self):
        with tempfile.TemporaryDirectory() as tmp:
            lib = Library(Path(tmp) / "lib", [])
            p0 = local_host_desktop.preferences(lib)
            self.assertFalse(p0["autoHandoff"])
            self.assertEqual(75, p0["softWatermarkPct"])
            self.assertEqual(82, p0["hardWatermarkPct"])

            p1 = local_host_desktop.set_preference(lib, "softWatermarkPct", 72, p0["version"])
            p2 = local_host_desktop.set_preference(lib, "hardWatermarkPct", 85, p1["version"])
            self.assertEqual(72, p2["softWatermarkPct"])
            self.assertEqual(85, p2["hardWatermarkPct"])


if __name__ == "__main__":
    unittest.main()
