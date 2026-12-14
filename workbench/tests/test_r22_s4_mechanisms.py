"""R22 Stage 4: mechanisms learned from the source review, each exercised through its production entry point.

Covers: release-gate contribution alignment / test-set reuse / evidence gaps / readiness; evidence gate before
polishing; two-phase session-leak cleaner; neighbour novelty matrix; 3-stage systematic-review funnel;
trajectory mining from real stored turns; integrity_review toolpack (dual-view stop-loss trips the live circuit
breaker, session diagnosis, teaching, AI-use disclosure).
"""
from __future__ import annotations

import json
from pathlib import Path
import sys
import tempfile
from types import SimpleNamespace
import unittest

ROOT = Path(__file__).resolve().parents[2]
for _p in (str(ROOT), str(ROOT / "frontend")):
    if _p not in sys.path:
        sys.path.insert(0, _p)

from sciauto.catalog import PublishedModel  # noqa: E402
from workbench import (  # noqa: E402
    academic_closures,
    academic_deliverables,
    agent_tools,
    autoresearch_runner,
    commit_queue,
    models,
    neighbour_matrix,
    release_gate,
    research_turn,
    sr_screener,
    toolpack_router,
    trajectory_bench,
    turns,
)
from local_backend import Library  # noqa: E402

MODEL = PublishedModel("agy-gemini--gemini-4-hydrogen-high", "Gemini 4 Hydrogen High")


class ScriptedModel:
    def __init__(self, rounds):
        self.rounds = list(rounds)
        self.requests: list[dict] = []

    def __call__(self, body):
        self.requests.append(body)
        step = self.rounds[len(self.requests) - 1]
        if isinstance(step, str):
            return "end_turn", [{"type": "text", "text": step}]
        return "tool_use", [{"type": "tool_use", "id": f"c{len(self.requests)}_{i}", "name": n, "input": a} for i, (n, a) in enumerate(step)]


def _exchange(tool, args, result, call_id):
    return [
        {"role": "assistant", "content": [{"type": "tool_use", "id": call_id, "name": tool, "input": args}]},
        {"role": "user", "content": [{"type": "tool_result", "tool_use_id": call_id, "content": json.dumps(result)}]},
    ]


class ReleaseGateTests(unittest.TestCase):
    def setUp(self):
        self.ws = Path(self.enterContext(tempfile.TemporaryDirectory()))

    def test_contribution_alignment_flags_missing_ablation_and_baseline(self):
        text = "## Abstract\nWe propose a new estimator.\n## Results\nThe estimator works well on all tasks (Table 1).\n"
        out = release_gate.validate_manuscript_release_gate(self.ws, manuscript_text=text, contributions=[{"type": "new_method", "claim": "estimator"}])
        self.assertEqual(["ablation", "baseline comparison"], out["contributionAlignment"][0]["missingEvidence"])
        self.assertEqual("needs_evidence", out["readiness"])
        good = text + "An ablation removes each term; against the strongest baseline the gain holds (Table 2).\n"
        out2 = release_gate.validate_manuscript_release_gate(self.ws, manuscript_text=good, contributions=[{"type": "new_method"}])
        self.assertEqual([], out2["contributionAlignment"][0]["missingEvidence"])
        self.assertEqual("needs_evidence", out2["readiness"])
        self.assertIn("claim_inventory_missing", [v["code"] for v in out2["violations"]])
        bad = release_gate.validate_manuscript_release_gate(self.ws, manuscript_text=text, contributions=[{"type": "magic"}])
        self.assertIn("unknown_contribution_type", [v["code"] for v in bad["violations"]])

    def test_quantitative_claims_without_locator_are_evidence_gaps(self):
        gaps = release_gate.find_evidence_gaps(
            "Accuracy improves by 12.5% over prior work. Latency drops by 30 ms (Table 2). 误差降低了 3 倍，见图 4。 Results are shown in Fig. 3."
        )
        self.assertEqual(["Accuracy improves by 12.5% over prior work."], gaps)

    def test_repeated_test_split_evaluation_blocks_release(self):
        runner = autoresearch_runner.AutoresearchRunner(self.ws)
        runner.record_trial(trial_id="t0", role="baseline", metric_name="test_accuracy", stdout_text="test_accuracy=0.80")
        out = release_gate.validate_manuscript_release_gate(self.ws, manuscript_text="ok")
        self.assertEqual(1, out["testSetReuse"]["testEvaluations"])
        self.assertFalse(out["passed"])
        self.assertNotIn("test_set_reuse", [v["code"] for v in out["violations"]])
        runner.record_trial(trial_id="t1", role="proposed", metric_name="test_accuracy", stdout_text="test_accuracy=0.84")
        out = release_gate.validate_manuscript_release_gate(self.ws, manuscript_text="ok")
        self.assertEqual(["t0", "t1"], out["testSetReuse"]["trials"])
        self.assertEqual("not_ready", out["readiness"])
        self.assertIn("test_set_reuse", [v["code"] for v in out["violations"]])

    def test_validation_metrics_are_not_counted_as_test_evaluations(self):
        runner = autoresearch_runner.AutoresearchRunner(self.ws)
        runner.record_trial(trial_id="v0", role="baseline", metric_name="latest_val_acc", stdout_text="latest_val_acc=0.5")
        runner.record_trial(trial_id="v1", role="proposed", metric_name="latest_val_acc", stdout_text="latest_val_acc=0.6")
        self.assertEqual(0, release_gate.audit_test_set_reuse(self.ws)["testEvaluations"])

    def test_pack_handler_passes_contributions(self):
        ctx = agent_tools.ToolContext(project_path=self.ws, chat_id="", job_id="1")
        out = json.loads(agent_tools.execute_tool(ctx, "sciauto_release_gate", {"manuscript_text": "x", "contributions": [{"type": "theory"}]}))
        self.assertEqual(["stated assumptions and proof"], out["contributionAlignment"][0]["missingEvidence"])


