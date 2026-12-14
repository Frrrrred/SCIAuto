import tempfile
import unittest
from pathlib import Path
from local_backend import Library
from local_members import ChangedReference, consume
from workbench.project import Busy


class HostRename(unittest.TestCase):
    def setUp(self):
        self.lib=Library(Path(self.enterContext(tempfile.TemporaryDirectory())),[])
        p=self.lib.create("rename");self.key=p["id"];self.path=Path(p["workdir"])
        (self.path/"Data").mkdir();(self.path/"Data/Curve.txt").write_bytes(b"paired\n")
    def parent(self,p):return self.lib.members(self.key,p)["folder"]
    def item(self,p,name):return next(r for r in self.lib.members(self.key,p)["items"] if r["name"]==name)
    def rename(self,p,item,name):return self.lib.rename_member(self.key,self.parent(p),item,name)
    def test_rename_file_then_directory_and_case_spelling(self):
        folder=self.parent("Data");old=self.item("Data","Curve.txt");original=self.path/"Data/Curve.txt"
        ident=original.stat().st_ino;attachment=self.lib.select_member(self.key,old)
        fresh=self.rename("Data",old,"Flux.txt")
        self.assertFalse(original.exists());self.assertEqual("Flux.txt",fresh["name"])
        current=self.rename("Data",fresh,"FLUX.TXT");self.assertEqual("Data/FLUX.TXT",current["path"])
        self.assertEqual(["FLUX.TXT"],[p.name for p in (self.path/"Data").iterdir()])
        with self.assertRaises((ChangedReference,FileNotFoundError)):self.lib.host_preview(self.key,fresh)
        with self.assertRaises((ChangedReference,FileNotFoundError)):
            with self.lib.selected(self.key) as (project,lease,_):consume(project,lease,self.lib.member_key,attachment,False)
        changed=self.rename("",folder,"DATA");self.assertEqual("DATA",changed["path"])
        with self.assertRaises(ChangedReference):self.lib.host_preview(self.key,current)
        with self.assertRaises(ChangedReference):self.lib.members(self.key,"Data")
        renewed=self.item("DATA","FLUX.TXT");self.assertEqual("paired\n",self.lib.host_preview(self.key,renewed)["text"])
        self.assertEqual(ident,(self.path/"DATA/FLUX.TXT").stat().st_ino)

    def test_conflict_cancel_equivalent_and_parent_scope(self):
        old=self.item("Data","Curve.txt");other=self.lib.create("second")
        foreign=self.lib.members(other["id"],"")["folder"]
        with self.assertRaises((Busy,PermissionError,ValueError)):self.lib.rename_member(self.key,foreign,old,"x")
        (self.path/"Data/other").mkdir()
        with self.assertRaises(FileExistsError):self.rename("Data",old,"OTHER")
        self.assertEqual(old["ticket"],self.rename("Data",old,"Curve.txt")["ticket"])
        for name in ("../outside","NUL",".sciauto",""):
            with self.assertRaises(ValueError):self.rename("Data",old,name)
        with self.assertRaises((Busy,ValueError,PermissionError)):self.rename("",old,"other")
        self.assertEqual(b"paired\n",(self.path/"Data/Curve.txt").read_bytes())

    def test_replaced_source_and_registered_subtree(self):
        old=self.item("Data","Curve.txt")
        (self.path/old["path"]).rename(self.path/"Data/keep.txt")
        (self.path/old["path"]).write_text("replacement")
        with self.assertRaises((Busy,PermissionError)):self.rename("Data",old,"wrong.txt")
        self.assertFalse((self.path/"Data/wrong.txt").exists())
        nested=self.path/"Data/nested";nested.mkdir();self.lib.explicit.add(nested)
        with self.assertRaises((Busy,PermissionError)):self.rename("",self.parent("Data"),"Other")

    def test_session_attachment_and_folder_reselection(self):
        from local_home import prepare_turn
        item=self.item("Data","Curve.txt")
        saved=self.lib.select_member(self.key,item)
        folder=self.parent("Data")
        def assemble(directory,file):
            with self.lib.selected(self.key) as (project,lease,_):
                return prepare_turn(project,lease,self.lib.member_key,"compare",directory,[file])
        original,prompt=assemble(folder,saved)
        self.assertEqual([{"name":"Data/Curve.txt","text":"paired\n"}],original)
        self.assertIn("Data/Curve.txt",prompt)
        self.rename("",folder,"DATA")
        with self.assertRaises(ChangedReference):assemble(None,saved)
        renewed=self.lib.select_member(self.key,self.item("DATA","Curve.txt"))
        with self.assertRaises(ChangedReference):assemble(folder,renewed)
        current,prompt=assemble(self.parent("DATA"),renewed)
        self.assertEqual([{"name":"DATA/Curve.txt","text":"paired\n"}],current)
        self.assertIn("DATA/Curve.txt",prompt)
        self.assertEqual("Data/Curve.txt",original[0]["name"])
        with self.assertRaises(PermissionError):assemble(None,renewed|{"stamp":"outdated"})
