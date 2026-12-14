import json
import os
from pathlib import Path
import subprocess
from tempfile import TemporaryDirectory
from unittest import TestCase

from local_backend import Library


class GitView(TestCase):
    def setUp(self):
        self.tmp=Path(self.enterContext(TemporaryDirectory()))
        self.lib=Library(self.tmp/"library",[])
        project=self.lib.create("站点")
        self.key=project["id"]
        self.root=Path(project["workdir"])

    def git(self,*args):
        env={k:v for k,v in os.environ.items() if not k.startswith("GIT_")}
        env.update(GIT_CONFIG_NOSYSTEM="1",GIT_CONFIG_GLOBAL=os.devnull)
        return subprocess.check_output(["git","-c","user.name=Lab","-c","user.email=lab@example.invalid",
                    "-c","core.hooksPath=NUL","-c","core.autocrlf=false",*args],cwd=self.root,env=env)

    def view(self,scope="auto",skip=0,anchor=""):
        return self.lib.git_view(self.key,scope,skip,anchor)

    def test_first_page_process_budget_and_renamed_path(self):
        from unittest.mock import patch
        self.git("init","-b","main")
        (self.root/"before.txt").write_bytes(b"science\n")
        self.git("add","before.txt")
        self.git("commit","-m","initial")
        self.git("mv","before.txt","after.txt")
        with patch("local_git_view.subprocess.run",wraps=subprocess.run) as runs:
            page=self.view()
        self.assertEqual(page["changes"],[{"path":"after.txt","xy":"R ","from":"before.txt"}])
        self.assertEqual(page["head"]["hash"],page["commits"][0]["hash"])
        self.assertLessEqual(runs.call_count,7)

    def test_change_scan_completes_while_history_waits(self):
        from threading import Event
        from unittest.mock import patch
        import local_git_view
        self.git("init","-b","main")
        self.git("commit","--allow-empty","-m","initial")
        (self.root/"sample.csv").write_bytes(b"n,value\n")
        scanned=Event()
        command=local_git_view.command_bytes
        def delayed(root,*args,**kwargs):
            if args[0]=="log":
                self.assertTrue(scanned.wait(8),"status blocked on commit history")
            data=command(root,*args,**kwargs)
            if "--porcelain=v1" in args:
                scanned.set()
            return data
        with patch.object(local_git_view,"command_bytes",delayed):
            page=self.view()
        self.assertEqual(page["changes"],[{"path":"sample.csv","xy":"??","from":None}])
        self.assertEqual(page["commits"][0]["message"],"initial")

    def test_reference_changes_while_reading_invalidate_snapshot(self):
        from unittest.mock import patch
        import local_git_view
        self.git("init","-b","main")
        self.git("commit","--allow-empty","-m","shared")
        self.git("branch","source")
        self.git("branch","--set-upstream-to=source","main")
        read=local_git_view.read_commits
        def switch(*args):
            rows=read(*args)
            self.git(*mutation)
            return rows
        # Direct snapshot allows a concurrent Git writer even where the Windows
        # project handle normally blocks a .git replacement while a view is open.
        for mutation in (("branch","--unset-upstream","main"),("symbolic-ref","HEAD","refs/heads/source"),
                         ("symbolic-ref","HEAD","refs/heads/new"),("symbolic-ref","HEAD","refs/heads/other")):
            with self.subTest(change=mutation),patch.object(local_git_view,"read_commits",switch):
                with self.assertRaisesRegex(ValueError,"刷新"):
                    local_git_view.snapshot(self.root,"auto",0,"")
        self.git("switch","--detach","main")
        self.git("commit","--allow-empty","-m","detached")
        mutation=("switch","--detach","main")
        with patch.object(local_git_view,"read_commits",switch),self.assertRaisesRegex(ValueError,"刷新"):
            local_git_view.snapshot(self.root,"auto",0,"")

    def test_missing_upstream_and_unborn_branch_alongside_existing_refs(self):
        self.git("init","-b","main")
        self.git("commit","--allow-empty","-m","first")
        self.git("branch","source")
        self.git("branch","--set-upstream-to=source","main")
        self.git("branch","-D","source")
        head=self.view()["head"]
        self.assertEqual(head["upstream"],"refs/heads/source")
        self.assertTrue(head["upstreamGone"])
        self.git("symbolic-ref","HEAD","refs/heads/fresh")
        page=self.view("all")
        self.assertEqual(page["head"],{"branch":"fresh","hash":None})
        self.assertEqual([head["hash"]],[r["hash"] for r in page["commits"]])

    def test_missing_repository_and_unborn_branch(self):
        self.assertFalse(self.view()["repo"])
        self.git("init","-b","main")
        s=self.view()
        self.assertEqual({"branch":"main","hash":None},s["head"])
        self.assertEqual(([],[],[]),(s["branches"],s["commits"],s["changes"]))

    def test_snapshot_reads_two_status_columns_and_ordered_commits(self):
        self.git("init","-b","main")
        f=self.root/"站 点.csv";f.write_bytes(b"first\n");self.git("add",f.name);self.git("commit","-m","initial")
        initial=self.git("rev-parse","HEAD").decode().strip()
        self.git("branch","calibration")
        f.write_bytes(b"second\n");self.git("add",f.name);f.write_bytes(b"third\n")
        s=self.view()
        self.assertEqual([(f.name,"MM")],[(c["path"],c["xy"]) for c in s["changes"]])
        self.assertEqual([initial],[c["hash"] for c in s["commits"]])
        self.assertEqual([],s["commits"][0]["parents"])
        self.assertEqual(initial,self.view("refs/heads/calibration")["head"]["hash"])
        self.git("commit","-m","second")
        self.assertEqual([initial],self.view()["commits"][0]["parents"])
        with self.assertRaisesRegex(ValueError,"刷新"):self.view("auto",1,s["anchor"])
        with self.assertRaises(ValueError):self.view("refs/heads/missing")

    def test_linked_or_parent_git_dir_never_supplies_this_project(self):
        self.git("init","-b","main",str(self.tmp))
        self.assertFalse(self.view()["repo"])
        (self.root/".git").write_text("gitdir: "+str(self.tmp/".git"),"utf8")
        with self.assertRaisesRegex(ValueError,"目录"):self.view()

    def test_project_metadata_and_nested_project_paths_are_hidden(self):
        self.git("init","-b","main")
        child=self.root/"nested";(child/".sciauto").mkdir(parents=True)
        (child/"notes.txt").write_text("private","utf8")
        (self.root/".sciauto/sentinel.txt").write_text("control","utf8")
        self.git("add","-f",".sciauto/sentinel.txt","nested/notes.txt")
        self.assertEqual([],self.view()["changes"])

    def test_git_has_no_access_to_the_managed_desktop_input(self):
        from unittest.mock import patch
        from local_git_view import command
        with patch("local_git_view.subprocess.run",return_value=subprocess.CompletedProcess([],0,b"ok",b"")) as child:
            self.assertEqual("ok",command(self.root,"version"))
            self.assertEqual(subprocess.DEVNULL,child.call_args.kwargs["stdin"])

    def test_pagination_bounds_and_file_without_history(self):
        from local_git_view import page_args,selected_tips
        for skip,anchor in ((-1,""),(True,"x"),(1,""),(0,None),(2147483648,"x")):
            with self.subTest(skip=skip),self.assertRaises(ValueError):page_args(skip,anchor)
        page_args(1,"current")
        self.assertEqual([],selected_tips("all",{"hash":None},{}))

    def test_detached_head_and_upstream_status_match_local_refs(self):
        self.git("init","-b","main")
        self.git("commit","--allow-empty","-m","first")
        self.git("branch","calibration")
        self.git("branch","--set-upstream-to=calibration","main")
        self.git("commit","--allow-empty","-m","second")
        first=self.view()
        head=first["head"]
        self.assertEqual(("refs/heads/calibration",1,0),(head["upstream"],head["ahead"],head["behind"]))
        (self.root/"new.dat").write_bytes(b"untracked")
        older=self.view("auto",1,first["anchor"])
        self.assertEqual(older["head"],head)
        self.assertEqual((older["changes"],older["commits"]),([],first["commits"][1:]))
        self.git("switch","--detach","HEAD")
        self.assertEqual({"branch":None,"hash":head["hash"]},self.view()["head"])

    def test_dirty_submodule_is_visible_before_its_commit_pointer_changes(self):
        self.git("init","-b","main")
        module=self.root/"calibration";self.git("init","-b","main",str(module))
        self.git("-C",str(module),"commit","--allow-empty","-m","module root")
        self.git("add","--","calibration");self.git("commit","-m","record calibration")
        self.assertEqual([],self.view()["changes"])
        (module/"measurement.csv").write_bytes(b"site,value\nA,7\n")
        self.assertEqual([("calibration"," M")],[(row["path"],row["xy"]) for row in self.view()["changes"]])

    def test_user_ignore_file_is_honored_without_modifying_the_index(self):
        from unittest.mock import patch
        self.git("init","-b","main")
        home=self.tmp/"profile";home.mkdir()
        patterns=home/"ignore";patterns.write_bytes(b"*.profile-cache\n")
        self.git("config","--file",str(home/".gitconfig"),"core.excludesFile",str(patterns))
        (self.root/"local.profile-cache").write_bytes(b"scratch")
        with patch.dict(os.environ,{"HOME":str(home),"XDG_CONFIG_HOME":str(home/"xdg")}):
            self.assertEqual([],self.view()["changes"])

    def test_absorbed_submodule_accepts_only_its_own_projects_module_store(self):
        from local_git_view import submodule_directory
        folder=self.root/"calibration"
        folder.mkdir()
        module=self.root/".git/modules/calibration";module.mkdir(parents=True)
        marker=folder/".git"
        marker.write_text("gitdir: ../.git/modules/calibration","utf8")
        self.assertEqual(module.resolve(),submodule_directory(self.root,folder))
        marker.write_text("not a gitdir reference","utf8")
        with self.assertRaisesRegex(ValueError,"无效"):submodule_directory(self.root,folder)
        other=self.tmp/"other-storage";other.mkdir()
        marker.write_text("gitdir: "+str(other),"utf8")
        with self.assertRaisesRegex(ValueError,"范围"):submodule_directory(self.root,folder)
