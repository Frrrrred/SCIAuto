import os
import tempfile
import subprocess
import unittest
from pathlib import Path
from local_backend import Library


class SessionSnapshots(unittest.TestCase):
    def setUp(self):
        self.temp=self.enterContext(tempfile.TemporaryDirectory())
        self.lib=Library(Path(self.temp),[])
        p=self.lib.create("station")
        self.project=p["id"]
        self.folder=Path(p["workdir"])
        self.chat=self.lib.new_chat(self.project)["id"]
        self.git("init","-b","main")
        self.write("counts","one\ntwo\n")
        self.write("notes","raw\n")
        self.git("add","counts","notes")
        self.git("commit","-m","base")

    def git(self,*args):
        env={k:v for k,v in os.environ.items() if not k.startswith("GIT_")}
        env.update(GIT_CONFIG_NOSYSTEM="1",GIT_CONFIG_GLOBAL=os.devnull)
        return subprocess.check_output(["git","-c","user.name=Lab","-c","user.email=lab@example.invalid","-c","core.hooksPath=NUL","-c","core.autocrlf=false",*args],cwd=self.folder,env=env,stderr=subprocess.STDOUT).decode().strip()

    def write(self,path,text):
        (self.folder/path).write_bytes(text.encode())

    def capture(self):
        return self.lib.git_capture(self.project,self.chat)["id"]

    def query(self,right,left="",path=""):
        return self.lib.git_compare(self.project,self.chat,right,left,path)

    def test_round_and_historical_comparison(self):
        self.assertEqual([],self.lib.git_snapshots(self.project,self.chat))
        self.write("counts","one\nthree\n")
        self.write("notes","checked\n")
        a=self.capture()
        self.assertEqual(a,self.capture())
        self.assertCountEqual(["counts","notes"],self.query(a)["paths"])
        self.write("notes","raw\n")
        self.write("counts","four\n")
        b=self.capture()
        self.assertNotEqual(a,b)
        self.assertEqual("checked\n",self.query(b,a,"notes")["before"]["text"])
        self.assertEqual("raw\n",self.query(b,a,"notes")["after"]["text"])
        self.assertEqual(1,self.query(a,"","counts")["diff"]["added"])
        self.assertEqual("four\n",self.query(b,a,"counts")["after"]["text"])
        self.assertEqual([b,a],[s["id"] for s in self.lib.git_snapshots(self.project,self.chat)])
        other=self.lib.new_chat(self.project)["id"]
        with self.assertRaises(KeyError):self.lib.git_compare(self.project,other,a,"","counts")
        with self.assertRaises(ValueError):self.query(a,"",".git/config")

    def test_binary_absent_and_empty(self):
        (self.folder/"instrument.bin").write_bytes(b"\x00\xff")
        (self.folder/"empty").write_bytes(b"")
        (self.folder/"notes").unlink()
        s=self.capture()
        self.assertEqual("binary",self.query(s,"","instrument.bin")["after"]["kind"])
        self.assertEqual("missing",self.query(s,"","empty")["before"]["kind"])
        self.assertEqual("text",self.query(s,"","empty")["after"]["kind"])
        self.assertEqual("missing",self.query(s,"","notes")["after"]["kind"])

    def test_clean_snapshots_across_commits_with_no_edits_in_either_worktree(self):
        before=self.capture()
        self.write("counts","committed\n")
        self.git("add","counts");self.git("commit","-m","change count")
        after=self.capture()
        self.assertEqual(["counts"],self.query(after,before)["paths"])
        details=self.query(after,before,"counts")
        self.assertEqual("one\ntwo\n",details["before"]["text"])
        self.assertEqual("committed\n",details["after"]["text"])

    def test_large_same_length_files_get_different_snapshots(self):
        f=self.folder/"large.bin"
        f.write_bytes(b"A"*65537);first=self.capture()
        f.write_bytes(b"B"*65537);second=self.capture()
        self.assertNotEqual(first,second)
        result=self.query(second,first,"large.bin")
        self.assertIn("64 KiB",result["notice"])
        import hashlib
        self.assertEqual(hashlib.sha256(f.read_bytes()).hexdigest(),result["after"]["sha"])

    def test_revision_tracks_real_objects_and_refuses_other_paths(self):
        base=self.git("rev-parse","HEAD")
        call=lambda oid,path:self.lib.git_commit_version(self.project,self.chat,oid,path)
        self.assertCountEqual(["counts","notes"],call(base,"")["paths"])
        self.assertEqual("missing",call(base,"counts")["before"]["kind"])
        self.write("counts","new\n");self.git("commit","-am","next")
        changed=self.git("rev-parse","HEAD")
        self.assertEqual("one\ntwo\n",call(changed,"counts")["before"]["text"])
        with self.assertRaises(ValueError):call(changed,"notes")
        with self.assertRaises(ValueError):call("HEAD","counts")

    def test_historical_child_project_is_private_after_it_leaves_worktree(self):
        child=self.folder/"nested"
        (child/".sciauto").mkdir(parents=True)
        (child/".sciauto/info").write_bytes(b"child")
        (child/"private.txt").write_bytes(b"sensitive")
        self.git("add","-f","nested")
        self.git("commit","-m","child fixture")
        self.git("rm","-r","nested")
        self.git("commit","-m","leave child")
        for r in (self.git("rev-parse","HEAD"),self.git("rev-parse","HEAD^")):
            data=self.lib.git_commit_version(self.project,self.chat,r,"")
            self.assertNotIn("nested/private.txt",data["paths"])
            with self.assertRaises(ValueError):self.lib.git_commit_version(self.project,self.chat,r,"nested/private.txt")

    def test_capture_rejects_changing_bytes_no_record_written(self):
        from unittest.mock import patch
        import local_git_files as files
        self.write("notes","changed\n")
        with patch.object(files,"working",side_effect=[files.content(b"first"),files.content(b"other")]):
            with self.assertRaisesRegex(ValueError,"文件改变"):self.capture()
        self.assertEqual([],self.lib.git_snapshots(self.project,self.chat))
