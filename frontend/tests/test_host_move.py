from contextlib import ExitStack
from pathlib import Path
import tempfile
import unittest
from local_backend import Library
import local_members as members
from workbench.project import Busy


class HostMove(unittest.TestCase):
    def setUp(self):
        root=Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.library=Library(root,[])
        first=self.library.create("move")
        self.key=first["id"];self.path=Path(first["workdir"])
        for name in ("src/band/empty","out","alt"):
            (self.path/name).mkdir(parents=True)
        (self.path/"src/file.txt").write_bytes(b"same observation\r\n")
        (self.path/"src/band/curve.bin").write_bytes(bytes(range(256)))

    def ref(self,path):
        if not path:return self.library.members(self.key,"")["folder"]
        parent,_,name=path.rpartition("/")
        return next(x for x in self.library.members(self.key,parent)["items"] if x["name"]==name)

    def move(self,source,folder):
        return self.library.move_member(self.key,self.ref(folder),self.ref(source))

    def test_move_file_and_open_preview_across_two_moves(self):
        old=self.ref("src/file.txt");file_id=(self.path/old["path"]).stat().st_ino
        fresh=self.move(old["path"],"out")
        self.assertEqual("out/file.txt",fresh["path"])
        with self.assertRaises(PermissionError):self.library.host_preview(self.key,old)
        self.assertEqual(fresh,self.library.follow_move(self.key,old,fresh["path"]))
        final=self.move(fresh["path"],"")
        self.assertEqual(file_id,(self.path/final["path"]).stat().st_ino)
        self.assertEqual(final,self.library.follow_move(self.key,old,final["path"]))
        (self.path/"src/file.txt").write_bytes(b"replacement")
        with self.assertRaises(PermissionError):self.library.follow_move(self.key,old,"src/file.txt")

    def test_directory_keeps_descendants_and_open_preview(self):
        old=self.ref("src/band/curve.bin");id_before=(self.path/"src/band").stat().st_ino
        self.move("src/band","out")
        self.assertFalse((self.path/"src/band").exists())
        self.assertEqual(id_before,(self.path/"out/band").stat().st_ino)
        self.assertTrue((self.path/"out/band/empty").is_dir())
        fresh=self.library.follow_move(self.key,old,"out/band/curve.bin")
        self.assertEqual(bytes(range(256)),(self.path/fresh["path"]).read_bytes())

    def test_lock_then_retry_with_same_reference(self):
        old=self.ref("src/file.txt");folder=self.ref("out")
        with (self.path/old["path"]).open("rb") as held:
            with self.assertRaisesRegex(Busy,"正在使用"):self.library.move_member(self.key,folder,old)
            self.assertEqual(b"same observation\r\n",held.read())
        self.assertFalse((self.path/"out/file.txt").exists())
        self.assertEqual("out/file.txt",self.library.move_member(self.key,folder,old)["path"])

    def test_destination_conflict_and_cycle_leave_sources_intact(self):
        (self.path/"out/FILE.TXT").write_bytes(b"keep")
        with self.assertRaises(FileExistsError):self.move("src/file.txt","out")
        self.assertEqual(b"keep",(self.path/"out/FILE.TXT").read_bytes())
        for source,folder in (("src","src/band"),("src","src"),("","out"),("src/file.txt","src"),("src","src/file.txt")):
            with self.assertRaises((ValueError,Busy)):self.move(source,folder)
        self.assertTrue((self.path/"src/band/curve.bin").is_file())

    def test_foreign_or_stale_references_cannot_move(self):
        old=self.ref("src/file.txt");folder=self.ref("out");other=self.library.create("other")
        with self.assertRaises((PermissionError,Busy)):
            self.library.move_member(self.key,self.library.members(other["id"],"")["folder"],old)
        (self.path/"src/file.txt").rename(self.path/"src/keep")
        (self.path/"src/file.txt").write_bytes(b"replaced")
        with self.assertRaises((PermissionError,Busy)):self.library.move_member(self.key,folder,old)
        with self.assertRaises(PermissionError):self.library.follow_move(self.key,old,"src/file.txt")
        self.assertEqual([],list((self.path/"out").iterdir()))

    def test_nested_control_or_unrepresentable_path_refused(self):
        (self.path/"src/band/empty/.sciauto").mkdir()
        with self.assertRaises(PermissionError):self.move("src","out")
        deep=self.path/"alt"
        for _ in range(30):deep=deep/"a";deep.mkdir()
        (self.path/"out/new").mkdir()
        with self.assertRaises((ValueError,Busy)):self.move("out",deep.relative_to(self.path).as_posix())
        self.assertTrue((self.path/"src/band/empty/.sciauto").is_dir())
