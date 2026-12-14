"""TDD test suite for R12 Stage 3 (`p3-memory-fabric-rules-and-compaction`):
- B1 Unified Provenance-Bound Memory Fabric (`workbench.memory_fabric`)
- B3 Supervised Auto-Memory proposals & <=200-line `MEMORY.md` + Negative Results Ledger
- B2 Hierarchical `SCIAuto.md` & `glob` / `model_decision` progressive rules + external import preview (`workbench.instruction_layers`)
- B4 Semantic Scientific State `/compact` with pinned negative findings, `image_budget`, 3-column diff & `@turn` lossless recall (`workbench.compaction`)
- B5 Context Anatomy calculator (`workbench.toolpack_router`) & F3 Skill/MCP Token Cost Projection (`workbench.skill_sources`)
"""
from __future__ import annotations
import hashlib
import json
from pathlib import Path
import sqlite3
import tempfile
from types import SimpleNamespace
import unittest

from workbench import compaction, instruction_layers, memory_policy, skill_sources, toolpack_router, ub_quality_and_memory
from workbench import memory_fabric


class TestR12P3MemoryRulesCompaction(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(self.enterContext(tempfile.TemporaryDirectory()))

    def test_b1_and_b3_memory_fabric_provenance_stale_detection_and_200_line_index(self):
        data_file = self.tmp / "data" / "clean_v1.csv"
        data_file.parent.mkdir(parents=True)
        data_bytes = b"id,val\n1,10.5\n"
        data_file.write_bytes(data_bytes)
        data_sha = hashlib.sha256(data_bytes).hexdigest()

        (self.tmp/"analysis").mkdir()
        (self.tmp/"analysis/fit.py").write_text("# fit source\n"*88)
        (self.tmp/"cal").mkdir()
        (self.tmp/"cal/c.py").write_text("# calibration row\n"*210)
        fabric = memory_fabric.MemoryFabric(self.tmp)

        # 1) Proposal without provenance must be mechanically rejected
        with self.assertRaises(ValueError):
            fabric.propose_memory(
                title="无出处猜测",
                body="可能是批次效应导致偏差",
                claim_type="working_hypothesis",
                provenance={},
            )

        # 2) Valid negative result proposal -> proposed (not active until human approval!)
        prop = fabric.propose_memory(
            title="双指数拟合在低剂量区不收敛",
            body="当 dose < 0.5 e/A^2 时双指数模型海森矩阵奇异，改用单指数加常数基线。",
            claim_type="negative_result",
            scope="project",
            provenance={
                "data_sha256": {"data/clean_v1.csv": data_sha},
                "file_line": "analysis/fit.py:L88",
            },
        )
        self.assertEqual(prop["review_state"], "proposed")
        self.assertEqual(len(fabric.search("双指数拟合", only_approved=True)), 0)

        # 3) Human approves proposal -> enters active store AND writes MEMORY.md + topics/negative_result.md
        approved = fabric.decide_proposal(prop["id"], action="approve", reviewer="user")
        self.assertEqual(approved["review_state"], "approved")

        index_md = self.tmp / ".sciauto" / "memory" / "MEMORY.md"
        neg_topic = self.tmp / ".sciauto" / "memory" / "topics" / "negative_result.md"
        self.assertTrue(index_md.is_file())
        self.assertTrue(neg_topic.is_file())
        self.assertIn("双指数拟合", index_md.read_text(encoding="utf-8"))
        self.assertIn("analysis/fit.py:L88", neg_topic.read_text(encoding="utf-8"))

        # Verify hard <=200 lines & <=25KB cap on MEMORY.md even with 230 approved entries
        for idx in range(210):
            p = fabric.propose_memory(
                title=f"标定记录 #{idx}",
                body=f"标定系数 k_{idx} = {idx * 0.01:.3f}",
                claim_type="calibration_constant",
                provenance={"file_line": f"cal/c.py:L{idx+1}"},
            )
            fabric.decide_proposal(p["id"], action="approve", reviewer="user")
        index_text = index_md.read_text(encoding="utf-8")
        self.assertLessEqual(len(index_text.splitlines()), 200)
        self.assertLessEqual(len(index_text.encode("utf-8")), 25_600)

        # 4) Modifying data/clean_v1.csv automatically downgrades linked memory to `stale` AND cleans up empty topics/negative_result.md!
        data_file.write_bytes(b"id,val\n1,99.9\n")
        stale_ids = fabric.refresh_provenance_validity()
        self.assertIn(prop["id"], stale_ids)
        reloaded = fabric.get_entry(prop["id"])
        self.assertEqual(reloaded["review_state"], "stale")
        self.assertFalse(neg_topic.exists(), "Stale topic ledger must be removed when zero approved entries remain for that claim_type")

        # Multi-line title normalization keeps MEMORY.md strictly <= 200 physical lines
        ml = fabric.propose_memory(
            title="跨行标题第一行\n第二行\n第三行",
            body="验证换行符不会撑破 MEMORY.md 行数预算",
            claim_type="preference",
            provenance={"file_line": "analysis/fit.py:L2"},
        )
        fabric.decide_proposal(ml["id"], action="approve", reviewer="user", expected_revision=ml["revision"])
        self.assertNotIn("\n", fabric.get_entry(ml["id"])["title"])
        self.assertLessEqual(len(index_md.read_text(encoding="utf-8").splitlines()), 200)

    def test_b2_hierarchical_sciauto_md_glob_rules_and_external_import_preview(self):
        (self.tmp / "SCIAuto.md").write_text("工程总契约：所有统计汇报须给出双侧 95% 置信区间。\n", encoding="utf-8")
        (self.tmp / "figures").mkdir()
        (self.tmp / "figures" / "SCIAuto.md").write_text("图表子目录规范：统一使用 Okabe-Ito 色盲安全调色板。\n", encoding="utf-8")

        rules_dir = self.tmp / ".sciauto" / "rules"
        rules_dir.mkdir(parents=True)
        (rules_dir / "plot_fonts.md").write_text(
            "---\n"
            "trigger: glob\n"
            "globs: [figures/**/*.py, **/*.figure]\n"
            "description: Nature 字号规范\n"
            "---\n"
            "坐标轴刻度字号不得小于 7pt。\n",
            encoding="utf-8",
        )
        (rules_dir / "bayesian_check.md").write_text(
            "---\n"
            "trigger: model_decision\n"
            "keywords: [mcmc, 贝叶斯, posterior, rhat]\n"
            "description: MCMC 收敛判据\n"
            "---\n"
            "报告后验均值前必须检查 R-hat < 1.01 且 ESS > 400。\n",
            encoding="utf-8",
        )
        # External ecosystem instruction file for read-only import preview
        (self.tmp / "CLAUDE.md").write_text("Claude legacy rule: prefer pytest fixtures.\n", encoding="utf-8")

        res_fig = instruction_layers.resolve_hierarchical_instructions(
            workspace_path=self.tmp,
            target_paths=["figures/fig2_panel.py"],
            prompt_text="绘制贝叶斯 posterior 区间对比图",
            host_text="主机基础纪律",
            chat_text="本会话使用中文图注",
        )
        rendered = res_fig["rendered"]
        self.assertIn("工程总契约", rendered)
        self.assertIn("Okabe-Ito", rendered)
        self.assertIn("不得小于 7pt", rendered)
        self.assertIn("R-hat < 1.01", rendered)
        self.assertGreaterEqual(len(res_fig["hits"]), 5)

        # Non-matching target path & prompt should NOT load glob / model_decision rules
        res_plain = instruction_layers.resolve_hierarchical_instructions(
            workspace_path=self.tmp,
            target_paths=["scripts/clean_table.py"],
            prompt_text="清洗缺失值",
        )
        self.assertNotIn("不得小于 7pt", res_plain["rendered"])
        self.assertNotIn("R-hat < 1.01", res_plain["rendered"])

        # External import preview is strictly read-only and tags ecosystem source
        preview = instruction_layers.preview_external_agent_rules(self.tmp)
        self.assertEqual(len(preview), 1)
        self.assertEqual(preview[0]["ecosystem"], "claude-code")
        self.assertIn("pytest fixtures", preview[0]["preview"])

    def test_b4_semantic_scientific_compaction_preserves_negative_findings_image_budget_and_turn_recall(self):
        t1 = "1" * 32
        t2 = "2" * 32
        messages = [
            {
                "role": "user",
                "content": "研究目标：验证低温电镜剂量加权滤波对 2.8A 分辨率峰的提升。约束：不得剔除边缘颗粒；数据集 data/particles.star (sha256: "
                + ("c" * 64)
                + ")，固定 seed=20261129。",
                "files": [{"name": "fig_raw_1.png"}, {"name": "fig_raw_2.png"}, {"name": "fig_raw_3.png"}],
            },
            {
                "role": "assistant",
                "turn": t1,
                "content": "假设 H1（高频 B-factor 线性衰减）已被证伪：在 `analysis/bfac.py` 实测 FSC=0.143 处分辨率恶化至 3.4A（阴性结果，排除该路线）。"
                + ("补充过程细节 " * 80),
                "tools": [{"name": "sciauto_run_python", "callId":"fit-a","isError":False,"value":json.dumps({"ok":True,"exitCode":0,"stdout":"resolution=3.4 Å","seed":20261129})}],
            },
            {
                "role": "user",
                "content": "改试假设 H2：自适应频带信噪比加权。",
                "files": [{"name": "fig_h2.png"}],
            },
            {
                "role": "assistant",
                "turn": t2,
                "content": "假设 H2 验证支持：实测分辨率提升至 2.74A，p=0.0018，详见 10.1038/s41592-024-0001-x。" + ("详细输出日志 " * 80),
                "tools": [{"name": "sciauto_run_python", "callId":"fit-b","isError":False,"value":json.dumps({"ok":True,"exitCode":0,"stdout":"resolution=2.74 Å; p_value=0.0018"})}],
            },
        ]

        state_pack = compaction.build_scientific_compaction_state(messages, max_kept_images=2)
        state = state_pack["state"]
        diff_view = state_pack["diffReport"]

        # Pinned negative results & constraints must NEVER be dropped
        self.assertTrue(any("证伪" in item or "阴性结果" in item for item in state["pinnedNegativeFindings"]))
        self.assertIn("c" * 64, json.dumps(state["activeDatasets"]))
        self.assertIn("20261129", json.dumps(state["seeds"]))

        # Key numbers cross-checked against tool outputs (`verified=True` for 2.74 / 0.0018)
        verified_vals = [kn["value"] for kn in state["keyNumbers"] if kn["verified"]]
        self.assertIn("2.74", [str(v) for v in verified_vals])

        # Image budget downgraded older excess images
        self.assertEqual(state["imageBudget"]["kept"], 2)
        self.assertEqual(state["imageBudget"]["downgraded"], 2)

        # 3-column diff report has kept, folded (with @turn links), and memoryCandidates
        self.assertIn("kept", diff_view)
        self.assertTrue(any(f"@turn:{t1}" in x for x in diff_view["foldedTurns"]))
        self.assertGreaterEqual(len(diff_view["memoryCandidates"]), 1)

        # P1-6: >20 negative findings are ALL preserved (no silent [:20] drop), excerpt() retains middle negative sentences,
        # and numeric verification uses numeric boundaries ("0.5" must NOT falsely match "10.53")
        many_neg_text = "\n".join(f"实验分支 B{i} 已被证伪（阴性结果 #{i}）。" for i in range(25))
        long_mid_neg = ("普通前置日志铺垫内容 " * 60) + "关键实验发现：路线 Z 在高噪声下不收敛（阴性结论）。" + ("普通尾部输出内容 " * 60)
        exc = compaction.excerpt(long_mid_neg)
        self.assertIn("不收敛", exc)

        s2 = compaction.build_scientific_compaction_state(
            [
                {"role": "assistant", "turn": t1, "content": many_neg_text + "\n汇报指标 p=0.50。", "tools": [{"name": "sciauto_run_python", "value": '{"val": 10.503}'}]},
            ]
        )["state"]
        self.assertEqual(len(s2["pinnedNegativeFindings"]), 25)
        kn_map = {k["value"]: k["verified"] for k in s2["keyNumbers"]}
        self.assertFalse(kn_map.get("0.50", True))

        # Round-7: Sign/exponent/metric/operator-exact numeric verification + tool-output & late-sentence negative findings!
        s3 = compaction.build_scientific_compaction_state(
            [
                {
                    "role": "assistant",
                    "turn": t2,
                    "content": (
                        "Claim A: p=0.05 and r2<0.85. "
                        + ("Introductory setup words " * 20)
                        + "However the ablation branch was not statistically significant and did not converge."
                    ),
                    "tools": [
                        {
                            "name": "sciauto_run_python",
                            "value": '{"lr": 0.05, "delta": -0.05, "tiny": 0.05e-3, "r2": 0.85}\nTool warning: Newton solver failed to converge on batch 7.',
                        }
                    ],
                }
            ]
        )["state"]
        # Neither `lr=0.05`, `-0.05`, `0.05e-3`, nor `r2=0.85` may falsely verify `p=0.05` or `r2<0.85`!
        for kn in s3["keyNumbers"]:
            self.assertFalse(kn["verified"], f"False positive numeric verification: {kn}")
        self.assertTrue(any("not statistically significant" in item for item in s3["pinnedNegativeFindings"]))
        self.assertTrue(any("failed to converge" in item for item in s3["pinnedNegativeFindings"]))

        # Round-7: MemoryFabric.search(only_approved=True) automatically marks drifted entries `stale` without manual refresh call!
        f_auto = self.tmp / "data" / "auto_stale.csv"
        f_auto.parent.mkdir(parents=True, exist_ok=True)
        f_auto.write_bytes(b"a,b\n1,2\n")
        sha_auto = hashlib.sha256(b"a,b\n1,2\n").hexdigest()
        fab = memory_fabric.MemoryFabric(self.tmp)
        m_auto = fab.propose_memory(
            title="自动漂移检测条目",
            body="依赖 auto_stale.csv 的结论",
            claim_type="verified_observation",
            provenance={"data_sha256": {"data/auto_stale.csv": sha_auto}},
            created_by="user",
            auto_approve=True,
        )
        self.assertEqual(len(fab.search("自动漂移检测条目", only_approved=True)), 1)
        f_auto.write_bytes(b"a,b\n1,999\n")
        self.assertEqual(len(fab.search("自动漂移检测条目", only_approved=True)), 0)
        self.assertEqual(fab.get_entry(m_auto["id"])["review_state"], "stale")

    def test_b5_context_anatomy_and_f3_skill_token_cost_projection(self):
        anatomy = toolpack_router.compute_context_anatomy(
            model_window=200_000,
            system_text="系统提示词 " * 100,
            instructions_text="SCIAuto.md 规则 " * 50,
            memory_text="工程记忆 " * 40,
            tools=[{"name": "t1", "description": "desc", "input_schema": {"type": "object"}}],
            messages=[{"role": "user", "content": "历史消息 " * 200}],
            attachments_bytes=12_000,
            image_count=2,
        )
        self.assertEqual(anatomy["modelWindow"], 200_000)
        self.assertIn("segments", anatomy)
        for seg in ("system", "instructions", "memory", "tools", "history", "attachments", "images"):
            self.assertIn(seg, anatomy["segments"])
        self.assertGreater(anatomy["totalEstimatedTokens"], 0)

        proj = skill_sources.project_skill_token_cost(
            name="nature-figure",
            description="Create, revise, audit, and export manuscript scientific figures in Python or R.",
            body_text="# Nature Figure Skill\n" + ("Detailed plotting specification line.\n" * 120),
            tool_schemas=[{"name": "plot_panel", "description": "Render SVG", "input_schema": {"type": "object", "properties": {"dpi": {"type": "integer"}}}}],
        )
        self.assertGreater(proj["alwaysOnTokens"], 0)
        self.assertGreater(proj["onTriggerTokens"], proj["alwaysOnTokens"])
        self.assertGreater(proj["schemaTokens"], 0)

    def test_round8_compact_regex_unit_binding_and_supervised_recall_gate(self):
        from workbench import agent_tools

        # 1) A3 P1-3 & P1-4: Compact `pvalue=0.0312` and `p<0.001` MUST verify;
        #    unitless `"elapsed 3.20 s"` MUST NOT verify `"3.20 Å"`, and `"baseline 92.50"` MUST NOT verify `"92.50%"`!
        t_r8 = "8" * 32
        s_r8 = compaction.build_scientific_compaction_state(
            [
                {
                    "role": "assistant",
                    "turn": t_r8,
                    "content": (
                        "Compact stats: p=0.0312 and p<0.001; resolution 3.20 Å; accuracy 92.50%; true yield 88.40%. "
                        "Branch K did not improve over control; 消融方案未见改善。"
                    ),
                    "tools": [
                        {
                            "name": "sciauto_run_python",
                            "callId":"metrics","value":json.dumps({"ok":True,"exitCode":0,"stdout":"pvalue=0.0312 p<0.001 elapsed 3.20 s baseline 92.50 yield 88.40%"}),
                        }
                    ],
                }
            ]
        )["state"]
        by_val = {(k.get("metric"), k.get("operator"), k["value"]): k["verified"] for k in s_r8["keyNumbers"]}
        self.assertTrue(by_val.get(("p", "=", "0.0312")), f"Compact pvalue=0.0312 failed to verify: {s_r8['keyNumbers']}")
        self.assertTrue(by_val.get(("p", "<", "0.001")), f"Compact p<0.001 failed to verify: {s_r8['keyNumbers']}")
        self.assertFalse(by_val.get((None, None, "3.20")), "3.20 s must NOT falsely verify 3.20 Å!")
        self.assertFalse(by_val.get((None, None, "92.50")), "Bare 92.50 must NOT falsely verify 92.50%!")
        self.assertTrue(by_val.get((None, None, "88.40")), "88.40% with matching % unit must verify!")
        self.assertTrue(any("did not improve" in x for x in s_r8["pinnedNegativeFindings"]))
        self.assertTrue(any("未见改善" in x for x in s_r8["pinnedNegativeFindings"]))

        # 2) A3 P1-5: `_tool_memory_store` propagates invalid provenance errors, and `_tool_memory_recall`
        #    NEVER returns unreviewed, rejected, or stale items in `matches`!
        ctx = agent_tools.ToolContext(project_path=self.tmp, chat_id="c-mem", job_id="turn_valid_01")
        bad_store = json.loads(
            agent_tools.execute_tool(
                ctx,
                "sciauto_memory_store",
                {"key": "bad-prov", "content": "x", "provenance": {"turn": "INVALID FORMAT"}},
            )
        )
        self.assertFalse(bad_store["ok"], "Invalid provenance in sciauto_memory_store must NOT silently return ok=True!")

        d_csv = self.tmp / "data" / "mem_guard.csv"
        d_csv.parent.mkdir(parents=True, exist_ok=True)
        d_csv.write_bytes(b"k,v\n1,42\n")
        d_sha = hashlib.sha256(b"k,v\n1,42\n").hexdigest()

        ok_store = json.loads(
            agent_tools.execute_tool(
                ctx,
                "sciauto_memory_store",
                {
                    "key": "cal-gain-factor",
                    "content": "探测器增益系数固定为 1.842",
                    "provenance": {"file_line":"data/mem_guard.csv:L2", "data_sha256": {"data/mem_guard.csv": d_sha}},
                },
            )
        )
        self.assertTrue(ok_store["ok"], ok_store)
        fab_id = ok_store["fabricId"]

        # While still `proposed` (unreviewed), `matches` MUST be empty (`unreviewedProposals` holds it separately)!
        rec_unrev = json.loads(
            agent_tools.execute_tool(ctx, "sciauto_memory_recall", {"query": "探测器增益 1.842", "include_ruflo": False})
        )
        self.assertEqual(len(rec_unrev["matches"]), 0)
        self.assertEqual(len(rec_unrev["unreviewedProposals"]), 1)

        # Human approves -> now returned in `matches`!
        fab = memory_fabric.MemoryFabric(self.tmp)
        fab.decide_proposal(fab_id, action="approve", reviewer="PI", edited_claim_type="calibration_constant")
        rec_app = json.loads(
            agent_tools.execute_tool(ctx, "sciauto_memory_recall", {"query": "探测器增益 1.842", "include_ruflo": False})
        )
        self.assertEqual(len(rec_app["matches"]), 1)
        self.assertEqual(rec_app["matches"][0]["reviewState"], "approved")

        # Data drifts -> automatically marked `stale` and excluded from BOTH `matches` and `unreviewedProposals`!
        d_csv.write_bytes(b"k,v\n1,999\n")
        rec_stale = json.loads(
            agent_tools.execute_tool(ctx, "sciauto_memory_recall", {"query": "探测器增益 1.842", "include_ruflo": False})
        )
        self.assertEqual(len(rec_stale["matches"]), 0)
        self.assertEqual(len(rec_stale["unreviewedProposals"]), 0)

        # Rejected proposal is ALSO excluded from BOTH `matches` and `unreviewedProposals`!
        rej_store = json.loads(
            agent_tools.execute_tool(
                ctx,
                "sciauto_memory_store",
                {"key": "rej-rule", "content": "错误标定假设 777", "provenance": {"turn": "@turn:turn_valid_01"}},
            )
        )
        fab.decide_proposal(rej_store["fabricId"], action="reject", reviewer="PI")
        rec_rej = json.loads(
            agent_tools.execute_tool(ctx, "sciauto_memory_recall", {"query": "错误标定假设 777", "include_ruflo": False})
        )
        self.assertEqual(len(rec_rej["matches"]), 0)
        self.assertEqual(len(rec_rej["unreviewedProposals"]), 0)


if __name__ == "__main__":
    unittest.main()
