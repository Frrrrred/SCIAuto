"""R8 Phase 4 behavioral tests: ResearchFlow 12 contracts, Idea Challenger & MVE, 5 Carbon-High specialist reviewers, ResearchDesk literature ingest + SyncTeX map, nature-ref-verifier, humanizer numeric preservation, Paper2PPT (.pptx), Paper-to-Patent (.docx), and evidence.v2.zip tamper check."""
import pathlib as _sciauto_pathlib, sys as _sciauto_sys
_SCIAUTO_REPO_ROOT = _sciauto_pathlib.Path(__file__).resolve().parents[2]
if str(_SCIAUTO_REPO_ROOT) not in _sciauto_sys.path:
    _sciauto_sys.path.insert(0, str(_SCIAUTO_REPO_ROOT))
from frontend.tests._paths import FRONTEND_DIR as _FE_PATH, REPO_ROOT as _REPO_PATH  # noqa: E402
from contextlib import closing
import json
from pathlib import Path
import sqlite3
import sys
import tempfile
import unittest
from unittest.mock import patch
import zipfile

ROOT = _REPO_PATH
FRONTEND = _FE_PATH
for _p in (str(ROOT), str(FRONTEND)):
    if _p not in sys.path:
        sys.path.insert(0, _p)

from sciauto.catalog import PublishedModel
from workbench import agent_tools, models, toolpack_router


