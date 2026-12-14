from contextlib import contextmanager
import sqlite3
import unittest
from types import SimpleNamespace
from unittest.mock import MagicMock,patch
from workbench import tool_permissions as permits,turn_permission,commit_queue
from workbench import research_turn

class TurnPermission(unittest.TestCase):
    def setUp(self):
        self.db=sqlite3.connect(":memory:")
        self.addCleanup(self.db.close);self.db.row_factory=sqlite3.Row
        self.lease=SimpleNamespace(sid="owner",generation=2,role="owner")
        self.task=SimpleNamespace(chat="c",id="job",lease=self.lease)
        self.job=MagicMock()
        @contextmanager
        def transaction(write):
            with self.db:yield self.db
        self.job.project.transaction=transaction
        self.scope=permits.scope("c",self.lease)
        self.tool="sciauto_column_notebook";self.body={"tools":[{"name":self.tool}]}
        self.call={"id":"turn-1","name":self.tool,"input":{"attachment":"test.csv","column":"count"}}

    def test_scoped_ordinary_tool_denial_and_unoffered_tool(self):
        permits.set_policy(self.db,self.scope,self.tool,"deny",0);self.db.commit()
        with self.assertRaises(PermissionError):turn_permission.wait(self.job,self.task,self.call,self.body)
        rows=permits.listing(self.db,self.scope)["calls"]
        self.assertEqual(["denied"],[r["status"] for r in rows])
        with self.assertRaises(PermissionError):turn_permission.wait(self.job,self.task,self.call,{"tools":[]})
        self.assertEqual(1,len(permits.listing(self.db,self.scope)["calls"]))

    def test_model_receives_the_result_only_while_original_grant_survives(self):
        turn_permission.wait(self.job,self.task,self.call,self.body)
        turn_permission.validate(self.db,self.task.id)
        row=permits.listing(self.db,self.scope)["calls"][0]
        permits.answer(self.db,self.scope,row["id"],"revoke",row["revision"])
        with self.assertRaises(PermissionError):turn_permission.validate(self.db,self.task.id)

    def test_recovered_research_reply_cannot_commit_after_revoke(self):
        self.db.execute("CREATE TABLE jobs(id TEXT PRIMARY KEY,status TEXT)")
        self.db.execute("INSERT INTO jobs VALUES('job','sent')")
        self.db.commit()
        turn_permission.wait(self.job,self.task,self.call,self.body)
        r=permits.listing(self.db,self.scope)["calls"][0]
        commit_queue.save(self.db,"job","synthetic",research_turn.Reply())
        permits.answer(self.db,self.scope,r["id"],"revoke",r["revision"])
        row={"id":"job","stopped":False,"actor":"owner","generation":2}
        with patch.object(commit_queue,"deliver") as deliver:
            self.assertTrue(commit_queue.restore(self.db,MagicMock(),self.lease,row))
            deliver.assert_not_called()
        self.assertEqual("stopped",self.db.execute("SELECT status FROM jobs").fetchone()[0])
        self.assertEqual(0,self.db.execute("SELECT count(*) FROM finished_research").fetchone()[0])