class PolishEvidenceGateTests(unittest.TestCase):
    def setUp(self):
        self.ctx = agent_tools.ToolContext(project_path=Path(self.enterContext(tempfile.TemporaryDirectory())), chat_id="", job_id="1")

    def test_rewrite_refuses_to_polish_over_evidence_gaps_until_acknowledged(self):
        text = "It is worth noting that our method improves accuracy by 12.5% over prior work."
        blocked = academic_deliverables._tool_humanize_prose(self.ctx, {"text": text})
        self.assertFalse(blocked["ok"])
        self.assertEqual("EVIDENCE_GAPS_BEFORE_POLISH", blocked["code"])
        self.assertEqual([text], blocked["evidenceGaps"])
        allowed = academic_deliverables._tool_humanize_prose(self.ctx, {"text": text, "acknowledge_evidence_gaps": True})
        self.assertNotEqual(False, allowed.get("ok"))
        self.assertIn("12.5%", allowed["revisedText"])
        cited = academic_deliverables._tool_humanize_prose(self.ctx, {"text": text.replace("work.", "work [4].")})
        self.assertNotEqual(False, cited.get("ok"))


class SessionLeakCleanerTests(unittest.TestCase):
    def test_rewrites_fact_bearing_sentences_and_removes_narration(self):
        src = (
            "# SPDX-License-Identifier: MIT. As we discussed earlier, keep this header.\n"
            "As we discussed in the previous session, the learning rate must stay at 1e-4. Let me now update the script.\n"
            "根据上次讨论，学习率固定为 0.001。接下来我将修改脚本。\n"
            "Use `As we discussed, x` literally.\n"
            "[INTERNAL PLAN] draft\n"
        )
        out = academic_closures.clean_cot_leakage(None, text=src)
        cleaned = out["cleanedText"]
        self.assertIn("# SPDX-License-Identifier: MIT. As we discussed earlier, keep this header.", cleaned)
        self.assertIn("The learning rate must stay at 1e-4.", cleaned)
        self.assertNotIn("Let me now update", cleaned)
        self.assertIn("学习率固定为 0.001。", cleaned)
        self.assertNotIn("根据上次讨论", cleaned)
        self.assertNotIn("接下来我将", cleaned)
        self.assertIn("`As we discussed, x`", cleaned)
        self.assertEqual(2, out["rewrittenCount"])
        self.assertEqual(2, len(out["removedSentences"]))
        self.assertIn("-As we discussed in the previous session", out["diffPreview"])


