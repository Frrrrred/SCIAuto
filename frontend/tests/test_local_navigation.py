from pathlib import Path
import tempfile
import unittest
from local_backend import Library
import local_navigation
from workbench import turns
from workbench.project import SCHEMA
import sqlite3


class HistoryListingTests(unittest.TestCase):
    def setUp(self):
        self.db = sqlite3.connect(":memory:")
        self.addCleanup(self.db.close)
        self.db.row_factory = sqlite3.Row
        self.db.executescript(SCHEMA)

    def test_history_respects_actor_branch_rewind_and_seen_boundary(self):
        db = self.db
        db.executescript("""
            INSERT INTO chats(id,actor) VALUES ('base','me'),('fork','me'),('theirs','other'),('empty','me');
            INSERT INTO jobs(id,chat,actor,generation,model,label,status) VALUES
                ('foreign','theirs','other',1,'m','l','done'), ('mixed','base','other',1,'m','l','done'),
                ('first','base','me',1,'m','l','done'), ('last','base','me',1,'m','l','done'),
                ('active','fork','me',1,'m','l','queued');
            INSERT INTO messages(job,role,text) VALUES
                ('foreign','user','private one'), ('mixed','user','private two'),
                ('first','user','my title'), ('first','assistant','reply'),
                ('last','user','later'), ('last','assistant','another');
            CREATE TABLE fork_jobs(branch,job,PRIMARY KEY(branch,job));
            INSERT INTO fork_jobs VALUES ('fork','first'),('fork','foreign'),('fork','last');
            CREATE TABLE rewound_jobs(chat,job,PRIMARY KEY(chat,job));
            INSERT INTO rewound_jobs VALUES ('fork','last');
            CREATE TABLE chat_seen(chat PRIMARY KEY,n);
            INSERT INTO chat_seen VALUES ('fork',4),('base',4);
            CREATE TABLE chat_metadata(chat PRIMARY KEY,title,pinned);
            INSERT INTO chat_metadata VALUES ('base','Pinned',1);
        """)
        listing = local_navigation.tasks(db, "me", "")
        self.assertEqual([(t["id"],t["title"],t["unread"],t["active"]) for t in listing],
                         [("base","Pinned",1,0),("empty","未命名任务",0,0),("fork","my title",0,1)])
        self.assertEqual(local_navigation.tasks(db, "me", "private"), [])
        self.assertEqual(local_navigation.tasks(db, "me", "LATER"), listing[:1])
        self.assertEqual(local_navigation.chat_summary(db, "me", "fork")["title"], "my title")
        for chat in ("base", "fork"):
            messages = turns.history(db, chat, display=True)
            self.assertEqual([m["content"] for m in messages],
                             ["my title","reply"] + (["later","another"] if chat == "base" else []))

    def test_listing_work_grows_with_history_not_chats_times_history(self):
        db = self.db
        def measure(start, end):
            for i in range(start, end):
                db.execute("INSERT INTO chats(id,actor) VALUES (?,'me')", (i,))
                db.execute("INSERT INTO jobs(id,chat,actor,generation,model,label,status) VALUES (?,?,'me',1,'m','l','done')", (i,i))
                db.execute("INSERT INTO messages(job,role,text) VALUES (?,'user','sample')", (i,))
            ticks = 0
            def count():
                nonlocal ticks
                ticks += 1
            db.set_progress_handler(count, 100)
            try:
                self.assertEqual(len(local_navigation.tasks(db, "me", "")), end)
                self.assertEqual(local_navigation.tasks(db, "me", "missing"), [])
                return ticks
            finally:
                db.set_progress_handler(None, 0)
        small = measure(0, 40)
        self.assertLess(measure(40, 160), 7 * small)


