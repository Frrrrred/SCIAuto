import unittest
from unittest.mock import patch
from workbench import tool_permissions as permits
import test_goal_runner
import local_goals as goals
import local_joint_research as joint
import local_tool_permissions as desktop

class FileApproval(unittest.TestCase):
    def setUp(self):
        f=test_goal_runner.GoalRuntime();f.setUp();self.addCleanup(f.doCleanups)
        self.f=f
        self.scope=permits.scope(f.chat,f.lease)

    def test_denied_legacy_write_creates_no_file_and_does_not_dispatch(self):
        f=self.f
        desktop.set_policy(f.lib,f.key,f.chat,"table","deny",0)
        with f.run.edit() as s:s["pending"]=[{"id":"summary","tool":"table"}]
        with patch.object(goals,"legacy_step") as consumer:
            self.assertEqual("halt",goals.next_step(f.run));consumer.assert_not_called()
        self.assertFalse(list(f.project.path.glob("goal-*.csv")))
        with f.run.edit() as s:self.assertFalse(s["done"]);self.assertEqual("blocked",s["status"])

    def test_revoked_write_cannot_publish_after_external_calculation(self):
        f=self.f
        with f.run.edit() as s:
            s["spec"]={"workflow":"joint","filename":"data.csv"}
            s["pending"]=[{"id":"report","tool":"report","args":{"summary":"fixture"}}]
        def calculate(*args):
            with f.project.transaction(write=True) as db:
                row=permits.listing(db,self.scope)["calls"][0]
                permits.answer(db,self.scope,row["id"],"revoke",row["revision"])
            return {"ok":True,"content":"synthetic report that must not be saved"}
        with patch.object(joint,"dispatch",side_effect=calculate),patch.object(joint.files,"publish") as publish:
            self.assertEqual("halt",goals.next_step(f.run));publish.assert_not_called()
        self.assertFalse(list(f.project.path.glob("goal-*.md")))
        with f.run.edit() as s:
            self.assertFalse(s["done"]);self.assertFalse(s["outputs"]);self.assertFalse(s["toolInflight"])
