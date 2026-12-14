"""First submission through the recovered home editor and its real project database."""
import os
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import Mock, patch

import local_home
from local_backend import Library
from workbench.models import Catalogue, PublishedModel, ChoiceError, Endpoint
from workbench.project import Busy


class HomeEditorTests(TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(TemporaryDirectory()))
        self.library = Library(self.root, [], Endpoint(str(self.root/"test.exe"), "a"*64, 15721))
        self.project = self.library.create("首页合成工程")
        self.key = self.project["id"]
        self.member = Path(self.project["workdir"]) / "观测.txt"
        self.member.write_text("calibration-421", encoding="utf8")
        model = PublishedModel("fixture", "校准模型")
        self.library.manager = Mock()
        self.library.manager.catalogue.return_value = Catalogue(self.library.endpoint, (42, 3), (model,))
        self.version = self.library.draft_models()["version"]

    def bundle(self):
        return self.library.members(self.key, "")

    def test_project_creation_information_is_available_after_reopen(self):
        reopened=self.library.open(self.key)
        self.assertEqual(self.project["createdAt"],reopened["createdAt"])
        self.assertRegex(reopened["createdAt"],r"^\d{4}-\d\d-\d\dT.*Z$")
        self.assertEqual("当前 Windows 用户",reopened["ownerLabel"])

    def test_first_turn_receipt_precedes_model_call_and_records_options(self):
        options={"mode":"solo","effort":"default"}
        with patch("workbench.jobs.Jobs._request",return_value=("end_turn",[{"type":"text","text":"完成"}])) as model:
            args=(self.key,self.version,"fixture","a"*32,"样本",None,[],options)
            with local_home.prepared(self.library,*args) as (receipt,execute):
                self.assertEqual("queued",receipt["status"])
                self.assertEqual(receipt,self.library.home_status(self.key,"a"*32))
                self.assertEqual(options,self.library.conversation(self.key,receipt["id"])["options"])
                with local_home.prepared(self.library,*args) as (second,again):
                    self.assertEqual(receipt,second)
                    self.assertIsNone(again)
                model.assert_not_called()
                self.assertEqual("done",execute())
            with local_home.prepared(self.library,*args) as (second,again):
                self.assertEqual("done",second["status"])
                self.assertIsNone(again)
            model.assert_called_once()

    def test_home_status_does_not_create_a_personal_project_or_reuse_a_revoked_grant(self):
        intent="b"*32
        self.assertEqual({},self.library.home_status(None,intent))
        self.assertFalse(self.library.personal_path.exists())
        self.assertEqual({},self.library.home_status(self.key,intent))
        with self.assertRaises(ValueError):
            self.library.home_status(self.key,[])
        with patch("workbench.jobs.Jobs._request", return_value="校准"):
            chat=self.start(intent)["id"]
        self.assertEqual({},self.library.home_status(self.key,"c"*32))
        view=self.library.conversation(self.key,chat)
        self.assertTrue(self.library.open(self.key)["chats"][0]["unread"])
        with self.assertRaises(PermissionError):
            self.library.seen(self.key,chat,"nonexistent")
        self.library.seen(self.key,chat,view["messages"][-1]["turn"])
        self.assertFalse(self.library.open(self.key)["chats"][0]["unread"])
        with self.library.selected(self.key) as (project,lease,_), project.transaction(write=True) as db:
            db.execute("UPDATE home_submissions SET generation=generation-1 WHERE actor=? AND intent=?",(lease.sid,intent))
        with self.assertRaises(Busy):
            self.library.home_status(self.key,intent)

    def start(self, intent, draft="读取记录", folder=None, files=None):
        return self.library.start_task(self.key, self.version, "fixture", intent, draft, folder, files or [])

    def test_member_reaches_one_correct_chat_and_survives_reopen(self):
        bundle = self.bundle()
        self.assertEqual(["观测.txt"], [m["name"] for m in bundle["items"]])
        ref = self.library.select_member(self.key,bundle["items"][0])
        with patch("workbench.jobs.Jobs._request", return_value="**校准回复**") as model:
            first = self.start("1"*32, folder=bundle["folder"], files=[ref])
            self.assertEqual(first, self.start("1"*32, folder=bundle["folder"], files=[ref]))
            with self.assertRaises(Busy):
                self.start("1"*32, "不同草稿", bundle["folder"], [ref])
            model.assert_called_once()
        self.member.write_text("updated", encoding="utf8")
        history = Library(self.root, []).conversation(self.key, first["id"])
        self.assertEqual("fixture", history["model"])
        self.assertEqual("读取记录", history["messages"][0]["content"])
        self.assertEqual([{"name":"观测.txt","text":"calibration-421"}], history["messages"][0]["files"])
        self.assertIn("calibration-421", model.call_args.args[0].prompt)
        self.assertEqual("**校准回复**", history["messages"][1]["content"])
        self.assertEqual(1, len(self.library.open(self.key)["chats"]))

    def test_replaced_member_and_cross_project_reference_refused_before_chat(self):
        ref = self.library.select_member(self.key,self.bundle()["items"][0])
        self.member.write_text("replacement", encoding="utf8")
        with self.assertRaises(PermissionError):
            self.start("2"*32, files=[ref])
        other = self.library.create("不同工程")
        with self.assertRaises((PermissionError,OSError)):
            self.library.start_task(other["id"], self.version, "fixture", "3"*32, "读取", None, [ref])
        self.assertFalse(self.library.open(self.key)["chats"])

    def test_invalid_or_control_paths_and_invalid_models_create_no_task(self):
        for path in ("..", ".sciauto", "file:ads", "/outside", "D:/private", "NUL", "a/../b"):
            with self.subTest(path=path), self.assertRaises((ValueError,PermissionError)):
                self.library.members(self.key, path)
        with self.assertRaises(ChoiceError):
            self.library.start_task(self.key, self.version, "missing", "4"*32, "读", None, [])
        self.assertFalse(self.library.open(self.key)["chats"])

    def test_same_size_preserved_timestamp_requires_reselection(self):
        ref=self.library.select_member(self.key,self.bundle()["items"][0])
        before=self.member.stat()
        self.member.write_text("calibration-999",encoding="utf8")
        os.utime(self.member,ns=(before.st_atime_ns,before.st_mtime_ns))
        with self.assertRaises(PermissionError):
            self.start("5"*32,files=[ref])

    def test_open_chat_rolls_back_if_the_first_job_cannot_be_reserved(self):
        with patch("workbench.jobs.Jobs._new_submission",side_effect=Busy("interrupted")), self.assertRaises(Busy):
            self.start("6"*32)
        self.assertEqual([], self.library.open(self.key)["chats"])

    def test_durable_reply_replays_without_opening_the_model_or_rereading_attachments(self):
        ref=self.library.select_member(self.key,self.bundle()["items"][0])
        with patch("workbench.jobs.Jobs._request", return_value="ok") as answer:
            first=self.start("7"*32,files=[ref])
            self.member.unlink()
            self.library.manager.catalogue.side_effect=OSError("offline")
            self.assertEqual(first,self.start("7"*32,files=[ref]))
        answer.assert_called_once()

    def test_nested_projects_and_linked_files_are_hidden(self):
        from workbench.project import Project
        root=self.member.parent
        with Project.create(root/"子工程"):
            pass
        os.link(self.member,root/"链接.txt")
        self.assertEqual([],self.bundle()["items"])
        with self.assertRaises(PermissionError):
            self.library.members(self.key,"子工程")

    def test_deletion_requires_current_confirmed_name(self):
        for name in (None, self.project["title"]+" old"):
            with self.subTest(name=name), self.assertRaises((ValueError,PermissionError)):
                self.library.delete_project(self.key,name)
        self.assertTrue(Path(self.project["workdir"]).is_dir())
        self.assertTrue(self.library.delete_project(self.key,self.project["title"])["deleted"])

    def test_deleting_parent_preserves_independent_project_and_registration(self):
        from workbench.project import Project
        parent = self.member.parent
        nested = parent / "子工程"
        with Project.create(nested) as child:
            child_id = child.id
        child_member = nested / "history.txt"
        child_member.write_bytes(b"child history")
        self.library.explicit.update((nested, parent))
        histories = {pid: self.library.new_chat(pid)["id"] for pid in (self.key, child_id)}
        before = {p["id"] for p in self.library.projects()}
        self.assertTrue({self.key, child_id} <= before)
        for registered in (True, False):
            if not registered:
                self.library.explicit.remove(nested)
            registration = self.library.explicit.copy()
            with patch("local_project_migration.shutil.rmtree") as remove:
                with self.assertRaises(PermissionError):
                    self.library.delete_project(self.key, self.project["title"])
                remove.assert_not_called()
            self.assertEqual(registration, self.library.explicit)
            self.assertIn(histories[self.key], [chat["id"] for chat in self.library.open(self.key)["chats"]])
            self.assertEqual(b"child history", child_member.read_bytes())
            self.assertEqual("calibration-421", self.member.read_text(encoding="utf8"))
            with Project.open(nested) as child:
                self.assertEqual(child_id, child.id)
        self.library.explicit.add(nested)
        self.assertIn(histories[child_id], [chat["id"] for chat in self.library.open(child_id)["chats"]])
        self.assertTrue(self.library.delete_project(child_id, nested.name)["deleted"])
        self.assertTrue(self.library.delete_project(self.key, self.project["title"])["deleted"])
        self.assertFalse(parent.exists())
        self.assertNotIn(parent, self.library.explicit)

    def test_reader_and_old_grant_cannot_publish_first_job(self):
        ref=self.library.select_member(self.key,self.bundle()["items"][0])
        with self.library.selected(self.key) as (p,lease,_), p.transaction(write=True) as db:
            db.execute("UPDATE grants SET role='reader',generation=generation+1 WHERE sid=?",(lease.sid,))
        self.assertNotIn(self.key,[r["id"] for r in self.library.projects()])
        with self.assertRaises(KeyError):
            self.start("8"*32)
        from workbench.project import Project
        with Project.open(self.project["workdir"]) as project, project.transaction(write=True) as db:
            db.execute("UPDATE grants SET role='owner',generation=generation+1 WHERE sid=?",(lease.sid,))
        with self.assertRaises(PermissionError):
            self.start("8"*32,files=[ref])
        self.assertFalse(self.library.open(self.key)["chats"])

    def test_completed_home_chat_and_receipt_delete_together(self):
        import sqlite3
        with patch("workbench.jobs.Jobs._request", return_value="synthetic reply"):
            first = self.start("1"*32)["id"]
            other = self.start("2"*32)["id"]
        before = self.library.home_status(self.key, "2"*32)
        with self.library.selected(self.key) as (project, _, _), project.transaction(write=True) as db:
            db.execute("CREATE TRIGGER defer_delete BEFORE DELETE ON chats BEGIN SELECT RAISE(ABORT,'fixture'); END")
        with self.assertRaises(sqlite3.IntegrityError):
            self.library.delete_task(self.key, first)
        self.assertEqual(first, self.library.home_status(self.key, "1"*32)["id"])
        with self.library.selected(self.key) as (project, _, _), project.transaction(write=True) as db:
            db.execute("DROP TRIGGER defer_delete")
        self.assertTrue(self.library.delete_task(self.key, first)["deleted"])
        self.assertEqual({}, self.library.home_status(self.key, "1"*32))
        self.assertEqual(before, self.library.home_status(self.key, "2"*32))
        self.assertTrue(self.library.history(self.key, other)["messages"])

    def test_real_skill_and_task_reference_use_only_selected_project_content(self):
        root=self.member.parent/".agents/skills"
        skill=root/"measure"/"SKILL.md"
        skill.parent.mkdir(parents=True)
        skill.write_text("---\nname: 星图校准\n---\nUse reference value 421.",encoding="utf8")
        hidden=root/"disabled"/"SKILL.md"
        hidden.parent.mkdir()
        hidden.write_text("---\nuser-invocable: false\n---\nHidden",encoding="utf8")
        catalog=self.library.draft_skills(self.key)["items"]
        self.assertEqual(["measure"],[s["slug"] for s in catalog])
        ref={"skill":"measure","stamp":catalog[0]["stamp"]}
        with patch("workbench.jobs.Jobs._request",return_value="REFERENCE_REPLY"):
            source=self.start("9"*32)
            text=f"@[conversation:{source['id']}|观测] @[skill:measure|星图校准]"
            reply=self.start("a"*32,text,files=[ref])
        body=self.library.history(self.key,reply["id"])["messages"][0]["content"]
        self.assertIn("REFERENCE_REPLY",body)
        self.assertIn("Use reference value 421.",body)
        skill.write_text("new",encoding="utf8")
        with self.assertRaises(PermissionError):
            self.start("b"*32,text,files=[ref])

    def test_os_selected_utf8_attachments_are_bounded_and_fail_before_chat(self):
        ref={"name":"说明.md","text":"FROM-OS-PICKER"}
        with patch("workbench.jobs.Jobs._request",return_value="ok"):
            result=self.start("c"*32,"",files=[ref])
        self.assertIn("FROM-OS-PICKER",self.library.history(self.key,result["id"])["messages"][0]["content"])
        for invalid in ([dict(ref,text="x"*65536)], [ref]*13, [dict(ref,name="../file")],
                        [dict(ref,text="a\x00b")], [42]):
            with self.subTest(case=type(invalid[0]).__name__), self.assertRaises(ValueError):
                self.start("d"*32,"x",files=invalid)
        self.assertEqual(1,len(self.library.open(self.key)["chats"]))

    def test_signed_member_and_directory_cannot_be_interchanged_or_forged(self):
        bundle=self.bundle()
        member=bundle["items"][0]
        for value in (None,{},dict(member,ticket="wrong"),bundle["folder"]):
            with self.subTest(item=value), self.assertRaises((PermissionError,ValueError)):
                self.library.select_member(self.key,value)
        for raw in (b"x"*65537,b"abc\x00def",b"\xff"):
            self.member.write_bytes(raw)
            with self.assertRaises(ValueError):
                self.library.select_member(self.key,self.bundle()["items"][0])

    def test_stopped_or_changed_grant_prevents_post_read_publication(self):
        from workbench.project import AccessDenied
        with self.library.selected(self.key) as (p,lease,_), p.transaction(write=True) as db:
            db.execute("UPDATE grants SET generation=generation+1 WHERE sid=?",(lease.sid,))
        with self.library.selected(self.key) as (p,lease,jobs):
            from local_members import listing
            p.leave(lease)
            with self.assertRaises(AccessDenied):
                listing(p,lease,self.library.member_key,"")

    def test_concurrent_home_submissions_share_one_chat_and_one_request(self):
        from threading import Barrier,Thread
        from workbench.jobs import Jobs
        import local_home
        barrier=Barrier(2)
        results=[]
        original=Jobs.enqueue
        def raced(jobs,*args,**kwargs):
            barrier.wait(timeout=10)
            return original(jobs,*args,**kwargs)
        with patch.object(Jobs,"enqueue",raced),patch.object(Jobs,"_request",return_value="ok") as answer:
            threads=[Thread(target=lambda:results.append(self.start("e"*32))) for _ in range(2)]
            for thread in threads:thread.start()
            for thread in threads:thread.join()
        self.assertEqual(2,len(results))
        self.assertEqual(1,len({row["id"] for row in results}))
        self.assertIn("done",[row["status"] for row in results])
        answer.assert_called_once()

    def test_task_reference_budget_prevents_oversized_history_reads(self):
        import local_home
        with patch("workbench.jobs.Jobs._request",return_value="answer"):
            source=self.start("f"*32)
        with self.library.selected(self.key) as (p,lease,_):
            def size_pair(n):
                with p.transaction(write=True) as db:
                    db.execute("UPDATE messages SET text=CASE WHEN role='user' THEN ? ELSE '' END",("x"*n,))
            size_pair(65516)
            self.assertIn("x"*65516,local_home.task_reference(p,lease,source["id"]))
            size_pair(65517)
            with self.assertRaises(ValueError):
                local_home.task_reference(p,lease,source["id"])
            with self.assertRaises(PermissionError):
                local_home.task_reference(p,lease,"1"*32)

    def test_skills_use_slug_as_fallback_and_exclude_builtin_or_malformed_folders(self):
        root=self.member.parent/".agents/skills"
        for name in ("local-a","goal","compact","UPPER"):
            path=root/name/"SKILL.md"
            path.parent.mkdir(parents=True);path.write_text("No header.",encoding="utf8")
        (root/"file-only").write_text("file",encoding="utf8")
        self.assertEqual([("local-a","local-a")],[(s["slug"],s["label"]) for s in self.library.draft_skills(self.key)["items"]])
