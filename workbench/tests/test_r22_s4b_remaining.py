"""R22 Stage 4b: tests for the remaining approved Stage 4 mechanisms.

Covers:
1. Subagent `data_access_level` (`none` / `metadata` / `full`) mechanical enforcement.
2. Anthropic review: line-interval overlap clustering in `build_consensus_matrix`, false-positive arbiter
   (`arbitrate_review_findings`), incremental `previous_versions` skip, and `.sciauto/review_eval_cases.jsonl`.
3. Office-hours privacy gate in `sciauto_literature_search` + plan-mode final answer structure check (`plan_structure`).
4. TokenEconomizer `k=3` cross-session recurring failure promotion & contradiction withdrawal.
5. `@poteto` `audit_agents_md_ratchet_retirement` lint hints.
6. PDF1 `translate_arxiv_tex_source(..., compile_pdf=True)` explicit error when unreachable & PDF save when typesetter succeeds.
7. Memory `fts5_bm25_rank` + `denseBackend` + post-turn non-blocking `Dreaming` consolidation.
8. `dsh-context` per-round timeline, context events, and parent+child family rollup in `telemetry`.
9. `AsyncJobBus` (`async_jobs` + `sciauto_async_job`): instant receipt, persisted status, completion wakeup, failure handling.
10. `plan_submission_schedule` topological critical path over `tasks`.
"""
from __future__ import annotations

import base64
import json
from pathlib import Path
import sys
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[2]
for _p in (str(ROOT), str(ROOT / "frontend")):
    if _p not in sys.path:
        sys.path.insert(0, _p)

from sciauto.catalog import PublishedModel  # noqa: E402
from tools import lint_sciauto_arch  # noqa: E402
from workbench import (  # noqa: E402
    academic_closures,
    agent_tools,
    experience_evolver,
    memory_dreamer,
    memory_fabric,
    models,
    parallel_subagents,
    plan_structure,
    research_contracts,
    research_turn,
    telemetry,
)
from workbench.mcp_providers import arxiv_tex_translator  # noqa: E402
from workbench.services import async_jobs  # noqa: E402

MODEL = PublishedModel("agy-gemini--gemini-4-hydrogen-high", "Gemini 4 Hydrogen High")
REVIEW_MODEL = PublishedModel("agy-gemini--gemini-4-carbon-high", "Gemini 4 Carbon High")
CAT = models.Catalogue(None, (1, 1), (MODEL, REVIEW_MODEL))


class SubagentDataAccessLevelTests(unittest.TestCase):
    def setUp(self):
        self.ws = Path(self.enterContext(tempfile.TemporaryDirectory()))
        (self.ws / "secret.csv").write_text("patient_id,score\n42,0.99\n", encoding="utf-8")

    def test_none_blocks_list_and_read_while_metadata_allows_list_only(self):
        ro_none = parallel_subagents.ReadOnlySubagentContext(
            project_path=self.ws, chat_id="c", job_id="j", data_access_level="none"
        )
        rej1, out1 = parallel_subagents._execute_readonly_call(ro_none, {"name": "sciauto_list_files", "input": {}})
        self.assertTrue(rej1)
        self.assertIn("none", out1)

        ro_meta = parallel_subagents.ReadOnlySubagentContext(
            project_path=self.ws, chat_id="c", job_id="j", data_access_level="metadata"
        )
        rej2, out2 = parallel_subagents._execute_readonly_call(ro_meta, {"name": "sciauto_list_files", "input": {}})
        self.assertFalse(rej2)
        self.assertIn("secret.csv", out2)

        rej3, out3 = parallel_subagents._execute_readonly_call(ro_meta, {"name": "sciauto_read_file", "input": {"path": "secret.csv"}})
        self.assertTrue(rej3)
        self.assertIn("metadata", out3)

    def test_run_single_subagent_enforces_level_and_rejects_review_inputs_under_metadata(self):
        calls_seen = []

        def fake_req(body):
            calls_seen.append(body)
            if len(calls_seen) == 1:
                return "tool_use", [{"type": "tool_use", "id": "t1", "name": "sciauto_read_file", "input": {"path": "secret.csv"}}]
            return "end_turn", [{"type": "text", "text": "Only metadata inspected @turn:abcdef1234567890"}]

        ctx = agent_tools.ToolContext(
            project_path=self.ws, chat_id="chat_parent", job_id="job_1",
            model_id=MODEL.id, catalogue=CAT, request_fn=fake_req,
        )
        with self.assertRaises(ValueError):
            parallel_subagents.run_single_subagent(
                ctx,
                {
                    "role": "methods-checker",
                    "objective": "check",
                    "justification_category": "spec_verification",
                    "data_access_level": "metadata",
                    "review_inputs": [{"path": "secret.csv", "sha": "abc"}],
                },
            )

        _del, res = parallel_subagents.run_single_subagent(
            ctx,
            {
                "role": "methods-checker",
                "objective": "check directory shape only",
                "justification_category": "spec_verification",
                "data_access_level": "metadata",
            },
        )
        self.assertEqual("metadata", res["dataAccessLevel"])
        self.assertEqual(1, res["rejectedWriteAttempts"])
        offered_names = {t["name"] for t in (calls_seen[0].get("tools") or ())}
        self.assertNotIn("sciauto_read_file", offered_names)
        self.assertIn("sciauto_list_files", offered_names)