class TestR8ResearchFlow(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(self.enterContext(tempfile.TemporaryDirectory(ignore_cleanup_errors=True)))
        self.workdir = self.tmp / "rf_proj"
        self.workdir.mkdir(parents=True, exist_ok=True)
        (self.workdir / ".sciauto").mkdir(exist_ok=True)
        db_file = self.workdir / ".sciauto" / "project.sqlite3"
        with closing(sqlite3.connect(db_file)) as conn:
            conn.execute("CREATE TABLE chats(id TEXT PRIMARY KEY, actor TEXT, model TEXT, label TEXT)")
            conn.execute("INSERT INTO chats VALUES('chat_rf', 'sid1', 'agy-claude--claude-opus-5-5', 'Claude Opus 5.5')")
            conn.commit()
        self.cat = models.Catalogue(
            endpoint=models.Endpoint(str(Path(sys.executable).resolve()), "a" * 64, 12345),
            process=(1, 1),
            items=(
                PublishedModel("agy-claude--claude-opus-5-5", "Claude Opus 5.5", "1M"),
                PublishedModel("agy-gemini--gemini-4-carbon-high", "Gemini 4 Carbon High", "1M"),
            ),
        )
        self.ctx = agent_tools.ToolContext(
            project_path=self.workdir,
            chat_id="chat_rf",
            job_id="4" * 32,
            model_id="agy-claude--claude-opus-5-5",
            catalogue=self.cat,
        )

    def test_twelve_contracts_and_tamper_evident_repro_bundle_v2(self):
        from workbench import research_contracts

        self.assertEqual(len(research_contracts.RESEARCHFLOW_CONTRACTS), 12)
        for cid in (
            "workflow",
            "research",
            "evidence",
            "literature",
            "design",
            "experiment",
            "figures",
            "reproduction",
            "theory",
            "manuscript",
            "revision",
            "release",
        ):
            self.assertIn(cid, research_contracts.RESEARCHFLOW_CONTRACTS)

        # Missing required experiment/manuscript evidence MUST block fake completion of 'workflow' contract
        gate_fail = research_contracts.validate_contract_completion(self.workdir, "workflow", {"doneTools": ["sciauto_list_files"]})
        self.assertFalse(gate_fail["ok"])

        # Populate artifacts, export researchflow.cs.evidence.v2 bundle, verify clean pass, then tamper 1 byte and verify detection!
        (self.workdir / "src").mkdir()
        (self.workdir / "src" / "run_exp.py").write_text("SEED = 42\nprint('PSNR=34.2')\n", encoding="utf-8")
        (self.workdir / "paper.typ").write_text("= Main Insight\nPSNR reaches 34.2 dB @chen2026.\n", encoding="utf-8")

        bundle_res = json.loads(
            agent_tools.execute_tool(
                self.ctx,
                "sciauto_export_repro_bundle",
                {"output_path": "releases/evidence_v2.zip", "contract": "workflow"},
            )
        )
        self.assertTrue(bundle_res["ok"], bundle_res)
        zpath = self.workdir / "releases" / "evidence_v2.zip"
        self.assertTrue(zpath.is_file())
        verified = research_contracts.verify_evidence_bundle(zpath)
        self.assertTrue(verified["ok"], verified)
        self.assertEqual(verified["format"], "researchflow.cs.evidence.v2")

        # Tamper with paper.typ inside a copy of the zip archive -> verifier MUST catch digest mismatch!
        tampered_zip = self.workdir / "releases" / "tampered.zip"
        with zipfile.ZipFile(zpath, "r") as zin, zipfile.ZipFile(tampered_zip, "w") as zout:
            for item in zin.infolist():
                raw = zin.read(item.filename)
                if item.filename.endswith("paper.typ"):
                    raw = raw.replace(b"34.2", b"99.9")
                zout.writestr(item, raw)
        bad_check = research_contracts.verify_evidence_bundle(tampered_zip)
        self.assertFalse(bad_check["ok"])
        self.assertTrue(any("paper.typ" in p for p in bad_check["tampered"]))

        # Extra unindexed file injection & corrupt manifest MUST also fail verification cleanly!
        injected_zip = self.workdir / "releases" / "injected_v2.zip"
        orig_zip = zpath
        with zipfile.ZipFile(orig_zip, "r") as zin, zipfile.ZipFile(injected_zip, "w") as zout:
            for item in zin.infolist():
                zout.writestr(item, zin.read(item.filename))
            zout.writestr("workspace/fake_metrics.json", b'{"psnr": 999}')
        inj_check = research_contracts.verify_evidence_bundle(injected_zip)
        self.assertFalse(inj_check["ok"])
        self.assertTrue(any("unindexed:workspace/fake_metrics.json" in p for p in inj_check["tampered"]))

        corrupt_zip = self.workdir / "releases" / "corrupt_v2.zip"
        with zipfile.ZipFile(corrupt_zip, "w") as zout:
            zout.writestr("manifest.json", b"{not-valid-json")
        cor_check = research_contracts.verify_evidence_bundle(corrupt_zip)
        self.assertFalse(cor_check["ok"])

    def test_idea_challenger_mve_and_five_specialist_carbon_high_reviewers(self):
        offered = {t["name"] for t in toolpack_router.offered_tools(prompt="执行选题反证 MVE 和五专家评审", options={"mode": "research"})}
        self.assertIn("sciauto_idea_challenger", offered)
        self.assertIn("sciauto_specialist_review", offered)

        with patch("workbench.agent_tools._tool_literature_search", return_value={"ok": True, "papers": [{"title": "Prior 4D-STEM TV Denoising", "year": 2025, "doi": "10.1038/s41592-025-0001-1"}]}):
            chal = json.loads(
                agent_tools.execute_tool(
                    self.ctx,
                    "sciauto_idea_challenger",
                    {
                        "title": "Adaptive Low-Dose 4D-STEM Phase Retrieval",
                        "claim": "Reduces dose by 50% without losing sub-angstrom lattice contrast.",
                        "proposed_method": "Physics-informed Poisson-TV alternating projection",
                    },
                )
            )
        self.assertTrue(chal["ok"], chal)
        self.assertIn("mve", chal)
        self.assertIn("discriminatingControl", chal["mve"])
        self.assertEqual(chal["mve"].get("resultStatus"), "not_run")
        self.assertIn("decisionRules", chal["mve"])
        self.assertIn("independentUnitCheck", chal)
        self.assertTrue((self.workdir / chal["reportPath"]).is_file())

        from threading import Barrier
        all_reviewers = Barrier(5, timeout=8)
        models_called = []

        def fake_review_req(body):
            models_called.append(body.get("model"))
            all_reviewers.wait()
            return ("end_turn", [{"type": "text", "text": "【独立审查结论】核心物理机制清晰，统计控制有效，无套话灌水。VERDICT: PASS"}])

        self.ctx.request_fn = fake_review_req
        rev = json.loads(
            agent_tools.execute_tool(
                self.ctx,
                "sciauto_specialist_review",
                {"specialists": ["all"], "target_summary": "评估 paper.typ 核心洞察与统计严谨性"},
            )
        )
        self.assertTrue(rev["ok"], rev)
        self.assertEqual(rev["count"], 5)
        self.assertTrue(all(m == "agy-gemini--gemini-4-carbon-high" for m in models_called))

    def test_stop_winning_at_final_commit_survives_reopen(self):
        import threading
        from concurrent.futures import ThreadPoolExecutor
        from unittest.mock import patch
        from workbench import parallel_subagents as lanes
        waiting, resume = threading.Event(), threading.Event()
        actual = lanes._update_swimlane
        target = []
        def before_commit(job, child, **changes):
            if changes.get("status") == "completed":
                target.append(child)
                waiting.set()
                if not resume.wait(5):
                    raise RuntimeError("late stop not delivered")
            return actual(job, child, **changes)
        self.ctx.request_fn = lambda body: ("end_turn", [{"type":"text","text":"Synthetic conclusion"}])
        job = self.ctx.job_id
        with patch.object(lanes, "_update_swimlane", before_commit), ThreadPoolExecutor(1) as pool:
            task = pool.submit(lanes.run_single_subagent, self.ctx, {"role":"reviewer","objective":"check"})
            try:
                self.assertTrue(waiting.wait(5))
                child = target[0]
                lanes.steer_subagent(job,target=child,instruction="late correction",require_active=True)
                lanes.stop_subagent(job,target=child,require_active=True)
                with self.assertRaises(ValueError):
                    lanes.steer_subagent(job,target=child,instruction="after stop",require_active=True)
            finally:
                resume.set()
            record, answer = task.result(timeout=8)
        self.assertIsNone(record)
        self.assertFalse(answer["ok"])
        self.assertEqual(answer["status"],"stopped")
        replay, = [r for r in lanes.recorded_lanes(self.ctx.project_path,job) if r["childId"]==child]
        self.assertEqual(replay["status"],"stopped")
        self.assertEqual(replay["summary"],"")
        self.assertIn("未送达",replay["steerNotice"])

    def test_literature_ingest_ref_verifier_humanizer_pptx_and_patent_docx(self):
        # 1) Literature ingest into ResearchDesk SQLite + deduplication + SyncTeX line map
        (self.workdir / "main.tex").write_text(
            "\\section{Introduction}\nLow-dose ptychography reaches 0.8 A \\cite{chen2026stem,ghost2099fake}.\n"
            "\\section{Methods}\nPoisson likelihood solver.\n",
            encoding="utf-8",
        )
        ing = json.loads(
            agent_tools.execute_tool(
                self.ctx,
                "sciauto_literature_ingest",
                {
                    "papers": [
                        {
                            "key": "chen2026stem",
                            "title": "Sub-angstrom Low-Dose 4D-STEM",
                            "authors": ["Lin Chen", "Hao Wang"],
                            "year": 2026,
                            "doi": "10.1038/s41586-026-00001-1",
                            "abstract": "Demonstrates 0.8 A resolution at 50% lower electron dose.",
                        },
                        {
                            "key": "chen2026arxiv",
                            "title": "Sub-angstrom Low-Dose 4D-STEM",
                            "authors": ["Lin Chen", "Hao Wang"],
                            "year": 2025,
                            "arxivId": "2511.01234",
                            "doi": "10.1038/s41586-026-00001-1",
                            "abstract": "Preprint edition of the same work.",
                        },
                    ],
                    "manuscript_path": "main.tex",
                },
            )
        )
        self.assertTrue(ing["ok"], ing)
        self.assertEqual(ing["ingestedUnique"], 1, "Preprint and published edition with same DOI/title must deduplicate!")
        self.assertIn("ghost2099fake", ing["missingCitations"])
        self.assertGreaterEqual(len(ing["lineMap"]), 2)

        # 2) nature-ref-verifier catches hallucinated DOI/reference AND resolves DataCite arXiv DOIs via OpenAlex fallback on Crossref 404
        bib_content = (
            "@article{chen2026stem,\n  title={Sub-angstrom Low-Dose {4D-STEM}},\n  author={Ch{\\\"e}n, Lin and Wang, Hao},\n  year={2026},\n  journal={Fixture Journal},volume={1},number={2},pages={33},doi={10.1038/s41586-026-00001-1}\n}\n"
            "@article{arxiv2025datacite,\n  title={Fast {Ptychographic} Reconstruction},\n  author={Zhang, Wei},\n  year={2025},\n  doi={10.48550/arXiv.2501.09999}\n}\n"
            "@article{hallucinated2026,\n  title={Completely Fabricated Quantum Banana Microscope},\n  author={Nobody, Fake},\n  year={2026},\n  doi={10.9999/fake.doi.2026}\n}\n"
        )
        (self.workdir / "refs.bib").write_text(bib_content, encoding="utf-8")

        def fake_http_json(url, timeout=15):
            if "10.1038" in url or "Sub-angstrom" in url:
                return {
                    "message": {
                        "DOI": "10.1038/s41586-026-00001-1",
                        "title": ["Sub-angstrom Low-Dose 4D-STEM"],
                        "published": {"date-parts": [[2026]]},
                        "author": [{"family": "Chen","given":"Lin"}, {"family": "Wang","given":"Hao"}],
                        "container-title":["Fixture Journal"],"type":"journal-article","volume":"1","issue":"2","page":"33",
                    }
                }
            if "openalex.org" in url and "2501.09999" in url:
                return {
                    "title": "Fast Ptychographic Reconstruction", "doi":"https://doi.org/10.48550/arXiv.2501.09999", "type":"preprint",
                    "publication_year": 2025,
                    "authorships": [{"author": {"display_name": "Wei Zhang"}}],
                }
            raise RuntimeError("404 Not Found")

        with patch("workbench.agent_tools._http_get_json", side_effect=fake_http_json), \
                patch("workbench.agent_tools._http_get_text", side_effect=OSError("offline Atom fixture")):
            vref = json.loads(agent_tools.execute_tool(self.ctx, "sciauto_verify_references", {"bib_path": "refs.bib"}))
        self.assertTrue(vref["ok"], vref)
        by_key = {r["key"]: r["status"] for r in vref["results"]}
        by_vstat = {r["key"]: r.get("verificationStatus") for r in vref["results"]}
        self.assertEqual(by_key["chen2026stem"], "verified")
        self.assertEqual(by_key["arxiv2025datacite"], "verified", "DataCite arXiv DOI should verify via OpenAlex fallback on Crossref 404!")
        self.assertEqual(by_vstat["chen2026stem"], "Verified")
        self.assertEqual(by_key["hallucinated2026"], "unverified_or_hallucinated")

        # 3) Humanizer removes AI filler while preserving multi-line YAML frontmatter, exact numbers, math, citations, AND 4-space fenced code indentation
        ai_draft = (
            "---\ntitle: 4D-STEM Study\nparams:\n    dose: 500\n    note: It is important to note that YAML indent stays intact\n---\n"
            "值得注意的是，在当今快速发展的科学研究背景下，我们的方法具有重要意义和深远影响。"
            "It is important to note that our solver delves into Poisson noise and achieves PSNR = 34.28 dB (p = 0.0012) "
            "with $\\lambda = 0.05$ \\cite{chen2026stem}.\n\n"
            "```python\ndef step():\n    # It is important to note that 4-space indent inside code MUST stay intact!\n    return 1\n```"
        )
        hum = json.loads(agent_tools.execute_tool(self.ctx, "sciauto_humanize_prose", {"text": ai_draft}))
        self.assertTrue(hum["ok"], hum)
        self.assertTrue(hum["preservedTokensVerified"])
        self.assertNotIn("当今快速发展", hum["revisedText"])
        self.assertNotIn("It is important to note that our solver", hum["revisedText"])
        self.assertIn("    dose: 500\n    note: It is important to note that YAML indent stays intact", hum["revisedText"])
        self.assertIn("    # It is important to note that 4-space indent inside code MUST stay intact!", hum["revisedText"])
        for token in ("34.28", "0.0012", "$\\lambda = 0.05$", "\\cite{chen2026stem}"):
            self.assertIn(token, hum["revisedText"])

        # 4) Paper2PPT editable 16:9 .pptx with ECMA-376 slideMaster/slideLayout/theme + speaker notes
        ppt = json.loads(
            agent_tools.execute_tool(
                self.ctx,
                "sciauto_export_ppt",
                {
                    "output_path": "deliverables/defense_talk.pptx",
                    "title": "低剂量 4D-STEM 相位恢复进展汇报",
                    "paper_type": "methods",
                    "slides": [
                        {"title": "研究动机与痛点", "bullets": ["电子束辐射损伤限制生物与钙钛矿样品表征", "传统反演在低剂量下信噪比骤降"], "notes": "开场强调剂量与分辨率矛盾。"},
                        {"title": "核心实验结果", "bullets": ["剂量降低 50% 下保持 0.8 Å 分辨率", "PSNR 提升至 34.28 dB (p = 0.0012)"], "notes": "重点讲解消融表。"},
                    ],
                },
            )
        )
        self.assertTrue(ppt["ok"], ppt)
        pptx_file = self.workdir / "deliverables" / "defense_talk.pptx"
        self.assertTrue(pptx_file.is_file())
        with zipfile.ZipFile(pptx_file) as zf:
            names = set(zf.namelist())
            self.assertIn("ppt/presentation.xml", names)
            self.assertIn("ppt/slideMasters/slideMaster1.xml", names)
            self.assertIn("ppt/slideLayouts/slideLayout1.xml", names)
            self.assertIn("ppt/theme/theme1.xml", names)
            self.assertIn("ppt/slides/slide1.xml", names)
            self.assertIn("ppt/notesSlides/notesSlide1.xml", names)
            pres_xml = zf.read("ppt/presentation.xml").decode("utf-8")
            self.assertIn('cx="12192000"', pres_xml)

        # 5) Paper-to-Patent structured Chinese invention patent disclosure .docx + CJK fonts + P001/C001 source grounding & exclusion of unsupported claims
        pat = json.loads(
            agent_tools.execute_tool(
                self.ctx,
                "sciauto_export_patent",
                {
                    "output_path": "deliverables/patent_disclosure.docx",
                    "invention_title": "一种基于泊松-全变分联合先验的低剂量四维扫描透射电镜相位重构方法及系统",
                    "technical_field": "本发明涉及计算显微成像与电子显微学领域。",
                    "background": "现有叠层衍射成像在低电子剂量条件下易受散粒噪声干扰导致相位发散。",
                    "summary": "通过构建泊松似然与自适应各向异性全变分交替投影算子，实现半剂量亚埃级重构。",
                    "embodiments": ["实施例1：在 500 e-/A^2 剂量下采集 128x128 衍射花样阵列并完成 30 轮迭代收敛。"],
                    "source_map": [
                        {"id": "P001", "support": "explicit", "summary": "Methods Section 2: Poisson negative log-likelihood objective"},
                        {"id": "C001", "support": "explicit", "summary": "src/solver.py::alternating_tv_step"},
                    ],
                    "claims": [
                        "1. [P001, C001] 一种基于泊松-全变分联合先验的低剂量四维扫描透射电镜相位重构方法，其特征在于，包括：采集衍射强度矩阵；构建泊松负对数似然目标函数；执行交替投影更新。",
                        "2. [P001] 根据权利要求1所述的方法，其特征在于，正则化权重根据局部电子计数自适应缩放。",
                    ],
                },
            )
        )
        self.assertTrue(pat["ok"], pat)
        self.assertTrue(pat.get("disclosureMdPath"))
        self.assertTrue((self.workdir / pat["disclosureMdPath"]).is_file())
        docx_file = self.workdir / "deliverables" / "patent_disclosure.docx"
        self.assertTrue(docx_file.is_file())
        with zipfile.ZipFile(docx_file) as zf:
            doc_xml = zf.read("word/document.xml").decode("utf-8")
            self.assertIn("权利要求书", doc_xml)
            self.assertIn("具体实施方式", doc_xml)
            self.assertIn("eastAsia", doc_xml)
            self.assertIn("P001", doc_xml)

    def test_newly_unlocked_skills_zotero_nature_response_figure_kit_rigor_and_biomed_guards(self):
        # 1) Rigor reproduction audit + byte-preserving ANNOTATED_README.md round-trip
        (self.workdir / "README.md").write_text("# Target Repo\nRun `python eval.py --seed 42`\n", encoding="utf-8")
        rigor = json.loads(
            agent_tools.execute_tool(
                self.ctx,
                "sciauto_rigor_repro_audit",
                {
                    "lane": "reproduce",
                    "readme_path": "README.md",
                    "target_command": "python eval.py --seed 42",
                    "expected_metric": "PSNR=34.28",
                    "observed_metric": "PSNR=34.28",
                    "paper_conflicts": ["Paper Section 4.1 states crop=128 while README defaults to crop=256"],
                },
            )
        )
        self.assertTrue(rigor["ok"], rigor)
        self.assertFalse(rigor["resultMatch"])
        self.assertTrue(rigor["annotatedReadmeBytePreserved"])
        self.assertTrue((self.workdir / "repro_outputs" / "COMPARABILITY_REPORT.md").is_file())

        # 2) Zotero sync write-confirmation guard
        z_deny = json.loads(agent_tools.execute_tool(self.ctx, "sciauto_zotero_sync", {"action": "import-bibtex"}))
        self.assertFalse(z_deny["ok"])
        z_stat = json.loads(agent_tools.execute_tool(self.ctx, "sciauto_zotero_sync", {"action": "status"}))
        self.assertTrue(z_stat["ok"], z_stat)

        # 3) nature-response peer-review point-by-point + clean manuscript quote consistency audit
        (self.workdir / "clean_ms.tex").write_text(
            "We added Poisson-TV regularization across all 12 low-dose scans.\n", encoding="utf-8"
        )
        resp_ok = json.loads(
            agent_tools.execute_tool(
                self.ctx,
                "sciauto_peer_review_response",
                {
                    "decision_type": "Major Revision",
                    "manuscript_path": "clean_ms.tex",
                    "comments": [
                        {
                            "id": "R1.1",
                            "reviewer": "Reviewer 1",
                            "comment": "Clarify regularization across low-dose scans.",
                            "reply": "We clarified the regularization protocol in Section 2.",
                            "manuscript_quote": "We added Poisson-TV regularization across all 12 low-dose scans.",
                            "location": "Section 2, Line 42",
                        },
                        {
                            "id": "R2.1",
                            "reviewer": "Reviewer 2",
                            "comment": "Provide cryo-holder drift calibration log.",
                        },
                    ],
                },
            )
        )
        self.assertTrue(resp_ok["ok"], resp_ok)
        self.assertTrue(resp_ok["packageConsistencyPassed"])
        self.assertIn("R2.1", resp_ok["authorInputNeededIds"])

        # 4) MathModel figure template copy + Nature-figure 1.5pt multi-panel alignment & NMI <300-word legend gate
        tpl = json.loads(
            agent_tools.execute_tool(
                self.ctx,
                "sciauto_publication_figure_kit",
                {"action": "copy-template", "template_id": "paired-raincloud"},
            )
        )
        self.assertTrue(tpl["ok"], tpl)
        self.assertTrue((self.workdir / tpl["scriptPath"]).is_file())

        fig_audit = json.loads(
            agent_tools.execute_tool(
                self.ctx,
                "sciauto_publication_figure_kit",
                {
                    "action": "audit-figure",
                    "journal": "nmi",
                    "legend_text": "Figure 1. Multi-panel dose calibration across twelve independent crystal regions.",
                    "panels": [
                        {"id": "a", "x": 20, "y": 20.0, "width": 160, "height": 120.0},
                        {"id": "b", "x": 200, "y": 23.2, "width": 160, "height": 120.0},
                    ],
                },
            )
        )
        self.assertTrue(fig_audit["ok"])
        self.assertEqual(fig_audit["verdict"], "FIX BEFORE DELIVERY")
        self.assertGreaterEqual(len(fig_audit["alignmentIssues"]), 1)

        # 5) Biomedical registry guards: bioRxiv rejects >28-day broad window, ClinicalTrials uses compact fields & writes .licenses notice
        bio_bad = json.loads(
            agent_tools.execute_tool(
                self.ctx,
                "sciauto_biomed_registry_query",
                {"source": "biorxiv", "start_date": "2025-01-01", "end_date": "2025-06-01", "query": "cryo-em"},
            )
        )
        self.assertFalse(bio_bad["ok"])
        self.assertIn("28", bio_bad["error"])

        with patch("workbench.agent_tools._http_get_json", return_value={"totalCount": 1, "studies": [{"protocolSection": {"identificationModule": {"nctId": "NCT01234567"}}}]}):
            ct = json.loads(
                agent_tools.execute_tool(
                    self.ctx,
                    "sciauto_biomed_registry_query",
                    {"source": "clinicaltrials", "query": "glioblastoma", "limit": 3},
                )
            )
        self.assertTrue(ct["ok"], ct)
        self.assertTrue((self.workdir / ".licenses" / "clinical_trials_database_LICENSE.txt").is_file())


if __name__ == "__main__":
    unittest.main()
