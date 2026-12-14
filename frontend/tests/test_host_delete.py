import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch
from contextlib import contextmanager

from local_backend import Library
import local_members as members
from workbench.project import Busy
from workbench.tests.lease_fixtures import expire_fixture, grant_fixture, lease_fixture


class HostDelete(unittest.TestCase):
    def setUp(self):
        root=Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.lib=Library(root,[])
        project=self.lib.create("delete");self.key=project["id"];self.root=Path(project["workdir"])
        (self.root/"data").mkdir();self.file=self.root/"data"/"counts.txt";self.file.write_bytes(b"12\r\n")
        self.folder=self.lib.members(self.key,"data")["folder"]
        self.item=self.lib.members(self.key,"data")["items"][0]

    def remove(self,item=None):
        return self.lib.delete_member(self.key,self.item if item is None else item)

    def test_file_archive_replay_and_same_name_replacement(self):
        original=self.file.stat().st_ino;result=self.remove()
        archived=self.root/".sciauto"/result["receipt"]
        manifest=json.loads((archived/"origin.json").read_bytes())
        self.assertEqual({"project":self.key,"path":"data/counts.txt","directory":False},manifest)
        self.assertEqual(original,(archived/"member").stat().st_ino)
        self.assertEqual(b"12\r\n",(archived/"member").read_bytes())
        self.assertFalse(self.file.exists())
        self.file.write_bytes(b"12\r\n")
        with self.assertRaises(Busy):self.remove()
        with self.assertRaises(PermissionError):self.lib.host_preview(self.key,self.item)
        self.assertEqual([archived],list(archived.parent.glob("deleted-*")))
        self.assertEqual(b"12\r\n",self.file.read_bytes())

    def test_nonempty_and_empty_directories_are_recoverable(self):
        (self.root/"data"/"empty").mkdir()
        result=self.remove(self.folder)
        tree=self.root/".sciauto"/result["receipt"]/"member"
        self.assertEqual(b"12\r\n",(tree/"counts.txt").read_bytes());self.assertTrue((tree/"empty").is_dir())
        self.assertFalse((self.root/"data").exists())

    def test_locked_source_unchanged_then_retry(self):
        with self.file.open("rb") as locked:
            with self.assertRaisesRegex(Busy,"使用"):self.remove()
            self.assertEqual(b"12\r\n",locked.read())
        self.assertEqual([],list((self.root/".sciauto").glob("deleted-*")))
        self.remove();self.assertFalse(self.file.exists())

    def test_protected_root_nested_project_and_wrong_project(self):
        with self.assertRaises((Busy,ValueError)):self.remove(self.lib.members(self.key,"")["folder"])
        (self.root/"data"/"nested"/".sciauto").mkdir(parents=True)
        with self.assertRaises(PermissionError):self.remove(self.folder)
        other=self.lib.create("other");otherfile=Path(other["workdir"])/"data";otherfile.mkdir()
        (otherfile/"counts.txt").write_bytes(b"other")
        with self.assertRaises((Busy,PermissionError)):self.lib.delete_member(other["id"],self.item)
        self.assertTrue(self.file.exists());self.assertEqual(b"other",(otherfile/"counts.txt").read_bytes())

    def test_unreadable_stale_grant_cannot_list_preview_or_delete(self):
        sid="S-1-5-21-101-202-303-4070"
        with self.lib.selected(self.key) as (project,owner,jobs):
            grant_fixture(project,owner,sid,"editor")
            lease=lease_fixture(project,sid);ref=members.listing(project,lease,self.lib.member_key,"data")["items"][0]
            @contextmanager
            def selected(_):yield project,lease,jobs
            for role in ("revoked","editor"):
                if role=="revoked":expire_fixture(project,owner,sid)
                else:grant_fixture(project,owner,sid,role)
                with patch.object(self.lib,"selected",selected):
                    for call,args in [(self.lib.delete_member,(ref,)),(self.lib.members,("data",)),(self.lib.host_preview,(ref,))]:
                        with self.assertRaises(PermissionError):call(self.key,*args)
            grant_fixture(project,owner,sid,"reader");lease=lease_fixture(project,sid)
            ref=members.listing(project,lease,self.lib.member_key,"data")["items"][0]
            with patch.object(self.lib,"selected",selected),self.assertRaises(PermissionError):self.lib.delete_member(self.key,ref)
        self.assertEqual(b"12\r\n",self.file.read_bytes())

    def test_explicit_publish_failure_keeps_file_and_cleans_only_unpublished_receipt(self):
        with patch("local_delete.handles.publish",side_effect=PermissionError(13,"publish denied")),self.assertRaises(OSError):
            self.remove()
        self.assertEqual(b"12\r\n",self.file.read_bytes())
        self.assertEqual([],list((self.root/".sciauto").glob("deleted-*")))