class ReviewConsensusArbiterIncrementalTests(unittest.TestCase):
    def setUp(self):
        self.ws = Path(self.enterContext(tempfile.TemporaryDirectory()))
        lines = [f"line {i}: baseline p = 0.01 on split A" for i in range(1, 31)]
        (self.ws / "paper.md").write_text("\n".join(lines) + "\n", encoding="utf-8")

    def test_interval_overlap_clusters_nearby_line_locators(self):
        op_a = json.dumps(
            {"topic": "missing multiple-comparison correction", "evidence": "paper.md", "stance": "oppose", "statement": "Needs Holm-Bonferroni", "locator": "L10-L20"}
        )
        op_b = json.dumps(
            {"topic": "missing multiple-comparison correction", "evidence": "paper.md", "stance": "oppose", "statement": "Raw p-values inflate FPR", "locator": "L15-L18"}
        )
        op_far = json.dumps(
            {"topic": "missing multiple-comparison correction", "evidence": "paper.md", "stance": "oppose", "statement": "Unrelated section", "locator": "L28-L30"}
        )
        matrix = parallel_subagents.build_consensus_matrix(
            [
                {"childId": "c1", "role": "stats-1", "summary": op_a + "\n" + op_far, "inputVersions": {"paper.md": "sha1"}},
                {"childId": "c2", "role": "stats-2", "summary": op_b, "inputVersions": {"paper.md": "sha1"}},
            ]
        )
        self.assertEqual(1, len(matrix["agreements"]))
        self.assertEqual("L10-L20", matrix["agreements"][0]["locator"])
        self.assertEqual(1, len(matrix["uniqueFindings"]))

    def test_false_positive_arbiter_and_incremental_skip_and_eval_cases(self):
        valid_op = json.dumps(
            {
                "topic": "p-value check",
                "evidence": "paper.md",
                "stance": "oppose",
                "statement": "Needs CI",
                "locator": "L2-L4",
                "quote": "line 2: baseline p = 0.01",
            }
        )
        hallucinated_quote = json.dumps(
            {
                "topic": "fabricated quote",
                "evidence": "paper.md",
                "stance": "oppose",
                "statement": "Hallucinated",
                "locator": "L2",
                "quote": "THIS SENTENCE DOES NOT EXIST IN PAPER",
            }
        )
        out_of_bounds = json.dumps(
            {
                "topic": "bad line",
                "evidence": "paper.md",
                "stance": "oppose",
                "statement": "Past EOF",
                "locator": "L999",
            }
        )

        def fake_sub(body):
            return "end_turn", [{"type": "text", "text": "\n".join(["Reviewed paper.md:L2.", valid_op, hallucinated_quote, out_of_bounds])}]

        ctx = agent_tools.ToolContext(
            project_path=self.ws, chat_id="c1", job_id="j1",
            model_id=MODEL.id, catalogue=CAT, request_fn=fake_sub,
        )
        res = research_contracts._tool_specialist_review(
            ctx,
            {"specialists": ["research-methods", "research-reproducibility"], "paths": ["paper.md"], "target_summary": "audit stats"},
        )
        self.assertTrue(res["ok"])
        arb = res["results"][0]["arbiter"]
        self.assertEqual(3, arb["checked"])
        self.assertEqual(2, len(arb["rejected"]))
        self.assertEqual(1, len(res["consensusMatrix"]["agreements"]))
        self.assertEqual("p-value check", res["consensusMatrix"]["agreements"][0]["topic"])

        eval_log = self.ws / ".sciauto" / "review_eval_cases.jsonl"
        self.assertTrue(eval_log.is_file())
        logged = json.loads(eval_log.read_text(encoding="utf-8").splitlines()[-1])
        self.assertEqual(2, len(logged["cases"][0]["rejected"]))

        # Incremental review: passing matching previous_versions skips unchanged files without calling model
        called_again = []
        ctx2 = agent_tools.ToolContext(
            project_path=self.ws, chat_id="c1", job_id="j2",
            model_id=MODEL.id, catalogue=CAT,
            request_fn=lambda b: called_again.append(b) or ("end_turn", []),
        )
        inc = research_contracts._tool_specialist_review(
            ctx2,
            {
                "specialists": res["specialistIds"],
                "paths": ["paper.md"],
                "previous_versions": res["inputVersions"],
                "target_summary": "round 2",
            },
        )
        self.assertEqual("unchanged", inc["status"])
        self.assertEqual(["paper.md"], inc["skippedUnchanged"])
        self.assertEqual([], called_again)


