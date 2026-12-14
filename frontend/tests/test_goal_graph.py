import unittest
from unittest.mock import patch
import local_goal_files as files
import local_goals as goals
import local_goal_graph as graph
import local_goal_store as store
import local_tool_permissions as consent
from workbench import tool_permissions as perms
from workbench import goal_plan
from workbench.project import Busy
import test_goal_runner


class GoalGraph(unittest.TestCase):
    def setUp(self):
        self.f = test_goal_runner.GoalRuntime()
        self.f.setUp()
        self.addCleanup(self.f.doCleanups)
        self.run = self.f.run
        self.plan = {"tasks":[{"id":"stats","title":"Count","after":[]},
                             {"id":"draw","title":"Independent plot","after":[]},
                             {"id":"audit","title":"Check both","after":["stats","draw"]}],
                     "run":[{"id":"stats","tool":"table"},{"id":"draw","tool":"chart","source":"selected"},
                            {"id":"audit","tool":"verify"}]}
        self.f.accept(self.plan)

    def test_two_workers_inside_real_tools_and_review_after_committed_results(self):
        goals.next_step(self.run)
        goals.next_step(self.run)
        with self.run.edit() as state:
            events=[e["detail"] for e in state["events"] if e["kind"]=="工具"]
            a,b,c=events
            self.assertEqual(["stats","draw","audit"],state["done"])
            self.assertNotEqual(a["timing"]["pid"],b["timing"]["pid"])
            self.assertGreaterEqual(int(c["timing"]["startNs"]),max(int(e["timing"]["endNs"]) for e in (a,b)))
            self.assertEqual([e["result"]["sha"] for e in (a,b)],[p["sha"] for p in c["parents"]])
            self.assertFalse(c["result"]["passed"])  # Selected draft lacks blue; the two inputs genuinely differ.
            self.assertIn("SVG",str(c["result"]["issues"]))

    def test_paused_csv_skips_dispatch_but_allows_independent_chart(self):
        with self.run.edit() as state:
            goal_plan.apply_node_action(state, "stats", "pause")
        goals.next_step(self.run)
        with self.run.edit() as state:
            self.assertEqual(["draw"], state["done"])
            self.assertNotIn("table", state["outputs"])
            self.assertEqual("paused", store.public(state)["nodeStates"]["stats"])
            goal_plan.apply_node_action(state, "stats", "resume_node")
        goals.next_step(self.run)
        with self.run.edit() as state:
            self.assertEqual(["draw", "stats"], state["done"])

    def test_skip_survives_reload_planner_and_retry(self):
        with self.run.edit() as state:
            state["spec"]["workflow"] = "agent"
            goal_plan.apply_node_action(state, "stats", "skip")
            state["done"].append("stats")
            store.event(state, "工具", {"id":"stats","tool":"table","result":{"ok":True}})
        with self.run.edit() as state:
            self.assertEqual("skipped", state["nodeStates"]["stats"])
            self.assertNotIn("stats", state["done"])
            with self.assertRaises(ValueError):
                goal_plan.decode({"tasks": [], "run": [{"id":"stats","tool":"sciauto_list_files"}]}, state)
            self.assertFalse(graph.agent_wave(state))
            goal_plan.apply_node_action(state, "stats", "retry")
            self.assertIn("stats", [s["id"] for s in state["pending"]])

    def test_retry_reopens_previously_finished_goal(self):
        with self.run.edit() as state:
            state["spec"]["workflow"]="agent"
            goal_plan.apply_node_action(state, "stats", "skip")
            state.update(status="complete", checked=True, done=["draw"])
            state["outputs"]["report"]={"path":"old-report.md"}
            store.event(state,"完成",{"evidence":["draw"]})
            goal_plan.apply_node_action(state,"stats","retry")
            self.assertEqual("ready",state["status"])
            self.assertFalse(state["checked"])
            self.assertNotIn("report",state["outputs"])

    def test_no_implicit_read_after_write_race(self):
        self.plan["run"][1].pop("source")
        self.f.accept(self.plan)
        goals.next_step(self.run)
        with self.run.edit() as s:self.assertEqual(["stats"],s["done"])

    def test_denied_branch_prevents_join(self):
        consent.set_policy(self.f.lib,self.f.key,self.f.chat,"chart","deny",0)
        self.assertEqual("halt",goals.next_step(self.run))
        with self.run.edit() as s:
            self.assertEqual([],s["done"]);self.assertFalse(s["outputs"])
        self.assertEqual([],list(self.f.project.path.glob("goal-*")))

    def test_dependency_is_rechecked_at_execution(self):
        with self.run.edit() as s:s["pending"] = s["pending"][2:]
        with self.assertRaises((Busy,ValueError)):goals.next_step(self.run)
        with self.run.edit() as s:self.assertFalse(s["done"])

    def test_unknown_is_not_automatically_resumed(self):
        with self.run.edit() as s:
            s["owner"]=[1,1];s["toolInflight"]=["stats","draw"]
            with patch("local_goal_store.definitely_exited",return_value=True):
                self.assertEqual("unknown",store.public(s)["status"])

    def test_chart_source_parameter_is_validated(self):
        for action in ({"id":"draw","tool":"chart","source":"unbound"},{"id":"stats","tool":"table","source":"selected"}):
            with self.run.edit() as s:
                with self.assertRaises(ValueError):goal_plan.schedule(s["tasks"],[],[action])

    def test_both_branches_wait_for_the_required_consent(self):
        consent.set_policy(self.f.lib,self.f.key,self.f.chat,"chart","ask",0)
        self.assertEqual("await",goals.next_step(self.run))
        who=perms.scope(self.f.chat,self.f.lease)
        with self.run.transaction() as (db,s):
            self.assertFalse(store.outstanding(s))
            rows=perms.listing(db,who)["calls"]
            self.assertEqual({"allowed","pending"},{r["status"] for r in rows})
            ask=next(r for r in rows if r["tool"]=="chart")
            perms.answer(db,who,ask["id"],"allow",ask["revision"])
        self.assertEqual("tool",goals.next_step(self.run))

    def test_revoked_after_compute_cannot_publish_or_release_review(self):
        original=graph.compute
        def revoke(run,jobs):
            results=original(run,jobs)
            with run.transaction(owned=True) as (db,s):
                self.assertTrue(store.outstanding(s))
                ticket=jobs[0][2]
                perms.answer(db,perms.scope(run.chat,run.lease),ticket["id"],"revoke",ticket["revision"])
            return results
        with patch.object(graph,"compute",side_effect=revoke):
            self.assertEqual("halt",goals.next_step(self.run))
        with self.run.edit() as s:
            self.assertEqual("blocked",s["status"]);self.assertEqual([],s["done"]);self.assertEqual([],s["pending"])
        self.assertEqual([],list(self.f.project.path.glob("goal-*")))

    def test_failed_compute_does_not_start_review(self):
        with patch.object(graph,"compute",side_effect=ValueError("invalid observation")):
            self.assertEqual("halt",goals.next_step(self.run))
        with self.run.edit() as s:
            self.assertEqual("failed",s["status"]);self.assertEqual([],s["done"]);self.assertFalse(store.outstanding(s))

    def test_review_rejects_other_output_version(self):
        goals.next_step(self.run)
        with self.run.edit() as s:s["outputs"]["chart"]["sha"]="0"*64
        with self.assertRaisesRegex(Busy,"前驱产物"):goals.next_step(self.run)
        with self.run.edit() as s:self.assertNotIn("audit",s["done"])

    def test_two_writers_of_one_output_slot_run_in_order(self):
        self.plan["run"][1]={"id":"draw","tool":"table"}
        self.f.accept(self.plan)
        goals.next_step(self.run)
        with self.run.edit() as s:
            self.assertEqual(["stats"],s["done"])
            self.assertEqual("draw",s["pending"][0]["id"])
