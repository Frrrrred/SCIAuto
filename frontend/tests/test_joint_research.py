import unittest
from unittest.mock import patch
from workbench import goal_plan
import local_backend
import local_joint_research as joint

class ResearchProtocol(unittest.TestCase):
    def state(self):
        return {"objective":"联合科研 test","spec":{"workflow":"joint"},"tasks":{},"done":[],
                "pending":[],"events":[],"inputs":[{"path":"obs.csv","sha":"a"}]}

    def test_model_action_retains_arguments_and_previous_goals_keep_their_tools(self):
        body={"tasks":[{"id":"a","title":"calculate","after":[]},{"id":"b","title":"read","after":["a"]}],
              "run":[{"id":"a","tool":"terminal","args":{"argv":["sciauto-csv","fields"]}}]}
        state=self.state()
        graph,actions=goal_plan.decode(body,state)
        self.assertEqual(body["run"],actions)
        self.assertIn("literature",goal_plan.model_body(state,"test")["system"])
        state["spec"]={}
        with self.assertRaises(ValueError):goal_plan.decode(body,state)

    def test_objective_rejects_unsourced_browser_access(self):
        with self.assertRaises(ValueError):joint.selected_paper(self.state(),"10.1371/journal.pone.0000308")

    def test_report_must_use_observed_text_and_terminal(self):
        state=self.state()
        with self.assertRaises(ValueError):joint.report(state,{"doi":"10.1371/journal.pone.0000308","quote":"invented","summary":"nothing"})
