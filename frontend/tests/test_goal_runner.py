import json
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
import unittest
from unittest.mock import patch

from local_backend import Library
import local_goals as goals
import local_goal_model as planner
import local_goal_store as store
import local_goal_files as files
import local_members
from workbench import goal_plan
from workbench.project import Busy


def graph():
    return [{"id":"audit","title":"audit source","after":[]},
            {"id":"stats","title":"calculate","after":["audit"]},
            {"id":"render","title":"draw mean","after":["stats"]},
            {"id":"check","title":"validate","after":["render"]}]


def decision(ids, new=False):
    tools = {"audit":"verify","stats":"table","render":"chart","check":"verify"}
    return {"tasks":graph() if new else [],"run":[{"id":key,"tool":tools[key]} for key in ids]}


def model_reply(item):
    return ("end_turn",[{"type":"text","text":json.dumps(item)}])


class GoalRuntime(unittest.TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(TemporaryDirectory()))
        self.lib = Library(self.root, [])
        key = self.lib.create("Research")["id"]
        self.project,self.lease,jobs = self.enterContext(self.lib.selected(key))
        self.key=key
        choice=SimpleNamespace(id="test", display_name="test")
        self.chat=jobs.new_chat(self.lease,choice)
        self.source = self.project.path/"data.csv"
        self.source.write_text("label,observation\nblue,2\nred,9\nblue,4\n",encoding="utf8")
        (self.project.path/"draft.csv").write_text("group,count,sum,mean\nred,1,9,9\n",encoding="utf8")
        rows=local_members.listing(self.project,self.lease,self.lib.member_key,"")["items"]
        refs=[local_members.select_file(self.project,self.lease,self.lib.member_key,r) for r in rows]
        identity="e"*32
        with patch.object(self.lib.manager,"catalogue"),patch("local_models.published",return_value=choice):
            goals.create(self.lib,(self.project,self.lease,jobs),self.chat,identity,"check both groups",refs,choice.id,"test")
        self.run=store.Run(self.project,self.lease,self.chat,identity)
        self.assertTrue(self.run.claim())
        self.assertFalse(self.run.claim())

    def accept(self, item):
        return planner.accept(self.run, model_reply(item),{})

    def test_progress_is_scoped_versioned_and_does_not_read_the_transcript(self):
        full = self.lib.conversation(self.key,self.chat)
        def poll(revision=None):
            return self.lib.conversation_progress(self.key,self.chat,revision)
        with patch("workbench.turns.history",side_effect=AssertionError("read the transcript")), \
             patch("local_turns.workspace_details",side_effect=AssertionError("opened workspace")):
            first = poll()
            self.assertEqual(first["goals"],full["goals"])
            self.assertEqual(first["toolPermissions"],full["toolPermissions"])
            unchanged = poll(first["revision"])
            self.assertEqual(set(unchanged),{"project","id","stopId","revision"})
            with self.run.edit() as state:
                state["requests"] += 1  # counters can change without appending an event
            delta = poll(first["revision"])
            self.assertNotIn("goals",delta)
            self.assertNotIn("toolPermissions",delta)
            self.assertEqual(delta["latestGoal"]["requests"],1)
            self.assertEqual(poll()["goals"][-1],delta["latestGoal"])
            with self.assertRaises(ValueError):
                poll({"latest":"invalid"})
        other = self.lib.new_chat(self.key)["id"]
        clean = self.lib.conversation_progress(self.key,other,delta["revision"])
        self.assertEqual(clean["goals"],[])
        self.assertIn("toolPermissions",clean)
        self.assertNotIn("latestGoal",clean)

    def test_progress_notification_follows_commit_not_rollback_or_noop(self):
        run=store.Run(self.project,self.lease,self.chat,self.run.identity,notify=self.lib._publish_event)
        bus = self.lib.event_bus
        start = bus.current_seq
        with run.edit():
            pass
        with self.assertRaises(ValueError), run.edit() as state:
            store.event(state,"未提交",{"text":"excluded"})
            raise ValueError
        with run.edit() as state:
            store.event(state,"进度",{"text":"not in notification"})
        _, events = bus.wait_since(start,actor=self.lease.sid,project=self.key,timeout_sec=0)
        self.assertEqual([(e["topic"],e["chat"]) for e in events],[("goal-progress",self.chat)])
        self.assertNotIn("payload",events[0])
        self.assertEqual(self.lib.conversation_progress(self.key,self.chat,None)["goals"][-1]["events"][-1]["kind"],"进度")

    def test_actual_fail_replan_verify_checkpoints_and_finalize(self):
        self.accept(decision(["audit"],True))
        self.assertEqual("tool",goals.next_step(self.run))
        with self.run.edit() as s:
            self.assertFalse(s["events"][-1]["detail"]["result"]["passed"])
            self.assertIn("blue",str(s["events"][-1]))
        self.accept({"complete":True,"summary":"premature","evidence":["audit"]})
        self.accept(decision(["stats","render","check"]))
        for _ in range(3):
            goals.next_step(self.run)
        with self.run.edit() as s:
            self.assertTrue(s["checked"])
            self.assertEqual(2, len(s["outputs"]))
            self.assertEqual(4,len(set(s["done"])))
            self.assertIn("blue,2,6,3",files.artifact(self.project,s,"table"))
        final={"complete":True,"summary":"finished","evidence":["check"]}
        self.assertEqual("complete",self.accept(final))
        self.assertFalse(self.run.claim())

    def test_changed_source_or_target_refused(self):
        self.source.write_text("label,observation\nblue,500\n",encoding="utf8")
        self.accept(decision(["audit"],True))
        with self.assertRaises(Busy):
            goals.next_step(self.run)
        with self.run.edit() as s:
            self.assertFalse(s["done"])
        with self.assertRaises(PermissionError):
            with store.Run(self.project,self.lease,"different chat",self.run.identity).edit(): pass

    def test_stopped_unknown_and_limit_never_send_again(self):
        with self.run.edit() as s:
            s["requests"]=planner.MAX_REQUESTS
        self.assertIsNone(planner.reserve(self.run))
        with self.run.edit() as s:
            self.assertEqual("budget",s["status"])
            s["status"]="running"
        planner.dispatch(self.run,lambda:None)
        goals.stop(self.lib,self.key,self.chat,self.run.identity)
        with self.run.edit() as s:
            self.assertEqual("unknown",s["status"])
        with self.assertRaises(Busy):
            planner.reserve(self.run)

    def test_model_decision_and_guarded_wire(self):
        def infer(library,run,body,receipt):
            self.assertEqual(1024,body["max_tokens"])
            self.assertIn("check both groups",body["messages"][0]["content"])
            planner.dispatch(run, lambda:None)
            receipt.usage.update(input_tokens=7,output_tokens=2)
            return model_reply(decision(["audit"],True))
        with patch.object(planner,"infer",side_effect=infer):
            planner.decide(self.lib,self.run)
        with self.run.edit() as s:
            self.assertEqual(1,s["requests"])
            self.assertFalse(s["inflight"])
            self.assertIn("input_tokens",str(s["events"]))

    def test_worker_runs_to_observed_failure_then_verifies_real_files(self):
        answers = [decision(["audit"],True), decision(["stats","render","check"]),
                   {"complete":True,"evidence":["check"],"summary":"observed both groups"}]
        def infer(library,run,body,receipt):
            planner.dispatch(run,lambda:None)
            return model_reply(answers.pop(0))
        with patch.object(planner,"infer",side_effect=infer):
            goals.execute(self.lib,self.run)
        with self.run.edit() as state:
            self.assertEqual("complete",state["status"])
            self.assertEqual(3,state["requests"])
            self.assertEqual(["audit","stats","render","check"],state["done"])
        self.assertEqual([],answers)

    def test_revoke_before_wire_prevents_business_write(self):
        with self.run.edit() as state:
            self.assertEqual("running",state["status"])
        with self.project.transaction(write=True) as db:
            db.execute("UPDATE grants SET generation=generation+1 WHERE sid=?",(self.lease.sid,))
        with self.assertRaises(PermissionError):
            planner.dispatch(self.run,lambda:self.fail("request escaped"))

    def test_plan_constraints(self):
        g=goal_plan.extend({},graph())
        for bad in (["check"], ["audit","audit"]):
            with self.assertRaises(ValueError):
                goal_plan.schedule(g, [], decision(bad)["run"])
        for rows in ([{"id":"a","after":["a"],"title":"a"},graph()[0]],
                     [graph()[1],graph()[2]], [graph()[0]], [{"id":"bad id","after":[],"title":"x"}]):
            with self.assertRaises(ValueError):
                goal_plan.extend({},rows)
        with self.assertRaises(ValueError):goal_plan.schedule(g,[],[])
        with self.assertRaises(ValueError):goal_plan.response_object("[]")
        with self.assertRaises(ValueError):goal_plan.task({"id":"a","title":"","after":[]})
        with self.assertRaises(ValueError):goal_plan.task({"id":"a","title":"a","after":"x"})