class OfficeHoursPrivacyAndPlanStructureTests(unittest.TestCase):
    def test_literature_search_scrubs_private_tokens_and_rejects_purely_private_query(self):
        ws = Path(self.enterContext(tempfile.TemporaryDirectory()))
        ctx = agent_tools.ToolContext(project_path=ws, chat_id="c", job_id="j", plan_mode=True)
        seen_urls = []

        def fake_http(url, **_kw):
            seen_urls.append(url)
            return {"message": {"items": [{"DOI": "10.1000/x", "title": ["Graph neural networks"], "author": [], "published": {"date-parts": [[2024]]}}]}}

        with patch.object(agent_tools, "_http_get_json", side_effect=fake_http), patch.object(agent_tools, "_search_arxiv", return_value=[]):
            out = agent_tools._tool_literature_search(
                ctx, {"query": "graph neural networks E:\\secret\\run.csv 0123456789abcdef0123 94.3821%"}
            )
        self.assertTrue(out["privacyGeneralized"])
        self.assertEqual("graph neural networks", out["query"])
        self.assertTrue(all("secret" not in u and "94.3821" not in u and "0123456789abcdef" not in u for u in seen_urls))

        with self.assertRaises(ValueError):
            agent_tools._tool_literature_search(ctx, {"query": "E:\\secret\\only_path.csv 99.1234%"})

    def test_plan_mode_turn_appends_missing_structure_note_until_complete(self):
        ws = Path(self.enterContext(tempfile.TemporaryDirectory()))
        incomplete_task = SimpleNamespace(
            id="p1",
            chat="c1",
            project_path=ws,
            model=SimpleNamespace(id="agy-gemini--gemini-4-hydrogen-high", window_label="1M"),
            turn={"planMode": True, "options": {"mode": "plan"}, "files": []},
        )
        rep1 = research_turn.run(
            incomplete_task,
            {"model": "agy-gemini--gemini-4-hydrogen-high", "messages": [{"role": "user", "content": "plan"}]},
            lambda _b: ("end_turn", [{"type": "text", "text": "直接改模型结构重跑。"}]),
            guard=lambda: None,
        )
        self.assertFalse(rep1.plan_structure["complete"])
        self.assertEqual(3, len(rep1.plan_structure["missing"]))
        self.assertIn("[计划结构检查]", rep1.final[-1]["text"])

        good_plan = (
            "前提假设：噪声服从独立同分布。\n"
            "方案 A：加权最小二乘；方案 B：Huber 稳健回归。\n"
            "止损条件：若验证集误差连续两轮恶化超过 5%，则停止该路线。"
        )
        rep2 = research_turn.run(
            incomplete_task,
            {"model": "agy-gemini--gemini-4-hydrogen-high", "messages": [{"role": "user", "content": "plan"}]},
            lambda _b: ("end_turn", [{"type": "text", "text": good_plan}]),
            guard=lambda: None,
        )
        self.assertTrue(rep2.plan_structure["complete"])
        self.assertEqual(1, len(rep2.final))
        self.assertTrue(plan_structure.check_plan_structure(good_plan)["complete"])


