"""R21 Stage 3 TDD Suite: Live TurnOrchestrator, SpillStore, Cache Slots, DAG Dataflow & Auto-Continuation."""
from __future__ import annotations

import json
from pathlib import Path
import sys
import tempfile
from types import SimpleNamespace
import unittest

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))
if str(ROOT / "frontend") not in sys.path:
    sys.path.insert(0, str(ROOT / "frontend"))


class TestR21Stage3LiveTurnOrchestrator(unittest.TestCase):
    def test_01_spill_store_and_slice_recovery(self):
        from workbench import agent_tools, research_turn
        from workbench.services import spill_store

        with tempfile.TemporaryDirectory() as tmp:
            ws = Path(tmp)
            big_lines = [f"row_{i:04d},metric={i * 0.125:.4f},note={'X' * 48}" for i in range(900)]
            (ws / "big_log.txt").write_text("\n".join(big_lines) + "\n", encoding="utf-8")

            task = SimpleNamespace(
                id="1" * 32,
                chat="chat_spill",
                project_path=ws,
                turn={"options": {"mode": "research"}, "files": []},
            )
            reply = research_turn.Reply()
            # Force _tool_read_file or custom large output > 8,000 tokens via SpillStore interception
            raw_huge = "\n".join(big_lines)
            spilled = spill_store.maybe_spill_tool_output(
                ws,
                job_id=task.id,
                call_id="call_big_01",
                tool_name="sciauto_run_python",
                content=json.dumps({"ok": True, "stdout": raw_huge}, ensure_ascii=False),
                max_tokens=2000,
            )
            env = json.loads(spilled)
            self.assertTrue(env["ok"])
            self.assertTrue(env["spilled"])
            self.assertIn(".sciauto/spills/", env["locator"])
            self.assertGreater(env["lineCount"], 800)
            self.assertLess(len(spilled), len(raw_huge) // 3)

            # Agent can slice exact lines from the spilled blob via sciauto_read_file, while writing to spills is denied!
            ctx = agent_tools.ToolContext(project_path=ws, chat_id="chat_spill", job_id=task.id, static_mode="allow")
            sliced = json.loads(
                agent_tools.execute_tool(
                    ctx,
                    "sciauto_read_file",
                    {"path": env["locator"], "start_line": 100, "end_line": 105},
                )
            )
            self.assertTrue(sliced["ok"])
            self.assertIn("row_0099", sliced["content"])

            write_blocked = json.loads(
                agent_tools.execute_tool(
                    ctx,
                    "sciauto_write_file",
                    {"path": env["locator"], "content": "forged"},
                )
            )
            self.assertFalse(write_blocked["ok"])

    def test_02_context_slot_registry_cache_stability_and_skill_index(self):
        from workbench import compaction, toolpack_router, turns
        from workbench.services import context_slots

        with tempfile.TemporaryDirectory() as tmp:
            ws = Path(tmp)
            (ws / "AGENTS.md").write_text("# Lab Protocol\n- Pin RNG seeds.\n", encoding="utf-8")

            # 1. Prefix-pinned system slot includes compact skill index (previously 0 callers!)
            sys_prefix = context_slots.build_stable_system_prefix("Base instructions.", project_path=ws)
            self.assertIn("sciauto_activate_skill", sys_prefix)
            self.assertIn("sciauto-idea-mve", sys_prefix)

            # 2. Ephemeral turn-tail slot does NOT mutate the stable system prefix
            msgs = [{"role": "user", "content": "请分析实验方差"}]
            out_msgs = context_slots.append_ephemeral_turn_tail(
                msgs,
                micro_skills_block="【本课题已验证经验规则】\n- 使用 Welch t-test",
                live_plan_prompt="【当前阶段计划】Step 1",
            )
            self.assertEqual(msgs[0]["content"], "请分析实验方差")
            self.assertIn("Welch t-test", out_msgs[-1]["content"])
            self.assertIn("Step 1", out_msgs[-1]["content"])

            # 3. `turns.configure` keeps `body["tools"]` byte-identical across different prompts & preserves sticky toolpacks
            opts1 = {"mode": "research", "effort": "default", "chatId": "c_cache_1", "workspacePath": str(ws)}
            b1 = turns.configure({"max_tokens": 8192, "messages": [{"role": "user", "content": "你好"}]}, opts1, files=())
            b2 = turns.configure(
                {"max_tokens": 8192, "messages": [{"role": "user", "content": "请用并行 dag 工作流跑多智能体附件分块"}]},
                opts1,
                files=(),
            )
            names1 = [t["name"] for t in b1["tools"]]
            names2 = [t["name"] for t in b2["tools"]]
            self.assertIn("sciauto_dag_workflow", names1)
            self.assertEqual([*names1, "sciauto_delegate_parallel"], names2)
            followup = turns.configure({"messages": [{"role":"user","content":"继续"}]}, opts1)
            self.assertEqual(b2["tools"], followup["tools"])

            # Sticky pack activated on Turn 1 remains mounted on Turn 2 via `chatId`
            toolpack_router.activate_session_packs("c_cache_1", ["deep_science"], workspace_path=ws)
            b3 = turns.configure({"max_tokens": 8192, "messages": [{"role": "user", "content": "继续下一步"}]}, opts1, files=())
            names3 = [t["name"] for t in b3["tools"]]
            self.assertTrue(any("excel" in n or "notebook" in n or "panel" in n or len(names3) > len(names1) for n in names3))

            # 4. Compaction prefix re-injects skill router hint
            pref = compaction.prefix('{"scientificState":{}}', project_path=ws)
            self.assertIn("sciauto_activate_skill", pref[1]["content"])

    def test_03_live_experience_distillation_contradiction_loop_guard_and_circuit_breaker(self):
        import sqlite3
        from workbench import agent_tools, experience_evolver, research_turn

        with tempfile.TemporaryDirectory() as tmp:
            ws = Path(tmp)
            store = experience_evolver.RepoMicroSkillStore(ws)
            # Admit an active non-user skill that will be contradicted if its tool fails
            store.admit_skill(
                skill_id="sk_fragile_flag",
                title="Fragile Flag Rule",
                slot="cmd:fragile",
                trigger_keywords=["fragile"],
                rule="Always pass --fragile",
                verification_passed=True,
                evidence_ref="init_ref",
                high_stakes=True,
            )

            # Live `Reply.exchanges` uses `[assistant_msg, user_msg]` pairs (NOT flat dicts!)
            live_exchanges = [
                [
                    {
                        "role": "assistant",
                        "content": [
                            {
                                "type": "tool_use",
                                "id": "c1",
                                "name": "sciauto_run_command",
                                "input": {"argv": ["python", "-m", "pytest", "--bad-flag"]},
                            }
                        ],
                    },
                    {
                        "role": "user",
                        "content": [
                            {
                                "type": "tool_result",
                                "tool_use_id": "c1",
                                "is_error": True,
                                "content": json.dumps({"ok": False, "exitCode": 4, "stderr": "unrecognized arguments: --bad-flag"}),
                            }
                        ],
                    },
                ],
                [
                    {
                        "role": "assistant",
                        "content": [
                            {
                                "type": "tool_use",
                                "id": "c2",
                                "name": "sciauto_run_command",
                                "input": {"argv": ["python", "-m", "pytest", "-q"]},
                            }
                        ],
                    },
                    {
                        "role": "user",
                        "content": [
                            {
                                "type": "tool_result",
                                "tool_use_id": "c2",
                                "content": json.dumps({"ok": True, "exitCode": 0, "stdout": "3 passed"}),
                            }
                        ],
                    },
                ],
            ]
            cand = store.observe_turn_trajectory(job_id="job_live_01", exchanges=live_exchanges, prompt="run fragile suite")
            self.assertIsNotNone(cand, "observe_turn_trajectory must parse live [assistant, user] exchange pairs!")
            self.assertIn("--bad-flag", cand["rule"])
            self.assertIn("-q", cand["rule"])
            # High-stakes active skill matched by prompt="run fragile suite" that encountered failure is evicted via contradiction!
            self.assertEqual([s["id"] for s in store.list_active()], [])

            # Circuit breaker trips cleanly at 3 consecutive failures in `research_turn.run`
            (ws / "noop.txt").write_text("ok\n", encoding="utf-8")
            rounds_called = [0]

            def failing_model(_body):
                rounds_called[0] += 1
                return (
                    "tool_use",
                    [
                        {
                            "type": "tool_use",
                            "id": f"fail_{rounds_called[0]}",
                            "name": "sciauto_read_file",
                            "input": {"path": f"missing_{rounds_called[0]}.txt"},
                        }
                    ],
                )

            task = SimpleNamespace(
                id="2" * 32,
                chat="c_cb",
                project_path=ws,
                turn={"options": {"mode": "research"}, "files": []},
            )
            agent_tools._TASK_BINDINGS[task.id] = {"project_path": ws, "chat_id": "c_cb", "lease": None}
            try:
                rep = research_turn.run(
                    task,
                    {"model": "agy-gemini--gemini-4-neon", "system": "sys", "messages": [{"role": "user", "content": "读取缺失文件"}]},
                    failing_model,
                    guard=lambda: None,
                )
            finally:
                agent_tools._TASK_BINDINGS.pop(task.id, None)
            self.assertEqual(rounds_called[0], 3, "3-Fix Circuit Breaker must trip after 3 consecutive failed rounds!")
            self.assertTrue(rep.circuit_breaker and rep.circuit_breaker.get("tripped"))

    def test_04_outbound_secret_masking_and_mid_turn_failover(self):
        from sciauto.catalog import PublishedModel
        from workbench.services import turn_orchestrator

        raw_secret = "sk-proj-AbCdEfGhIjKlMnOpQrStUvWxYz1234567890"
        body = {
            "model": "agy-claude--claude-sonnet-5-5",
            "system": "sys",
            "messages": [{"role": "user", "content": f"Use token {raw_secret} locally"}],
        }
        masked_body, vault = turn_orchestrator.mask_outbound_secrets(body)
        serialized = json.dumps(masked_body)
        self.assertNotIn(raw_secret, serialized)
        self.assertIn("{{SCIAUTO_SECRET_", serialized)
        restored = turn_orchestrator.unmask_secrets_in_obj({"token": next(iter(vault.keys()))}, vault)
        self.assertEqual(restored["token"], raw_secret)

        # Mid-turn 429/503 failover selects admitted non-paid backup model and NEVER selects paid relay
        cat = SimpleNamespace(
            items=(
                PublishedModel("agy-claude--claude-sonnet-5-5", "Claude Sonnet"),
                PublishedModel("paid-relay--gpt-5", "Paid Relay GPT"),
                PublishedModel("agy-gemini--gemini-4-neon", "Gemini 4 Neon"),
            )
        )
        tried_models: list[str] = []

        class Transient503Error(RuntimeError):
            status = 503

        def flaky_stream(req_body):
            tried_models.append(req_body["model"])
            if len(tried_models) == 1:
                raise Transient503Error("503 Service Unavailable")
            return ("end_turn", [{"type": "text", "text": "Failover succeeded"}])

        reason, blocks = turn_orchestrator.request_with_admitted_failover(
            body,
            flaky_stream,
            catalogue=cat,
        )
        self.assertEqual(reason, "end_turn")
        self.assertEqual(tried_models, ["agy-claude--claude-sonnet-5-5", "agy-gemini--gemini-4-neon"])
        self.assertEqual(blocks[0]["text"], "Failover succeeded")

    def test_05_dag_inter_wave_dataflow_and_two_stage_subagent_gate(self):
        from workbench import agent_tools, dag_executor, parallel_subagents

        with tempfile.TemporaryDirectory() as tmp:
            ws = Path(tmp)
            (ws / "seed_cfg.json").write_text('{"alpha": 0.25}\n', encoding="utf-8")
            ctx = agent_tools.ToolContext(project_path=ws, chat_id="c_dag", job_id="3" * 32, static_mode="allow")

            # 1. Inter-wave `{{nodes.<id>.output.<field>}}` dataflow binding
            res_wf = dag_executor.execute_dag_workflow(
                ctx,
                {
                    "action": "execute",
                    "workflow_id": "wf_dataflow_01",
                    "objective": "Verify inter-wave output interpolation",
                    "nodes": [
                        {
                            "id": "read_cfg",
                            "title": "Read config",
                            "after": [],
                            "tool": "sciauto_read_file",
                            "args": {"path": "seed_cfg.json"},
                        },
                        {
                            "id": "write_receipt",
                            "title": "Write upstream sha receipt",
                            "after": ["read_cfg"],
                            "tool": "sciauto_write_file",
                            "writeScope": ["derived/receipt.txt"],
                            "args": {
                                "path": "derived/receipt.txt",
                                "content": "upstream_sha={{nodes.read_cfg.output.sourceSha256}}\n",
                            },
                        },
                    ],
                },
            )
            self.assertEqual(res_wf["status"], "complete")
            receipt_txt = (ws / "derived" / "receipt.txt").read_text(encoding="utf-8")
            self.assertRegex(receipt_txt.strip(), r"^upstream_sha=[0-9a-f]{64}$")

            # 2. Condition 3 (`spec_verification`) folds back into main loop when target artifact does not exist!
            ctx_model = agent_tools.ToolContext(project_path=ws, chat_id="c_sub", job_id="4" * 32)
            ctx_model.from_model_turn = True
            folded = parallel_subagents.evaluate_host_multiagent_gate(
                ctx_model,
                [{"role": "spec-reviewer", "justification_category": "spec_verification", "objective": "Review missing_spec.md"}],
            )
            self.assertIsNotNone(folded)
            self.assertTrue(folded["foldedIntoMainLoop"])

            # When target artifact exists (`seed_cfg.json`), `spec_verification` is admitted!
            admitted = parallel_subagents.evaluate_host_multiagent_gate(
                ctx_model,
                [{"role": "spec-reviewer", "justification_category": "spec_verification", "objective": "Review seed_cfg.json"}],
            )
            self.assertIsNone(admitted)

            # 3. Persistent subagent transcript + Two-Stage Review (`Spec Compliance -> Scientific/Code Quality`)
            stage_prompts: list[str] = []

            def sub_req(sub_body):
                stage_prompts.append(json.dumps(sub_body["messages"], ensure_ascii=False))
                return ("end_turn", [{"type": "text", "text": "Stage audit passed: seed_cfg.json#L1 verified."}])

            from sciauto.catalog import PublishedModel as _PubModel

            ctx_sub = agent_tools.ToolContext(
                project_path=ws,
                chat_id="c_sub",
                job_id="5" * 32,
                catalogue=SimpleNamespace(items=(_PubModel("agy-gemini--gemini-4-carbon-high", "Gemini Carbon High"),)),
                request_fn=sub_req,
            )
            _del, sub_res = parallel_subagents.run_single_subagent(
                ctx_sub,
                {
                    "role": "methods-reviewer",
                    "justification_category": "spec_verification",
                    "objective": "Audit seed_cfg.json",
                    "two_stage_review": True,
                },
            )
            self.assertTrue(sub_res["ok"])
            self.assertEqual(len(stage_prompts), 2, "Two-Stage Review must run Stage 1 Spec Compliance then Stage 2 Quality!")
            self.assertTrue(sub_res.get("transcriptPath"))
            self.assertTrue((ws / sub_res["transcriptPath"]).is_file())

    def test_06_scientific_process_md_end_turn_handoff_and_auto_continuation(self):
        from unittest.mock import patch
        self.enterContext(patch("workbench.request_scope.current_sample", return_value={"utilizationPct":86}))
        from frontend.local_backend import Library
        import local_turns
        from sciauto.catalog import PublishedModel
        from workbench import agent_tools, commit_queue, models, process_handoff, research_turn

        with tempfile.TemporaryDirectory() as tmp:
            lib = Library(Path(tmp) / "lib", [])
            prefs0 = lib.preferences()
            lib.set_preference("autoHandoff", True, prefs0["version"])
            proj_entry = lib.create("AutoContinueLab")
            pid = proj_entry["id"]
            ws = Path(proj_entry["workdir"])
            (ws / "AGENTS.md").write_text("# AutoContinueLab\n", encoding="utf-8")

            # 1. Process.md fuses scientific compaction state (verified numbers + negative findings) without filler padding
            maint = process_handoff.auto_maintain_process_md(
                ws,
                chat_id="",
                utilization=0.84,
                scientific_state={
                    "pinnedNegativeFindings": [{"claim": "LR=1e-1 diverged at epoch 3 (loss=NaN)"}],
                    "keyNumbers": [{"metric": "f1", "operator": "=", "value": "0.914", "verified": True}],
                    "activeDatasets": [{"path": "raw/train.csv", "sha256": "a" * 64}],
                },
            )
            self.assertIn("LR=1e-1 diverged", maint["content"])
            self.assertIn("0.914", maint["content"])
            self.assertNotIn("最小可行实验（MVE）通过前默认冻结大规模网格扫描", maint["content"])

            # 2. `end_turn` at >= 82% ALSO triggers `auto_spawn_clean_window = True` and auto-continuation!
            model = PublishedModel("agy-gemini--gemini-4-hydrogen-high", "Gemini 4 Hydrogen High")
            cat = models.Catalogue(None, (1, 1), (model,))
            lib.manager = SimpleNamespace(catalogue=lambda _ep: cat)

            with lib.selected(pid) as (project, lease, jobs):
                source_chat = jobs.new_chat(lease, model)
                job_id = "6" * 32
                with project.transaction(write=True) as db:
                    db.execute(
                        "INSERT INTO jobs(id,chat,actor,generation,model,label,status,owner_pid,owner_birth) VALUES(?,?,?,?,?,?,'sent',0,0)",
                        (job_id, source_chat, lease.sid, lease.generation, model.id, model.display_name),
                    )
                    db.execute(
                        "CREATE TABLE IF NOT EXISTS conversation_turns(job TEXT PRIMARY KEY, draft TEXT, blocks TEXT, result TEXT, finished INTEGER)"
                    )
                    db.execute("INSERT INTO conversation_turns VALUES(?, '总结阶段一并继续阶段二', '[]', '[]', 1)", (job_id,))

                task = SimpleNamespace(
                    id=job_id,
                    chat=source_chat,
                    lease=lease,
                    project_path=ws,
                    model=SimpleNamespace(id=model.id, window_label="10K"),
                    turn={
                        "options": {"mode": "research", "autoHandoff": True},
                        "files": [],
                    },
                )
                agent_tools._TASK_BINDINGS[job_id] = {"project_path": ws, "chat_id": source_chat, "lease": lease, "prompt": "总结阶段一并继续阶段二"}
                try:
                    rep_end = research_turn.run(
                        task,
                        {"model": model.id, "system": "sys", "messages": [{"role": "user", "content": "总结阶段一并继续阶段二"}]},
                        lambda _b: ("end_turn", [{"type": "text", "text": "阶段一已完成。"}]),
                        guard=lambda: None,
                    )
                    self.assertTrue(rep_end.handoff_ready)
                    self.assertTrue(rep_end.auto_spawn_clean_window, "end_turn at >=82% must also set auto_spawn_clean_window!")
                    with project.transaction(write=True) as db:
                        commit_queue.deliver(db, job_id, "总结阶段一并继续阶段二", rep_end, "AutoContinueLab")
                    commit_queue.publish_handoffs(project, lease, job_id)
                finally:
                    agent_tools._TASK_BINDINGS.pop(job_id, None)

            continued_chats: list[str] = []
            relayed = local_turns.auto_relay_clean_chat(
                lib,
                pid,
                source_chat,
                job=job_id,
                auto_continue=True,
                continuation_runner=lambda target_chat, boot_prompt: continued_chats.append(target_chat) or "job_cont_01",
            )
            self.assertEqual(continued_chats, [relayed["id"]])
            self.assertIsNone(relayed.get("continuationJobId"))
            self.assertEqual(relayed["continuationStatus"], "pending")


if __name__ == "__main__":
    unittest.main()
