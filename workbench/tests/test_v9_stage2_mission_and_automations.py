"""V9 Stage 2 TDD tests: Codex-inspired Mission Control, Attention Inbox, and Scheduled Research Automations."""
from __future__ import annotations

import json
from pathlib import Path
import sys
import tempfile
import time
import unittest

REPO_ROOT = Path(__file__).resolve().parents[2]
FRONTEND_DIR = REPO_ROOT / "frontend"
for _p in (str(REPO_ROOT), str(FRONTEND_DIR)):
    if _p not in sys.path:
        sys.path.insert(0, _p)

from local_backend import Library  # noqa: E402
from workbench import automations, memory_fabric, mission_control  # noqa: E402


class MissionControlAndAutomationsTests(unittest.TestCase):
    def test_01_automations_crud_real_run_now_templates_and_receipts(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            lib = Library(root, [])
            proj = lib.create("超快光谱巡检工程")
            pid = proj["id"]
            ws = Path(proj["workdir"])

            # Seed real manuscript with 1 valid citation and 1 missing citation key
            (ws / "refs.bib").write_text(
                "@article{Smith2024,\n  title={Ultrafast Spectroscopy},\n  author={Smith, J.},\n  year={2024}\n}\n",
                encoding="utf-8",
            )
            (ws / "main.tex").write_text(
                "\\documentclass{article}\n\\begin{document}\nPump-probe signal \\cite{Smith2024,MissingKey2026}.\n\\end{document}\n",
                encoding="utf-8",
            )

            tpl_res = lib.automations_rpc(pid, "templates", {})
            self.assertTrue(tpl_res["ok"])
            tpl_ids = {t["id"] for t in tpl_res["templates"]}
            self.assertEqual(
                tpl_ids,
                {
                    "literature_watch",
                    "environment_doctor",
                    "manuscript_citation_check",
                    "cluster_experiment_watch",
                    "custom_research_patrol",
                },
            )

            # 1. Create manuscript_citation_check rule and Run Now
            created = lib.automations_rpc(
                pid,
                "create",
                {
                    "title": "每日手稿引文完备性自检",
                    "template": "manuscript_citation_check",
                    "scheduleKind": "interval",
                    "intervalMinutes": 60,
                    "params": {"manuscriptPath": "main.tex"},
                },
            )
            self.assertTrue(created["ok"])
            rule_id = created["automation"]["id"]

            run_res = lib.automations_rpc(pid, "run-now", {"id": rule_id})
            self.assertTrue(run_res["ok"])
            receipt = run_res["run"]
            self.assertEqual(receipt["status"], "attention")
            self.assertIn("MissingKey2026", receipt["metrics"].get("missingCitations", []))
            self.assertTrue((ws / receipt["artifactPath"]).is_file())

            # 2. Literature watch Run Now with deterministic offline scholarly fetcher (0 A6API)
            lit_rule = lib.automations_rpc(
                pid,
                "create",
                {
                    "title": "4D-STEM 相位恢复文献追踪",
                    "template": "literature_watch",
                    "scheduleKind": "daily",
                    "intervalMinutes": 1440,
                    "params": {"query": "4D-STEM ptychography"},
                },
            )["automation"]
            fake_papers = [
                {
                    "title": "Direct Electron Ptychography at Sub-Angstrom Resolution",
                    "year": 2026,
                    "doi": "10.1038/s41586-026-00001-x",
                    "source": "OpenAlex",
                }
            ]
            lit_run = automations.run_automation_now(
                lib,
                lit_rule["id"],
                literature_fetcher=lambda q: fake_papers,
            )
            self.assertTrue(lit_run["ok"])
            self.assertEqual(lit_run["run"]["metrics"]["paperCount"], 1)
            self.assertTrue((ws / lit_run["run"]["artifactPath"]).is_file())

            # 3. Environment doctor Run Now
            doc_rule = lib.automations_rpc(
                pid,
                "create",
                {
                    "title": "科研环境健康巡检",
                    "template": "environment_doctor",
                    "scheduleKind": "interval",
                    "intervalMinutes": 120,
                    "params": {},
                },
            )["automation"]
            doc_run = lib.automations_rpc(pid, "run-now", {"id": doc_rule["id"]})
            self.assertTrue(doc_run["ok"])
            self.assertEqual(doc_run["run"]["metrics"]["a6apiCount"], 0)

            # 4. Pause & delete lifecycle
            paused = lib.automations_rpc(pid, "toggle", {"id": doc_rule["id"], "enabled": False})
            self.assertFalse(paused["automation"]["enabled"])
            deleted = lib.automations_rpc(pid, "delete", {"id": doc_rule["id"]})
            self.assertTrue(deleted["deleted"])

    def test_02_in_process_scheduler_runs_due_rule_and_exits_cleanly_on_closing(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            lib = Library(root, [])
            proj = lib.create("定时调度测试")
            pid = proj["id"]

            rule = lib.automations_rpc(
                pid,
                "create",
                {
                    "title": "即时到期巡检",
                    "template": "cluster_experiment_watch",
                    "scheduleKind": "interval",
                    "intervalMinutes": 15,
                    "params": {},
                },
            )["automation"]
            # Force nextRunAt into the past so scheduler ticks it immediately
            automations.force_next_run_at_for_test(lib, rule["id"], time.time() - 5.0)

            sched = automations.start_scheduler(lib, poll_seconds=0.08)
            try:
                deadline = time.time() + 3.0
                ran = False
                while time.time() < deadline:
                    snap = lib.automations_rpc(pid, "list", {})
                    item = next((x for x in snap["items"] if x["id"] == rule["id"]), None)
                    if item and item["runCount"] >= 1:
                        ran = True
                        break
                    time.sleep(0.06)
                self.assertTrue(ran, "In-process scheduler must execute overdue automation")
            finally:
                lib.live.closing.set()
                sched.stop(timeout=1.5)
                self.assertFalse(sched.is_alive(), "Scheduler thread must exit cleanly with 0 orphan background threads")

    def test_03_mission_control_aggregates_inbox_and_sessions_and_resolves_inline(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            lib = Library(root, [])
            proj = lib.create("总控与收件箱课题")
            pid = proj["id"]
            ws = Path(proj["workdir"])
            chat = lib.new_chat(pid)
            cid = chat["id"]

            # 1. Seed a pending MemoryFabric memory proposal with verifiable file:L1 provenance
            (ws / "experiment_log.md").write_text("350C annealing 30min narrowed FWHM by 18%\n", encoding="utf-8")
            fab = memory_fabric.MemoryFabric(ws)
            prop = fab.propose_memory(
                title="低温退火降低晶界缺陷密度",
                body="350C 退火 30 min 可使 FWHM 收窄 18%",
                claim_type="verified_observation",
                provenance={"file_line": "experiment_log.md:L1"},
                created_by="research-agent",
            )
            mem_entry_id = prop["id"]

            # 2. Seed an automation alert via missing citation check
            (ws / "paper.tex").write_text("\\cite{UnresolvedRef2026}\n", encoding="utf-8")
            rule = lib.automations_rpc(
                pid,
                "create",
                {"title": "引文巡检", "template": "manuscript_citation_check", "params": {"manuscriptPath": "paper.tex"}},
            )["automation"]
            lib.automations_rpc(pid, "run-now", {"id": rule["id"]})

            snap = lib.mission_control_rpc(pid, "snapshot", {})
            self.assertTrue(snap["ok"])
            self.assertGreaterEqual(snap["summary"]["inboxCount"], 2)
            kinds = {item["kind"] for item in snap["inbox"]}
            self.assertIn("memory_proposal", kinds)
            self.assertIn("automation_alert", kinds)
            self.assertTrue(any(m["chatId"] == cid for m in snap["missions"]))

            # Inline resolve memory proposal right from Inbox
            mem_item = next(i for i in snap["inbox"] if i["kind"] == "memory_proposal")
            res1 = lib.mission_control_rpc(
                pid,
                "resolve-inbox",
                {"itemId": mem_item["id"], "decision": "approve", "projectId": pid, "memoryId": mem_entry_id},
            )
            self.assertTrue(res1["ok"])

            # Inline dismiss automation alert right from Inbox
            alert_item = next(i for i in snap["inbox"] if i["kind"] == "automation_alert")
            res2 = lib.mission_control_rpc(
                pid,
                "resolve-inbox",
                {"itemId": alert_item["id"], "decision": "dismiss", "alertId": alert_item["alertId"]},
            )
            self.assertTrue(res2["ok"])

            snap_after = lib.mission_control_rpc(pid, "snapshot", {})
            remaining_ids = {i["id"] for i in snap_after["inbox"]}
            self.assertNotIn(mem_item["id"], remaining_ids)
            self.assertNotIn(alert_item["id"], remaining_ids)


if __name__ == "__main__":
    unittest.main()
