"""Inspect synthetic requests at the Official input boundary without launching Codex."""
import json
import unittest
from unittest.mock import patch

from workbench import agent_tools, models, official_inputs, official_tools, parallel_subagents as lanes


MODEL = "ccs-via-official--synthetic"
RULE = "请独立判断，明确列出证据与未知。"


def branch(role, objective):
    return dict(role=role, objective=objective, model=MODEL, data_access_level="none",
                max_rounds=1, system_prompt=RULE, justification_category="parallel_speedup")


class CompactLanes(unittest.TestCase):
    def setUp(self):
        self.received = {}
        catalog = models.Catalogue(None, (), (models.PublishedModel(MODEL,"Synthetic"),))
        self.ctx = agent_tools.ToolContext(None, "offline", self.id(), model_id=MODEL,
                                          reviewer_policy={"mode":"model", "model":MODEL},
                                          catalogue=catalog, request_fn=self.request)

    def request(self, body):
        _, child, role = lanes.current_lane.get()
        prompt, = official_inputs.turn_input(body)
        offered = official_tools.Offered(body)
        self.received[role] = (child, prompt["text"], {name for name, _ in offered.original.values()})
        return "end_turn", [{"type":"text", "text":role + "独立意见"}]

    def run_team(self, specs):
        self.ctx.approved_team_models = {s["role"]:s["model"] for s in specs}
        return lanes.run_parallel_subagents(self.ctx, specs)

    def test_distinct_text_only_branches_keep_role_target_and_scientific_instructions_once(self):
        target = "请并行核查统计方法、复现代码、文献引用和图表标注。"
        specs = [branch(role, f"只分析{role}。\n{target}") for role in ("统计", "代码", "文献", "图件")]
        result = self.run_team(specs)
        self.assertEqual(len({r[0] for r in self.received.values()}), 4)
        self.assertEqual([r["summary"] for r in result["results"]], [s["role"]+"独立意见" for s in specs])
        self.assertEqual(len(result["consensusMatrix"]["uniqueFindings"]), 4)
        for spec in specs:
            _, prompt, tools = self.received[spec["role"]]
            self.assertFalse(tools)
            self.assertIn(f'【只读子智能体角色：{spec["role"]}】', prompt)
            self.assertEqual(prompt.count(spec["objective"]), 1)
            self.assertEqual(prompt.count(RULE), 1)
            self.assertNotIn("独立意见", prompt)
            self.assertNotIn("实际投递路径", prompt)
            self.assertNotIn("topicVersion", prompt)
            self.assertNotIn("读取文件与公开文献", prompt)

    def test_no_tools_authorized_does_not_offer_the_entire_readonly_menu_on_earlier_steps(self):
        spec = dict(branch("路线建议", "独立提出待验证事项"), max_rounds=3,
                    justification_category="spec_verification")
        lanes.run_single_subagent(self.ctx, spec, profiles={})
        self.assertFalse(self.received[spec["role"]][2])
        self.assertTrue(lanes.readonly_schemas())
        self.assertEqual(lanes.readonly_schemas([]), [])

    def test_metadata_branch_offers_only_metadata_and_never_promises_full_access(self):
        spec = dict(branch("目录核查", "判断目录结构"), max_rounds=2, data_access_level="metadata",
                    justification_category="spec_verification")
        with patch("workbench.skill_router.discover_all_available_skills", return_value=[]):
            lanes.run_single_subagent(self.ctx, spec, profiles={}, overview="\nfile_list")
        _, prompt, tools = self.received[spec["role"]]
        self.assertEqual(tools, set(lanes.DATA_ACCESS_LEVELS["metadata"]))
        self.assertIn("file_list", prompt)
        self.assertIn("元数据", prompt)
        self.assertNotIn("实际投递路径", prompt)
        self.assertNotIn("读取文件与公开文献", prompt)

    def test_default_rules_still_request_evidence_and_limits_without_file_claims(self):
        spec = dict(branch("澄清", "分析潜在局限"), system_prompt="", justification_category="spec_verification")
        lanes.run_single_subagent(self.ctx, spec, profiles={})
        _, prompt, tools = self.received[spec["role"]]
        self.assertFalse(tools)
        self.assertIn("无工具权限", prompt)
        self.assertIn("证据缺口", prompt)
        self.assertIn("可证伪", prompt)

    def test_blank_objective_does_not_dispatch_without_a_team_mapping(self):
        with self.assertRaisesRegex(ValueError, "目标"):
            lanes.run_single_subagent(self.ctx, branch("澄清", "   \n   "), profiles={})
        self.assertFalse(self.received)

    def test_long_objective_keeps_final_constraints_and_leading_whitespace_verbatim(self):
        objective = "  " + "核对每一步的原始条件与样本选择规则。\n" * 200 + "最终按样本量报告，不得插补。\n"
        result = self.run_team([branch("统计", objective), branch("图件","核对标注")])
        self.assertIn(objective, self.received["统计"][1])
        self.assertEqual(self.ctx.delegations[0]["objective"], objective)
        self.assertTrue(result["ok"])

    def test_excessive_objective_stops_entire_wave_before_first_request(self):
        with self.assertRaisesRegex(ValueError, "目标"):
            self.run_team([branch("A","first"), branch("B","研究" * 10922 + "12345")])
        self.assertFalse(self.received)

    def test_exact_byte_limit_preserves_each_character(self):
        objective = "研究" * 10922 + "1234"
        self.assertEqual(len(objective.encode("utf-8")), 65536)
        self.run_team([branch("A", objective), branch("B","other")])
        self.assertIn(objective, self.received["A"][1])

    def test_versioned_reviews_keep_evidence_guidance_and_full_preview(self):
        evidence = [{"path":"synthetic.txt","sha":"a"*64,"preview":"one\n两段内容\n第三行。"}]
        spec = dict(branch("复现", "复核证据"), review_inputs=evidence, data_access_level="full",
                    justification_category="spec_verification")
        with patch("workbench.skill_router.discover_all_available_skills", return_value=[]):
            _, result = lanes.run_single_subagent(self.ctx, spec, profiles={})
        _, prompt, _ = self.received[spec["role"]]
        for part in (RULE, "topicVersion", "locator", "quote", "预览", "全文", "核对"):
            self.assertIn(part, prompt)
        self.assertEqual(json.loads(prompt.splitlines()[-1]), evidence)
        self.assertEqual(result["inputVersions"], {"synthetic.txt":"a"*64})
