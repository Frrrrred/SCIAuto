"""Cold recovery of the owner-only sidebar and plain message history."""
from contextlib import closing
from pathlib import Path
import sqlite3
import tempfile
from unittest import TestCase

from frontend import local_navigation
from workbench import project_recovery as recovery
from workbench.jobs import Jobs
from workbench.project import Project


class RecoveryChat(TestCase):
    def setUp(self):
        base = Path(self.enterContext(tempfile.TemporaryDirectory())).resolve()
        self.source, self.snapshot, self.target = base/"合成原件", base/"快照", base/"新工程"
        self.proof = base/"独立"/"回执.json"
        self.proof.parent.mkdir()
        with Project.create(self.source) as project:
            self.pid, self.db = project.id, project.db
            jobs, lease = Jobs(project, None), project.enter()
            self.chat = jobs.new_chat(lease)
            self.other = jobs.new_chat(lease)
            with project.transaction(write=True) as db:
                project.authorize(db, lease, "write")
                for job, chat in (("first", self.chat), ("second", self.other)):
                    db.execute("""INSERT INTO jobs(id,chat,actor,generation,model,label,status)
                                  VALUES(?,?,?,?,'synthetic','合成','done')""",
                               (job, chat, lease.sid, lease.generation))
                    db.executemany("INSERT INTO messages(job,role,text) VALUES(?,?,?)",
                                   [(job, "user", "提问"), (job, "assistant", "答复")])

    def annotate(self, *, edit=True, seen=True):
        with Project.open(self.source) as project:
            lease = project.enter()
            if edit:
                local_navigation.edit(project, lease, self.chat, "  会话一  ", True)
                local_navigation.edit(project, lease, self.other, "读"*160, False)
            if seen:
                local_navigation.acknowledge(project, lease, self.chat, "first")

    def test_rebind_preserves_sidebar_and_messages_without_reopening_jobs(self):
        self.annotate()
        original = self.db.read_bytes()
        inspected = recovery.inspect(self.source, offline=True)
        self.assertEqual(inspected, recovery.backup(self.source, self.snapshot, self.pid,
                                                   receipt=self.proof, offline=True))
        self.assertEqual(inspected, recovery.verify(self.snapshot, receipt=self.proof, against=self.source))
        result = recovery.restore(self.snapshot, self.target, self.pid, receipt=self.proof,
                                  offline=True, rebind=True)
        self.assertNotEqual(result["projectId"], self.pid)
        with Project.open(self.target) as restored:
            self.assertEqual(result["projectId"], restored.id)
            with restored.owner_snapshot() as (lease, db):
                self.assertEqual(lease.generation, 2)
                self.assertEqual([r[0] for r in db.execute("SELECT generation FROM jobs")], [1, 1])
                rows = local_navigation.tasks(db, lease.sid, "", lease=lease)
            self.assertEqual([(row["id"], row["title"], row["pinned"], row["unread"], row["active"])
                              for row in rows], [(self.chat, "会话一", True, 0, 0), (self.other, "读"*160, False, 1, 0)])
            self.assertEqual(Jobs(restored, None).history(restored.enter(), self.chat),
                             [{"role":"user", "content":"提问"}, {"role":"assistant", "content":"答复"}])
        self.assertEqual(self.db.read_bytes(), original)

    def test_each_sidebar_table_is_optional(self):
        with Project.open(self.source) as project:
            local_navigation.edit(project, project.enter(), self.chat, "一", False)
        self.assertEqual(self.pid, recovery.inspect(self.source, offline=True)["projectId"])

    def test_seen_without_manual_titles(self):
        self.annotate(edit=False)
        self.assertEqual(self.pid, recovery.inspect(self.source, offline=True)["projectId"])

    def assert_rejected(self, statement, match):
        with closing(sqlite3.connect(self.db)) as db, db:
            db.execute(statement)
        with self.assertRaisesRegex(ValueError, match):
            recovery.backup(self.source, self.snapshot, self.pid, receipt=self.proof, offline=True)
        self.assertFalse(self.snapshot.exists())
        self.assertFalse(self.proof.exists())

    def test_seen_cannot_point_into_another_chat(self):
        self.annotate()
        self.assert_rejected("UPDATE chat_seen SET n=4", "已读")

    def test_seen_cannot_point_to_a_question(self):
        self.annotate()
        self.assert_rejected("UPDATE chat_seen SET n=1", "已读")

    def test_seen_must_point_to_a_real_message(self):
        self.annotate()
        self.assert_rejected("UPDATE chat_seen SET n=17", "已读")

    def test_metadata_must_refer_to_a_chat(self):
        self.annotate()
        self.assert_rejected("UPDATE chat_metadata SET chat=NULL", "会话元数据")

    def test_reject_nontext_titles(self):
        self.annotate()
        self.assert_rejected("UPDATE chat_metadata SET title=x'41'", "会话元数据")

    def test_reject_empty_titles(self):
        self.annotate()
        self.assert_rejected("UPDATE chat_metadata SET title=''", "会话元数据")

    def test_reject_untrimmed_titles(self):
        self.annotate()
        self.assert_rejected("UPDATE chat_metadata SET title='　标题'", "会话元数据")

    def test_reject_oversized_titles(self):
        self.annotate()
        self.assert_rejected("UPDATE chat_metadata SET title=title||'a'", "会话元数据")

    def test_unrecognized_columns_are_not_transferred(self):
        self.annotate()
        self.assert_rejected("ALTER TABLE chat_seen ADD COLUMN token TEXT", "表结构")

    def test_unrecognized_chat_tables_are_not_transferred(self):
        self.annotate()
        self.assert_rejected("CREATE TABLE chat_private(value TEXT)", "不支持的表")

    def test_owner_mismatch_cannot_be_hidden_by_metadata(self):
        self.annotate()
        self.assert_rejected("UPDATE chats SET actor='another'", "所有者")

    def test_active_jobs_are_still_blocked(self):
        self.annotate()
        self.assert_rejected("UPDATE jobs SET status='sent'", "活动")
