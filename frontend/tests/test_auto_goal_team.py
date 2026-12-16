"""Pure admission and loopback service checks for automatic, per-goal delegation."""
from types import SimpleNamespace
import unittest

from frontend.tests import test_goal_team as fixture
import local_goal_store
import local_goal_team
import local_goals

TARGET = "请并行核查实验方法和绘图结果，再给出综合建议。"


class Admission(unittest.TestCase):
    def test_full_prompt_suggestions_never_grant_execution_or_copy_user_text(self):
        for target in ("请核查统计和文献。", "请核查统计。另请核查文献。", "请核查统计。\n请核查文献。",
                       "Review statistics. Also check citations.", "请核查统计。另请核查文献。核对统计。"):
            with self.subTest(target=target):
                state = self.configure(target)
                self.assertFalse(state["pending"])
                self.assertNotIn("teamRoutes",state)
                self.assertEqual(local_goal_store.public(state).get("teamSuggestion"), ["定量分析","文献证据"])
        for text in ("请核查统计。文献仅作背景", "请核查统计。原文为“请核查文献。”",
                     "请核查统计和文献。不要并行。", "请核查统计。先核对文献然后交付",
                     "Review statistics. Review citations. Do not use other agents."):
            self.assertNotIn("teamSuggestion",local_goal_store.public(self.configure(text)))
        self.assertNotIn("teamSuggestion",local_goal_store.public(self.configure("请核查统计和文献",{"mode":"off"})))

    def test_rejection_beats_manual_team_and_cannot_be_bypassed_by_planner(self):
        from workbench import goal_plan, team_planner
        self.assertFalse(team_planner.delegation_locked(self.configure("请核查统计假设")))
        self.assertFalse(team_planner.delegation_locked(self.configure("请核查统计和图件",contract="release")))
        manual = {"mode":"team","analyst":"lead","model":"peer"}
        allowed = self.configure("请比较不确定性和其他模型的误差", manual)
        self.assertIn("teamRoutes",allowed)
        self.assertFalse(team_planner.delegation_locked(allowed))
        self.assertFalse(self.configure("Review methods. Review figures in parallel.")["pending"])
        for ending in ("不要并行。", "请勿委派。", "必须单独完成", "Do not delegate."):
            with self.subTest(ending=ending), self.assertRaisesRegex(ValueError,"并行"):
                self.configure("请核查统计和文献。"+ending, manual)
        for text in ("请核查统计。另请核查文献。", "请并行核查统计和文献。不要并行。"):
            state = self.configure(text)
            step = dict(id="child",tool="sciauto_delegate_parallel",args={})
            self.assertTrue(local_goal_team.dispatch_error(state,step,None,"lead"))
            with self.assertRaises(PermissionError):
                local_goal_team.reserve_child(state,step,"lead","call")
            self.assertNotIn("reviewRequests",state)
            with self.assertRaisesRegex(ValueError,"协作"):
                goal_plan.decode(dict(tasks=[],run=[step]),state)

    def configure(self, prompt, policy=None, *, reviewer_explicit=True, **spec):
        state = local_goal_store.make("f"*32, prompt, {"workflow":"agent","maxRequests":16,**spec}, [], "lead", "Demo")
        catalog = SimpleNamespace(items=[SimpleNamespace(id="lead", display_name="Demo"),
                                         SimpleNamespace(id="peer", display_name="Expert")])
        state["reviewerPolicy"] = local_goal_team.configure(
            state, policy or {"mode":"auto"}, catalog, reviewer_explicit=reviewer_explicit)
        return state

    def test_no_automatic_spend_for_single_sequential_negative_and_special_goals(self):
        cases = ["修复一个错别字", "分析实验设计并核查绘图结果", "并行检查统计方法", "并行审查论文图表",
                 "请不要并行核查实验方法和绘图结果", "仅由主模型并行核查实验方法和绘图结果",
                 "请单智能体分别审阅实验设计和图件", "串行检查统计和图表，不要调用专家组",
                 "先检查实验设计，再根据结果并行审查图表和文献", "请并行检查实验设计，然后根据它生成图表",
                 "请勿调用子任务；并行评估统计方法与图表", "不并行核查实验方法和绘图结果",
                 "请并行分析统计方法与图表，不要分给其他模型", "只用一个智能体同时核查文献与复现",
                 "请并行检查统计分析和图表，但不调用子智能体", "请解释并行核查实验方法和图件的优缺点",
                 "请翻译：并行评估实验设计和图件", "请翻译「并行评估实验设计和图件」",
                 "Please explain parallel reviews of methods and figures", "No parallel checks of figures and literature",
                 "Do not run parallel reviews of methods and figures", "How can I review methods and figures in parallel?"]
        for prompt in cases:
            with self.subTest(prompt=prompt):
                self.assertFalse(self.configure(prompt)["pending"])
        for kw in ({"policy":{"mode":"off"}}, {"workflow":"joint"}, {"contract":"release"}, {"researchAction":"review"}):
            with self.subTest(**kw):
                self.assertNotIn("teamRoutes", self.configure(TARGET, **kw))

    def test_roles_selected_by_topic_and_no_file_access(self):
        for prompt in (TARGET, "请分头评估数据质量与可复现性", "Review statistics and citations in parallel",
                       "请并行分析论文的统计方法与图表", "请并行核查图件和实验方法",
                       "请并行检查数据质量和文献，但不要改动工程文件"):
            with self.subTest(prompt=prompt):
                state = self.configure(prompt)
                step, = state["pending"]
                self.assertEqual(step["tool"], "sciauto_delegate_parallel")
                tasks = step["args"]["tasks"]
                self.assertEqual(len({row["role"] for row in tasks}),2)
                self.assertEqual(len({row["objective"] for row in tasks}),2)
                self.assertTrue(all(t["model"]=="lead" and t["max_rounds"]==1 and t["data_access_level"]=="none"
                                    for t in tasks))
                self.assertTrue(local_goal_store.public(state)["team"]["sameModel"])

    def test_ambiguous_or_cost_limited_requests_stay_single(self):
        for prompt in (
            "请分别分析统计方法和图件，只发一次请求，不要额外花费。",
            "请分别分析统计方法和图件", "请同时检查图表和文献",
            "请并行分析统计和图表，只调用一次", "请并行分析统计和图表，不要额外花费。",
            "请并行核对图表与文献，限 1 次请求", "请并行评估统计与图件，预算不超过 0.1 元",
            "请并行核对图表与文献，用一次请求完成", "请并行分析统计和图表，节省开销",
            "Review statistics and citations in parallel with only one request",
            "Check methods and figures in parallel at zero additional cost",
            "Review methods and figures in parallel. Limit to 1 API call.",
            "Review methods and figures in parallel, once only",
            "Review methods and figures in parallel using one model only",
        ):
            with self.subTest(prompt=prompt):
                self.assertFalse(self.configure(prompt)["pending"])

    def test_review_route_consent_and_display_names_match_the_pending_tasks(self):
        policy = {"mode":"model", "model":"peer"}
        for explicit in (True, False):
            with self.subTest(explicit=explicit):
                state = self.configure(TARGET, policy, reviewer_explicit=explicit)
                team = local_goal_store.public(state)["team"]
                self.assertEqual(team["sameModel"], not explicit)
                self.assertEqual([m["label"] for m in team["members"]], ["Demo", "Expert" if explicit else "Demo"])
                self.assertEqual(state["reviewerPolicy"]["model"], "peer" if explicit else "lead")

    def test_manual_team_keeps_precedence_and_rejects_contracts(self):
        selected = {"mode":"team", "analyst":"lead", "model":"peer"}
        with self.assertRaisesRegex(ValueError,"确认"):
            self.configure(TARGET, selected, reviewer_explicit=False)
        self.assertFalse(local_goal_store.public(self.configure(TARGET,selected))["team"]["automatic"])
        with self.assertRaises(ValueError):
            self.configure(TARGET, selected, contract="release")
        with self.assertRaises(ValueError):
            local_goal_team.selection({"mode":"team", "model":"peer"}, "lead")

    def test_same_model_cannot_substitute_one_roles_answer_for_both(self):
        state = self.configure(TARGET)
        step, = state["pending"]
        first, second = step["args"]["tasks"]
        opinion = dict(role=first["role"], model=first["model"], ok=True, summary="synthetic")
        result = {"ok":True, "results":[opinion, opinion]}
        local_goal_team.collect(state,step,result)
        self.assertNotEqual(first["role"],second["role"])
        self.assertFalse(result["ok"])
        self.assertNotIn("teamOpinions",state)


