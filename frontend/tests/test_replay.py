"""Regression checks for delegated reads and a single worker claim."""
import tempfile
import unittest
from pathlib import Path

import local_backend
import local_replay_store as replay
from workbench.project import Project


class ReplayTest(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.project = Project.create(Path(temp.name)/"project")
        self.addCleanup(self.project.close)
        lease = self.project.enter()
        with self.project.transaction(write=True) as db:
            db.execute("INSERT INTO chats VALUES(?,?,?,?)",("chat",lease.sid,None,""))
        self.store = replay.Store(self.project,lease,"chat")
        self.task, fresh = self.store.create("a"*32,{"citation":"c","image":"i","version":"v"})
        self.assertTrue(fresh)

    def test_single_execution(self):
        self.assertFalse(self.store.create("a"*32,{"citation":"c","image":"i","version":"v"})[1])
        with self.assertRaises(ValueError):
            self.store.create("a"*32,{"citation":"other"})
        self.assertTrue(self.store.claim(self.task,1234))
        self.assertFalse(self.store.claim(self.task,1235))
        self.assertEqual([1,2],[e["sequence"] for e in self.store.page(self.task,0,10)["events"]])

    def test_grant_cursor_and_revocation(self):
        token=self.store.grant(self.task,"device")
        with self.store.delegated(self.task,token) as (db,row):
            self.assertEqual(0,row["cursor"])
        self.store.subscribe(self.task,token,0,1)
        self.store.ack(self.task,token,1)
        self.store.ack(self.task,token,0)
        with self.store.delegated(self.task,token) as (_,row):
            self.assertEqual(1,row["cursor"])
        with self.assertRaises(ValueError):
            self.store.ack(self.task,token,9)
        self.store.revoke(self.task)
        with self.assertRaises(PermissionError),self.store.delegated(self.task,token):pass

    def test_boundaries(self):
        with self.assertRaises(ValueError):self.store.page(self.task,2,10)
        with self.assertRaises(ValueError):self.store.page(self.task,False,10)
        with self.assertRaises(PermissionError),self.store.delegated(self.task,"wrong"):pass
