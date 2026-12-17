from __future__ import annotations

import json
import sys
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import MagicMock, patch

ROOT = Path(__file__).resolve().parents[2]
FRONTEND_DIR = ROOT / "frontend"
for _p in (str(FRONTEND_DIR), str(ROOT)):
    if _p not in sys.path:
        sys.path.insert(0, _p)

from local_backend import Library
from sciauto.messages import TARGET_MODEL
from workbench import automations, dag_executor, mission_control, turn_decisions, turns
from workbench.models import Catalogue, Endpoint, PublishedModel


class V10Stage2InboxSseAndCitationAuditTests(unittest.TestCase):
    def test_01_four_tier_citation_coverage_audit_distinguishes_external_local_conflict_and_missing(self):
        with tempfile.TemporaryDirectory() as tmp:
            lib = Library(Path(tmp), [])
            proj = lib.create("四层引文透明审计")
            pid = proj["id"]
            ws = Path(proj["workdir"])

            (ws / "refs.bib").write_text(
                "\n".join(
                    [
                        "@article{vaswani2017,",
                        "  title={Attention Is All You Need},",
                        "  author={Vaswani, Ashish},",
                        "  year={2017},",
                        "  doi={10.48550/arXiv.1706.03762}",
                        "}",
                        "@article{localonly2025,",
                        "  title={Internal Beamline Calibration Note},",
                        "  author={Lab Team},",
                        "  year={2025}",
                        "}",
                        "@article{wrongyear2024,",
                        "  title={Fabricated Quantum Perpetual Motion},",
                        "  author={Nobody},",
                        "  year={2024},",
                        "  doi={10.1103/PhysRev.140.A1133}",
                        "}",
                    ]
                )
                + "\n",
                encoding="utf-8",
            )
            (ws / "main.tex").write_text(
                "\\documentclass{article}\n\\begin{document}\n"
                "See \\cite{vaswani2017,localonly2025,wrongyear2024,ghost2099}.\n"
                "\\end{document}\n",
                encoding="utf-8",
            )

            def fake_resolver(entry: dict) -> dict | None:
                doi = str(entry.get("doi") or "").lower()
                if "1706.03762" in doi:
                    return {
                        "found": True,
                        "title": "Attention Is All You Need",
                        "year": 2017,
                        "doi": "10.48550/arXiv.1706.03762",
                        "source": "OpenAlex",
                    }
                if "physrev.140.a1133" in doi:
                    return {
                        "found": True,
                        "title": "Self-Consistent Equations Including Exchange and Correlation Effects",
                        "year": 1965,
                        "doi": "10.1103/PhysRev.140.A1133",
                        "source": "Crossref",
                    }
                return None

            rule = lib.automations_rpc(
                pid,
                "create",
                {
                    "title": "四层透明引文巡检",
                    "template": "manuscript_citation_check",
                    "scheduleKind": "interval",
                    "intervalMinutes": 60,
                    "params": {"manuscriptPath": "main.tex", "onlineVerify": True},
                },
            )["automation"]

            run_res = automations.run_automation_now(
                lib,
                rule["id"],
                citation_metadata_resolver=fake_resolver,
            )
            self.assertTrue(run_res["ok"])
            run_obj = run_res["run"]
            self.assertEqual(run_obj["status"], "attention")
            tiers = run_obj["metrics"]["citationTiers"]
            self.assertEqual(tiers["external_verified"], ["vaswani2017"])
            self.assertEqual(tiers["local_bib_only"], ["localonly2025"])
            self.assertEqual(tiers["metadata_conflict"], ["wrongyear2024"])
            self.assertEqual(tiers["missing_key"], ["ghost2099"])

            # Verify read-receipt RPC returns full Markdown table & breakdown
            receipt_res = lib.automations_rpc(pid, "read-receipt", {"runId": run_obj["id"]})
            self.assertTrue(receipt_res["ok"])
            self.assertIn("vaswani2017", receipt_res["markdown"])
            self.assertIn("wrongyear2024", receipt_res["markdown"])
            self.assertIn("localonly2025", receipt_res["markdown"])

            # Even when 0 keys are missing, unverified local-only keys must NEVER be called "100% 审阅通过"!
            (ws / "main.tex").write_text(
                "\\documentclass{article}\n\\begin{document}\nOnly local \\cite{localonly2025}.\n\\end{document}\n",
                encoding="utf-8",
            )
            local_only_run = automations.run_automation_now(
                lib,
                rule["id"],
                citation_metadata_resolver=lambda _e: None,
            )["run"]
            self.assertNotIn("审阅通过", local_only_run["summary"])
            self.assertNotIn("100% 完备", local_only_run["summary"])
            self.assertIn("未外核", local_only_run["summary"])

    def test_02_custom_research_patrol_rule_edit_and_receipt_reader(self):
        with tempfile.TemporaryDirectory() as tmp:
            lib = Library(Path(tmp), [])
            proj = lib.create("自定义科研规则巡检")
            pid = proj["id"]
            ws = Path(proj["workdir"])
            (ws / "results").mkdir(parents=True, exist_ok=True)
            (ws / "results" / "metrics.json").write_text('{"loss": "NaN", "acc": 0.91}\n', encoding="utf-8")

            tpl_ids = {t["id"] for t in lib.automations_rpc(pid, "templates", {})["templates"]}
            self.assertIn("custom_research_patrol", tpl_ids)

            created = lib.automations_rpc(
                pid,
                "create",
                {
                    "title": "实验数值 NaN 与随机种子断言",
                    "template": "custom_research_patrol",
                    "scheduleKind": "interval",
                    "intervalMinutes": 30,
                    "params": {
                        "targetGlob": "results/*.json",
                        "forbidPattern": "NaN|Infinity",
                        "mustContain": "seed",
                    },
                },
            )["automation"]

            r1 = lib.automations_rpc(pid, "run-now", {"id": created["id"]})["run"]
            self.assertEqual(r1["status"], "attention")

            # Edit rule parameters & schedule via update op
            updated = lib.automations_rpc(
                pid,
                "update",
                {
                    "id": created["id"],
                    "title": "实验数值与随机种子门禁 v2",
                    "scheduleKind": "daily",
                    "intervalMinutes": 1440,
                    "params": {
                        "targetGlob": "results/*.json",
                        "forbidPattern": "NaN|Infinity",
                        "mustContain": "random_seed",
                    },
                },
            )["automation"]
            self.assertEqual(updated["scheduleKind"], "daily")
            self.assertEqual(updated["title"], "实验数值与随机种子门禁 v2")

            (ws / "results" / "metrics.json").write_text('{"loss": 0.12, "random_seed": 42}\n', encoding="utf-8")
            r2 = lib.automations_rpc(pid, "run-now", {"id": created["id"]})["run"]
            self.assertEqual(r2["status"], "ok")

    def test_03_inbox_inline_closures_for_stale_dag_plan_approval_and_ask_question(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            ep = Endpoint(str(root / "test.exe"), "b" * 64, 15721)
            lib = Library(root, [], ep)
            lib.manager = MagicMock()
            model = PublishedModel(TARGET_MODEL, "Claude Test")
            cat = Catalogue(ep, (45, 3), (model,))
            lib.manager.catalogue.return_value = cat

            proj = lib.create("全闭环收件箱")
            pid = proj["id"]
            ws = Path(proj["workdir"])

            # 1. Seed DAG workflow with upstream done node + downstream `stale` node
            dag_executor.save_workflow_state(
                ws,
                {
                    "id": "wf_ablation",
                    "objective": "超参变更消融重验",
                    "status": "ready",
                    "tasks": {
                        "prep": {"id": "prep", "title": "预处理数据", "after": []},
                        "eval_downstream": {"id": "eval_downstream", "title": "下游评估指标", "after": ["prep"]},
                    },
                    "done": ["prep"],
                    "nodeStates": {"prep": "done", "eval_downstream": "stale"},
                    "pending": [],
                },
            )

            snap1 = mission_control.snapshot_mission_control(lib, pid)
            stale_item = next((i for i in snap1["inbox"] if i["kind"] == "dag_breakpoint"), None)
            self.assertIsNotNone(stale_item, "Must surface upstream-invalidated stale DAG workflow in Inbox")
            self.assertIn("eval_downstream", stale_item.get("staleNodes", []))

            dag_res = mission_control.resolve_inbox_item(
                lib,
                pid,
                {
                    "itemId": stale_item["id"],
                    "decision": "approve",
                    "projectId": pid,
                    "workflowId": "wf_ablation",
                    "executeNow": False,
                },
            )
            self.assertTrue(dag_res["ok"])
            reloaded_wf = dag_executor.load_workflow_state(ws, "wf_ablation")
            self.assertNotEqual(reloaded_wf.get("nodeStates", {}).get("eval_downstream"), "stale")
            self.assertIn("prep", reloaded_wf.get("done", []))

            # 2. Plan approval inline resolution
            ver = lib.draft_models(pid)["version"]

            def fake_streaming(_owner, _body, _model, send_cb, *_args, **_kw):
                send_cb(lambda: None)
                return ("end_turn", [{"type": "text", "text": "已完成方案勘察或执行。"}])

            with patch("workbench.jobs.process_key", return_value=(45, 3)), patch(
                "workbench.wire.published", return_value=(model,)
            ), patch("workbench.wire.streaming", fake_streaming):
                plan_chat = lib.start_home_turn(
                    pid,
                    ver,
                    TARGET_MODEL,
                    "1" * 32,
                    "请先给出只读实验方案",
                    None,
                    [],
                    {"mode": "plan", "effort": "high"},
                )["id"]

                snap2 = mission_control.snapshot_mission_control(lib, pid)
                plan_item = next((i for i in snap2["inbox"] if i["kind"] == "plan_approval" and i["chatId"] == plan_chat), None)
                self.assertIsNotNone(plan_item)

                res_plan = mission_control.resolve_inbox_item(
                    lib,
                    pid,
                    {
                        "itemId": plan_item["id"],
                        "decision": "approve",
                        "projectId": pid,
                        "chatId": plan_chat,
                        "note": "同意该方案，开始执行第一组基线。",
                    },
                )
                self.assertTrue(res_plan["ok"])
                after_conv = lib.conversation(pid, plan_chat)
                self.assertEqual(after_conv["options"]["mode"], "research")

                # 3. ask_question inline resolution
                ask_chat = lib.new_chat(pid)["id"]
                lib.choose(pid, ask_chat, ver, TARGET_MODEL)
                lib.set_options(pid, ask_chat, ver, TARGET_MODEL, {"mode": "research", "effort": "high"})
                lib.send_turn(pid, ask_chat, ver, TARGET_MODEL, "2" * 32, "选择正则化策略", {"mode": "research", "effort": "high"}, [])
                with lib.selected(pid) as (project_obj, lease_obj, _jobs_obj), project_obj.transaction(write=True) as db:
                    last_job = db.execute("SELECT id FROM jobs WHERE chat=? ORDER BY rowid DESC LIMIT 1", (ask_chat,)).fetchone()["id"]
                    fake_reply = SimpleNamespace(
                        final="请确认正则化项：",
                        plan_mode=False,
                        questions=[
                            {
                                "callId": "call_q1",
                                "blocks": [{"type": "tool_use", "id": "call_q1", "name": "sciauto_ask_question", "input": {}}],
                                "questions": [
                                    {
                                        "id": "reg_choice",
                                        "question": "采用哪种稀疏正则化？",
                                        "options": ["L1 Lasso", "ElasticNet"],
                                        "isMultiSelect": False,
                                    }
                                ],
                            }
                        ],
                    )
                    turn_decisions.publish(db, last_job, lease_obj, ask_chat, fake_reply)

                snap3 = mission_control.snapshot_mission_control(lib, pid)
                ask_item = next((i for i in snap3["inbox"] if i["kind"] == "ask_question" and i["chatId"] == ask_chat), None)
                self.assertIsNotNone(ask_item)
                self.assertEqual(ask_item["questions"][0]["id"], "reg_choice")

                res_ask = mission_control.resolve_inbox_item(
                    lib,
                    pid,
                    {
                        "itemId": ask_item["id"],
                        "decision": "approve",
                        "projectId": pid,
                        "chatId": ask_chat,
                        "answers": {"reg_choice": ["ElasticNet"]},
                        "note": "混合比 alpha 取 0.5",
                    },
                )
                self.assertTrue(res_ask["ok"])
                after_ask = lib.conversation(pid, ask_chat)
                self.assertIsNone(after_ask.get("turnDecision"))


if __name__ == "__main__":
    unittest.main()