class Delivery(unittest.TestCase):
    def test_suggestion_only_never_starts_a_child_or_sends_a_second_plan(self):
        f = self.f
        target = "请核查统计。另请核查文献。"
        f.lib.tool_policy(f.pid,f.chat,"sciauto_delegate_parallel","allow",0)
        local_goals.create(f.lib,f.scope,f.chat,f.run.identity,target,[],f.model,f.version)
        self.assertTrue(f.run.claim())
        self.assertFalse(f.received)
        f.decisions=iter([{"blocked":"缺少可核对的附件"}])
        local_goals.execute(f.lib,f.run)
        self.assertEqual(len(f.received),1)
        self.assertEqual(f.received[0][0],"lead")
        self.assertNotIn("sciauto_delegate_parallel",f.received[0][-1])
        self.assertNotIn("sciauto_delegate_subagent",f.received[0][-1])
        self.assertIn(target,f.received[0][-1])
        item=f.lib.conversation(f.pid,f.chat)["goals"][0]
        self.assertEqual(item["teamSuggestion"], ["定量分析","文献证据"])
        self.assertNotIn("team",item)
        self.assertEqual(item["reviewRequests"],0)

    def setUp(self):
        self.f = fixture.GoalTeam()
        self.addCleanup(self.f.doCleanups)
        self.f.setUp()

    def start(self, permission="allow", policy=None, target=TARGET):
        f = self.f
        f.lib.tool_policy(f.pid, f.chat, "sciauto_delegate_parallel", permission, 0)
        local_goals.create(f.lib, f.scope, f.chat, f.run.identity, target, [], f.model, f.version, policy)
        self.assertTrue(f.run.claim())
        with f.run.edit() as state:
            self.assertIn("teamRoutes",state)
            team = local_goal_store.public(state)["team"]
            self.assertTrue(team["automatic"])
            self.assertTrue(team["reason"])
            self.assertEqual(len(team["members"]), 2)
        return f

    def test_same_account_gets_parallel_readonly_requests_and_synthesis(self):
        f = self.start()
        local_goals.execute(f.lib, f.run)
        self.assertEqual([row[0] for row in f.received],["lead"]*3)
        self.assertIn("lead-observation",f.received[-1][3])
        self.assertIn("同一模型",f.received[-1][3])
        view=f.lib.conversation(f.pid,f.chat)["goals"][0]
        self.assertEqual((view["requests"],view["reviewRequests"]), (1,2))
        self.assertTrue(view["team"]["sameModel"])
        self.assertIn("实验设计",str(view["team"]["opinions"]))
        self.assertIn("图件",str(view["team"]["opinions"]))
        self.assertIn("同一模型",f.lib.goal_report(f.pid,f.chat,f.run.identity)["text"])

    def test_only_explicit_reviewer_may_receive_second_branch(self):
        f = self.start(policy={"mode":"model","model":self.f.team["model"]},target="请并行检查统计分析和文献引用")
        local_goals.execute(f.lib, f.run)
        self.assertEqual(sorted(r[0] for r in f.received[:2]), ["lead","review"])
        self.assertEqual([r[0] for r in f.received[2:]], ["lead"])
        view=f.lib.conversation(f.pid,f.chat)["goals"][0]
        self.assertTrue(view["team"]["sameModel"])  # Both channels publish the same "demo" model.
        self.assertEqual([op["model"] for op in view["team"]["opinions"]],[f.model,f.team["model"]])
        self.assertEqual(view["status"],"complete")

    def test_cc_stack_waits_for_approval_before_parallel_requests(self):
        self.f.select_cc_stack()
        f = self.start("ask", policy={"mode":"model", "model":self.f.team["model"]})
        self.assertEqual(local_goals.next_step(f.run, f.lib), "await")
        view = f.lib.conversation(f.pid, f.chat)
        self.assertEqual(view["goals"][0]["reviewRequests"], 0)
        self.assertEqual([m["model"] for m in view["goals"][0]["team"]["members"]], [f.model,f.team["model"]])
        self.assertFalse(f.received)
        call, = [c for c in view["toolPermissions"]["calls"] if c["status"] == "pending"]
        f.lib.answer_tool(f.pid, f.chat, call["id"], "allow", call["revision"])
        local_goals.execute(f.lib, f.run)
        self.assertEqual(sorted(r[1] for r in f.received[:2]), ["ccs-lead/demo", "ccs-review/demo"])
        self.assertEqual([r[1] for r in f.received[2:]], ["ccs-lead/demo"])
        self.assertTrue(all(r[2] is None for r in f.received))
        self.assertEqual(f.lib.conversation(f.pid,f.chat)["goals"][0]["status"], "complete")

    def test_previous_review_account_is_not_silently_reused_or_replaced(self):
        from workbench import turns
        import json
        old={"mode":"model", "model":self.f.team["model"]}
        with self.f.run.project.transaction(write=True) as db:
            db.execute("CREATE TABLE IF NOT EXISTS chat_review_choice (chat TEXT PRIMARY KEY, policy TEXT)")
            db.execute("INSERT OR REPLACE INTO chat_review_choice VALUES (?, ?)", (self.f.chat, json.dumps(old)))
        f=self.start()
        local_goals.execute(f.lib, f.run)
        self.assertEqual([r[0] for r in f.received], ["lead"]*3)
        with f.run.project.transaction() as db:
            self.assertEqual(turns.reviewer_choice(db,f.chat),old)

    def test_explicit_auto_remains_auto_after_assignment(self):
        from workbench import turns
        f=self.start(policy={"mode":"auto"})
        with f.run.project.transaction() as db:
            self.assertEqual(turns.reviewer_choice(db,f.chat),{"mode":"auto"})
        with f.run.edit() as state:
            state["reviewRequests"]=79
        local_goals.execute(f.lib, f.run)
        self.assertFalse(f.received)

    def test_lost_reviewer_blocks_all_branches_before_any_post(self):
        f=self.start(policy={"mode":"model","model":self.f.team["model"]})
        f.add_channel("review")
        local_goals.execute(f.lib, f.run)
        self.assertFalse(f.received)
        with f.run.edit() as state:
            self.assertIn("渠道",str(state["events"]))

    def test_insufficient_synthesis_budget_stops_before_first_request(self):
        f = self.start()
        with f.run.edit() as state:
            state["requests"] = state["spec"]["maxRequests"]
        local_goals.execute(f.lib, f.run)
        self.assertFalse(f.received)
        with f.run.edit() as state:
            self.assertIn("额度",str(state["events"]))

    def test_refused_delegation_never_dispatches(self):
        f = self.start("deny")
        local_goals.execute(f.lib, f.run)
        self.assertEqual(f.received,[])
        with f.run.edit() as state:
            self.assertNotEqual(state["status"],"complete")
            self.assertNotIn("teamOpinions",state)

    def revoke_running(self):
        f = self.f
        calls = f.lib.conversation(f.pid,f.chat)["toolPermissions"]["calls"]
        call, = [row for row in calls if row["status"] == "running"]
        f.lib.answer_tool(f.pid, f.chat, call["id"], "revoke", call["revision"])
        return call["id"]

    def test_revoked_during_catalogue_refresh_never_sends(self):
        from threading import Barrier
        from unittest.mock import patch
        from workbench.parallel_subagents import current_lane
        f = self.start()
        catalog = f.lib.manager.catalogue
        revoked = []

        waiting = Barrier(2, action=lambda: revoked.append(self.revoke_running()), timeout=8)
        def refreshed(*args, **kwargs):
            result = catalog(*args, **kwargs)
            if current_lane.get():
                waiting.wait()
            return result

        with patch.object(f.lib.manager, "catalogue", side_effect=refreshed):
            local_goals.execute(f.lib, f.run)
        self.assertEqual(len(revoked), 1)
        self.assertFalse(f.received)
        with f.run.edit() as state:
            self.assertEqual(state["status"],"blocked")
            self.assertFalse(state.get("subInflight"))

    def test_revoke_between_durable_marks_and_wire_write_never_sends(self):
        self.before_wire(replace_call=False)

    def test_superseded_tool_cannot_send_or_clear_its_successor(self):
        self.before_wire(replace_call=True)

    def before_wire(self, *, replace_call):
        from contextlib import contextmanager
        from threading import Barrier
        from unittest.mock import patch
        f = self.start()
        transaction = f.run.transaction
        changed = []

        def change():
            if replace_call:
                with transaction(owned=True) as (_,state):
                    state["toolInflight"] = "new-invocation"
            else:
                self.revoke_running()
            changed.append(True)

        waiting = Barrier(2, action=change, timeout=8)
        @contextmanager
        def after_mark(*args, **kwargs):
            with transaction(*args, **kwargs) as (db,state):
                before = set(state.get("subInflight", []))
                yield db,state
                marked = set(state.get("subInflight", [])) - before
            if marked:
                waiting.wait()

        with patch.object(f.run,"transaction",after_mark):
            self.assertEqual(local_goals.next_step(f.run, f.lib),"halt")
        self.assertEqual(changed,[True])
        self.assertFalse(f.received)
        with f.run.edit() as state:
            self.assertFalse(state.get("subInflight"))
            self.assertEqual(state.get("toolInflight"), "new-invocation" if replace_call else None)
