from workbench.tests.lease_fixtures import grant_fixture, lease_fixture
import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch
from uuid import uuid4

from local_backend import Library
from workbench.project import Busy


class FileChanges(unittest.TestCase):
    def setUp(self):
        root=Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.lib=Library(root,[])
        self.key=self.lib.create("diff")["id"]
        self.root=root/"diff"
        self.chat=self.lib.new_chat(self.key)["id"]
        self.file=self.root/"data.txt"
        self.file.write_bytes(b"a\r\nb\r\n")
        self.item=self.select()
        self.intent=uuid4().hex

    def select(self):
        return next(i for i in self.lib.members(self.key,"")["items"] if i["name"]=="data.txt")

    def save(self,text):
        selected=self.lib.edit_source(self.key,self.chat,self.item)
        return self.lib.edit_save(self.key,self.chat,self.item,selected["sha"],text,self.intent)

    def version(self,event,side):
        return self.lib.edit_version(self.key,self.chat,event,side)

    def test_bound_disk_bytes_events_and_version_survive_another_edit(self):
        result=self.save("a\nc\n")
        self.assertEqual(b"a\r\nc\r\n",self.file.read_bytes())
        self.assertEqual(self.intent,result["id"])
        self.assertEqual("done",result["status"])
        self.file.write_bytes(b"later")
        self.assertEqual("a\r\nb\r\n",self.version(result["id"],"before")["text"])
        self.assertEqual("a\r\nc\r\n",self.version(result["id"],"after")["text"])
        diff=self.version(result["id"],"diff")
        self.assertEqual([("ctx","a"),("del","b"),("add","c")],[(r["type"],r["text"]) for r in diff["lines"]])
        self.assertEqual((1,1),(diff["added"],diff["removed"]))
        self.assertEqual([self.intent],[r["id"] for r in self.lib.conversation(self.key,self.chat)["fileChanges"]])
        other=self.lib.new_chat(self.key)["id"]
        with self.assertRaises((KeyError,PermissionError)):self.lib.edit_version(self.key,other,self.intent,"before")
        self.assertEqual([],self.lib.conversation(self.key,other)["fileChanges"])

    def test_repeated_action_preserves_file_and_conflicts_with_different_payload(self):
        base=self.lib.edit_source(self.key,self.chat,self.item)["sha"]
        send=lambda content:self.lib.edit_save(self.key,self.chat,self.item,base,content,self.intent)
        a=send("one");self.file.write_bytes(b"outside")
        self.assertEqual(a,send("one"))
        self.assertEqual(b"outside",self.file.read_bytes())
        with self.assertRaises((ValueError,Busy)):send("two")

    def test_no_change_and_stale_reference(self):
        self.assertIsNone(self.save("a\nb\n")["id"])
        self.file.write_bytes(b"changed")
        with self.assertRaises((ValueError,PermissionError,Busy)):self.save("new")
        self.assertEqual(b"changed",self.file.read_bytes())

    def test_recovery_after_prepared_and_after_disk_write(self):
        import local_file_changes as edits
        with patch.object(edits.Editor,"apply",side_effect=RuntimeError("interrupted")):
            with self.assertRaises(RuntimeError):self.save("x")
        self.assertEqual(b"a\r\nb\r\n",self.file.read_bytes())
        with patch.object(edits,"completed",side_effect=RuntimeError("interrupted after write")):
            with self.assertRaises(RuntimeError):self.lib.edit_apply(self.key,self.chat,self.intent)
        self.assertEqual(b"x",self.file.read_bytes())
        with patch.object(edits,"write_checked",side_effect=AssertionError("second write")):
            self.assertEqual("done",self.lib.edit_apply(self.key,self.chat,self.intent)["status"])

    def test_recovery_rejects_other_bytes_and_keeps_both_saved_versions(self):
        import local_file_changes as edits
        with patch.object(edits.Editor,"apply",side_effect=RuntimeError):
            with self.assertRaises(RuntimeError):self.save("after")
        self.file.write_bytes(b"third party")
        with self.assertRaises(Busy):self.lib.edit_apply(self.key,self.chat,self.intent)
        self.assertEqual(b"third party",self.file.read_bytes())
        self.assertEqual("a\r\nb\r\n",self.version(self.intent,"before")["text"])

    def test_corrupt_snapshot_cannot_be_shown_as_a_valid_diff(self):
        self.save("new")
        with self.lib.selected(self.key) as (project,_,_),project.transaction(write=True) as db:
            db.execute("UPDATE session_file_changes SET after=? WHERE id=?",(b"corrupt",self.intent))
        for side in ("diff","after"):
            with self.subTest(side=side),self.assertRaises(Busy):self.version(self.intent,side)

    def test_failed_write_restores_original_and_pending_save_can_resume(self):
        import local_file_changes as edits
        original=edits.write_bytes
        def broken(fd,data):
            if data==b"new":
                original(fd,b"n")
                raise OSError("interrupted write")
            original(fd,data)
        with patch.object(edits,"write_bytes",side_effect=broken):
            with self.assertRaises(OSError):self.save("new")
        self.assertEqual(b"a\r\nb\r\n",self.file.read_bytes())
        self.assertEqual("done",self.lib.edit_apply(self.key,self.chat,self.intent)["status"])
        self.assertEqual(b"new",self.file.read_bytes())

    def test_different_file_identity_even_at_same_path_and_same_bytes(self):
        import local_file_changes as edits
        with patch.object(edits.Editor,"apply",side_effect=RuntimeError):
            with self.assertRaises(RuntimeError):self.save("new")
        self.file.rename(self.root/"original")
        self.file.write_bytes(b"a\r\nb\r\n")
        with self.assertRaises(Busy):self.lib.edit_apply(self.key,self.chat,self.intent)

    def test_invalid_side_identifier_and_stale_digest(self):
        for identity in ("", "../x"):
            with self.assertRaises(ValueError):self.lib.edit_save(self.key,self.chat,self.item,"x","new",identity)
        with self.assertRaises(Busy):self.lib.edit_save(self.key,self.chat,self.item,"0"*64,"new",self.intent)
        self.save("")
        self.assertEqual(b"",self.file.read_bytes())
        with self.assertRaises(ValueError):self.version(self.intent,"latest")

    def test_read_only_and_revoked_lease_cannot_apply_pending_change(self):
        import local_file_changes as edits
        with self.lib.selected(self.key) as (project,owner,jobs):
            sid="S-1-5-21-100-110-120-1010"
            grant_fixture(project, owner,sid,"editor")
            lease=lease_fixture(project, sid)
            chat=jobs.new_chat(lease)
            editor=edits.Editor((project,lease,jobs),self.lib.member_key,chat)
            import local_members
            item=local_members.listing(project,lease,self.lib.member_key,"")["items"][0]
            base=editor.source(item)["sha"]
            with patch.object(edits.Editor,"apply",side_effect=RuntimeError):
                with self.assertRaises(RuntimeError):editor.save(item,base,"other",self.intent)
            grant_fixture(project, owner,sid,"reader")
            with self.assertRaises(PermissionError):editor.apply(self.intent)
            reader=edits.Editor((project,lease_fixture(project, sid),jobs),self.lib.member_key,chat)
            with self.assertRaises(PermissionError):reader.apply(self.intent)
            with self.assertRaises(KeyError):reader.version(self.intent,"after")
            self.assertEqual(b"a\r\nb\r\n",self.file.read_bytes())