class NeighbourMatrixTests(unittest.TestCase):
    IDEA = {"mechanisms": ["contrastive pretraining", "graph attention"], "task": "protein function prediction", "assumptions": ["labels are noisy"]}
    NEIGHBOURS = [
        {"title": "Contrastive pretraining for protein sequences", "abstract": "Self-supervised representations."},
        {"title": "Graph attention networks for protein function prediction", "methodText": "We apply graph attention over residue contact maps.", "doi": "10.1/x"},
    ]

    def test_stitching_and_unverified_neighbours(self):
        out = neighbour_matrix.build_neighbour_matrix(self.IDEA, self.NEIGHBOURS)
        self.assertTrue(out["stitchingRisk"])
        self.assertEqual(2, out["unverifiedCount"])
        self.assertEqual("neighbour_unverified", out["matrix"][0]["verification"])
        self.assertTrue(out["matrix"][1]["task"])
        self.assertEqual([], out["uncoveredMechanisms"])

    def test_interaction_rationale_suppresses_stitching(self):
        idea = {**self.IDEA, "interaction": "An ablation shows the attention weights couple to contrastive negatives."}
        out = neighbour_matrix.build_neighbour_matrix(idea, self.NEIGHBOURS)
        self.assertFalse(out["stitchingRisk"])

    def test_requires_mechanism_and_task(self):
        with self.assertRaises(ValueError):
            neighbour_matrix.build_neighbour_matrix({"mechanisms": [], "task": ""}, [])


class ScreeningFunnelTests(unittest.TestCase):
    RIS = "\n".join(
        [
            "TY  - JOUR", "TI  - Deep learning for sepsis prediction", "AB  - deep learning sepsis cohort", "DO  - 10.1000/a", "ER  - ",
            "TY  - JOUR", "TI  - Sepsis deep learning preprint", "AB  - deep learning sepsis", "DO  - 10.48550/arXiv.2501.1", "ER  - ",
            "TY  - JOUR", "TI  - Sepsis deep learning in mice", "AB  - deep learning sepsis animal study", "DO  - 10.1000/c", "ER  - ",
            "TY  - JOUR", "TI  - Heart failure registry", "AB  - registry", "DO  - 10.1000/d", "ER  - ",
        ]
    )

    def test_three_stage_funnel_with_reasons_and_preprints(self):
        out = sr_screener.run_systematic_screening(
            ris_or_csv_text=self.RIS,
            inclusion_keywords=["deep learning", "sepsis"],
            exclusion_keywords=["animal"],
            fulltext_by_doi={"10.1000/a": "Retrospective adult cohort.", "10.48550/arxiv.2501.1": "Simulated data only."},
            fulltext_exclusion_keywords=["simulated"],
        )
        p = out["prisma2020"]
        self.assertEqual((4, 2, 2, 1, 1), (p["screened"], p["excluded"], p["fullTextAssessed"], p["fullTextExcluded"], p["included"]))
        self.assertEqual(1, out["preprints"])
        self.assertEqual({"exclusion keyword: animal": 1, "no inclusion criterion matched": 1, "full-text exclusion: simulated": 1}, out["exclusionReasons"])

    def test_missing_full_text_is_awaiting_not_included(self):
        out = sr_screener.run_systematic_screening(ris_or_csv_text=self.RIS, inclusion_keywords=["deep learning", "sepsis"], exclusion_keywords=["animal"], fulltext_by_doi={})
        self.assertEqual(0, out["prisma2020"]["included"])
        self.assertEqual(2, out["prisma2020"]["awaitingFullText"])

    def test_pack_handler_passes_fulltext_arguments(self):
        ctx = agent_tools.ToolContext(project_path=Path(self.enterContext(tempfile.TemporaryDirectory())), chat_id="", job_id="1")
        out = json.loads(
            agent_tools.execute_tool(
                ctx,
                "sciauto_sr_screen",
                {"ris_or_csv_text": self.RIS, "inclusion_keywords": ["deep learning", "sepsis"], "fulltext_by_doi": {"10.1000/a": "x"}},
            )
        )
        self.assertEqual(1, out["prisma2020"]["fullTextAssessed"])


