from workbench.tests.lease_fixtures import expire_fixture, grant_fixture, lease_fixture
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import Mock

from workbench.jobs import Jobs, Busy
from workbench.project import Project, AccessDenied
from workbench.tests.test_models import Catalogue, PROFILE, SOL, OTHER


class JobsContract(unittest.TestCase):
    def test_recovery_cannot_change_a_job_using_a_reader_or_expired_lease(self):
        guest = "guest"
        grant_fixture(self.p, self.owner, guest, "reader")
        reader = lease_fixture(self.p, guest)
        with self.p.transaction(write=True) as db:
            db.execute("""INSERT INTO jobs(id,chat,actor,generation,model,label,status)
                VALUES('unfinished',?,?,1,'synthetic','fixture','queued')""", (self.chat, self.owner.sid))
        Jobs(self.p, self.manager, recovery_lease=reader)
        expire_fixture(self.p, self.owner, guest)
        with self.assertRaises(AccessDenied):
            Jobs(self.p, self.manager, recovery_lease=reader)
        from unittest.mock import patch
        with patch("workbench.project.current_sid", return_value=guest), self.assertRaises(AccessDenied):
            Jobs(self.p, self.manager)
        with self.p.transaction() as db:
            self.assertEqual(db.execute("SELECT status FROM jobs WHERE id='unfinished'").fetchone()[0], "queued")

    def test_recovery_isolates_bad_owner_and_rechecks_later_jobs(self):
        import subprocess, sys
        from workbench.identity import current_process
        pid, birth = map(int, subprocess.check_output([sys.executable, "-B", "-c",
            "from workbench.identity import current_process; print(*current_process())"]).split())
        cases = [("bad", "sent", "invalid", 1), ("finished-owner", "queued", pid, birth),
                 ("live-owner", "queued", *current_process())]
        with self.p.transaction(write=True) as db:
            for name, state, owner_pid, owner_birth in cases:
                db.execute("""INSERT INTO jobs(id,chat,actor,generation,model,label,status,owner_pid,owner_birth)
                    VALUES(?,?,?,?,?,?,?,?,?)""", (name,self.chat,self.owner.sid,self.owner.generation,
                    "synthetic","fixture",state,owner_pid,owner_birth))
        for _ in range(2):
            Jobs(self.p,self.manager)
        with self.p.transaction(write=True) as db:
            actual = dict(db.execute("SELECT id,status FROM jobs"))
            notes = list(db.execute("SELECT subject FROM changes WHERE event='invalid_job_owner'"))
            db.execute("UPDATE jobs SET status='stopped' WHERE id='live-owner'")
        self.assertEqual({"bad":"unknown","finished-owner":"stopped","live-owner":"queued"}, actual)
        self.assertEqual(["bad"], [row[0] for row in notes])

    def setUp(self):
        t = tempfile.TemporaryDirectory()
        self.addCleanup(t.cleanup)
        self.p = Project.create(Path(t.name).resolve() / "Project")
        self.addCleanup(self.p.close)
        self.owner = self.p.enter()
        self.cat = Catalogue(PROFILE, (11,22), (SOL,OTHER))
        self.manager = Mock()
        self.jobs = Jobs(self.p, self.manager)
        self.chat = self.jobs.new_chat(self.owner,SOL)
        self.worker = Mock()

    def test_first_send_binds_only_the_current_recommendation_atomically(self):
        from workbench import turns
        from workbench.models import ChoiceError, routing_recommendations
        from workbench.jobs import AlreadySubmitted
        chat = self.jobs.new_chat(self.owner)
        preferred = routing_recommendations(self.cat, workspace_path=self.p.path)["balanced"]["model"]
        selected = next(item for item in self.cat.items if item.id == preferred)
        other = next(item for item in self.cat.items if item.id != preferred)
        def enqueue(choice, **kwargs):
            return self.jobs.enqueue(self.owner, chat, self.cat, "hello", expected=choice, **kwargs)
        with self.assertRaises(ChoiceError):
            enqueue(other)
        with self.assertRaises(ChoiceError):
            enqueue(selected, turn={"options": {"mode": "invalid"}})
        with self.p.transaction() as db:
            row = self.jobs._chat(db, self.owner, chat)
            self.assertEqual((row["model"], row["label"]), (None, None))
            self.assertIsNone(db.execute("SELECT id FROM jobs WHERE chat=?", (chat,)).fetchone())
        receipt = ("intent", "fingerprint")
        task = enqueue(selected, submission=receipt)
        with self.assertRaises(AlreadySubmitted):
            enqueue(selected, submission=receipt)
        with self.assertRaises(ChoiceError):
            enqueue(other)
        with self.p.transaction() as db:
            row = self.jobs._chat(db, self.owner, chat)
            self.assertEqual((row["model"], row["label"]), (selected.id, selected.display_name))
            self.assertEqual(turns.routing_stage(db, chat, row["model"]), "balanced")
            self.assertEqual([r[0] for r in db.execute("SELECT id FROM jobs WHERE chat=?", (chat,))], [task.id])
        self.jobs.stop(self.owner, task.id)
        self.jobs.run(task)

    def test_prompt_utf8_limit_is_inclusive(self):
        limit = "文" * 21845 + "x"
        for invalid in (limit + "x", "", "  ", None):
            with self.assertRaises(ValueError):
                self.jobs.enqueue(self.owner, self.chat, self.cat, invalid)
        record = self.jobs.enqueue(self.owner, self.chat, self.cat, limit)
        self.assertEqual(65536, len(record.prompt.encode("utf-8")))
        self.jobs.stop(self.owner, record.id)
        self.assertEqual("stopped", self.jobs.run(record))

    def test_only_originator_or_owner_can_stop_another_members_job(self):
        for sid in ("S-1-5-21-111-222-333-1010", "S-1-5-21-111-222-333-1011"):
            grant_fixture(self.p, self.owner, sid, "editor")
        a = lease_fixture(self.p, "S-1-5-21-111-222-333-1010")
        b = lease_fixture(self.p, "S-1-5-21-111-222-333-1011")
        chat = self.jobs.new_chat(a, SOL)
        for authorized in (a, self.owner):
            record = self.jobs.enqueue(a, chat, self.cat, "内容")
            with self.assertRaises(AccessDenied):
                self.jobs.stop(b, record.id)
            self.assertEqual("queued", self.jobs.status(record.id, a))
            self.jobs.stop(authorized, record.id)
            self.assertEqual("stopped", self.jobs.run(record))

    def test_disabled_queue_is_registered_before_any_network(self):
        record = self.jobs.enqueue(self.owner,self.chat,self.cat,"hello")
        self.assertEqual("queued",self.jobs.status(record.id,self.owner))
        self.jobs.stop(self.owner,record.id)
        self.jobs.run(record)
        self.manager.connect.assert_not_called()
        self.assertEqual("stopped",self.jobs.status(record.id,self.owner))

    def test_model_is_frozen_at_enqueue(self):
        record = self.jobs.enqueue(self.owner,self.chat,self.cat,"hello")
        self.jobs.choose(self.owner,self.chat,OTHER,self.cat)
        self.assertEqual(SOL,record.model)
        with self.assertRaises(Busy):
            self.jobs.enqueue(self.owner,self.chat,self.cat,"second")
        self.jobs.stop(self.owner,record.id)
        self.jobs.run(record)
        new = self.jobs.enqueue(self.owner,self.chat,self.cat,"second")
        self.assertEqual(OTHER,new.model)
        self.jobs.stop(self.owner,new.id)
        self.jobs.run(new)

    def test_queued_grant_revoked_and_regranted_stays_dead(self):
        guest="S-1-5-21-111-222-333-1003"
        grant_fixture(self.p, self.owner,guest,"editor")
        lease=lease_fixture(self.p, guest)
        chat=self.jobs.new_chat(lease,SOL)
        record=self.jobs.enqueue(lease,chat,self.cat,"hello")
        expire_fixture(self.p, self.owner,guest)
        grant_fixture(self.p, self.owner,guest,"editor")
        self.jobs.run(record)
        self.manager.connect.assert_not_called()
        self.assertEqual("stopped",self.jobs.status(record.id,self.owner))

    def test_live_job_guards_project_close_and_dead_owner_is_recovered(self):
        task=self.jobs.enqueue(self.owner,self.chat,self.cat,"hello")
        with self.assertRaises(Busy):
            self.p.close()
        with self.p.transaction(write=True) as db:
            db.execute("UPDATE jobs SET owner_pid=4294967294 WHERE id=?", (task.id,))
        with Project.open(self.p.path) as reopened:
            restored=Jobs(reopened,self.manager)
            self.assertEqual("stopped",restored.status(task.id,reopened.enter()))
        self.jobs.run(task)

