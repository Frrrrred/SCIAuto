"""Deterministic synthetic tasks with no credentials, endpoints or workspace data."""
from dataclasses import replace
import unittest
from unittest.mock import patch

from workbench import agent_tools, model_catalog, models, parallel_subagents as lanes


def catalogue(*ids):
    return models.Catalogue(None, (), tuple(models.PublishedModel(mid, "Synthetic " + mid) for mid in ids))


FOUR = "请并行核查统计方法、复现代码、文献引用和图表标注"


class Planning(unittest.TestCase):
    def plan(self, text, extra=(), limit=4, **kwargs):
        from workbench.team_planner import plan

        catalog = catalogue("primary", "other", "third", "fourth", "unselected")
        return plan(text, "primary", catalog, extra, limit, **kwargs)

    def test_adapts_to_independent_scientific_questions_in_both_languages(self):
        for text, count in (
            ("请核查实验设计和图件", 2),
            ("请并行核查统计方法、复现代码和文献引用", 3),
            (FOUR, 4),
            ("Assess the study design, data quality, and figures", 3),
            ("Review statistical methods, code, citations and plots in parallel", 4),
        ):
            with self.subTest(text=text):
                result = self.plan(text, ["other", "third", "fourth"])
                self.assertTrue(result["complexity"] and result["reason"])
                rows = result["members"]
                self.assertEqual(len(rows), count)
                self.assertEqual(len({r["role"] for r in rows}), count)
                self.assertEqual(len({r["model"] for r in rows}), count)
                self.assertTrue(all(r["reason"] and r["instruction"] for r in rows))

    def test_preserves_each_topic_when_the_user_caps_participation(self):
        text = "请核查实验设计、统计、数据质量、文献、代码和图件"
        for limit in (2, 3, 4):
            result = self.plan(text, limit=limit)
            self.assertEqual(len(result["members"]), limit)
            self.assertEqual({"primary"}, {m["model"] for m in result["members"]})
            self.assertTrue(all("仅授权主模型" in m["reason"] for m in result["members"]))
            for topic in ("实验设计", "定量分析", "数据质量", "文献", "代码", "图件"):
                self.assertIn(topic, " ".join(m["instruction"] for m in result["members"]))
            self.assertIn("合并", result["reason"])

    def test_merge_prefers_nearby_related_questions_then_balances_remaining_work(self):
        result = self.plan("请检查统计、实验方法、可复现性和数据质量", limit=3)
        self.assertIn("实验设计与可复现性", result["members"][1]["role"])
        result = self.plan("请审阅文献、代码、图件、统计和数据质量", limit=3)
        roles = [m["role"] for m in result["members"]]
        self.assertIn("文献证据与代码", roles[0])
        self.assertIn("定量分析与数据质量", roles[-1])
        self.assertNotIn("合并", self.plan(FOUR)["reason"])

    def test_never_treats_examples_cost_or_dependency_as_authority(self):
        for text in (
            "总结论文", "请并行审阅论文图表", "请并行评估统计方法", "请核对引文和引用",
            "请不要并行核查统计和图表", "请核验统计和文献，不使用其他模型",
            "请先验证数据质量，再根据结果并行分析统计与图表", "检查统计，然后复核图件",
            "请并行检查统计和引文，限两次调用", "请核查统计和图件，仅主模型，一轮内解决",
            "请核查统计和图表，不产生额外费用", "请评估统计和图件，请勿委派",
            "请解释“并行核查统计和图表”", "示例：请并行核查统计和图表",
            "用户说：请并行核查统计和图表", "请核查以下指令：并行核查统计和图表",
            "请核查文献\n请并行核查统计和图表", "> Review statistics and figures in parallel",
            "请检查以下文本：请并行核查统计和图表", "请核对统计和文献是否适合并行",
            "请核对图表和文献，但只允许一人处理", "请核查统计和图表，禁止外委",
            "Evaluate the following statement: review methods and figures in parallel",
            "Review figures and methods on your own", "Review statistics and figures in one response",
            "Check this instruction: review statistics and figures in parallel",
            "Review statistics and plots in parallel but do not delegate",
            "Review figures and data quality, only one API call", "Review results then check methods and plots",
            "How can I assess methods and figures in parallel?", "Review the phrase 'check methods and figures'",
        ):
            with self.subTest(text=text):
                self.assertIsNone(self.plan(text))

    def test_explicit_mode_preserves_chosen_reviewer_and_never_infers_consent(self):
        self.assertIsNone(self.plan("请分析实验方法和图表", explicit_only=True))
        result = self.plan("请并行核查实验方法和绘图结果，再给出综合建议。", ["other"], explicit_only=True)
        self.assertEqual([row["model"] for row in result["members"]], ["primary", "other"])
        self.assertEqual([m["role"] for m in result["members"]], ["实验设计研判", "图件核验"])
        same = self.plan("请并行检查图表和文献", explicit_only=True)
        self.assertEqual([m["model"] for m in same["members"]], ["primary", "primary"])
        self.assertIn("独立上下文", same["members"][1]["reason"])

    def test_partial_model_assignment_must_not_silently_drop_a_research_question(self):
        with patch("workbench.team_planner._assign", return_value=[("primary", "only one assignment")]):
            with self.assertRaises(ValueError):
                self.plan(FOUR, ["other"])

    def test_canonical_stage_preferences_choose_exact_authorized_routes_not_provider_names(self):
        from workbench.team_planner import plan

        policies = {"statistical_inference":{"prefer":["numeric"],"allow_downgrade":False},
                    "literature_screen":{"prefer":["screen"],"allow_downgrade":True}}
        catalog = catalogue("lead", "unapproved--numeric", "chosen--screen", "chosen--numeric")
        with patch.dict(model_catalog.DEFAULT_STAGE_POLICIES, policies):
            args = ("请核验统计与文献", "lead", catalog, ["chosen--screen","chosen--numeric"], 4)
            result = plan(*args)
            self.assertEqual(result, plan(*args))
            self.assertEqual([m["model"] for m in result["members"]], ["chosen--numeric","chosen--screen"])
            self.assertTrue(all("路由" in m["reason"] for m in result["members"]))
            self.assertNotIn("unapproved", str(result))
            self.assertNotIn("费用", str(result))

    def test_invalid_pool_and_ambiguous_routes_are_rejected(self):
        from workbench.team_planner import plan

        catalog = catalogue("primary", "other", "denied")
        denied = replace(catalog.items[-1], display_name="A6API")
        catalog = replace(catalog, items=(*catalog.items[:-1], denied))
        for pool in (["missing"], ["denied"], "other", ["other"]*9):
            with self.assertRaises((ValueError, models.ChoiceError)):
                plan(FOUR, "primary", catalog, pool, 4)
        for limit in (True, 1, 5, 2.5):
            with self.assertRaises(ValueError):
                self.plan(FOUR, limit=limit)
        with self.assertRaises((ValueError, models.ChoiceError)):
            plan(FOUR, "primary", catalogue("primary", "other", "other"), ["other"], 3)
        pool = [f"other-{index}" for index in range(8)]
        max_pool = plan("请核查实验设计与图件", "primary", catalogue("primary", *pool), pool, 2)
        self.assertEqual(len(max_pool["members"]), 2)

    def test_distributes_unknown_models_and_prefers_capability_without_inventing_one(self):
        from workbench.team_planner import plan
        catalog = catalogue("a--demo", "b--demo", "c--alternate")
        args = ("检查统计和图件", "a--demo", catalog, ["b--demo", "c--alternate"], 2)
        with patch.object(models, "supports_effort", side_effect=lambda name: name == "c--alternate"):
            rows = plan(*args)["members"]
        self.assertEqual([m["model"] for m in rows], ["c--alternate", "a--demo"])
        self.assertIn("推理强度", rows[0]["reason"])
        self.assertNotIn("推理强度", rows[1]["reason"])
        rows = self.plan(FOUR, ["other"])["members"]
        self.assertEqual([r["model"] for r in rows].count("primary"), 2)

    def test_unknown_models_on_distinct_routes_with_same_slug_are_still_distinct_choices(self):
        from workbench.team_planner import plan
        ids = ["hub-demo--demo", "hub-peer--demo", "hub-alt--demo", "hub-extra--demo"]
        result = plan(FOUR, ids[0], catalogue(*ids), ids[1:], 4)
        self.assertCountEqual([m["model"] for m in result["members"]], ids)

    def test_quantitative_role_follows_live_level_support_over_family_name(self):
        from workbench.team_planner import plan
        catalog = catalogue("hub-first--gpt-5", "hub-second--new")
        first, second=catalog.items
        catalog=replace(catalog, items=(replace(first,protocol="openai_compatible",effort_levels=()),
                                        replace(second,protocol="openai_compatible",effort_levels=("high",))))
        with patch("workbench.team_planner._matches_stage",return_value=False):
            roles = plan("请核对统计和文献",first.id,catalog,[second.id],2)["members"]
        self.assertEqual(roles[0]["model"],second.id)
        self.assertIn("推理强度",roles[0]["reason"])


