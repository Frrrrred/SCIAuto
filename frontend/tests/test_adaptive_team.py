"""Exercise adaptive goal admission, durable handoff and HTTP routing on synthetic providers."""
from collections import Counter
import base64
import json
from threading import Barrier
import unittest
from unittest.mock import patch

from frontend.tests import test_goal_team as fixture
import local_goal_store
import local_goal_team
import local_goals
from workbench import goal_plan, models, turns


TARGET = "请并行核查统计方法、复现代码、文献引用和图表标注"


def adaptive(*models, limit=4):
    return {"mode":"adaptive", "models":list(models), "maxAgents":limit}


class Admission(unittest.TestCase):
    def test_allowlist_is_explicit_bounded_and_unambiguous(self):
        self.assertEqual(local_goal_team.selection(adaptive(), "lead"), adaptive())
        allowed = adaptive(*map(str,range(8)),limit=2)
        self.assertEqual(local_goal_team.selection(allowed, "lead"), allowed)
        for item in (
            adaptive("lead"), adaptive("peer","peer"), adaptive(""), adaptive(" peer"),
            adaptive(None), adaptive(123), adaptive(*map(str,range(9))),
            adaptive(limit=1), adaptive(limit=5), adaptive(limit=True), adaptive(limit=2.0),
            {**adaptive(), "models":"peer"}, {**adaptive(), "token":"hidden"},
            {"mode":"adaptive", "models":[]},
        ):
            with self.subTest(item=item), self.assertRaises((ValueError,models.ChoiceError)):
                local_goal_team.selection(item, "lead")

    def test_contract_uses_its_own_review_and_never_inherits_a_pool(self):
        state = local_goal_store.make("f"*32,TARGET,{"workflow":"agent","contract":"release"},[],"lead","Demo")
        from types import SimpleNamespace
        catalogue = SimpleNamespace(items=[SimpleNamespace(id="lead",display_name="Demo")])
        with self.assertRaises(ValueError):
            local_goal_team.configure(state,adaptive(),catalogue,reviewer_explicit=False)
        chosen = local_goal_team.configure(state,adaptive(),catalogue,reviewer_explicit=True)
        self.assertEqual(chosen,{"mode":"model","model":"lead"})
        self.assertEqual(state["adaptive"]["complexity"],"专项流程")
        self.assertFalse(state["pending"])

    def test_missing_member_on_reopen_invalidates_report(self):
        state = local_goal_store.make("c"*32,TARGET,{"workflow":"agent"},[],"lead","Demo")
        members = [dict(role=r,model="lead") for r in ("图表","引用","统计")]
        state.update(status="complete",done=["team"],teamMembers=members,teamRoutes={"lead":["Demo",""]},
                     teamOpinions=[dict(m,summary="ok") for m in members[:-1]],outputs={"report":"report.md"})
        restored = goal_plan.load_goal_state(local_goal_store.dump(state))
        self.assertEqual(restored["status"],"blocked")
        self.assertNotIn("report",restored["outputs"])

    def test_a_missing_route_snapshot_cannot_be_treated_as_unrestricted(self):
        state = {"adaptive":{"maxAgents":4},"model":"lead"}
        self.assertFalse(local_goal_team.routes_match(state,None,"lead"))

    def test_repeated_or_unplanned_requests_do_not_consume_new_grants(self):
        from workbench.parallel_subagents import current_lane
        state = {"adaptive":{"maxAgents":2},"spec":{"workflow":"agent"},
                 "teamMembers":[{"role":"甲","model":"lead"},{"role":"乙","model":"peer"}]}
        lane = current_lane.set(("job","child","甲"))
        try:
            step = {"id":"team"}
            local_goal_team.reserve_child(state,step,"lead","team")
            with self.assertRaises(PermissionError):
                local_goal_team.reserve_child(state,step,"lead","different-call-for-same-attempt")
            for req,model in ((step,"lead"),(step,"peer"),({"id":"later"},"lead")):
                with self.assertRaises(PermissionError):
                    local_goal_team.reserve_child(state,req,model,"team")
        finally:
            current_lane.reset(lane)
        self.assertEqual(state["reviewRequests"],1)
        state["reviewRequests"] = local_goal_team.REQUEST_LIMIT
        with self.assertRaisesRegex(ValueError,"额度"):
            local_goal_team.reserve_child(state,step,"lead","team")


