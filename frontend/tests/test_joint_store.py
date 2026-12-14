"""Break the real project grant or executor at a known external-call boundary."""
import json
import unittest
from unittest.mock import patch

import local_goal_store as store
import local_goals as goals
import local_joint_research as joint
from workbench.project import Busy
import test_goal_runner

STEP={"id":"measure","tool":"terminal","args":{"argv":["sciauto-csv","fields"]}}

class ProjectBoundaries(unittest.TestCase):
    def setUp(self):
        fixture=test_goal_runner.GoalRuntime()
        fixture.setUp()
        self.addCleanup(fixture.doCleanups)
        self.fixture=fixture
        self.run=fixture.run
        with self.run.edit() as s:
            s["spec"]={"workflow":"joint","filename":"data.csv"}
            s["pending"]=[STEP]

    def audit(self):
        with self.run.project.transaction() as db:
            return json.loads(db.execute("SELECT state FROM research_goals WHERE id=?",(self.run.identity,)).fetchone()[0])

    def test_changed_file_before_dispatch_can_start_another_goal(self):
        self.fixture.source.write_text("class,count\na,99\n",encoding="utf8")
        with patch.object(joint,"dispatch") as cmd:
            with self.assertRaises(Busy) as failure:goals.next_step(self.run)
        goals.failure(self.run,failure.exception)
        cmd.assert_not_called()
        s=self.audit()
        self.assertEqual("failed",s["status"])
        self.assertFalse(store.outstanding(s))
        self.assertEqual([],s["done"])

    def test_revoked_generation_during_external_call_cannot_commit(self):
        def revoke(state,step,source,guard):
            with self.run.project.transaction(write=True) as db:
                db.execute("UPDATE grants SET generation=generation+1 WHERE sid=?",(self.run.lease.sid,))
            guard()
            self.fail("revoked call continued")
        with patch.object(joint,"dispatch",side_effect=revoke) as call:
            with self.assertRaises(PermissionError):goals.next_step(self.run)
            self.assertEqual(1,call.call_count)
        s=self.audit()
        self.assertTrue(s["toolInflight"])
        self.assertFalse(s["done"])
        self.assertFalse(s["outputs"])
        with self.assertRaises(PermissionError):self.run.claim()

    def test_stop_after_dispatch_persists_unknown_and_prevents_second_execution(self):
        def interrupt(state,step,source,guard):
            self.fixture.lib.stop_goal(self.fixture.key,self.fixture.chat,self.run.identity)
            guard()
        with patch.object(joint,"dispatch",side_effect=interrupt) as call:
            with self.assertRaises(Busy):goals.next_step(self.run)
            self.assertFalse(self.run.claim())
            with self.assertRaises(Busy):goals.next_step(self.run)
            self.assertEqual(1,call.call_count)
        s=self.audit()
        self.assertEqual("unknown",s["status"])
        self.assertTrue(s["toolInflight"])
        self.assertEqual([],s["done"])
