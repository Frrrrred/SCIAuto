"""R18 Phase 4 TDD behavioral suite:
1) Toolpack sliding-window TTL decay (`toolpack_router.advance_session_pack_window`) unmounts idle packs while keeping active ones.
2) Self-evolving repo micro-skills (`k=3` cap, verification gate, contradiction eviction) + `r=1` gentle loop redirect (`experience_evolver`).
3) Trajectory-to-benchmark (`Verifier + Oracle`) exporter (`experience_evolver.export_trajectory_benchmark_case`) with self-verifying Oracle pass.
4) Memory metabolism in `MemoryFabric`: access-weighted recall/retention, hypothesis lifecycle (`working_hypothesis -> supported/verified_observation` & `falsified/negative_result`), and `Dreaming` doc-rot audit.
5) Executable architectural invariant linter (`tools/lint_sciauto_arch.py`).
"""
from __future__ import annotations

from pathlib import Path
import subprocess
import sys
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[2]
FRONTEND = ROOT / "frontend"
for _p in (str(ROOT), str(FRONTEND)):
    if _p not in sys.path:
        sys.path.insert(0, _p)

from workbench import memory_fabric, toolpack_router


class R18EvolutionAndMetabolismTests(unittest.TestCase):
    def test_01_toolpack_sliding_window_ttl_decays_idle_packs(self):
        chat_id = "chat_ttl_test"
        toolpack_router.activate_session_packs(chat_id, ["deep_science", "paper2agent"], ttl_turns=2)
        self.assertIn("deep_science", toolpack_router.select_pack_ids(options={"chatId": chat_id}))
        self.assertIn("paper2agent", toolpack_router.select_pack_ids(options={"chatId": chat_id}))

        # Turn 1: deep_science is actively used, paper2agent is idle (TTL 2 -> 1)
        toolpack_router.advance_session_pack_window(chat_id, used_tools=["sciauto_inspect_table_precision"])
        active_t1 = toolpack_router.select_pack_ids(options={"chatId": chat_id})
        self.assertIn("deep_science", active_t1)
        self.assertIn("paper2agent", active_t1)

        # Turn 2: neither is used -> paper2agent decays to 0 and unmounts; deep_science (refreshed to 2 on Turn 1) stays at 1!
        toolpack_router.advance_session_pack_window(chat_id, used_tools=["sciauto_read_file"])
        active_t2 = toolpack_router.select_pack_ids(options={"chatId": chat_id})
        self.assertIn("deep_science", active_t2)
        self.assertNotIn("paper2agent", active_t2)

    def test_02_micro_skills_k3_cap_verification_gate_contradiction_eviction_and_r1_redirect(self):
        from workbench import experience_evolver

        with tempfile.TemporaryDirectory() as tmp:
            ws = Path(tmp)
            (ws / ".sciauto").mkdir()
            store = experience_evolver.RepoMicroSkillStore(ws)

            # Unverified candidate MUST be refused
            with self.assertRaises(ValueError):
                store.admit_skill(
                    skill_id="sk_unverified",
                    title="未验证的经验",
                    slot="csv_encoding",
                    trigger_keywords=["csv"],
                    rule="盲目猜测编码",
                    verification_passed=False,
                    evidence_ref="",
                )

            # Admit 3 verified skills up to k=3 cap
            store.admit_skill(
                skill_id="sk_1",
                title="CSV UTF-8-SIG BOM 读取",
                slot="csv_encoding",
                trigger_keywords=["csv", "编码"],
                rule="读取仪器导出的 CSV 时统一使用 utf-8-sig 消除首列 BOM。",
                verification_passed=True,
                evidence_ref="tests/test_loader.py:passed",
            )
            store.admit_skill(
                skill_id="sk_2",
                title="拉曼波数轴单调性核查",
                slot="raman_axis",
                trigger_keywords=["拉曼", "raman"],
                rule="拟合前先将波数轴按升序重排。",
                verification_passed=True,
                evidence_ref="tests/test_raman.py:passed",
            )
            store.admit_skill(
                skill_id="sk_3",
                title="SVG 字体转路径兼容",
                slot="svg_export",
                trigger_keywords=["svg", "图件"],
                rule="Matplotlib 导出 SVG 时固定 svg.fonttype='none' 保留可编辑文本。",
                verification_passed=True,
                evidence_ref="tests/test_plot.py:passed",
            )
            self.assertEqual(3, len(store.list_active()))

            # Contradicting update on same slot `csv_encoding` evicts `sk_1` cleanly
            store.admit_skill(
                skill_id="sk_1_v2",
                title="CSV GB18030 回退解码",
                slot="csv_encoding",
                trigger_keywords=["csv", "编码"],
                rule="先试 utf-8-sig，捕获 UnicodeDecodeError 后回退 gb18030。",
                verification_passed=True,
                evidence_ref="tests/test_loader_gbk.py:passed",
            )
            active_ids = [s["id"] for s in store.list_active()]
            self.assertEqual(3, len(active_ids))
            self.assertIn("sk_1_v2", active_ids)
            self.assertNotIn("sk_1", active_ids)

            # Adding a 4th distinct slot respects k=3 cap by evicting lowest-utility skill
            store.record_hit("sk_1_v2")
            store.record_hit("sk_2")
            store.admit_skill(
                skill_id="sk_4",
                title="HDF5 句柄显式关闭",
                slot="hdf5_io",
                trigger_keywords=["h5", "hdf5"],
                rule="Windows 下使用 with h5py.File(...) 防止文件句柄锁死。",
                verification_passed=True,
                evidence_ref="tests/test_h5.py:passed",
            )
            active_after = [s["id"] for s in store.list_active()]
            self.assertEqual(3, len(active_after))
            self.assertNotIn("sk_3", active_after)  # sk_3 had 0 hits, evicted first!

            # Gentle r=1 loop redirect triggers immediately on 1st repeated failed call
            redirect = experience_evolver.detect_gentle_loop_redirect(
                call_fingerprints=["sciauto_run_python:{\"code\":\"import missing_pkg\"}", "sciauto_run_python:{\"code\":\"import missing_pkg\"}"],
                last_was_error=True,
            )
            self.assertIsNotNone(redirect)
            self.assertIn("r=1", redirect)

    def test_03_trajectory_to_benchmark_verifier_and_oracle_self_check(self):
        from workbench import experience_evolver

        with tempfile.TemporaryDirectory() as tmp:
            ws = Path(tmp)
            (ws / ".sciauto").mkdir()
            exported = experience_evolver.export_trajectory_benchmark_case(
                ws,
                case_id="bench_fwhm_01",
                prompt="修复洛伦兹半高宽计算中的 2 倍系数遗漏",
                initial_files={"fwhm.py": "def fwhm(gamma):\n    return gamma\n"},
                oracle_files={"fwhm.py": "def fwhm(gamma):\n    return 2.0 * gamma\n"},
                verifier_code="from fwhm import fwhm\nassert abs(fwhm(1.7) - 3.4) < 1e-9\n",
            )
            self.assertTrue(exported["ok"], exported)
            self.assertTrue(exported["oraclePassed"])
            self.assertFalse(exported["initialPassed"])
            self.assertTrue((ws / "benchmarks" / "bench_fwhm_01" / "case.json").is_file())
            self.assertTrue((ws / "benchmarks" / "bench_fwhm_01" / "verify.py").is_file())

    def test_04_memory_metabolism_hypothesis_evolution_access_boost_and_dreaming_doc_rot(self):
        with tempfile.TemporaryDirectory() as tmp:
            ws = Path(tmp)
            (ws / ".sciauto").mkdir()
            (ws / "exp1.txt").write_text("trial_1: p=0.42 no significant gain\n", encoding="utf-8")
            (ws / "AGENTS.md").write_text("# Lab\nSee `scripts/deleted_pipeline.py` and `exp1.txt`.\n", encoding="utf-8")

            fab = memory_fabric.MemoryFabric(ws)
            hyp = fab.propose_memory(
                claim_type="working_hypothesis",
                title="假设：温度升高导致量子产率线性提升",
                body="初步推测 300K-400K 区间量子产率单调递增。",
                provenance={"file_line": "exp1.txt:L1"},
                created_by="user",
                auto_approve=True,
            )
            # A non-significant result alone is only a review note, not falsification.
            reviewed = fab.evolve_hypothesis(
                hyp["id"], outcome="tested", expected_revision=hyp["revision"], evidence_note="p=0.42，待复测",
            )
            self.assertEqual(reviewed["claim_type"], "working_hypothesis")
            (ws / "exp2.txt").write_text("paired yield delta at 370 K vs 350 K = -18% (95% CI -21% to -15%)\n", encoding="utf8")
            falsified = fab.evolve_hypothesis(
                hyp["id"],
                outcome="falsified",
                expected_revision=reviewed["revision"],
                evidence_note="独立复测 370K 比 350K 量子产率下降 18%，区间与单调递增预测相反。",
                provenance={"file_line": "exp2.txt:L1"},
                reviewer="user",
            )
            self.assertEqual("negative_result", falsified["claim_type"])
            self.assertEqual("falsified", falsified["provenance"]["_hypothesis"]["outcome"])

            # Access-weighted recall boosts frequently recalled item over un-recalled peer
            m_cold = fab.propose_memory(
                claim_type="dataset_quirk",
                title="光谱批次冷数据说明",
                body="光谱采样步长说明文档备查。",
                provenance={"file_line": "exp1.txt:L1"},
                created_by="user",
                auto_approve=True,
            )
            m_hot = fab.propose_memory(
                claim_type="dataset_quirk",
                title="光谱批次高频校准说明",
                body="光谱采样步长说明高频使用校准。",
                provenance={"file_line": "exp1.txt:L1"},
                created_by="user",
                auto_approve=True,
            )
            for _ in range(4):
                fab.record_recall_access([m_hot["id"]])
            hits = fab.search("光谱采样步长说明")
            hit_ids = [h["id"] for h in hits]
            self.assertLess(hit_ids.index(m_hot["id"]), hit_ids.index(m_cold["id"]))

            # Dreaming doc-rot detector flags `scripts/deleted_pipeline.py` while keeping `exp1.txt` clean
            rot = fab.audit_doc_rot()
            broken_refs = [r["ref"] for r in rot["staleDocRefs"]]
            self.assertIn("scripts/deleted_pipeline.py", broken_refs)
            self.assertNotIn("exp1.txt", broken_refs)

    def test_05_architectural_invariant_linter_passes_on_repository(self):
        linter = ROOT / "tools" / "lint_sciauto_arch.py"
        self.assertTrue(linter.is_file(), "tools/lint_sciauto_arch.py must exist")
        proc = subprocess.run([sys.executable, str(linter), "--json"], cwd=ROOT, capture_output=True, text=True, timeout=30)
        self.assertEqual(0, proc.returncode, proc.stderr or proc.stdout)


if __name__ == "__main__":
    unittest.main()