class Delivery(unittest.TestCase):
    def setUp(self):
        self.f = fixture.GoalTeam()
        self.addCleanup(self.f.doCleanups)
        self.f.setUp()

    def create(self, policy, *, target=TARGET, permission="allow", selected=None):
        f = self.f
        f.lib.tool_policy(f.pid,f.chat,"sciauto_delegate_parallel",permission,0)
        local_goals.create(f.lib,f.scope,f.chat,f.run.identity,target,selected or [],f.model,f.version,policy)
        self.assertTrue(f.run.claim())
        return f

    def view(self):
        return self.f.lib.conversation(self.f.pid,self.f.chat)["goals"][0]

    def assert_wave(self, count):
        f = self.f
        view = self.view()
        team = view["team"]
        self.assertTrue(team["adaptive"] and team["automatic"])
        self.assertTrue(team["reason"] and team["complexity"])
        self.assertEqual(len(team["members"]),count)
        self.assertTrue(all(m["reason"] for m in team["members"]))
        self.assertEqual(len({m["role"] for m in team["members"]}),count)
        f.both = Barrier(count, timeout=8)
        local_goals.execute(f.lib,f.run)
        final = self.view()
        self.assertEqual(final["status"],"complete", final["events"][-1])
        self.assertEqual((final["requests"],final["reviewRequests"]), (1,count))
        for delivered, planned in zip(final["team"]["members"],team["members"],strict=True):
            self.assertEqual(delivered["performance"]["status"],"succeeded")
            self.assertEqual({k:v for k,v in delivered.items() if k!="performance"},planned)
        self.assertEqual([(o["role"],o["model"]) for o in final["team"]["opinions"]],
                         [(m["role"],m["model"]) for m in team["members"]])
        self.assertEqual(len(f.received),count+1)
        self.assertEqual(f.received[-1][0],"lead")
        self.assertIn("teamOpinions",f.received[-1][-1])
        for m in team["members"]:
            self.assertIn(m["role"],f.received[-1][-1])
        return final

    def test_four_distinct_roles_follow_only_the_approved_routes(self):
        f=self.f
        f.add_channel("other")
        f.version = f.lib.models(f.pid,f.chat)["version"]
        pool = [*map(f.team.get, ("analyst","model")), "hub-other--demo"]
        self.create(adaptive(*pool))
        final = self.assert_wave(4)
        ids = [m["model"] for m in final["team"]["members"]]
        self.assertEqual(set(ids),{f.model,*pool})
        self.assertTrue(final["team"]["sameModel"])
        self.assertEqual(Counter(f"hub-{r[0]}--demo" for r in f.received[:-1]), Counter(ids))
        for name,_,key,_ in f.received:
            self.assertEqual(key,"Bearer fixture-"+name)
        self.assertNotIn("fixture-", str(final["team"]))
        report = f.lib.goal_report(f.pid,f.chat,f.run.identity)["text"]
        self.assertIn("仅基于目标描述",report)
        self.assertNotIn("已验证子任务",report)
        self.assertNotIn("sciauto_delegate_parallel",report)

    def test_three_roles_use_primary_only_and_do_not_inherit_or_persist_old_selection(self):
        f = self.f
        old = {"mode":"model","model":f.team["model"]}
        with f.run.project.transaction(write=True) as db:
            db.execute("CREATE TABLE IF NOT EXISTS chat_review_choice (chat TEXT PRIMARY KEY, policy TEXT)")
            db.execute("INSERT OR REPLACE INTO chat_review_choice VALUES (?,?)",(f.chat,json.dumps(old)))
        self.create(adaptive(),target="请并行核查统计方法、复现代码、文献引用")
        final = self.assert_wave(3)
        self.assertTrue(final["team"]["sameModel"])
        self.assertTrue(all(row[0]=="lead" for row in f.received))
        self.assertIn("同一模型",f.received[-1][-1])
        with f.run.project.transaction() as db:
            self.assertEqual(turns.reviewer_choice(db,f.chat),old)

    def test_authorized_cc_stack_reloads_plan_without_rescheduling(self):
        f = self.f
        f.select_cc_stack()
        policy = adaptive(f.team["model"],limit=2)
        self.create(policy,permission="ask")
        self.assertEqual(local_goals.next_step(f.run,f.lib),"await")
        self.assertFalse(f.received)
        call, = [r for r in f.lib.conversation(f.pid,f.chat)["toolPermissions"]["calls"] if r["status"]=="pending"]
        f.lib.answer_tool(f.pid,f.chat,call["id"],"allow",call["revision"])
        with f.run.edit() as state:
            state["status"] = "resume"
        f.run = local_goal_store.Run(f.run.project,f.run.lease,f.chat,f.run.identity)
        self.assertTrue(f.run.claim())
        with patch("workbench.team_planner.plan",side_effect=AssertionError("replanned")):
            self.assert_wave(2)
        self.assertEqual(sorted(r[1] for r in f.received[:-1]),["ccs-lead/demo","ccs-review/demo"])

    def test_single_intent_does_not_dispatch_or_retain_candidates(self):
        f=self.create(adaptive(self.f.team["model"]),target="修正文稿标题中的一个错别字")
        self.assertNotIn("team",self.view())
        self.assertTrue(self.view()["adaptive"]["reason"])
        with f.run.edit() as state:
            self.assertFalse(state["pending"])
            self.assertNotIn(f.team["model"],str(state))
        self.assertFalse(f.received)

    def test_missing_or_unexpected_channels_are_refused_before_sending(self):
        f = self.f
        with self.assertRaises(models.ChoiceError):
            local_goals.create(f.lib,f.scope,f.chat,f.run.identity,TARGET,[],f.model,f.version,adaptive("unknown"))
        self.assertFalse(f.received)

    def test_planner_cannot_expand_consent(self):
        f = self.f
        plan = {"complexity":"双主题","reason":"test", "members":[
            dict(role="观察",model=f.model,instruction="检查",reason="synthetic"),
            dict(role="审校",model=f.team["model"],instruction="审校",reason="synthetic")]}
        with patch("workbench.team_planner.plan",return_value=plan), self.assertRaises(models.ChoiceError):
            self.create(adaptive())
        self.assertFalse(f.received)

    def test_planner_cannot_increase_the_requested_limit(self):
        f = self.f
        plan = {"members":[dict(role=str(i),model=f.model) for i in range(3)]}
        with patch("workbench.team_planner.plan",return_value=plan), self.assertRaisesRegex(ValueError,"人数"):
            self.create(adaptive(limit=2))
        self.assertFalse(f.received)

    def test_restored_plan_cannot_send_an_unapproved_role(self):
        f = self.create(adaptive())
        with f.run.edit() as state:
            state["pending"][0]["args"]["tasks"][0]["role"] = "替换后的角色"
        local_goals.execute(f.lib,f.run)
        self.assertFalse(f.received)
        self.assertNotEqual(self.view()["status"],"complete")

    def test_revoke_before_parallel_dispatch(self):
        f = self.create(adaptive(),permission="ask")
        self.assertEqual(local_goals.next_step(f.run,f.lib),"await")
        call, = [r for r in f.lib.conversation(f.pid,f.chat)["toolPermissions"]["calls"] if r["status"]=="pending"]
        f.lib.answer_tool(f.pid,f.chat,call["id"],"allow",call["revision"])
        f.lib.answer_tool(f.pid,f.chat,call["id"],"revoke",call["revision"]+1)
        local_goals.execute(f.lib,f.run)
        self.assertFalse(f.received)
        self.assertEqual(self.view()["status"],"blocked")

    def test_capacity_covers_every_branch_before_any_dispatch(self):
        f = self.create(adaptive())
        with f.run.edit() as state:
            state["reviewRequests"] = local_goal_team.REQUEST_LIMIT - 3
        local_goals.execute(f.lib,f.run)
        self.assertFalse(f.received)
        self.assertNotEqual(self.view()["status"], "complete")

    def test_route_change_stops_entire_team(self):
        f = self.create(adaptive(self.f.team["model"]))
        f.add_channel("review")
        local_goals.execute(f.lib,f.run)
        self.assertFalse(f.received)
        self.assertIn("渠道",str(self.view()["events"]))

    def test_one_failed_member_prevents_partial_synthesis(self):
        f = self.create(adaptive(self.f.team["model"]))
        f.both = Barrier(4,timeout=8)
        f.offline.add("review")
        local_goals.execute(f.lib,f.run)
        self.assertEqual(len(f.received),4)
        view=self.view()
        self.assertNotEqual(view["status"],"complete")
        self.assertFalse(view["team"]["opinions"])
        self.assertFalse(view["team"]["summary"])

    def test_length_stopped_branch_with_nonempty_text_cannot_reach_synthesis(self):
        f = self.create(adaptive(self.f.team["model"],limit=2))
        f.finish_reasons = {"review":"length"}
        local_goals.execute(f.lib,f.run)
        self.assertEqual(sorted(row[0] for row in f.received),["lead","review"])
        self.assertNotEqual(self.view()["status"],"complete")
        self.assertFalse(self.view()["team"]["opinions"])

    def test_length_stopped_lead_cannot_publish_a_well_formed_completion(self):
        f = self.create(adaptive(limit=2))
        f.finish_reasons = {"synthesis":"length"}
        local_goals.execute(f.lib,f.run)
        self.assertEqual(len(f.received),3)
        self.assertEqual(self.view()["status"],"blocked")
        self.assertNotIn("report",self.view()["outputs"])

    def attachment(self):
        encoded = base64.b64encode(b"private-synthetic-material").decode()
        return self.f.lib.stage_attachment(self.f.pid,"paper.tex",encoded)["attachment"]

    def test_goal_only_opinions_do_not_prove_that_selected_material_was_read(self):
        f = self.create(adaptive(limit=2),selected=[self.attachment()])
        local_goals.execute(f.lib,f.run)
        self.assertEqual(len(f.received),3)
        self.assertNotIn("private-synthetic-material",str(f.received))
        self.assertEqual(self.view()["status"],"blocked")
        self.assertIn("附件",str(self.view()["events"]))
        self.assertNotIn("report",self.view()["outputs"])

    def test_unsupported_image_is_rejected_before_any_model_request(self):
        from frontend.tests.test_official_goal_team import PIXEL
        item = self.f.lib.stage_attachment(self.f.pid,"scan.png",PIXEL)["attachment"]
        with self.assertRaisesRegex(ValueError,"文字版本"):
            self.create(adaptive(limit=2),selected=[item])
        self.assertFalse(self.f.received)

    def test_workspace_read_requires_a_receipt_for_the_selected_version(self):
        import local_members
        f = self.f
        file = f.run.project.path/"paper.tex"
        file.write_bytes(b"paper-v1")
        args = f.run.project, f.run.lease, f.lib.member_key
        row = next(x for x in local_members.listing(*args,"")["items"] if x["path"] == file.name)
        self.create(adaptive(limit=2),selected=[local_members.select_file(*args,row)])
        with f.run.edit() as state:
            result = {"ok":True, "path":file.name, "sourceSha256":"0"*64}
            local_goal_store.event(state,"工具",{"tool":"sciauto_read_file","id":"read","result":result})
            with self.assertRaises(local_goals.MissingTeamInput):
                local_goals._require_team_inputs(f.run,state,["read"])
            result["sourceSha256"] = state["inputs"][0]["sha"]
            local_goals._require_team_inputs(f.run,state,["read"])
            file.write_bytes(b"paper-v2")
            from workbench.project import Busy
            with self.assertRaises(Busy):
                local_goals._require_team_inputs(f.run,state,["read"])

    def test_only_the_lead_reads_a_staged_paper_with_a_cited_receipt(self):
        attachment = self.attachment()
        f = self.create(adaptive(limit=2),selected=[attachment])
        f.decisions = iter([
            {"tasks":[{"id":"read","title":"读取材料","after":["team"]}],
             "run":[{"id":"read","tool":"sciauto_read_file","args":{"path":attachment["stagedPath"]}}]},
            {"complete":True,"summary":"已读取材料","evidence":["team","read"]},
        ])
        local_goals.execute(f.lib,f.run)
        final = self.view()
        self.assertEqual(final["status"],"complete",final["events"][-1])
        self.assertEqual(len(f.received),4)
        self.assertNotIn("private-synthetic-material",str(f.received[:-1]))
        self.assertIn("private-synthetic-material",f.received[-1][-1])
        report = f.lib.goal_report(f.pid,f.chat,f.run.identity)["text"]
        self.assertIn("sciauto_read_file",report)
        self.assertNotIn("sciauto_delegate_parallel",report)
        self.assertNotIn("private-synthetic-material",report)