class TrajectorySliceTests(unittest.TestCase):
    def test_legacy_edit_cannot_recover_decision_from_current_files(self):
        ws = Path(self.enterContext(tempfile.TemporaryDirectory()))
        (ws / "calc.py").write_text("def area(r):\n    return 3.14159 * r * r\n", encoding="utf-8")
        ep = {"tool": "sciauto_edit_file", "fixedArgs": {"path": "calc.py", "target": "return 3.14 * r", "replacement": "return 3.14159 * r"}}
        cut = trajectory_bench.slice_episode_files(ws, ep)
        self.assertFalse(cut["ok"])
        self.assertFalse(trajectory_bench.slice_episode_files(ws, {"tool": "sciauto_read_file", "fixedArgs": {}})["ok"])


class LiveIntegrityTests(unittest.TestCase):
    """Runs through Library + turns.configure + research_turn.run + commit_queue.deliver (scripted model only)."""

    def setUp(self):
        with toolpack_router._PACK_LOCK:
            toolpack_router._SESSION_STICKY_PACKS.clear()
            toolpack_router._SESSION_PACK_TTL.clear()
            toolpack_router._SESSION_PACK_BASE_TTL.clear()
            toolpack_router._SESSION_LAST_TOUCH_TS.clear()
        tmp = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.lib = Library(tmp / "lib", [])
        entry = self.lib.create("R22S4")
        self.pid, self.ws = entry["id"], Path(entry["workdir"])
        cat = models.Catalogue(None, (1, 1), (MODEL,))
        self.lib.manager = SimpleNamespace(catalogue=lambda _ep: cat)

    def _run(self, project, lease, jobs, prompt, job_id, rounds):
        chat = jobs.new_chat(lease, MODEL)
        with project.transaction(write=True) as db:
            db.execute(
                "INSERT INTO jobs(id,chat,actor,generation,model,label,status,owner_pid,owner_birth) VALUES(?,?,?,?,?,?,'sent',0,0)",
                (job_id, chat, lease.sid, lease.generation, MODEL.id, MODEL.display_name),
            )
            db.execute("CREATE TABLE IF NOT EXISTS conversation_turns(job TEXT PRIMARY KEY, draft TEXT, blocks TEXT, result TEXT, finished INTEGER)")
            db.execute("INSERT INTO conversation_turns VALUES(?, ?, '[]', '[]', 1)", (job_id, prompt))
        agent_tools._TASK_BINDINGS[job_id] = {"project_path": self.ws, "chat_id": chat, "lease": lease, "prompt": prompt}
        self.addCleanup(agent_tools._TASK_BINDINGS.pop, job_id, None)
        opts = {"effort": "default", "mode": "research", "chatId": chat, "projectId": self.pid, "workspacePath": str(self.ws)}
        body = turns.configure({"model": MODEL.id, "messages": [{"role": "user", "content": prompt}], "max_tokens": 8192}, opts)
        script = ScriptedModel(rounds)
        task = SimpleNamespace(id=job_id, chat=chat, lease=lease, project_path=self.ws, model=SimpleNamespace(id=MODEL.id, window_label="1M"), turn={"options": opts, "files": []})
        reply = research_turn.run(task, body, script, guard=lambda: None)
        with project.transaction(write=True) as db:
            commit_queue.deliver(db, job_id, prompt, reply, "R22S4")
        return reply, script

    def test_dual_view_low_confidence_trips_live_circuit_breaker(self):
        views = [{"label": "model A", "diagnosis": "data leak", "confidence": 0.4}, {"label": "model B", "diagnosis": "seed variance", "confidence": 0.5}]
        with self.lib.selected(self.pid) as (project, lease, jobs):
            reply, script = self._run(
                project, lease, jobs, "这个结果为什么复现不了，帮我诊断", "a" * 32,
                [[("sciauto_activate_toolpack", {"packs": ["integrity_review"]})], [("sciauto_dual_view_diagnosis", {"views": views})], "不应到达"],
            )
        self.assertEqual(2, len(script.requests))
        self.assertIsNotNone(reply.circuit_breaker)
        self.assertTrue(reply.circuit_breaker["lowDualConfidence"])
        self.assertEqual([0.4, 0.5], reply.dual_confidence_scores)
        self.assertIn("60%", reply.final[0]["text"])

    def test_stored_turns_feed_mining_disclosure_and_diagnosis(self):
        (self.ws / "data").mkdir()
        (self.ws / "data" / "raw_v2.csv").write_text("x,y\n1,2\n", encoding="utf-8")
        with self.lib.selected(self.pid) as (project, lease, jobs):
            self._run(
                project, lease, jobs, "定稿前检查并读取数据", "b" * 32,
                [
                    [("sciauto_release_gate", {"manuscript_text": "## Abstract\nfine\n"})],
                    [("sciauto_read_file", {"path": "data/raw.csv"})],
                    [("sciauto_read_file", {"path": "data/raw_v2.csv"})],
                    "完成",
                ],
            )
        ctx = agent_tools.ToolContext(project_path=self.ws, chat_id="", job_id="1")
        mined = json.loads(agent_tools.execute_tool(ctx, "sciauto_trajectory_bench", {"action": "mine"}))
        self.assertEqual(0, mined["count"])  # Legacy exchanges have no scoped decision snapshot.
        export = json.loads(agent_tools.execute_tool(ctx, "sciauto_trajectory_bench", {"action": "export", "episode": 0, "case_id": "c1", "verifier_code": "pass"}))
        self.assertFalse(export["ok"])
        self.assertIn("决策记录", export["error"])

        disclosure = json.loads(agent_tools.execute_tool(ctx, "sciauto_ai_disclosure", {"human_verified": True}))
        self.assertIn("manuscript checks", disclosure["evidence"])
        self.assertIn("checked by the authors", disclosure["statementEn"])
        self.assertEqual(2, disclosure["toolCallCounts"]["sciauto_read_file"])

        diag = json.loads(agent_tools.execute_tool(ctx, "sciauto_diagnose_session", {}))
        self.assertEqual("recent turns", diag["source"])
        self.assertEqual(1, diag["failures"])
        self.assertTrue(diag["healthy"])

    def test_diagnosis_of_current_turn_finds_repeats_and_failure_streak(self):
        fail = {"ok": False, "error": "file 12 not found"}
        reply = SimpleNamespace(exchanges=[_exchange("sciauto_read_file", {"path": "a.csv"}, fail, f"x{i}") for i in range(3)])
        ctx = agent_tools.ToolContext(project_path=self.ws, chat_id="", job_id="1")
        ctx.reply = reply
        diag = json.loads(agent_tools.execute_tool(ctx, "sciauto_diagnose_session", {}))
        self.assertEqual("current turn", diag["source"])
        self.assertEqual(3, diag["longestFailureStreak"])
        self.assertFalse(diag["healthy"])
        self.assertEqual(3, len(diag["findings"]))

    def test_teach_locates_definition_and_references(self):
        (self.ws / "lib.py").write_text('def fit_curve(x):\n    """Least-squares fit."""\n    return x\n', encoding="utf-8")
        (self.ws / "main.py").write_text("from lib import fit_curve\nprint(fit_curve(3))\n", encoding="utf-8")
        ctx = agent_tools.ToolContext(project_path=self.ws, chat_id="", job_id="1")
        out = json.loads(agent_tools.execute_tool(ctx, "sciauto_teach", {"symbol": "fit_curve"}))
        self.assertEqual([{"path": "lib.py", "line": 1, "kind": "FunctionDef", "doc": "Least-squares fit."}], out["definitions"])
        self.assertEqual({"main.py"}, {r["path"] for r in out["references"]})
        self.assertIn("error", json.loads(agent_tools.execute_tool(ctx, "sciauto_teach", {"symbol": "x; rm -rf /"})))


if __name__ == "__main__":
    unittest.main()
