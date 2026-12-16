"""Offline usage and consent checks through real project transactions and local SSE providers."""
from types import SimpleNamespace
import unittest
from unittest.mock import patch
from uuid import uuid4

from frontend.tests import test_goal_team as fixture
import local_goal_store
import local_goal_team
import local_goals
from workbench.project import Busy


OBJECTIVE = "请并行核查统计方法和文献依据。"


def adaptive(*pool, **options):
    return {"mode":"adaptive","models":list(pool),"maxAgents":2,**options}


class Settings(unittest.TestCase):
    def test_new_fields_are_optional_and_only_apply_to_authorized_ids(self):
        self.assertEqual(local_goal_team.selection(adaptive(), "primary"),adaptive())
        price = {"model":"peer","input":2,"output":4}
        valid = adaptive("peer",learn=True,prices=[price],maxOutputTokens=512)
        self.assertEqual(local_goal_team.selection(valid,"primary"),valid)
        full = {**valid,"prices":[price,dict(price,model="primary")]}
        self.assertEqual(local_goal_team.selection(full,"primary"),full)
        for bad in ({"learn":1}, {"learn":"true"}, {"prices":{}}, {"prices":None},
                    {"prices":[price,price]}, {"prices":[dict(price,model="foreign")]},
                    {"prices":[{"model":"peer","input":1}]},{"prices":[dict(price,extra=1)]},
                    {"prices":[dict(price,model=42)]},{"prices":[None]},
                    {"maxOutputTokens":True},{"maxOutputTokens":255},{"maxOutputTokens":4097}):
            with self.subTest(bad=bad), self.assertRaises(ValueError):
                local_goal_team.selection({**valid,**bad},"primary")

    def test_terminal_service_rejection_is_distinct_from_cancellation_and_transport_loss(self):
        import local_team_performance as perf
        from sciauto.catalog import ServiceResponseError
        from workbench.parallel_subagents import LaneStopped
        for code in (429,500,503,529):
            self.assertEqual(perf._status(None,ServiceResponseError(code,True)),"failed")
            self.assertEqual(perf._status(None,ServiceResponseError(code,False)),"unknown")
        self.assertEqual(perf._status(None,ServiceResponseError(403,True)),"cancelled")
        self.assertEqual(perf._status(None,ServiceResponseError(600,True)),"unknown")
        self.assertEqual(perf._status(None,ServiceResponseError(400,True)),"unknown")
        self.assertEqual(perf._status(None,PermissionError()),"cancelled")
        self.assertEqual(perf._status(None,LaneStopped()),"cancelled")

    def test_late_lane_cancellation_overrides_a_finished_wire_reply(self):
        import local_team_performance as perf
        sample={"status":"succeeded"}
        state={"adaptive":{"learn":True},"teamSubmitted":{"peer":"team"},"teamMeasurements":{"peer":sample}}
        perf.admit(state,{"id":"team"},"team",{"results":[{"role":"peer","status":"stopped"}]})
        self.assertEqual(sample["status"],"cancelled")
        self.assertNotIn("admitted",sample)