class TokenEconomizerAndLintRatchetTests(unittest.TestCase):
    def test_three_session_window_promotes_recurring_failure_and_contradictions_withdraw_it(self):
        ws = Path(self.enterContext(tempfile.TemporaryDirectory()))
        store = experience_evolver.RepoMicroSkillStore(ws)
        fail_step = [{"tool": "sciauto_run_python", "args": {"code": "1"}, "result": {"ok": False, "error": "CUDA error 2 on /tmp/a.py"}, "is_error": True}]
        ok_step = [{"tool": "sciauto_run_python", "args": {"code": "1"}, "result": {"ok": True}, "is_error": False}]

        store.observe_turn_trajectory(job_id="j1", exchanges=fail_step, session_id="sess_1")
        store.observe_turn_trajectory(job_id="j2", exchanges=ok_step, session_id="sess_2")
        self.assertEqual([], store.list_candidates())
        store.observe_turn_trajectory(job_id="j3", exchanges=fail_step, session_id="sess_3")
        cands = store.list_candidates()
        self.assertEqual(1, len(cands))
        self.assertEqual("recurring_failure", cands[0]["origin"])
        self.assertEqual(["sess_1", "sess_3"], cands[0]["sessions"])

        # Two later sessions succeed on sciauto_run_python without hitting that error -> candidate withdrawn
        store.observe_turn_trajectory(job_id="j4", exchanges=ok_step, session_id="sess_4")
        self.assertEqual(1, len(store.list_candidates()))
        store.observe_turn_trajectory(job_id="j5", exchanges=ok_step, session_id="sess_5")
        self.assertEqual([], store.list_candidates())

    def test_agents_md_ratchet_retirement_hints(self):
        sample = (
            "# Project Rules\n"
            "- L0 sciauto must not import workbench (strict unidirectional layering).\n"
            "- Never use `sleep infinity` in docker-compose.yml.\n"
            "- Write clear commit messages explaining scientific hypotheses.\n"
        )
        hints = lint_sciauto_arch.audit_agents_md_ratchet_retirement(sample)
        rules = [h["enforcedByRule"] for h in hints]
        self.assertEqual(["unidirectional_layer_violation", "no_compose_sleep_placeholder"], rules)


