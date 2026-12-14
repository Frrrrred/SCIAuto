import unittest


import local_goals
import test_goal_runner
import test_project_migration
from workbench import tool_permissions as permits
from workbench.project import Busy, Project


class PermissionLifecycle(unittest.TestCase):
    def test_stop_closes_only_the_goal_ticket_and_old_card_cannot_allow(self):
        f=test_goal_runner.GoalRuntime()
        f.setUp()
        self.addCleanup(f.doCleanups)
        who=permits.scope(f.chat,f.lease)
        with f.project.transaction(write=True) as db:
            permits.set_policy(db,who,"terminal","ask",0)
            row=permits.request(db,who,f.run.identity,"step","terminal",{})
            other=permits.request(db,who,"unrelated","step","terminal",{})
        local_goals.stop(f.lib,f.key,f.chat,f.run.identity)
        with f.project.transaction(write=True) as db:
            self.assertEqual("stopped",permits.get(db,who,row["id"])["status"])
            self.assertEqual("pending",permits.get(db,who,other["id"])["status"])
            with self.assertRaises(PermissionError):
                permits.answer(db,who,row["id"],"allow",row["revision"])

    def test_migration_preserves_history_and_requires_new_positive_consent(self):
        f=test_project_migration.ProjectMigration()
        f.setUp()
        self.addCleanup(f.doCleanups)
        with Project.open(f.path) as project, project.transaction(write=True) as db:
            who=permits.scope("chat",project.enter())
            permits.set_policy(db,who,"terminal","allow",0)
            permits.set_policy(db,who,"browser","deny",0)
            old=permits.request(db,who,"legacy-ended-job","action","terminal",{})
        f.migrate()
        with Project.open(f.target.root/"副本") as target, target.transaction(write=True) as db:
            who=permits.scope("chat",target.enter())
            self.assertEqual("ask",permits.policy(db,who,"terminal")["mode"])
            self.assertEqual("deny",permits.policy(db,who,"browser")["mode"])
            with self.assertRaises(PermissionError):permits.start(db,who,old["id"])
            self.assertEqual("pending",permits.request(db,who,"new-job","action","terminal",{})["status"])
            self.assertEqual("历史回复",db.execute("SELECT text FROM messages").fetchone()[0])
        with Project.open(f.path) as source, source.transaction() as db:
            self.assertEqual("allowed",permits.get(db,who,old["id"])["status"])

    def test_migration_waits_for_an_active_goal(self):
        f=test_project_migration.ProjectMigration()
        f.setUp()
        self.addCleanup(f.doCleanups)
        with Project.open(f.path) as source, source.transaction(write=True) as db:
            db.execute(local_goals.store.TABLE)
            db.execute("INSERT INTO research_goals VALUES('g','chat',?,1,?)",(source.owner,'{"status":"running"}'))
        with self.assertRaises(Busy):f.migrate()
        self.assertFalse((f.target.root/"副本").exists())