class NavigationTests(unittest.TestCase):
    def setUp(self):
        self.library = Library(Path(self.enterContext(tempfile.TemporaryDirectory())), [])
        self.a,self.b = [self.library.create(n)["id"] for n in ["工程甲","工程乙"]]
        self.chat = self.library.new_chat(self.a)["id"]

    def test_open_reads_sidebar_and_policy_from_one_snapshot_per_database(self):
        from unittest.mock import patch
        from workbench import handoff_policy
        self.library.personal_id()
        with patch.object(self.library, "profile_scope", wraps=self.library.profile_scope) as profile, \
             patch.object(local_navigation, "tasks", wraps=local_navigation.tasks) as tasks, \
             patch.object(handoff_policy, "effective", wraps=handoff_policy.effective) as effective:
            opened = self.library.open(self.a)
        self.assertEqual(opened["chats"][0]["id"], self.chat)
        self.assertEqual(profile.call_count, 1)
        self.assertIs(tasks.call_args.args[0], effective.call_args.args[0])

    def test_navigation_does_not_reopen_the_database_after_reading_the_grant(self):
        from unittest.mock import patch
        original = sqlite3.connect
        with patch.object(sqlite3, "connect", wraps=original) as connect:
            self.assertEqual(len(self.library.navigation("")["projects"]), 2)
        # Each project needs an identity check and one read-only listing snapshot.
        self.assertEqual(connect.call_count, 4)

    def test_real_titles_pins_and_search_are_scoped_and_survive_reopen(self):
        library=self.library
        self.assertEqual(2,len(library.navigation("")["projects"]))
        self.assertEqual([],library.navigation("不存在")["tasks"])
        library.edit_task(self.a,self.chat,"样品分析",True)
        reopened=Library(library.root,[])
        result=reopened.navigation("样品")
        self.assertEqual([(self.a,self.chat,"样品分析",True)],[(r["project"],r["id"],r["title"],r["pinned"]) for r in result["tasks"]])
        self.assertEqual(["工程乙"],[r["title"] for r in reopened.navigation("乙")["projects"]])
        with self.assertRaises(PermissionError): reopened.edit_task(self.b,self.chat,"其他",False)
        with self.assertRaises(ValueError): reopened.edit_task(self.a,self.chat,"标题",1)

    def test_same_title_in_two_projects_retains_its_actual_parent_in_search(self):
        second = self.library.new_chat(self.b)["id"]
        for project, chat in ((self.a, self.chat), (self.b, second)):
            self.library.edit_task(project, chat, "相同名称", True)
        result = self.library.navigation("相同名称")
        self.assertEqual([], result["projects"])
        self.assertEqual({"工程甲", "工程乙"}, {row["projectTitle"] for row in result["tasks"]})

    def test_personal_tasks_reopen_without_appearing_as_a_named_project(self):
        first = self.library.new_personal_chat()
        second = Library(self.library.root, []).new_personal_chat()
        self.assertEqual(first["project"], second["project"])
        self.assertNotEqual(first["id"], second["id"])
        nav = self.library.navigation("")
        self.assertEqual({self.a,self.b}, {p["id"] for p in nav["projects"]})
        self.assertEqual({first["id"],second["id"]}, {t["id"] for t in nav["tasks"] if t["personal"]})
        self.assertTrue(self.library.open(first["project"])["personal"])

    def test_task_title_limits_and_pin_types(self):
        for title in ("a","文"*160):
            self.assertEqual(title,self.library.edit_task(self.a,self.chat,title,False)["title"])
        for title,pinned in (("",True),("  ",False),("文"*161,False),([],False),("标题",0)):
            with self.subTest(title=title,pinned=pinned),self.assertRaises(ValueError):
                self.library.edit_task(self.a,self.chat,title,pinned)

    def test_conversation_and_notice_do_not_materialize_the_sidebar(self):
        from types import SimpleNamespace
        from unittest.mock import patch
        import local_navigation

        self.library.edit_task(self.a, self.chat, "同名标题", True)
        other = self.library.new_chat(self.a)["id"]
        self.library.edit_task(self.a, other, "同名标题", False)
        with self.library.selected(self.a) as (_, lease, _):
            task = SimpleNamespace(lease=lease, chat=self.chat, id="a"*32)
            self.library.live.complete(self.a, task, "done")
        with patch.object(local_navigation, "tasks", side_effect=AssertionError("whole sidebar loaded")):
            self.assertEqual(self.library.conversation(self.a, self.chat)["title"], "同名标题")
            events = self.library.completions(0)["events"]
            self.assertEqual([(v["chat"], v["title"]) for v in events], [(self.chat, "同名标题")])
