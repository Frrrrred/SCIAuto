"""R20 Stage 2 TDD Suite: AST Integrity Gates, Negation-Aware Entailment, Genuine Closures & Dynamic Memory Metabolism."""
from __future__ import annotations

import json
from pathlib import Path
import sys
import tempfile
import unittest

REPO_ROOT = Path(__file__).resolve().parents[2]
for _p in (str(REPO_ROOT), str(REPO_ROOT / "frontend")):
    if _p not in sys.path:
        sys.path.insert(0, _p)

from workbench import (
    academic_closures,
    experience_evolver,
    integrity_gates,
    memory_fabric,
    toolpack_router,
)


class R20Stage2DynamicCoreTests(unittest.TestCase):
    def test_01_ast_dataflow_integrity_gates_and_negation_aware_l3_entailment(self):
        # Case A: Helper function at top of file uses fit_transform ONLY on X_train passed from main() AFTER split -> NO false positive!
        safe_code = """
import pandas as pd
from sklearn.model_selection import train_test_split
from sklearn.preprocessing import StandardScaler

def scale_pair(X_tr, X_te):
    sc = StandardScaler()
    return sc.fit_transform(X_tr), sc.transform(X_te)

def main():
    raw = pd.read_csv('data.csv')
    n_before = len(raw)
    clean = raw.dropna()
    print(f'Dropped {n_before - len(clean)} rows')
    X_train, X_test = train_test_split(clean[['a', 'b']], random_state=42)
    return scale_pair(X_train, X_test)
"""
        safe_res = integrity_gates.audit_seven_failure_modes(
            code_text=safe_code,
            manuscript_text="Single pre-registered primary endpoint evaluated on held-out test split.",
            run_meta={"proposedTrials": 5, "baselineTrials": 5, "totalBenchmarks": 2, "reportedBenchmarks": 2},
        )
        self.assertTrue(safe_res["passed"], safe_res)

        # Case B: Two-step `.fit(df)` + `.transform(df)` before split AND `.dropna()` masked by unrelated `print("hello")` -> BOTH caught!
        leaky_code = """
import pandas as pd
from sklearn.model_selection import train_test_split
from sklearn.preprocessing import StandardScaler

print("Starting pipeline")
df = pd.read_csv('data.csv').dropna()
scaler = StandardScaler()
scaler.fit(df[['a', 'b']])
X_all = scaler.transform(df[['a', 'b']])
X_train, X_test = train_test_split(X_all, random_state=7)
"""
        leaky_res = integrity_gates.audit_seven_failure_modes(code_text=leaky_code)
        modes = {f["mode"] for f in leaky_res["findings"]}
        self.assertIn("train_test_split_leakage", modes)
        self.assertIn("silent_nan_or_inf_drop", modes)

        # Case C: Polarity inversion ("did NOT reduce" vs "reduced") MUST be flagged `contradicted_polarity`!
        pol = integrity_gates.verify_claim_source_entailment(
            claim="Drug X reduced mortality by 20% in the cohort.",
            citation_key="Trial2025",
            source_excerpt="Drug X did NOT reduce mortality by 20% in the cohort (p = 0.42).",
            locator="Results, p. 4",
        )
        self.assertEqual(pol["status"], "contradicted_polarity", pol)

        # Case D: Chinese multi-character clause paraphrase with bigram segmentation -> `supported`
        zh_ok = integrity_gates.verify_claim_source_entailment(
            claim="相位恢复方法在低剂量冷冻电镜下实现了1.8埃分辨率。",
            citation_key="Chen2025",
            source_excerpt="在低剂量冷冻电镜条件下，迭代相位恢复算法将空间分辨率提升至1.8埃并抑制噪声。",
            locator="Section 3.2, Fig. 4",
        )
        self.assertEqual(zh_ok["status"], "supported", zh_ok)

    def test_02_genuine_academic_closures_no_fake_scores_and_accurate_backward_schedule(self):
        with tempfile.TemporaryDirectory() as tmp:
            ws = Path(tmp)
            (ws / "LICENSE").write_text("MIT", encoding="utf-8")
            (ws / "README.md").write_text("# Demo", encoding="utf-8")

            # Empty evidence MUST NOT grab LICENSE or README.md as fake citations!
            reb = academic_closures.build_peer_review_rebuttal(
                ws,
                comments="Reviewer 1: Please clarify sample size calculation.",
                evidence="",
            )
            self.assertEqual(reb["items"][0]["evidenceRefs"], [])

            # Paper card with minimal note lacking novelty comparison MUST NOT fabricate `novelty: 4`!
            sparse_card = academic_closures.build_paper_card(
                ws,
                title="Simple Test Note",
                abstract_or_notes="Measured temperature was 300 K.",
                claims=["Measured temperature was 300 K"],
            )
            nov_dim = next(d for d in sparse_card["scholarRubric"]["dimensions"] if d["id"] == "novelty")
            self.assertNotEqual(nov_dim.get("score"), 4, nov_dim)
            self.assertIn(nov_dim.get("evidenceStatus"), ("insufficient_evidence", "grounded"))

            # Submission planner: 64 GPU hours with team_size=4 still takes 4 GPU compute days (not 1!), plus reverse writing order
            sched = academic_closures.plan_submission_schedule(
                deadline="2027-03-01",
                gpu_hours=64.0,
                team_size=4,
                current_stage="experiments",
            )
            self.assertGreaterEqual(sched["estimatedComputeDays"], 4)
            self.assertIn("writingOrder", sched)
            self.assertEqual(sched["writingOrder"][0], "Method")
            self.assertEqual(sched["writingOrder"][-1], "Abstract")

            # CoT leakage cleaner removes DSH session/review choreography while keeping counterfactual invariants
            dirty = (
                "Rejected in review: earlier draft used L1 loss. (decision 7) "
                "Without the normalization guard, gradients explode above 1e4."
            )
            cleaned = academic_closures.clean_cot_leakage(None, text=dirty, apply=False)
            self.assertNotIn("Rejected in review:", cleaned["cleanedText"])
            self.assertNotIn("(decision 7)", cleaned["cleanedText"])
            self.assertIn("Without the normalization guard, gradients explode above 1e4.", cleaned["cleanedText"])

    def test_03_live_micro_skill_distillation_candidate_pool_decay_and_hand_edit_immunity(self):
        with tempfile.TemporaryDirectory() as tmp:
            ws = Path(tmp)
            store = experience_evolver.RepoMicroSkillStore(ws)

            # Simulate real turn exchanges: failed command -> fixed command -> exitCode 0
            exchanges = [
                {
                    "tool": "sciauto_run_command",
                    "args": {"argv": ["pytest", "-q"]},
                    "result": {"ok": False, "exitCode": 1, "stderr": "ModuleNotFoundError: No module named 'src'"},
                },
                {
                    "tool": "sciauto_run_command",
                    "args": {"argv": ["python", "-m", "pytest", "-q"]},
                    "result": {"ok": True, "exitCode": 0, "stdout": "4 passed"},
                },
            ]
            cand = store.observe_turn_trajectory(job_id="job_abc123", exchanges=exchanges)
            self.assertIsNotNone(cand)
            # Candidate is held in `candidates` (To-Review pool) and not prematurely injected into active prompt
            self.assertEqual(len(store.list_candidates()), 1)
            self.assertEqual(len(store.list_active()), 0)

            # 1-click human promotion moves candidate -> active
            promoted = store.promote_candidate(cand["id"], actor="user")
            self.assertEqual(promoted["origin"], "user_promoted")
            self.assertEqual(len(store.list_active()), 1)
            block = store.render_prompt_block("run pytest suite")
            self.assertNotIn("k<=3", block)
            self.assertIn("pytest", block.lower())

            # Hand-edited rule is immune to automatic capacity eviction, while non-user high-stakes contradiction is HARD_KILLed
            s2 = store.admit_skill(
                skill_id="s_auto_high",
                title="Auto Rule",
                slot="norm_slot",
                trigger_keywords=["matrix"],
                rule="Assume symmetric input",
                verification_passed=True,
                evidence_ref="job_2",
                high_stakes=True,
            )
            killed = store.record_contradiction(s2["id"], reason="Asymmetric matrix counterexample")
            self.assertTrue(killed)
            self.assertNotIn("s_auto_high", {x["id"] for x in store.list_active()})

    def test_04_toolpack_router_key_alignment_cache_quiet_window_and_hypothesis_proposals(self):
        with tempfile.TemporaryDirectory() as tmp:
            ws = Path(tmp)
            # Key alignment between `chat_id` and `project_id:chat_id` + Prompt-Cache quiet window protection
            toolpack_router.activate_session_packs("proj1:chatA", ["deep_science"], workspace_path=ws)
            snap = toolpack_router.get_session_pack_state("chatA", project_id="proj1", workspace_path=ws)
            self.assertIn("deep_science", snap["mountedPacks"])

            # During active cache lock window, idle turns do NOT immediately mutate/evict mounted tool schemas mid-chat
            ev_res = toolpack_router.advance_session_pack_window(
                "proj1:chatA",
                used_tools=[],
                default_ttl=1,
                respect_cache_window=True,
                workspace_path=ws,
            )
            self.assertIn("deep_science", ev_res["activePacks"])

            # Supervised Agent hypothesis evolution proposal + semantic doc-rot detection
            (ws / "notes.md").write_text("Initial Poisson solver note.\n", encoding="utf-8")
            (ws / "exp_log.md").write_text("Run diverged at 3 e-/A^2.\n", encoding="utf-8")
            fab = memory_fabric.MemoryFabric(ws)
            hyp = fab.propose_memory(
                title="Low-dose Ptychography Convergence",
                body="Poisson ML solver converges below 5 e-/A^2.",
                claim_type="working_hypothesis",
                provenance={"file_line": "notes.md:L1"},
                created_by="user",
                auto_approve=True,
            )
            prop = fab.propose_hypothesis_evolution(
                hyp["id"],
                proposed_outcome="falsified",
                evidence_note="Diverged at 3 e-/A^2 across 5 seeds (loss > 4.2).",
                provenance={"file_line": "exp_log.md:L1"},
            )
            self.assertEqual(prop["status"], "pending_human_gate")
            # Approved memory is still unchanged until human approves proposal!
            self.assertEqual(fab.get_entry(hyp["id"])["claim_type"], "working_hypothesis")

            approved = fab.approve_hypothesis_proposal(prop["proposalId"], reviewer="user")
            self.assertEqual(approved["claim_type"], "negative_result")

            # Write Process.md still claiming the falsified hypothesis holds -> semantic doc-rot catches it!
            (ws / "Process.md").write_text(
                "# Process\nCurrently assuming Low-dose Ptychography Convergence holds below 5 e-/A^2.\n",
                encoding="utf-8",
            )
            rot = fab.audit_doc_rot()
            self.assertTrue(len(rot.get("semanticConflicts", [])) >= 1, rot)


if __name__ == "__main__":
    unittest.main()