class Usage(unittest.TestCase):
    def setUp(self):
        self.f = fixture.GoalTeam()
        self.addCleanup(self.f.doCleanups)
        self.f.setUp()
        self.f.lib.tool_policy(self.f.pid,self.f.chat,"sciauto_delegate_parallel","allow",0)

    def plan(self, *, target=OBJECTIVE, **options):
        f = self.f
        f.run = local_goal_store.Run(f.run.project,f.run.lease,f.chat,uuid4().hex)
        policy=adaptive(f.team["model"],**options)
        local_goals.create(f.lib,f.scope,f.chat,f.run.identity,target,[],f.model,f.version,policy)
        return f

    def execute(self):
        f = self.f
        self.assertTrue(f.run.claim())
        local_goals.execute(f.lib,f.run)
        self.assertFalse(f.run.claim())
        return self.view()

    def view(self):
        with self.f.run.edit() as state:
            return local_goal_store.public(state)

    def submit(self,role,rating,revision):
        import local_team_performance as perf
        f = self.f
        return perf.feedback(f.lib,f.pid,f.chat,f.run.identity,role,rating,revision)

    def test_each_real_sse_request_has_its_own_limit_receipt_and_rate(self):
        f=self.f
        f.usage = {"lead":{"prompt_tokens":11,"completion_tokens":7,"total_tokens":18},
                   "review":{"prompt_tokens":20,"completion_tokens":4,"total_tokens":24}}
        self.plan(learn=True,prices=[{"model":f.model,"input":2,"output":4}],maxOutputTokens=512)
        goal=self.execute()
        self.assertEqual(goal["status"],"complete",goal["events"][-1])
        self.assertEqual(f.request_caps[:2],[512,512])
        self.assertNotEqual(f.request_caps[-1],512)
        self.assertTrue(goal["adaptive"]["learn"])
        self.assertEqual(goal["adaptive"]["maxOutputTokens"],512)
        members = {m["model"]:m for m in goal["team"]["members"]}
        for model,item in members.items():
            receipt = item["performance"]
            self.assertEqual(receipt["status"],"succeeded")
            self.assertGreaterEqual(receipt["durationMs"],0)
            self.assertIs(receipt["estimated"],False)
            self.assertEqual((receipt["inputTokens"],receipt["outputTokens"]),
                             (11,7) if model==f.model else (20,4))
        self.assertAlmostEqual(members[f.model]["performance"]["costUsd"],0.00005)
        self.assertIsNone(members[f.team["model"]]["performance"]["costUsd"])
        self.assertNotIn("prices",str(f.received))
        self.assertNotIn("prices",str(goal))

    def test_missing_usage_is_unknown_and_no_opt_in_means_no_ratings_or_learning(self):
        self.plan()
        goal = self.execute()
        member = goal["team"]["members"][0]
        self.assertIsNone(member["performance"]["inputTokens"])
        self.assertIsNone(member["performance"]["outputTokens"])
        self.assertIsNone(member["performance"]["costUsd"])
        with self.assertRaises((PermissionError,ValueError)):
            self.submit(member["role"],4,0)
        self.plan(learn=True)
        self.assertTrue(all(m["historyCount"]==0 for m in self.view()["team"]["members"]))

    def test_feedback_is_personal_revisioned_and_replay_safe(self):
        self.plan(learn=True)
        view=self.execute()
        role=view["team"]["members"][0]["role"]
        for bad in (0,6,True,3.5,"5",{"rating":5}):
            with self.subTest(bad=bad),self.assertRaises(ValueError):
                self.submit(role,bad,0)
        with self.assertRaises((PermissionError,ValueError)):
            self.submit("unknown role",5,0)
        updated=self.submit(role,5,0)
        self.assertEqual(updated,self.submit(role,5,0))
        self.assertEqual(updated["team"]["members"][0]["performance"]["revision"],1)
        with self.assertRaises((Busy,ValueError)):
            self.submit(role,1,0)
        cleared=self.submit(role,None,1)
        self.assertIsNone(cleared["team"]["members"][0]["performance"]["feedback"])
        self.assertEqual(cleared["team"]["members"][0]["performance"]["revision"],2)

    def test_feedback_reaches_only_later_opted_in_tasks_with_matching_subject_and_channel(self):
        f=self.plan(learn=True)
        prior=self.execute()
        for m in prior["team"]["members"]:
            self.submit(m["role"],4,0)
        self.plan(learn=True)
        for member in self.view()["team"]["members"]:
            self.assertEqual((member["historyCount"],member["feedbackCount"]),(1,1))
        self.execute()
        f.add_channel("review")
        f.version=f.lib.models(f.pid,f.chat)["version"]
        self.plan(learn=True)
        review=next(m for m in self.view()["team"]["members"] if m["model"]==f.team["model"])
        self.assertEqual(review["historyCount"],0)

    def test_truncated_branch_is_failed_without_misattributing_usage_to_its_peer(self):
        f=self.plan(learn=True)
        f.finish_reasons={"review":"length"}
        view=self.execute()
        self.assertFalse(view["team"]["summary"])
        members={m["model"]:m for m in view["team"]["members"]}
        self.assertEqual(members[f.model]["performance"]["status"],"succeeded")
        self.assertEqual(members[f.team["model"]]["performance"]["status"],"failed")
        with self.assertRaises((PermissionError,ValueError)):
            self.submit(members[f.model]["role"],5,0)

    def test_partial_legacy_measurement_remains_an_attempt_with_unknown_usage(self):
        import local_team_performance as perf
        f=self.plan(learn=True)
        f.usage={"lead":{"prompt_tokens":31,"completion_tokens":9,"total_tokens":40}}
        self.execute()
        with f.run.edit() as state:
            sample=next(s for s in state["teamMeasurements"].values() if s["model"]==f.model)
            for key in ("estimated","outputTokens","feedback"):
                sample.pop(key)
        catalogue=f.lib.manager.catalogue(f.lib.endpoint)
        with f.run.project.transaction() as db:
            row, = perf.history(db,f.run.lease,catalogue,{f.model})
        self.assertIsNone(row["outputTokens"])
        self.assertIsNone(row["rating"])
        self.assertTrue(row["estimated"])
        member=next(m for m in self.view()["team"]["members"] if m["model"]==f.model)
        self.assertIsNone(member["performance"]["costUsd"])
        self.assertTrue(member["performance"]["estimated"])

    def test_three_explicit_ratings_reassign_real_requests_without_trying_new_channels(self):
        for i in range(3):
            self.plan(learn=True)
            view=self.execute()
            members=view["team"]["members"]
            self.assertEqual([x["historyCount"] for x in members],[i,i])
            for member in members:
                self.submit(member["role"],1,0)
        initial=[m["model"] for m in members]
        f=self.plan(learn=True)
        count=len(f.received)
        result=self.execute()
        self.assertEqual(result["status"],"complete")
        changed=result["team"]["members"]
        self.assertEqual([m["model"] for m in changed],initial[::-1])
        self.assertEqual(len(f.received)-count,3)
        for member in changed:
            route=next(r[0] for r in f.received[count:count+2] if member["role"] in r[3])
            self.assertEqual(member["model"],"hub-"+route+"--demo")
        with patch("local_team_performance.history",side_effect=AssertionError("learning disabled")):
            self.plan(learn=False)
        self.assertEqual([m["model"] for m in self.view()["team"]["members"]],initial)

    def test_consent_denied_before_dispatch_leaves_no_measurements(self):
        f=self.plan(learn=True)
        f.lib.tool_policy(f.pid,f.chat,"sciauto_delegate_parallel","deny",1)
        view=self.execute()
        self.assertFalse(f.received)
        self.assertTrue(all("performance" not in m for m in view["team"]["members"]))

    def test_history_cannot_cross_actor_generation_or_previously_unrelated_topic(self):
        import local_team_performance as perf
        f=self.plan(learn=True)
        self.execute()
        catalogue=f.lib.manager.catalogue(f.lib.endpoint)
        lease=f.run.lease
        with f.run.project.transaction() as db:
            def query(sid=lease.sid,generation=lease.generation):
                return perf.history(db,SimpleNamespace(sid=sid,generation=generation),catalogue,{f.model})
            self.assertEqual(len(query()),1)
            self.assertFalse(query(sid="someone-else"))
            self.assertFalse(query(generation=lease.generation+1))
            self.assertNotIn(OBJECTIVE,str(query()))
        self.plan(learn=True,target="请并行核查代码复现和图件")
        self.assertTrue(all(m["historyCount"]==0 for m in self.view()["team"]["members"]))

    def test_feedback_is_not_permitted_for_another_chat(self):
        import local_team_performance as perf
        f=self.plan(learn=True)
        first=self.execute()["team"]["members"][0]
        other=f.lib.new_chat(f.pid)["id"]
        with self.assertRaises((PermissionError,ValueError)):
            perf.feedback(f.lib,f.pid,other,f.run.identity,first["role"],5,0)
        self.assertEqual(self.view()["team"]["members"][0]["performance"]["revision"],0)

    def test_duplicate_settlement_and_uncertain_transport_are_never_counted_twice(self):
        import local_team_performance as perf
        from time import monotonic
        sample = {"child":"a","durationMs":None,"model":"lead"}
        state={"teamMeasurements":{"analyst":sample}}
        run=SimpleNamespace(role="analyst",started_at=monotonic())
        perf.settle(state,run,"a",{"output_tokens":12},None,ConnectionError())
        self.assertEqual(sample["status"],"unknown")
        self.assertEqual(sample["outputTokens"],12)
        self.assertIsNone(sample["inputTokens"])
        self.assertTrue(sample["estimated"])
        saved=dict(sample)
        perf.settle(state,run,"a",{},("end_turn",[{"type":"text","text":"ignored"}]),None)
        self.assertEqual(sample,saved)

    def test_legacy_pending_wave_can_dispatch_without_new_learning_metadata(self):
        import local_team_performance as perf
        state={"teamMembers":[{"role":"legacy","model":"lead"}],"teamRoutes":{"lead":["Label",""]}}
        perf.sent(state,SimpleNamespace(role="legacy"),"child")
        self.assertEqual(perf.members(state)[0]["performance"]["status"],"unknown")
        self.assertFalse(perf._eligible(state["teamMeasurements"]["legacy"],{"lead":""},set()))

    def test_legacy_adaptive_goal_resumes_without_implicitly_enabling_learning(self):
        f=self.plan()
        with f.run.edit() as state:
            for member in state["teamMembers"]:
                member.pop("topics",None)
            for task in state["pending"][0]["args"]["tasks"]:
                task.pop("max_tokens",None)
            state["adaptive"].pop("learn",None)
            state["adaptive"].pop("maxOutputTokens",None)
        self.assertEqual(self.execute()["status"],"complete")
        with f.run.edit() as state:
            self.assertFalse(any(s.get("admitted") for s in state["teamMeasurements"].values()))

    def test_missing_admission_and_untrusted_flags_cannot_opt_in(self):
        import local_team_performance as perf
        f=self.plan(learn=True)
        role=self.execute()["team"]["members"][0]["role"]
        with f.run.edit() as state:
            for sample in state["teamMeasurements"].values():
                sample["admitted"]="false"
        with self.assertRaises((PermissionError,ValueError)):
            self.submit(role,5,0)
        cat=f.lib.manager.catalogue(f.lib.endpoint)
        with f.run.project.transaction() as db:
            self.assertFalse(perf.history(db,f.run.lease,cat,{f.model,f.team["model"]}))

    def test_real_usage_is_forwarded_once_per_subagent_telemetry_lane(self):
        f=self.plan(learn=True)
        f.usage={"lead":{"prompt_tokens":31,"completion_tokens":9,"total_tokens":40},
                 "review":{"prompt_tokens":42,"completion_tokens":8,"total_tokens":50}}
        with patch("workbench.telemetry.record_turn_telemetry") as record:
            self.execute()
        rows=[c.kwargs["usage"] for c in record.call_args_list if c.kwargs.get("phase")=="subagent"]
        self.assertEqual(sorted((r["input_tokens"],r["output_tokens"]) for r in rows),[(31,9),(42,8)])

    def test_reexecution_discards_prior_results_and_old_score_requests_cannot_touch_new_output(self):
        f=self.plan(learn=True)
        first=self.execute()
        role=first["team"]["members"][0]["role"]
        self.submit(role,5,0)
        with patch("local_goals.resume"):
            local_goals.node_action(f.lib,f.pid,f.chat,f.run.identity,"team","rerun")
        reset=self.view()
        self.assertFalse(reset["team"]["opinions"])
        self.assertFalse(reset["team"]["summary"])
        self.assertTrue(all("performance" not in m for m in reset["team"]["members"]))
        again=self.execute()
        self.assertEqual(again["status"],"complete")
        self.assertEqual(len(f.received),6)
        new=again["team"]["members"][0]["performance"]
        self.assertIsNone(new["feedback"])
        self.assertGreater(new["revision"],1)
        with self.assertRaises(Busy):
            self.submit(role,1,1)
        with self.assertRaises(Busy):
            self.submit(role,None,1)
        scored=self.submit(role,4,new["revision"])
        self.assertEqual(scored["team"]["members"][0]["performance"]["feedback"],4)

    def check_http_status(self,status,expected):
        import local_team_performance as perf
        f=self.plan(learn=True)
        f.http_status=status
        f.offline.add("review")
        view=self.execute()
        self.assertEqual(len(f.received),2)
        review=next(m for m in view["team"]["members"] if m["model"]==f.team["model"])
        self.assertEqual(review["performance"]["status"],expected)
        cat=f.lib.manager.catalogue(f.lib.endpoint)
        with f.run.project.transaction() as db:
            samples=perf.history(db,f.run.lease,cat,{f.team["model"]})
        self.assertEqual([x["success"] for x in samples],[False] if expected=="failed" else [])

    def test_forbidden_http_is_not_model_failure(self):
        self.check_http_status(403,"cancelled")

    def test_terminal_rate_limit_rejection_counts_as_one_failure(self):
        self.check_http_status(429,"failed")

    def test_a_repeated_goal_submission_is_not_a_second_sample(self):
        import local_team_performance as perf
        f=self.plan(learn=True)
        self.execute()
        local_goals.create(f.lib,f.scope,f.chat,f.run.identity,OBJECTIVE,[],f.model,f.version,
                           adaptive(f.team["model"],learn=True))
        self.assertFalse(f.run.claim())
        self.assertEqual(len(f.received),3)
        cat=f.lib.manager.catalogue(f.lib.endpoint)
        with f.run.project.transaction() as db:
            self.assertEqual(len(perf.history(db,f.run.lease,cat,{f.model,f.team["model"]})),2)
