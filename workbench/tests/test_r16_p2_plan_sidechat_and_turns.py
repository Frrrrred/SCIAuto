"""R16 Phase 2 TDD & behavioral verification suite:
Covers fuzzy `@` mentions, zero-pollution `/btw` Side Chat, KV-cache switch advisories,
`sciauto_ask_question`, 3-tier permission presets, read-only `Plan Mode` + non-blocking Harness intake,
parallel read-only single-step tool execution, non-flashing live step focus preview, and clean-window handoff.
"""
from __future__ import annotations

import json
from pathlib import Path
import sys
import tempfile
import time
from types import SimpleNamespace
import unittest
from unittest.mock import Mock

ROOT = Path(__file__).resolve().parents[2]
FRONTEND = ROOT / "frontend"
for _p in (str(ROOT), str(FRONTEND)):
    if _p not in sys.path:
        sys.path.insert(0, _p)

from workbench import (
    harness_chat,
    interactive_controls,
    models,
    research_turn,
    turns,
)
from local_backend import Library
import local_tool_permissions
import local_turns


class R16Phase2PlanSideChatAndTurnsTests(unittest.TestCase):
    def test_01_slash_commands_and_fuzzy_at_mentions_across_six_scopes(self):
        cmds = {c["name"] for c in interactive_controls.SLASH_COMMANDS}
        for expected in ("plan", "btw", "grill", "compact", "handoff", "rewind", "review", "doctor", "permissions", "memory", "goal", "new"):
            self.assertIn(expected, cmds)

        with tempfile.TemporaryDirectory() as tmp:
            lib = Library(Path(tmp) / "lib", [])
            proj = lib.create("MentionLab")
            pid = proj["id"]
            ws = Path(proj["workdir"])
            (ws / "src").mkdir()
            (ws / "src" / "hamiltonian_solver.py").write_text("def solve_eigen():\n    return 42\n", encoding="utf-8")
            (ws / ".agents" / "skills" / "dft-check").mkdir(parents=True)
            (ws / ".agents" / "skills" / "dft-check" / "SKILL.md").write_text("---\nname: dft-check\n---\nCheck k-mesh.\n", encoding="utf-8")
            lib.save_subagent(
                pid,
                None,
                None,
                {"name": "quantum-auditor", "description": "量子化学审计", "prompt": "核查基组收敛。", "skills": [], "mcpServers": []},
            )
            lib.save_memory(
                pid,
                None,
                None,
                {"title": "截断能基准", "description": "平面波", "type": "reference", "body": "ENCUT = 520 eV"},
            )

            hits_file = interactive_controls.search_fuzzy_mentions(ws, query="hamil", kind="file")
            self.assertTrue(any("hamiltonian_solver.py" in h["value"] for h in hits_file["items"]))
            hits_folder = interactive_controls.search_fuzzy_mentions(ws, query="src", kind="folder")
            self.assertTrue(any(h["value"] == "src" for h in hits_folder["items"]))
            hits_skill = interactive_controls.search_fuzzy_mentions(ws, query="dft", kind="skill")
            self.assertTrue(any(h["value"] == "dft-check" for h in hits_skill["items"]))
            hits_agent = interactive_controls.search_fuzzy_mentions(ws, query="quantum", kind="agent")
            self.assertTrue(any(h["value"] == "quantum-auditor" for h in hits_agent["items"]))
            hits_mem = interactive_controls.search_fuzzy_mentions(ws, query="截断能", kind="memory")
            self.assertTrue(any("截断能基准" in h["label"] for h in hits_mem["items"]))

            expanded = interactive_controls.expand_mention_tokens(
                ws,
                "请结合 @file:src/hamiltonian_solver.py 与 @memory:截断能基准 让 @agent:quantum-auditor 评估",
            )
            self.assertIn("solve_eigen", expanded["augmentedPrompt"])
            self.assertIn("ENCUT = 520 eV", expanded["augmentedPrompt"])
            self.assertIn("quantum-auditor", expanded["mentionedAgents"])

    def test_02_side_chat_zero_history_pollution_and_kv_cache_advisory(self):
        with tempfile.TemporaryDirectory() as tmp:
            lib = Library(Path(tmp) / "lib", [])
            proj = lib.create("SideChatLab")
            pid = proj["id"]
            ws = Path(proj["workdir"])
            (ws / "analysis.py").write_text("alpha = 0.05\n", encoding="utf-8")
            with lib.selected(pid) as (project, lease, jobs):
                chat_id = jobs.new_chat(lease)
                with project.transaction() as db:
                    before_jobs = db.execute("SELECT count(*) FROM jobs").fetchone()[0]
                    before_msgs = db.execute("SELECT count(*) FROM messages").fetchone()[0]

                res = interactive_controls.run_side_chat(
                    workspace_path=ws,
                    chat_id=chat_id,
                    question="为什么这里选 alpha=0.05？",
                    context_file="analysis.py",
                    requester=lambda msgs, sys_p: f"旁路解答：基于 {len(msgs)} 条临时消息核查显著性水平。",
                )
                self.assertTrue(res["ephemeral"])
                self.assertIn("旁路解答", res["answer"])

                with project.transaction() as db:
                    after_jobs = db.execute("SELECT count(*) FROM jobs").fetchone()[0]
                    after_msgs = db.execute("SELECT count(*) FROM messages").fetchone()[0]
                self.assertEqual((before_jobs, before_msgs), (after_jobs, after_msgs))

        adv_switch = interactive_controls.assess_kv_cache_impact(
            previous_model="agy-claude--claude-opus-5-5",
            next_model="codex-oauth--gpt-6.2-sol",
            previous_effort="high",
            next_effort="high",
            message_count=12,
        )
        self.assertTrue(adv_switch["invalidatesCache"])
        self.assertEqual("high", adv_switch["severity"])

    def test_03_plan_mode_readonly_guard_ask_question_and_parallel_readonly_tools(self):
        # 1. validate_turn_options admits mode='plan'
        validated = models.validate_turn_options("agy-claude--claude-opus-5-5", {"mode": "plan", "effort": "high"})
        self.assertEqual("plan", validated["mode"])

        with tempfile.TemporaryDirectory() as tmp:
            ws = Path(tmp)
            (ws / "a.txt").write_text("data-A", encoding="utf-8")
            (ws / "b.txt").write_text("data-B", encoding="utf-8")

            task = SimpleNamespace(
                id="0123456789abcdef0123456789abcdef",
                chat="chat-plan",
                project_path=ws,
                turn={
                    "options": {"mode": "research"},
                    "planMode": True,
                    "files": [{"name": "f1.txt", "text": "hello-1"}, {"name": "f2.txt", "text": "hello-2"}],
                },
            )
            # Step 1: Two concurrent read-only calls + one write attempt (which Plan Mode must block)
            step1 = (
                "tool_use",
                [
                    {"type": "text", "text": "正在勘察输入数据…"},
                    {"type": "tool_use", "id": "c1", "name": "sciauto_read_attachment", "input": {"attachment": "f1.txt"}},
                    {"type": "tool_use", "id": "c2", "name": "sciauto_read_attachment", "input": {"attachment": "f2.txt"}},
                    {"type": "tool_use", "id": "c3", "name": "sciauto_write_file", "input": {"path": "hack.txt", "content": "x"}},
                ],
            )
            step2 = (
                "tool_use",
                [
                    {
                        "type": "tool_use",
                        "id": "q1",
                        "name": "sciauto_ask_question",
                        "input": {
                            "questions": [
                                {
                                    "question": "选择归一化基准",
                                    "options": ["Z-score 标准化", "Min-Max 归一化"],
                                    "recommended": "Z-score 标准化",
                                }
                            ]
                        },
                    }
                ],
            )
            step3 = ("end_turn", [{"type": "text", "text": "## 待审执行计划\n1. 读取并归一化\n2. 回归检验"}])
            provider = Mock(side_effect=[step1, step2, step3])

            live = turns.LiveReplies()
            live.push(task.id, 0, "正在勘察输入数据…")
            rep = research_turn.run(task, {"messages": [{"role": "user", "content": "请制定分析计划"}]}, provider, lambda: None)

            self.assertFalse((ws / "hack.txt").exists())
            tool_results_1 = rep.exchanges[0][1]["content"]
            self.assertEqual("hello-1", tool_results_1[0]["content"])
            self.assertEqual("hello-2", tool_results_1[1]["content"])
            self.assertTrue(tool_results_1[2].get("is_error"))
            self.assertIn("Plan Mode", tool_results_1[2]["content"])

            # Ask question recorded structured recommended option
            self.assertEqual(1, len(rep.questions))
            self.assertTrue(rep.questions[0]["questions"][0]["options"][0].startswith("(Recommended)"))
            # LiveReplies preserved buffered step text without wiping to empty
            rich = live.read_rich(task.id)
            self.assertGreaterEqual(rich["step"], 1)

    def test_04_harness_chat_allows_readonly_intake_and_exposes_pending_plan_card(self):
        with tempfile.TemporaryDirectory() as tmp:
            ws = Path(tmp)
            ref, notice = harness_chat.route(
                ws,
                "chat-complex",
                "请设计并执行完整的跨模块多阶段架构重构与回归测试：阶段1梳理接口，阶段2重构实现，阶段3全量回归验收。",
                request_id="req-001",
            )
            self.assertIsNotNone(ref)
            # Must NOT short-circuit with blocking canned notice before the model reads project files!
            self.assertIsNone(notice)
            card = harness_chat.pending_plan_card(ws, "chat-complex")
            self.assertIsNotNone(card)
            self.assertEqual("pending_user_review", card["phase"])

    def test_public_clean_window_preserves_both_files_and_retry(self):
        from workbench import process_handoff
        with tempfile.TemporaryDirectory() as tmp:
            lib = Library(Path(tmp), [])
            project = lib.create("Handoff")
            key, root = project["id"], Path(project["workdir"])
            chat = lib.new_chat(key)["id"]
            other = lib.new_chat(key)["id"]
            process_handoff.auto_maintain_process_md(root, chat_id=chat, utilization=.85,
                                                      latest_summary="RESULT-458", sync_docs_handoff=True)
            paths = [root / "Process.md", root / "docs/HANDOFF.md"]
            before = [p.read_bytes() for p in paths]
            args = dict(action="clean-window", chat=chat, intent="c"*32)
            made = lib.lab_resources(key, "r16-handoff", args)
            self.assertIn("RESULT-458", made["bootstrapPrompt"])
            self.assertEqual(before, [p.read_bytes() for p in paths])
            self.assertEqual(made, lib.lab_resources(key, "r16-handoff", args))
            noted = lib.lab_resources(key, "r16-handoff", dict(args, intent="a"*32, note="NEXT"))
            self.assertIn("NEXT", noted["bootstrapPrompt"])
            self.assertEqual(before, [p.read_bytes() for p in paths])
            with self.assertRaises(ValueError):
                lib.lab_resources(key, "r16-handoff", dict(args, chat=other))

    def test_clean_window_retries_failed_publication_and_pins_source_job(self):
        from types import SimpleNamespace
        from unittest.mock import patch
        from workbench import commit_queue, process_handoff
        with tempfile.TemporaryDirectory() as tmp:
            lib = Library(Path(tmp), [])
            pid = lib.create("PinnedHandoff")["id"]
            with lib.selected(pid) as (project, lease, jobs):
                chat = jobs.new_chat(lease, SimpleNamespace(id="m", display_name="Model"))
                with project.transaction(write=True) as db:
                    db.execute("INSERT INTO jobs(id,chat,actor,generation,model,label,status) VALUES('sample',?,?,?,'m','Model','done')",
                               (chat, lease.sid, lease.generation))
                    db.execute("CREATE TABLE handoff_publications(job TEXT PRIMARY KEY, utilization REAL, summary TEXT, status TEXT)")
                    db.execute("INSERT INTO handoff_publications VALUES('sample',.85,'published-673','pending')")
                args = dict(action="clean-window",chat=chat,job="sample",intent="2"*32)
                with patch.object(process_handoff, "auto_maintain_process_md", side_effect=OSError("fixture delivery failure")):
                    commit_queue.publish_handoffs(project, lease, "sample")
                with self.assertRaises(ValueError):
                    lib.lab_resources(pid, "r16-handoff", args)
                with project.transaction(write=True) as db:
                    db.execute("UPDATE chats SET model='next-model' WHERE id=?", (chat,))
                made = lib.lab_resources(pid, "r16-handoff", dict(args, retryPublication=True))
                self.assertIn("published-673", made["bootstrapPrompt"])
                self.assertEqual("sample", made["publicationJob"])
                process_handoff.auto_maintain_process_md(project.path,chat_id=jobs.new_chat(lease),latest_summary="other-content")
                self.assertEqual(made, lib.lab_resources(pid, "r16-handoff", args))
                again=lib.lab_resources(pid, "r16-handoff", dict(args,intent="3"*32))
                self.assertIn("published-673", again["bootstrapPrompt"])
                self.assertNotIn("other-content", again["bootstrapPrompt"])

    def test_05_permission_presets_and_clean_window_handoff_chat(self):
        with tempfile.TemporaryDirectory() as tmp:
            lib = Library(Path(tmp) / "lib", [])
            proj = lib.create("PermAndHandoff")
            pid = proj["id"]
            ws = Path(proj["workdir"])
            (ws / "Process.md").write_text("# Process Handoff\n- 已完成：数据清洗\n- 待办：显著性检验\n", encoding="utf-8")

            with lib.selected(pid) as (project, lease, jobs):
                chat_id = jobs.new_chat(lease)
                with project.transaction(write=True) as db:
                    db.execute("INSERT INTO jobs(id,chat,actor,generation,model,label,status) VALUES('j1',?,?,1,'m','M','done')", (chat_id, lease.sid))
                    db.execute("INSERT INTO messages(job,role,text) VALUES('j1','user','很长的旧历史消息')")
                    db.execute("INSERT INTO messages(job,role,text) VALUES('j1','assistant','很长的旧回复')")

            applied = local_tool_permissions.apply_preset(lib, pid, chat_id, "auto_edit")
            self.assertEqual("auto_edit", applied["preset"])

            clean = local_turns.handoff_clean_chat(lib, pid, chat_id, "e" * 32)
            self.assertNotEqual(chat_id, clean["id"])
            self.assertIn("显著性检验", clean["bootstrapPrompt"])
            with lib.selected(pid) as (project, lease, jobs), project.transaction() as db:
                msgs = turns.history(db, clean["id"], display=True)
                self.assertEqual([], msgs)


if __name__ == "__main__":
    unittest.main()
