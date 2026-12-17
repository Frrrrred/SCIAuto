"""R19 Phase f1 TDD behavioral suite for `r18-front` backend-to-frontend RPC bridge."""
from __future__ import annotations

from pathlib import Path
import sys
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[2]
FRONTEND = ROOT / "frontend"
for _p in (str(ROOT), str(FRONTEND)):
    if _p not in sys.path:
        sys.path.insert(0, _p)


class R19FrontendRpcBridgeTests(unittest.TestCase):
    def test_01_watermarks_and_process_md_live_rpc(self):
        from local_backend import Library

        with tempfile.TemporaryDirectory() as tmp:
            lib = Library(Path(tmp) / "lib", [])
            proj = lib.create("proj_demo")
            pid = proj["id"]

            wm = lib.lab_resources(pid, "r18-front", {"action": "watermarks"})
            self.assertEqual(75, wm["softWatermarkPct"])
            self.assertEqual(82, wm["hardWatermarkPct"])

            updated = lib.lab_resources(
                pid,
                "r18-front",
                {"action": "set-watermarks", "softWatermarkPct": 72, "hardWatermarkPct": 84},
            )
            self.assertTrue(updated["ok"])
            self.assertEqual(72, updated["softWatermarkPct"])
            self.assertEqual(84, updated["hardWatermarkPct"])

            lib.lab_resources(pid, "r16-handoff", {"action": "maintain", "utilization": 0.78, "summary": "Completed baseline"})
            pmd = lib.lab_resources(pid, "r18-front", {"action": "process-md"})
            self.assertTrue(pmd["exists"])
            self.assertIn("Process.md", pmd["path"])
            self.assertGreater(len(pmd["content"]), 20)

    def test_02_inline_dag_workflows_list_topology_and_cascading_rerun(self):
        from local_backend import Library
        from workbench import dag_executor

        with tempfile.TemporaryDirectory() as tmp:
            lib = Library(Path(tmp) / "lib", [])
            proj = lib.create("proj_demo")
            pid = proj["id"]
            with lib.selected(pid) as (project, _lease, _jobs):
                ws = project.path
            dag_executor.save_workflow_state(
                ws,
                {
                    "id": "wf_r19_demo",
                    "objective": "Parallel preprocessing and plot",
                    "status": "complete",
                    "done": ["prep", "plot"],
                    "nodeStates": {"prep": "done", "plot": "done"},
                    "outputs": {"prep": {"sha": "111"}, "plot": {"sha": "222"}},
                    "tasks": {
                        "prep": {"title": "Clean dataset", "tool": "sciauto_run_python", "after": [], "writeScope": ["data/clean.csv"]},
                        "plot": {"title": "Render figure", "tool": "sciauto_run_python", "after": ["prep"], "writeScope": ["figs/out.svg"]},
                    },
                },
            )

            listing = lib.lab_resources(pid, "r18-front", {"action": "workflows-list"})
            self.assertEqual(1, len(listing["workflows"]))
            self.assertEqual("wf_r19_demo", listing["workflows"][0]["id"])
            self.assertGreaterEqual(listing["maxConcurrency"], 2)

            topo = lib.lab_resources(pid, "r18-front", {"action": "workflow-topology", "workflowId": "wf_r19_demo"})
            self.assertEqual(2, len(topo["nodes"]))
            self.assertEqual(["data/clean.csv"], topo["nodes"][0]["writeScope"])

            rerun = lib.lab_resources(
                pid,
                "r18-front",
                {"action": "workflow-node", "workflowId": "wf_r19_demo", "node": "prep", "nodeOp": "rerun_node"},
            )
            self.assertTrue(rerun["ok"])
            by_id = {n["id"]: n for n in rerun["topology"]["nodes"]}
            self.assertEqual("ready", by_id["prep"]["status"])
            self.assertEqual("stale", by_id["plot"]["status"])
            self.assertGreaterEqual(by_id["plot"]["historicalCount"], 1)

    def test_03_evolution_micro_skills_hypothesis_doc_rot_and_benchmark_rpc(self):
        from local_backend import Library
        from workbench import experience_evolver, memory_fabric

        with tempfile.TemporaryDirectory() as tmp:
            lib = Library(Path(tmp) / "lib", [])
            proj = lib.create("proj_demo")
            pid = proj["id"]
            with lib.selected(pid) as (project, _lease, _jobs):
                ws = project.path
            (ws / "AGENTS.md").write_text("See `missing_script.py` and `real_note.md`.\n", encoding="utf-8")
            (ws / "real_note.md").write_text("SNR=18.5 dB\n", encoding="utf-8")

            store = experience_evolver.RepoMicroSkillStore(ws)
            store.admit_skill(
                skill_id="ms_utf8",
                title="Force UTF-8 CSV reader",
                slot="csv_encoding",
                trigger_keywords=["csv"],
                rule="Always pass encoding='utf-8-sig' when loading exported instrument tables.",
                verification_passed=True,
                evidence_ref="real_note.md:L1",
            )
            fab = memory_fabric.MemoryFabric(ws)
            hyp = fab.propose_memory(
                title="Adaptive threshold improves recall",
                body="Hypothesis: adaptive thresholding raises recall by >= 5%.",
                claim_type="working_hypothesis",
                provenance={"file_line": "real_note.md:L1"},
                created_by="user",
            )
            current = fab.decide_proposal(hyp["id"], action="approve", reviewer="user")

            evo = lib.lab_resources(pid, "r18-front", {"action": "evolution-state"})
            self.assertEqual(1, len(evo["microSkills"]["active"]))
            self.assertLessEqual(evo["toolpacks"]["coreToolCount"], 20)

            (ws / "run.txt").write_text("Held-out split recall change -1.2% (95% CI -1.6% to -0.8%)\n", encoding="utf8")
            review = dict(action="evolve-hypothesis", memoryId=hyp["id"], outcome="falsified",
                          evidenceNote="Recall dropped by 1.2% on held-out split.",
                          expectedRevision=current["revision"], provenance={"file_line": "run.txt:L1"})
            for missing in ("outcome", "expectedRevision", "provenance"):
                with self.subTest(missing=missing), self.assertRaises(ValueError):
                    lib.lab_resources(pid, "r18-front", {k: v for k, v in review.items() if k != missing})
            self.assertEqual(fab.get_entry(hyp["id"]), current)
            evolved = lib.lab_resources(
                pid,
                "r18-front",
                review,
            )
            self.assertEqual("negative_result", evolved["entry"]["claim_type"])

            rot = lib.lab_resources(pid, "r18-front", {"action": "audit-doc-rot"})
            self.assertTrue(any(r["ref"] == "missing_script.py" for r in rot["staleDocRefs"]))

            bench = lib.lab_resources(
                pid,
                "r18-front",
                {
                    "action": "export-benchmark",
                    "caseId": "case_add_fix",
                    "prompt": "Fix add(a, b)",
                    "initialFiles": {"calc.py": "def add(a, b):\n    return a - b\n"},
                    "oracleFiles": {"calc.py": "def add(a, b):\n    return a + b\n"},
                    "verifierCode": "import calc\nassert calc.add(2, 3) == 5\n",
                },
            )
            self.assertTrue(bench["ok"])
            self.assertTrue(bench["oraclePassed"])

    def test_04_prose_integrity_gates_builtin_skills_and_mcp_rpc(self):
        from local_backend import Library

        with tempfile.TemporaryDirectory() as tmp:
            lib = Library(Path(tmp) / "lib", [])
            proj = lib.create("proj_demo")
            pid = proj["id"]

            prose = lib.lab_resources(
                pid,
                "r18-front",
                {
                    "action": "prose-audit",
                    "text": "This revolutionary paradigm — dramatically unleashes — unprecedented magic (foo) (bar) (baz)!",
                },
            )
            self.assertFalse(prose["passed"])
            self.assertGreater(prose["totalViolations"], 0)

            integ = lib.lab_resources(
                pid,
                "r18-front",
                {
                    "action": "integrity-audit",
                    "mode": "failure-modes",
                    "codeText": "X = scaler.fit_transform(raw_X)\nX_train, X_test = train_test_split(X)",
                    "manuscriptText": "We tested 6 hypotheses (uncorrected p < 0.05).",
                },
            )
            self.assertFalse(integ["passed"])
            self.assertGreaterEqual(integ["findingCount"], 2)

            ent = lib.lab_resources(
                pid,
                "r18-front",
                {
                    "action": "integrity-audit",
                    "mode": "claim-entailment",
                    "claim": "Accuracy reached 94.2% on dataset B.",
                    "citationKey": "smith2025",
                    "sourceExcerpt": "Table 2 reports an accuracy of 88.5% on dataset B.",
                    "locator": "Table 2, p. 6",
                },
            )
            self.assertEqual("contradicted_numeric", ent["status"])

            skills = lib.lab_resources(pid, "r18-front", {"action": "builtin-skills", "includeBody": True})
            self.assertEqual(12, len(skills["items"]))
            self.assertTrue(all(len(s.get("body", "")) > 100 for s in skills["items"]))


if __name__ == "__main__":
    unittest.main()
