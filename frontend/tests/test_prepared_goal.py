import unittest
from unittest.mock import patch

import local_goal_files as files
import local_goals as goals
from workbench import goal_compute, tool_permissions as permits
from workbench.project import Busy
import test_goal_runner

class PreparedGoal(unittest.TestCase):
    def setUp(self):
        self.fixture=test_goal_runner.GoalRuntime()
        self.fixture.setUp()
        self.addCleanup(self.fixture.doCleanups)
        self.run=self.fixture.run
        self.fixture.accept({"tasks":[{"id":"stats","title":"calculate","after":[]},
                                      {"id":"audit","title":"check","after":["stats"]}],
                             "run":[{"id":"stats","tool":"table"}]})

    def interrupt(self):
        publish=files.publish
        def interrupted(*args):
            publish(*args)
            raise RuntimeError("receipt interrupted")
        with patch.object(files,"publish",side_effect=interrupted),self.assertRaisesRegex(RuntimeError,"interrupted"):
            goals.next_step(self.run)

    def test_saved_calculation_is_adopted_without_computing_or_publishing_twice(self):
        self.interrupt()
        with patch.object(goal_compute,"calculate",side_effect=AssertionError("recomputed")),patch.object(files,"publish",side_effect=AssertionError("rewritten")):
            self.assertEqual("tool",goals.next_step(self.run))
        with self.run.edit() as state:
            self.assertEqual(["stats"],state["done"])
            self.assertNotIn("preparedFile",state)

    def test_prepared_file_is_already_running(self):
        from workbench import goal_plan
        self.interrupt()
        with self.run.edit() as state:
            self.assertEqual("running", goal_plan.inspect_node_detail(state, "stats")["status"])
            for action in ("pause", "skip"):
                with self.assertRaises(ValueError):
                    goal_plan.apply_node_action(state, "stats", action)
        goals.next_step(self.run)
        with self.run.edit() as state:
            self.assertEqual(["stats"], state["done"])

    def test_old_paused_reservation_cannot_publish(self):
        goals.reserve_step(self.run)
        with self.run.edit() as state:
            self.assertIn("preparedFile",state)
            state.setdefault("nodeStates",{})["stats"]="paused"
        goals.next_step(self.run)
        with self.run.edit() as state:
            self.assertFalse(state["done"])
            self.assertFalse(state["outputs"])
            self.assertEqual("stats",state["pending"][0]["id"])
            from workbench import goal_plan
            goal_plan.apply_node_action(state,"stats","resume_node")
        goals.next_step(self.run)
        with self.run.edit() as state:self.assertEqual(["stats"],state["done"])

    def test_changed_output_refuses_adoption(self):
        self.interrupt()
        next(self.fixture.project.path.glob("goal-*.csv")).write_text("different",encoding="utf8")
        with self.assertRaises(Busy):goals.next_step(self.run)
        with self.run.edit() as state:self.assertEqual([],state["done"])

    def test_changed_input_blocks_release(self):
        self.interrupt()
        self.fixture.source.write_text("label,observation\nblue,901\n",encoding="utf8")
        with self.assertRaises(Busy):goals.next_step(self.run)
        with self.run.edit() as state:self.assertFalse(state["outputs"])

    def test_revoked_ticket_cannot_release_saved_result(self):
        self.interrupt()
        with self.run.transaction() as (db,state):
            ticket=state["preparedFile"]["ticket"]
            permits.answer(db,permits.scope(self.run.chat,self.run.lease),ticket["id"],"revoke",ticket["revision"])
        self.assertEqual("halt",goals.next_step(self.run))
        with self.run.edit() as state:self.assertEqual([],state["done"])