class TranslatorCompileMemoryTelemetryAsyncCriticalPathTests(unittest.TestCase):
    def test_arxiv_translator_compile_pdf_explicit_error_and_success(self):
        ws = Path(self.enterContext(tempfile.TemporaryDirectory()))
        (ws / "main.tex").write_text("\\documentclass{article}\n\\begin{document}\nHello $x=1$.\n\\end{document}\n", encoding="utf-8")
        with patch("workbench.container_rpc.can_use_project_sandbox", return_value=False):
            r_err = arxiv_tex_translator.translate_arxiv_tex_source(ws, tex_path="main.tex", compile_pdf=True)
        self.assertTrue(r_err["ok"])
        self.assertFalse(r_err["compile"]["ok"])
        self.assertIn("sciauto-typesetter", r_err["compile"]["error"])

        fake_pdf = base64.b64encode(b"%PDF-1.4 fake compiled pdf").decode("ascii")
        with (
            patch("workbench.container_rpc.can_use_project_sandbox", return_value=True),
            patch("workbench.container_rpc.try_project_sandbox_exec", return_value={"ok": True, "pdfBase64": fake_pdf}),
        ):
            r_ok = arxiv_tex_translator.translate_arxiv_tex_source(ws, tex_path="main.tex", compile_pdf=True)
        self.assertTrue(r_ok["compile"]["ok"])
        self.assertEqual("main_zh.pdf", r_ok["compile"]["pdfPath"])
        self.assertTrue((ws / "main_zh.pdf").read_bytes().startswith(b"%PDF-1.4"))
        self.assertIn("\\IfFileExists{ctex.sty}", r_ok["translatedTex"])
        self.assertIn("\\IfFileExists{fontspec.sty}", r_ok["translatedTex"])
        self.assertIn("WenQuanYi Micro Hei", r_ok["translatedTex"])

    def test_memory_backends_and_post_turn_dream_schedule(self):
        ws = Path(self.enterContext(tempfile.TemporaryDirectory()))
        (ws / "note.txt").write_text("alpha=0.5\n", encoding="utf-8")
        fab = memory_fabric.MemoryFabric(ws)
        fab.propose_memory(
            claim_type="verified_observation",
            title="温度漂移校准规律",
            body="温度每升高 5K 漂移 0.2 nm。",
            provenance={"file_line": "note.txt:L1"},
            created_by="user",
            auto_approve=True,
        )
        hits = fab.search("温度漂移")
        self.assertEqual("fts5_bm25_rank", hits[0]["lexicalBackend"])
        self.assertIn(hits[0]["denseBackend"], ("trigram", "onnx"))

        t = memory_dreamer.schedule_post_turn_dream(ws, min_interval_sec=0.0)
        self.assertIsNotNone(t)
        t.join(timeout=5.0)
        obs_file = ws / ".sciauto" / "memory" / "observations.json"
        self.assertTrue(obs_file.is_file())
        obs = json.loads(obs_file.read_text(encoding="utf-8"))
        self.assertEqual("verified_observation", obs["observations"][0]["claimType"])

    def test_telemetry_timeline_events_and_family_rollup(self):
        telemetry.reset_all()
        self.addCleanup(telemetry.reset_all)
        telemetry.record_turn_telemetry(
            "chat_main", "job_1", model="agy-gemini--gemini-4-hydrogen-high",
            usage={"input_tokens": 1200, "output_tokens": 300, "cache_read_input_tokens": 900},
        )
        telemetry.record_context_event("chat_main", "skill_loaded", "mve-design")
        telemetry.record_context_event("chat_main", "output_spilled", "sciauto_activate_skill: 42000 chars")
        telemetry.register_child_chat("chat_main", "child_sub_1")
        telemetry.record_turn_telemetry(
            "child_sub_1", "job_1", model="agy-gemini--gemini-4-hydrogen-high",
            usage={"input_tokens": 400, "output_tokens": 100, "estimated": True},
        )
        snap = telemetry.context_efficiency_snapshot("chat_main")
        self.assertEqual(1, len(snap["chatTimeline"]))
        self.assertEqual(900, snap["chatTimeline"][0]["cacheReadTokens"])
        self.assertEqual(2, len(snap["events"]))
        self.assertEqual(1500, snap["family"]["parentTokens"])
        self.assertEqual(2000, snap["family"]["familyTotalTokens"])
        self.assertTrue(snap["family"]["children"][0]["usageEstimated"])

    def test_async_job_bus_submit_wakeup_and_failure(self):
        ws = Path(self.enterContext(tempfile.TemporaryDirectory()))
        woken = []
        async_jobs.register_runner("unit_echo", lambda root, a: {"echo": a.get("msg"), "rootExists": root.is_dir()})
        async_jobs.register_runner("unit_boom", lambda _root, _a: (_ for _ in ()).throw(RuntimeError("boom")))
        async_jobs.register_wakeup_listener(lambda root, w: woken.append((root, w)))
        self.addCleanup(lambda: async_jobs._LISTENERS.clear())

        ctx = agent_tools.ToolContext(project_path=ws, chat_id="c", job_id="j")
        receipt = json.loads(
            agent_tools.execute_tool(ctx, "sciauto_async_job", {"action": "submit", "kind": "unit_echo", "job_args": {"msg": "ok"}})
        )
        self.assertTrue(receipt["ok"])
        done = async_jobs.wait_for_job(ws, receipt["jobId"], timeout=5.0)
        self.assertEqual("succeeded", done["status"])
        self.assertEqual("ok", done["result"]["echo"])
        self.assertEqual(1, len(woken))

        wake = json.loads(agent_tools.execute_tool(ctx, "sciauto_async_job", {"action": "wakeups"}))
        self.assertEqual(1, wake["count"])
        self.assertEqual(receipt["jobId"], wake["wakeups"][0]["jobId"])
        # Consumed once -> empty on second read
        self.assertEqual(0, json.loads(agent_tools.execute_tool(ctx, "sciauto_async_job", {"action": "wakeups"}))["count"])

        bad = async_jobs.submit(ws, "unit_boom", {})
        bad_done = async_jobs.wait_for_job(ws, bad["jobId"], timeout=5.0)
        self.assertEqual("failed", bad_done["status"])
        self.assertIn("RuntimeError: boom", bad_done["error"])

        # Lock-order stress: 20 rapid tool-dispatched submits while holding workspace guard lock must never AB-BA deadlock
        burst_ids = []
        for i in range(20):
            r_i = json.loads(
                agent_tools.execute_tool(ctx, "sciauto_async_job", {"action": "submit", "kind": "unit_echo", "job_args": {"msg": str(i)}})
            )
            burst_ids.append(r_i["jobId"])
        for jid in burst_ids:
            self.assertEqual("succeeded", async_jobs.wait_for_job(ws, jid, timeout=5.0)["status"])

    def test_submission_planner_critical_path_and_cycle_detection(self):
        out = academic_closures.plan_submission_schedule(
            deadline="2027-06-01",
            gpu_hours=8.0,
            capacity={"default": 16, "aux": 16},
            tasks=[
                {"id": "prep", "hours": 8, "depends_on": []},
                {"id": "baseline", "hours": 16, "depends_on": ["prep"], "resource": "aux"},
                {"id": "ablation", "hours": 40, "depends_on": ["prep"]},
                {"id": "paper_figs", "hours": 8, "depends_on": ["baseline", "ablation"]},
            ],
        )
        self.assertEqual(["prep", "ablation", "paper_figs"], out["criticalPath"]["criticalPath"])
        self.assertEqual(56.0, out["criticalPath"]["criticalPathHours"])
        self.assertEqual(4, out["criticalPath"]["criticalPathDays"])

        with self.assertRaises(ValueError):
            academic_closures.plan_submission_schedule(
                deadline="2027-06-01",
                tasks=[{"id": "a", "hours": 4, "depends_on": ["b"]}, {"id": "b", "hours": 4, "depends_on": ["a"]}],
            )

    def test_verify_doi_bibtex_shorthand_returns_verified_metadata_and_bibtex(self):
        from workbench import research_mcp_server

        def fake_fetch(url, **_kw):
            if "api.crossref.org" in url:
                return {
                    "message": {
                        "DOI": "10.1038/s41586-021-03819-2",
                        "title": ["Highly accurate protein structure prediction with AlphaFold"],
                        "author": [{"given": "John", "family": "Jumper"}],
                        "published": {"date-parts": [[2021]]},
                        "container-title": ["Nature"],
                        "volume": "596",
                        "type": "journal-article",
                    }
                }
            return {}

        out = research_mcp_server.dispatch_research_mcp_tool(
            "verify_doi_bibtex",
            {"doi": "10.1038/s41586-021-03819-2", "expected_title": ""},
            fetch_fn=fake_fetch,
        )
        self.assertTrue(out["ok"])
        self.assertTrue(out["verified"])
        self.assertIn("AlphaFold", out["metadata"]["title"])
        self.assertIn("@article{jumper2021,", out["bibtex"])
        self.assertIn("10.1038/s41586-021-03819-2", out["bibtex"])


if __name__ == "__main__":
    unittest.main()
