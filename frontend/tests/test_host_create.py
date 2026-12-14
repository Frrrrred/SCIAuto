import hashlib
from pathlib import Path
import tempfile
import unittest
from concurrent.futures import ThreadPoolExecutor
from unittest.mock import patch
from local_backend import Library
from workbench.project import Busy


class CreateMemberTests(unittest.TestCase):
    def setUp(self):
        self.lib=Library(Path(self.enterContext(tempfile.TemporaryDirectory())),[])
        item=self.lib.create("synthetic")
        self.key=item["id"];self.path=Path(item["workdir"]);self.parent=self.folder("")

    def folder(self,path):
        return self.lib.members(self.key,path)["folder"]

    def create(self,folder,name,kind="file",content=""):
        return self.lib.create_member(self.key,folder,name,kind,content)

    def test_publish_text_empty_files_and_same_leaf_in_different_parents(self):
        for site,body in [("north","α\nμm"),("south","")]:
            self.create(self.parent,site,"directory")
            result=self.create(self.folder(site),"obs.txt",content=body)
            self.assertEqual(body.encode(),(self.path/site/"obs.txt").read_bytes())
            self.assertEqual(len(body.encode()),result["size"])
        self.assertTrue(self.lib.members(self.key,"south")["items"][0]["ticket"])

    def test_collisions_do_not_replace_original_objects(self):
        self.create(self.parent,"kept",content="original")
        self.create(self.parent,"folder","directory")
        for name in ("KEPT","folder"):
            for kind in ("file","directory"):
                with self.subTest(name=name,kind=kind),self.assertRaises(FileExistsError):
                    self.create(self.parent,name,kind)
        self.assertEqual(b"original",(self.path/"kept").read_bytes())
        self.assertEqual([],list((self.path/"folder").iterdir()))

    def test_stale_parent_or_foreign_ticket(self):
        self.create(self.parent,"target","directory")
        prior=self.folder("target")
        (self.path/"target").rename(self.path/"retained")
        (self.path/"target").mkdir()
        with self.assertRaisesRegex(Busy,"重新选择目录"):self.create(prior,"wrong.txt")
        self.assertFalse((self.path/"target/wrong.txt").exists())
        other=self.lib.create("independent")
        foreign=self.lib.members(other["id"],"")["folder"]
        with self.assertRaises(Busy):self.create(foreign,"wrong.txt","directory")
        with self.assertRaises(ValueError):self.create(self.parent,"x","directory","ignored")

    def test_invalid_leaf_and_ordinary_file_as_parent(self):
        for bad in ("","a/b","..",".SCIAuto","NUL","x."):
            with self.subTest(bad=bad),self.assertRaises(ValueError):self.create(self.parent,bad)
        with self.assertRaises(ValueError):self.create(self.parent,"x","link")
        with self.assertRaises(ValueError):self.create(self.parent,"x","file",None)
        self.create(self.parent,"ordinary")
        row=self.lib.members(self.key,"")["items"][0]
        with self.assertRaises(ValueError):self.create(row,"child")

    def test_concurrent_creation_has_one_winner(self):
        def publish(body):
            try:self.create(self.parent,"winner.txt",content=body);return body
            except FileExistsError:return None
        with ThreadPoolExecutor(2) as pool:results=list(pool.map(publish,["first","second"]))
        self.assertEqual(1,results.count(None));self.assertIn((self.path/"winner.txt").read_text(),results)
