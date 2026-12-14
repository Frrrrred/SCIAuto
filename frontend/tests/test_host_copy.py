import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch
from local_backend import Library
from workbench.project import Busy


class HostCopy(unittest.TestCase):
    def setUp(self):
        self.library = Library(Path(self.enterContext(tempfile.TemporaryDirectory())), [])
        project = self.library.create("copy")
        self.root = Path(project["workdir"])
        self.key = project["id"]
        for name in ("source", "source/empty", "source/nested", "dest"):
            (self.root/name).mkdir()
        self.content = bytes(range(256))*1025+b"\x00\xff"
        (self.root/"source/nested/data.bin").write_bytes(self.content)
        (self.root/"source/empty.txt").write_bytes(b"")
        self.intent = None

    def ref(self,path):
        if not path:return self.library.members(self.key,"")["folder"]
        parent,_,name=path.rpartition("/")
        return next(r for r in self.library.members(self.key,parent)["items"] if r["name"]==name)

    def copy(self,src,dest,check=None):
        self.intent = self.library.reserve_copy(self.key)["intent"]
        return self.library.copy_member(self.key,self.ref(dest),self.ref(src),self.intent,connected=check)

    def test_copies_tree_and_binary_independently(self):
        answer=self.copy("source","dest")
        target=self.root/"dest/source"
        self.assertTrue((target/"empty").is_dir())
        self.assertEqual(b"", (target/"empty.txt").read_bytes())
        self.assertEqual(self.content,(target/"nested/data.bin").read_bytes())
        self.assertNotEqual((target/"nested/data.bin").stat().st_ino,(self.root/"source/nested/data.bin").stat().st_ino)
        self.assertEqual("dest/source",answer["path"])
        self.copy("source/nested/data.bin","dest")
        self.assertEqual(self.content,(self.root/"dest/data.bin").read_bytes())

    def test_conflicts_no_overwrite_or_merge(self):
        for name in ("SOURCE","DATA.BIN"):
            (self.root/"dest"/name).write_bytes(b"untouched")
        for name in ("source","source/nested/data.bin"):
            with self.assertRaises(FileExistsError):self.copy(name,"dest")
        self.assertEqual([b"untouched"]*2,[p.read_bytes() for p in (self.root/"dest").iterdir()])
        (self.root/"dest/empty.txt").mkdir()
        with self.assertRaises(FileExistsError):self.copy("source/empty.txt","dest")
        self.assertEqual([],list((self.root/"dest/empty.txt").iterdir()))

    def test_rejects_root_descendant_stale_and_foreign_references(self):
        for src,dest in [("","dest"),("source","source"),("source","source/nested"),("source","source/empty.txt")]:
            with self.assertRaises((ValueError,Busy)):self.copy(src,dest)
        old=self.ref("source/nested/data.bin")
        (self.root/old["path"]).write_bytes(b"changed")
        with self.assertRaises(PermissionError):self.library.copy_member(self.key,self.ref("dest"),old,self.library.reserve_copy(self.key)["intent"])
        other=self.library.create("other")
        with self.assertRaises(PermissionError):
            self.library.copy_member(self.key,self.library.members(other["id"],"")["folder"],self.ref("source"),self.library.reserve_copy(self.key)["intent"])
        self.assertEqual([],list((self.root/"dest").iterdir()))

    def test_cancel_after_staging_bytes(self):
        from local_copy import CopyCancelled
        control=self.root/".sciauto"
        def check():
            if any(p.stat().st_size>0 for p in control.glob("install-*/payload")):
                self.assertTrue(self.library.cancel_copy(self.key,self.intent)["cancelled"])
        with self.assertRaises(CopyCancelled):self.copy("source/nested/data.bin","dest",check)
        self.assertFalse(self.library.cancel_copy(self.key,self.intent)["cancelled"])
        self.assertEqual([],list((self.root/"dest").iterdir()))
        self.assertEqual([],list(control.glob("install-*")))
        self.assertEqual(self.content,(self.root/"source/nested/data.bin").read_bytes())

    def test_protected_child_aborts_whole_copy(self):
        (self.root/"source/nested/.sciauto").mkdir()
        with self.assertRaises(PermissionError):self.copy("source","dest")
        self.assertEqual([],list((self.root/"dest").iterdir()))
        self.assertEqual([],list((self.root/".sciauto").glob("install-*")))

    def test_cancel_before_copy_request_arrives(self):
        intent=self.library.reserve_copy(self.key)["intent"]
        self.assertTrue(self.library.cancel_copy(self.key,intent)["cancelled"])
        with self.assertRaisesRegex(Busy,"复制已取消"):
            self.library.copy_member(self.key,self.ref("dest"),self.ref("source"),intent)
        self.assertEqual([],list((self.root/"dest").iterdir()))
        self.assertFalse(self.library.cancel_copy(self.key,intent)["cancelled"])

    def test_directory_snapshot_changes_never_publish_partial_target(self):
        from local_copy import TreeCopy
        original = TreeCopy.validate
        def replace_after_reading(tree):
            (self.root/"source/nested/data.bin").write_bytes(b"new observation")
            original(tree)
        with patch.object(TreeCopy,"validate",replace_after_reading):
            with self.assertRaisesRegex(Busy,"源文件已改变"):
                self.copy("source","dest")
        def add_after_reading(tree):
            (self.root/"source/later.txt").write_bytes(b"new member")
            original(tree)
        with patch.object(TreeCopy,"validate",add_after_reading):
            with self.assertRaisesRegex(Busy,"源目录已改变"):
                self.copy("source","dest")
        self.assertEqual([],list((self.root/"dest").iterdir()))
        self.assertEqual([],list((self.root/".sciauto").glob("install-*")))

    def test_two_concurrent_copies_publish_once(self):
        from concurrent.futures import ThreadPoolExecutor
        from threading import Barrier
        import local_copy
        gate = Barrier(2)
        original = local_copy.require_free
        def arrive(fd, name):
            original(fd,name)
            gate.wait(timeout=15)
        source = self.ref("source/nested/data.bin")
        target = self.ref("dest")
        def attempt():
            intent = self.library.reserve_copy(self.key)["intent"]
            try:
                self.library.copy_member(self.key,target,source,intent)
            except FileExistsError:
                return "conflict"
            return "copied"
        with patch.object(local_copy,"require_free",arrive), ThreadPoolExecutor(2) as pool:
            results = [pool.submit(attempt) for _ in range(2)]
            self.assertCountEqual(["copied","conflict"],[job.result(timeout=30) for job in results])
        self.assertEqual(self.content,(self.root/"dest/data.bin").read_bytes())
        self.assertEqual([],list((self.root/".sciauto").glob("install-*")))
