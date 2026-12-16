"""R21 Stage 4 TDD Suite: 20-Source MCP, Multi-DB Citation Audit, Autoresearch, Release Gate, Deep Research, CLI Factory & 4-Way Memory."""
from __future__ import annotations

import hashlib
import json
from pathlib import Path
import sys
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))
if str(ROOT / "frontend") not in sys.path:
    sys.path.insert(0, str(ROOT / "frontend"))


class TestR21Stage4ScientificEngines(unittest.TestCase):
    def test_01_twenty_source_mcp_workspace_confinement_ttl_cache_and_arxiv_tex_translator(self):
        from workbench import research_mcp_server

        # 1. 20 supported academic sources
        self.assertGreaterEqual(len(research_mcp_server.SUPPORTED_ACADEMIC_SOURCES), 20)
        for new_src in ("core", "openaire", "hal", "iacr", "chemrxiv", "base"):
            self.assertIn(new_src, research_mcp_server.SUPPORTED_ACADEMIC_SOURCES)

        # 2. Strict workspace confinement blocks path escape when project_path is bound
        with tempfile.TemporaryDirectory() as tmp:
            ws = Path(tmp) / "project"
            ws.mkdir()
            outside = Path(tmp) / "outside_escape"
            res_escape = research_mcp_server.dispatch_research_mcp_tool(
                "paper_fetch_arxiv_tex",
                {"arxiv_id": "2401.12345", "save_dir": str(outside), "project_path": str(ws)},
                fetch_fn=lambda _u, **_kw: b"not_reached",
            )
            self.assertFalse(res_escape["ok"])
            self.assertFalse(outside.exists())

            # 3. TTL cache avoids duplicate upstream hits for identical search query
            hits = [0]

            def fake_fetch(url, raw=False):
                hits[0] += 1
                if "iacr" in url:
                    return {"total": 1, "results": [{"title": "Lattice Zero-Knowledge Proofs", "authors": ["Alice"], "year": 2025, "doi": "10.1007/iacr.2025.1"}]}
                return {"results": [{"title": "OpenAIRE Quantum Sensing", "publication_year": 2025, "doi": "10.5281/zenodo.999"}]}

            r1 = research_mcp_server.dispatch_research_mcp_tool(
                "paper_search",
                {"query": "lattice zk", "sources": ["iacr"], "max_results": 3, "project_path": str(ws)},
                fetch_fn=fake_fetch,
            )
            r2 = research_mcp_server.dispatch_research_mcp_tool(
                "paper_search",
                {"query": "lattice zk", "sources": ["iacr"], "max_results": 3, "project_path": str(ws)},
                fetch_fn=fake_fetch,
            )
            self.assertTrue(r1["ok"])
            self.assertEqual(r1["items"][0]["title"], r2["items"][0]["title"])
            self.assertEqual(hits[0], 1, "MCP TTL cache must serve warm identical queries without re-hitting upstream!")

            # 4. Terminology-locked arXiv LaTeX -> Chinese translation preserves \cite, \ref, \label, and math $...$ verbatim!
            src_tex = (
                "\\section{Introduction}\n"
                "Transformer attention \\cite{vaswani2017} minimizes $\\mathcal{L}(\\theta) = \\sum_{i=1}^N x_i^2$ "
                "in Equation~\\ref{eq:main}\\label{sec:intro}.\n"
            )
            (ws / "ref-papers" / "1706.03762").mkdir(parents=True)
            (ws / "ref-papers" / "1706.03762" / "main.tex").write_text(src_tex, encoding="utf-8")
            tr_res = research_mcp_server.dispatch_research_mcp_tool(
                "paper_translate_arxiv_tex",
                {
                    "tex_path": "ref-papers/1706.03762/main.tex",
                    "glossary": {"Transformer": "Transformer", "attention": "注意力机制"},
                    "project_path": str(ws),
                },
            )
            self.assertTrue(tr_res["ok"])
            self.assertTrue(tr_res["invariantsPreserved"])
            self.assertIn("\\cite{vaswani2017}", tr_res["translatedTex"])
            self.assertIn("$\\mathcal{L}(\\theta) = \\sum_{i=1}^N x_i^2$", tr_res["translatedTex"])
            self.assertIn("\\ref{eq:main}", tr_res["translatedTex"])

    def test_02_multi_db_citation_corroboration_helper_ast_leakage_and_disk_entailment(self):
        from workbench import citation_audit, integrity_gates

        # 1. Citation audit queries >=2 independent databases instead of short-circuiting on 1st hit
        queried_urls: list[str] = []

        def mock_cit_fetch(url):
            queried_urls.append(url)
            if "crossref.org" in url:
                return {
                    "message": {
                        "DOI": "10.1038/s41586-021-03819-2",
                        "title": ["Highly accurate protein structure prediction with AlphaFold"],
                        "author": [{"given": "John", "family": "Jumper"}],
                        "issued": {"date-parts": [[2021]]},
                        "container-title": ["Nature"],
                        "volume": "596",
                        "page": "583-589",
                        "type": "journal-article",
                    }
                }
            return {
                "doi": "https://doi.org/10.1038/s41586-021-03819-2",
                "display_name": "Highly accurate protein structure prediction with AlphaFold",
                "authorships": [{"author": {"display_name": "John Jumper"}}],
                "publication_year": 2021,
                "primary_location": {"source": {"display_name": "Nature"}},
                "biblio": {"volume": "596", "first_page": "583", "last_page": "589"},
                "type": "article",
            }

        ver = citation_audit.verify(
            {
                "doi": "10.1038/s41586-021-03819-2",
                "title": "Highly accurate protein structure prediction with AlphaFold",
                "author": "John Jumper",
                "year": "2021",
                "journal": "Nature",
                "volume": "596",
                "pages": "583-589",
            },
            mock_cit_fetch,
        )
        self.assertGreaterEqual(len(queried_urls), 2)
        self.assertTrue(ver.get("multiSourceCorroborated"))
        self.assertGreaterEqual(len(ver.get("corroboratedSources") or ()), 2)

        # 2. Integrity AST analyzer catches train/test leakage inside helper functions (not just top-level/main)!
        helper_leak_code = (
            "from sklearn.preprocessing import StandardScaler\n"
            "from sklearn.model_selection import train_test_split\n"
            "def run_pipeline(X, y):\n"
            "    X_scaled = StandardScaler().fit_transform(X)\n"
            "    return train_test_split(X_scaled, y, test_size=0.2, random_state=42)\n"
        )
        audit_ast = integrity_gates.audit_seven_failure_modes(code_text=helper_leak_code)
        modes = [f["mode"] for f in audit_ast["findings"]]
        self.assertIn("train_test_split_leakage", modes)

        # 3. On-disk source entailment catches fabricated `source_excerpt` not present in disk artifact!
        with tempfile.TemporaryDirectory() as tmp:
            ws = Path(tmp)
            (ws / "ref-papers").mkdir()
            (ws / "ref-papers" / "smith2024.txt").write_text(
                "Section 3.2: Catalyst yield reached 61.4% at 350 K under N2 flow.\n",
                encoding="utf-8",
            )
            forged = integrity_gates.verify_claim_source_entailment(
                claim="Catalyst yield reached 94.2% at 350 K.",
                citation_key="smith2024",
                source_excerpt="Catalyst yield reached 94.2% at 350 K.",
                locator="Section 3.2",
                workspace=ws,
                source_path="ref-papers/smith2024.txt",
            )
            self.assertEqual(forged["status"], "contradicted_ungrounded_excerpt")
            self.assertFalse(forged["onDiskVerified"])

    def test_03_autoresearch_runner_pilot_judge_and_release_gate(self):
        from workbench import autoresearch_runner, pilot_judge, release_gate

        with tempfile.TemporaryDirectory() as tmp:
            ws = Path(tmp)
            (ws / "model_cfg.py").write_text("LR = 1e-3\n", encoding="utf-8")

            # 1. AutoresearchRunner locks baseline, then auto-reverts workspace edit when proposed trial regresses!
            runner = autoresearch_runner.AutoresearchRunner(ws)
            b_rec = runner.record_trial(
                trial_id="t0_base",
                role="baseline",
                metric_name="val_f1",
                higher_is_better=True,
                stdout_text="EPOCH 5 val_f1=0.8800",
                tracked_paths=["model_cfg.py"],
            )
            self.assertEqual(b_rec["status"], "baseline_locked")

            snap = runner.snapshot_tracked_files(["model_cfg.py"])
            (ws / "model_cfg.py").write_text("LR = 5e-1  # unstable\n", encoding="utf-8")
            reg_rec = runner.evaluate_and_settle_trial(
                trial_id="t1_bad_lr",
                hypothesis="Aggressive LR improves F1",
                metric_name="val_f1",
                higher_is_better=True,
                stdout_text="EPOCH 5 val_f1=0.7100",
                pre_snapshot=snap,
            )
            self.assertEqual(reg_rec["status"], "reverted")
            self.assertEqual((ws / "model_cfg.py").read_text(encoding="utf-8"), "LR = 1e-3\n")
            self.assertTrue((ws / ".sciauto" / "autoresearch.jsonl").is_file())
            self.assertTrue((ws / "CHANGELOG.md").is_file())

            # 2. PilotJudge catches implausibly fast (<0.05s) fake runs and separates Step 5a (<=3) vs Step 5b (<=2)
            fake_pilot = pilot_judge.evaluate_pilot_run(
                failure_kind="none",
                elapsed_sec=0.002,
                expected_min_sec=0.2,
                code_bug_retries=0,
                algo_adjustments=0,
            )
            self.assertFalse(fake_pilot["plausibleWallClock"])
            algo_trip = pilot_judge.evaluate_pilot_run(
                failure_kind="algorithm_underperformance",
                elapsed_sec=4.2,
                expected_min_sec=0.5,
                code_bug_retries=0,
                algo_adjustments=3,
            )
            self.assertTrue(algo_trip["circuitTripped"])
            self.assertEqual(algo_trip["step"], "5b")

            # 3. ReleaseGateValidator blocks simulator-only claims in Abstract & detects stale upstream artifacts
            fig_p = ws / "fig1.svg"
            fig_p.write_text("<svg/>", encoding="utf-8")
            fig_sha = hashlib.sha256(fig_p.read_bytes()).hexdigest()
            ms_tex = "\\begin{abstract}\nOur simulator proves 99.1% clinical survival gain [C1].\n\\end{abstract}\n"
            gate_bad = release_gate.validate_manuscript_release_gate(
                ws,
                manuscript_text=ms_tex,
                claim_inventory=[{"id": "C1", "tier": "simulator", "inAbstract": True, "text": "99.1% clinical survival gain"}],
                figures_manifest=[{"path": "fig1.svg", "sha256": fig_sha}],
            )
            self.assertFalse(gate_bad["passed"])
            self.assertTrue(any("simulator" in v["code"] for v in gate_bad["violations"]))

    def test_04_deep_research_4role_sr_screener_prisma_and_upgraded_closures(self):
        from workbench import academic_closures, concept_mastery, deep_research_pipeline, sr_screener

        with tempfile.TemporaryDirectory() as tmp:
            ws = Path(tmp)
            # 1. 4-Role DeepResearchPipeline deduplicates across tiers, grounds claims, and writes topic-*.md
            raw_papers = [
                {"title": "Sparse MoE Scaling Laws", "doi": "10.48550/arxiv.2401.00001", "year": 2024, "abstract": "Sparse routing reduces FLOPs by 38% at iso-perplexity."},
                {"title": "Sparse MoE Scaling Laws!", "arxivId": "2401.00001", "year": 2024, "abstract": "Duplicate entry."},
                {"title": "Dense Baseline Limits", "doi": "10.1000/dense.2023", "year": 2023, "abstract": "Dense models saturate memory bandwidth above 70B parameters."},
            ]
            dr = deep_research_pipeline.run_deep_research_synthesis(
                ws,
                topic="Sparse MoE Scaling",
                raw_papers=raw_papers,
            )
            self.assertTrue(dr["ok"])
            self.assertEqual(dr["deduplicatedCount"], 2)
            self.assertTrue((ws / dr["topicLedgerPath"]).is_file())
            # The two remaining papers are unrelated, so neither can corroborate the other (R22: no self-verification).
            self.assertEqual(dr["groundingReport"]["corroboratedClaims"], 0)
            self.assertEqual(dr["groundingReport"]["singleSourceClaims"], dr["groundingReport"]["totalClaims"])

            # 2. SystematicReviewScreener parses RIS, runs blinded dual-screening, computes Cohen's kappa & PRISMA 2020
            ris_text = (
                "TY  - JOUR\nTI  - Randomized trial of cryo-EM motion correction\nAB  - Double-blind cryo-EM dose study.\nDO  - 10.1000/a\nER  -\n\n"
                "TY  - JOUR\nTI  - Editorial opinion on microscopy\nAB  - Commentary without data.\nDO  - 10.1000/b\nER  -\n"
            )
            sr = sr_screener.run_systematic_screening(
                ris_or_csv_text=ris_text,
                inclusion_keywords=["cryo-em", "dose", "trial"],
                exclusion_keywords=["editorial", "commentary"],
            )
            self.assertTrue(sr["ok"])
            self.assertIn("cohensKappa", sr)
            self.assertEqual(sr["prisma2020"]["identified"], 2)
            self.assertEqual(sr["prisma2020"]["included"], 1)

            # 3. 9-Dimension Scholar Rubric + 3-Clock AoE Tiered Submission Planner + Pre-committed Concept Mastery
            card = academic_closures.build_paper_card(
                ws,
                title="Adaptive Dose Weighting",
                abstract_or_notes="Unlike prior work, we prove convergence p < 0.01 with 15% gain, open github code seed=42, and analyze thick-specimen failure limits.",
                claims=["prove convergence p < 0.01"],
                evaluation_mode="comprehensive",
            )
            self.assertEqual(len(card["scholarRubric"]["dimensions"]), 9)

            sched = academic_closures.plan_submission_schedule(
                deadline="2027-05-15",
                gpu_hours=32.0,
                team_size=2,
                current_stage="experiments",
            )
            self.assertIn("threeClocks", sched)
            self.assertIn("tierPortfolio", sched)

            mastery = concept_mastery.evaluate_concept_mastery(
                topic="Benjamini-Hochberg FDR",
                reference_facts=["controls expected false discovery proportion", "orders p-values ascending", "p_(k) <= (k/m)*alpha"],
                learner_response="It orders p-values ascending and checks p_(k) <= (k/m)*alpha to control expected false discovery proportion.",
                prior_repetitions=1,
            )
            self.assertTrue(mastery["passed"])
            self.assertGreater(mastery["nextIntervalDays"], 1)

    def test_05_cli_adapter_factory_trajectory_bench_hypothesis_tree_and_4way_memory(self):
        from workbench import cli_adapter_factory, hypothesis_tree, memory_dreamer, memory_fabric, telemetry, trajectory_bench

        with tempfile.TemporaryDirectory() as tmp:
            ws = Path(tmp)
            # 1. CLI-Anything clean-room factory inspects classes/functions/argparse & verifies non-empty output substance
            sample_py = ws / "spectrum_tool.py"
            sample_py.write_text(
                "import argparse\n"
                "class SpectrumAnalyzer:\n"
                "    def normalize_peaks(self, window: int = 5, threshold: float = 0.1) -> dict:\n"
                "        '''Smooth and normalize spectral peaks.'''\n"
                "        return {'window': window, 'threshold': threshold}\n",
                encoding="utf-8",
            )
            wrapped = cli_adapter_factory.build_cli_adapter_bundle(ws, source_path="spectrum_tool.py")
            self.assertTrue(wrapped["ok"])
            self.assertTrue(any("normalize_peaks" in s["name"] for s in wrapped["toolSchemas"]))

            # 2. TrajectoryBench strictly rejects cases where initial ALREADY passes (`verify(initial)==FAIL && verify(oracle)==PASS`)!
            with self.assertRaises(ValueError):
                trajectory_bench.build_verified_trajectory_case(
                    ws,
                    case_id="trivial_already_green",
                    prompt="Fix bug",
                    initial_files={"calc.py": "def add(a, b):\n    return a + b\n"},
                    oracle_files={"calc.py": "def add(a, b):\n    return a + b\n"},
                    verifier_code="import calc\nassert calc.add(2, 3) == 5\n",
                )
            good_case = trajectory_bench.build_verified_trajectory_case(
                ws,
                case_id="real_bug_case",
                prompt="Fix subtraction bug in add()",
                initial_files={"calc.py": "def add(a, b):\n    return a - b\n"},
                oracle_files={"calc.py": "def add(a, b):\n    return a + b\n"},
                verifier_code="import calc\nassert calc.add(2, 3) == 5\n",
            )
            self.assertTrue(good_case["ok"])
            self.assertFalse(good_case["initialPassed"])
            self.assertTrue(good_case["oraclePassed"])
            self.assertTrue((ws / good_case["caseDir"] / "Dockerfile").is_file())

            # 3. 5-State HypothesisThoughtTree cascades `needs_revisit` to child hypotheses when parent is `falsified`!
            tree = hypothesis_tree.HypothesisThoughtTree(ws)
            root_h = tree.add_node(title="H1: Linear calibration holds up to 500K")
            child_h = tree.add_node(title="H1.1: Extrapolate linear slope to 600K", parent_id=root_h["id"])
            tree.transition_node(root_h["id"], new_state="falsified", evidence="Quadratic drift observed above 420K")
            snap_tree = tree.snapshot()
            nodes_by_id = {n["id"]: n for n in snap_tree["nodes"]}
            self.assertEqual(nodes_by_id[root_h["id"]]["state"], "falsified")
            self.assertEqual(nodes_by_id[child_h["id"]]["state"], "needs_revisit")

            # 4. Bi-directional `.md` sync + 4-way RRF recall + Memory Reflect/Dreamer + dsh-context Cache-Hit telemetry
            fab = memory_fabric.MemoryFabric(ws)
            m1 = fab.propose_memory(
                title="Cryo-EM Dose Limit",
                body="Electron dose above 45 e/A^2 degrades high-resolution side-chain density.",
                claim_type="verified_observation",
                provenance={"file_line": "spectrum_tool.py:L1"},
                created_by="user",
                auto_approve=True,
            )
            # Edit Markdown directly on disk -> bi-directional sync updates SQLite!
            md_topic = ws / ".sciauto" / "memory" / "topics" / "verified_observation.md"
            edited_md = md_topic.read_text(encoding="utf-8").replace("45 e/A^2", "42 e/A^2 (human-calibrated)")
            md_topic.write_text(edited_md, encoding="utf-8")
            sync_res = fab.sync_from_markdown()
            self.assertGreaterEqual(sync_res["updated"], 1)
            self.assertIn("42 e/A^2", fab.get_entry(m1["id"])["body"])

            rrf_hits = fab.search("electron dose side-chain density", limit=5)
            self.assertGreaterEqual(len(rrf_hits), 1)
            self.assertIn("rrfScore", rrf_hits[0])

            dream = memory_dreamer.run_post_turn_dream_consolidation(ws)
            self.assertTrue(dream["ok"])

            telemetry.record_gateway_round(
                host="antigravity",
                model="agy-claude--claude-sonnet-5-5",
                input_tokens=1000,
                output_tokens=200,
                cache_read_tokens=750,
            )
            ctx_tl = telemetry.context_efficiency_snapshot()
            self.assertGreater(ctx_tl["cacheHitPct"], 0.0)


if __name__ == "__main__":
    unittest.main()