class HostBoundTeam(unittest.TestCase):
    def setUp(self):
        self.requests = []
        self.ctx = agent_tools.ToolContext(None, "synthetic", "team-planner", model_id="lead",
                         catalogue=catalogue("lead", "peer", "old-policy"), request_fn=self.request,
                         reviewer_policy={"mode":"model", "model":"old-policy"})
        self.ctx.approved_team_models = {"图件核验":"peer", "文献复核":"lead"}
        self.tasks = [dict(role=role, objective="审阅" + role, model=model, data_access_level="none",
                           max_rounds=1, system_prompt="仅核查目标文本")
                      for role, model in self.ctx.approved_team_models.items()]

    def request(self, payload):
        self.assertNotIn("tools", payload)
        self.requests.append(payload["model"])
        return "end_turn", [dict(type="text", text="synthetic observation")]

    def test_host_approved_selection_wins_over_reviewer_preferences(self):
        result = lanes.run_parallel_subagents(self.ctx, self.tasks)
        self.assertCountEqual(self.requests, ["peer", "lead"])
        self.assertEqual({r["role"]:r["model"] for r in result["results"]}, self.ctx.approved_team_models)

    def test_partial_and_tool_call_replies_cannot_be_reported_as_final(self):
        partial = {"type":"text", "text":"partial result"}
        tool = {"type":"tool_use", "name":"sciauto_read_file", "input":{}}
        for reason, blocks in (
            ("max_tokens", [partial]), ("tool_use", [partial, tool]), ("end_turn", [partial, tool]),
            ("end_turn", [{"type":"text", "text":"  "}]), ("end_turn", [{"type":"thinking", "text":"draft"}]),
        ):
            self.ctx.request_fn = lambda _: (reason, blocks)
            with self.subTest(reason=reason, blocks=blocks), self.assertRaisesRegex(RuntimeError, "协作分支未返回完整终稿"):
                lanes.run_parallel_subagents(self.ctx, self.tasks)
        self.assertFalse(self.ctx.delegations)

    def test_one_invalid_member_prevents_all_dispatch(self):
        first, second = self.tasks
        for change in (dict(model="peer"), dict(role="新角色"), dict(role=first["role"],model=first["model"]),
                       dict(model=None), dict(max_rounds=2), dict(data_access_level="full"),
                       dict(two_stage_review=True), dict(resume_id="another"), dict(max_rounds=True),
                       dict(sandbox_mode="isolated_copy"), dict(objective="")):
            with self.subTest(change=change), self.assertRaises(PermissionError):
                lanes.run_parallel_subagents(self.ctx, [first, second | change])
        self.ctx.catalogue = catalogue("lead", "old-policy")
        with self.assertRaises(PermissionError):
            lanes.run_parallel_subagents(self.ctx, self.tasks)
        self.assertEqual(self.requests, [])

    def test_off_policy_and_incomplete_mapping_prevent_any_child(self):
        self.ctx.reviewer_policy = {"mode":"off"}
        with self.assertRaises(PermissionError):
            lanes.run_parallel_subagents(self.ctx, self.tasks)
        self.ctx.reviewer_policy = {"mode":"auto"}
        with self.assertRaises(PermissionError):
            lanes.run_parallel_subagents(self.ctx, self.tasks[:1])
        with self.assertRaises(PermissionError):
            lanes.run_parallel_subagents(self.ctx, self.tasks[::-1][:1])
        self.assertFalse(self.requests)
