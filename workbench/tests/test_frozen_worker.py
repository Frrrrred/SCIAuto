from workbench.tests.lease_fixtures import expire_fixture, grant_fixture, lease_fixture
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from contextlib import contextmanager

from workbench.project import AccessDenied, Project
from workbench.frozen_worker import authorized, read_version
import sqlite3


class RecordingWorker:
    def __init__(self, ready=lambda: None, finish=lambda: None):
        self.events = []
        self.on_ready, self.on_finish = ready, finish

    @contextmanager
    def start(self):
        self.events.append("started")
        try:
            yield self
        finally:
            self.events.append("closed")

    def ready(self):
        self.on_ready()

    def grant(self):
        self.events.append("granted")

    def result(self):
        self.on_finish()
        return "SCIAuto P2"


class FrozenWorkerTests(unittest.TestCase):
    def setUp(self):
        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.project = Project.create(Path(tmp.name) / "project")
        self.addCleanup(self.project.close)
        self.owner = self.project.enter()
        self.sid = "S-1-5-21-123-234-345-1001"
        grant_fixture(self.project, self.owner, self.sid, "reader")
        self.reader = lease_fixture(self.project, self.sid)

    def revoke(self):
        expire_fixture(self.project, self.owner, self.sid)

    def test_permission_check_and_handoff_exclude_other_grant_writers(self):
        with authorized(self.project,self.owner):
            db=sqlite3.connect(self.project.db,timeout=0,isolation_level=None)
            try:
                with self.assertRaisesRegex(sqlite3.OperationalError,"locked"):
                    db.execute("BEGIN IMMEDIATE")
            finally:
                db.close()

    def test_reader_observes_the_result_and_resources_close(self):
        worker = RecordingWorker()
        self.assertEqual(read_version(self.project, self.reader, worker), "SCIAuto P2")
        self.assertEqual(worker.events, ["started", "granted", "closed"])

    def test_old_generation_cannot_start_after_regrant(self):
        self.revoke()
        grant_fixture(self.project, self.owner, self.sid, "reader")
        worker = RecordingWorker()
        with self.assertRaises(AccessDenied):
            read_version(self.project, self.reader, worker)
        self.assertEqual(worker.events, [])

    def test_revoked_while_suspended_does_not_resume(self):
        worker = RecordingWorker(ready=self.revoke)
        with self.assertRaises(AccessDenied):
            read_version(self.project, self.reader, worker)
        self.assertEqual(worker.events, ["started", "closed"])

    def test_revoked_after_resume_suppresses_publication(self):
        worker = RecordingWorker(finish=self.revoke)
        with self.assertRaises(AccessDenied):
            read_version(self.project, self.reader, worker)
        self.assertEqual(worker.events, ["started", "granted", "closed"])
