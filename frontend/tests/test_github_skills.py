"""Pinned public repository selection through the same Library operations as the desktop."""
from io import BytesIO
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import patch
from zipfile import ZipFile,ZipInfo
import hashlib
from local_backend import Library
from local_skill_package import PackageError

PIN="f5"*20
URL="https://github.com/example/team/tree/"+PIN
MANIFEST=b"---\nname: spectrum\ndescription: passive color guidance\n---\nGuide\n"
def snapshot(rows,comment=PIN):
    data=BytesIO()
    with ZipFile(data,"w") as z:
        z.comment=comment.encode()
        for name,body in rows:z.writestr("team-"+PIN+"/"+name,body)
    return data.getvalue()
ROWS=[("README.md",b"outside"),("skills/x/SKILL.md",MANIFEST),("skills/x/refs/LICENSE.txt",b"sample\r\n"),("skills/xx/SKILL.md",MANIFEST)]

class RepositoryInstall(TestCase):
    def setUp(self):
        self.root=Path(self.enterContext(TemporaryDirectory()))
        self.lib=Library(self.root,[]);self.p=self.lib.create("合成光谱")
        self.key=self.p["id"];self.folder=Path(self.p["workdir"])
    def test_lists_selected_paths_and_persists_exact_bytes(self):
        with patch("local_github_skills.download",return_value=snapshot(ROWS)):
            self.assertEqual(["skills/x","skills/xx"],self.lib.github_list(self.key,URL)["directories"])
            self.assertEqual(["skills/x"],self.lib.github_list(self.key,URL+"/skills/x")["directories"])
            info=self.lib.github_preview(self.key,URL,"skills/x")
            proof=info["origin"];self.assertEqual(("example/team",PIN,"skills/x"),(proof["repository"],proof["commit"],proof["directory"]))
            self.assertEqual(2,info["files"]);self.assertFalse((self.folder/".agents").exists())
            with self.assertRaises(PermissionError):self.lib.github_install(self.key,URL,"skills/xx",info["ticket"])
            self.lib.github_install(self.key,URL,"skills/x",info["ticket"])
            with self.assertRaises(FileExistsError):self.lib.github_install(self.key,URL,"skills/x",info["ticket"])
        lib=Library(self.root,[]);row,=lib.lab_catalog(self.key)["items"]
        details=lib.lab_detail(self.key,row["slug"],row["stamp"]);self.assertEqual(proof,details["origin"])
        files=self.folder/".agents/skills/spectrum"
        self.assertEqual({"SKILL.md":MANIFEST,"refs/LICENSE.txt":b"sample\r\n"},{f.relative_to(files).as_posix():f.read_bytes() for f in files.rglob("*") if f.is_file()})
        for rec in proof["files"]:
            body=(files/rec["path"]).read_bytes()
            self.assertEqual((len(body),hashlib.sha256(body).hexdigest()),(rec["size"],rec["sha256"]))
    def test_t25_alias_scope_and_candidate_permissions(self):
        import local_host_skills as host
        from workbench import skill_router
        from test_skill_install import archive
        from local_skill_updates import uninstall
        def content(slug,rights):
            return ("---\nname: "+slug+"\ncapability: calibration\noutputs: report\nstate: readonly\npermissions: "+rights+"\n"
                    +("aliases: former-scale\n" if slug=="spectrum" else "")+"---\nGuide\n").encode()
        data=archive([("SKILL.md","---\nname: spectrum\nversion: host\n---\nHost guide")])
        host_preview=self.lib.inspect_host_skill(self.key,data)
        self.lib.install_host_skill(self.key,data,host_preview["ticket"])
        rows=[("skills/x/SKILL.md",content("spectrum","read")),("skills/xx/SKILL.md",content("second","write"))]
        with patch("local_github_skills.download",return_value=snapshot(rows)):
            view=self.lib.github_preview(self.key,URL,"skills/x")
            self.assertIn("former-scale",view["aliases"])
            self.lib.github_install(self.key,URL,"skills/x",view["ticket"])
            other=self.lib.github_preview(self.key,URL,"skills/xx")
            candidate=other["mergeCandidates"][0]
            self.assertTrue(candidate["comparisons"]["outputs"])
            self.assertFalse(candidate["comparisons"]["permissions"])
            self.assertFalse((self.folder/".agents/skills/second").exists())
        with self.lib.selected(self.key) as (project,lease,_):
            row,_=host.resolved(self.lib,project,lease,"former-scale")
            self.assertEqual(row["scope"],"project")
            self.assertEqual(skill_router.resolve_skill_markdown(project.path,"former-scale")[0]["slug"],"spectrum")
            (project.path/".agents/skills/spectrum/notes.md").write_text("my notes")
            uninstall(project,lease,"spectrum",PIN)
            row,_=host.resolved(self.lib,project,lease,"spectrum")
            self.assertEqual(row["scope"],"host")
            self.assertEqual((project.path/".agents/skills/spectrum/notes.md").read_text(),"my notes")

    def test_interrupted_skill_directory_switch_recovers_original(self):
        from uuid import uuid4
        import local_members as fs
        from local_skill_updates import recover_swap
        with patch("local_github_skills.download",return_value=snapshot(ROWS)):
            preview=self.lib.github_preview(self.key,URL,"skills/x")
            self.lib.github_install(self.key,URL,"skills/x",preview["ticket"])
        with self.lib.selected(self.key) as (project,lease,_):
            slug="spectrum";backup="skill-previous-"+uuid4().hex
            src=project.path/".agents/skills"/slug
            dst=project.path/".sciauto"/backup
            with fs.scoped(project,".agents/skills/"+slug) as (_,directory,_,_):
                with project.transaction(write=True) as db:
                    db.execute("CREATE TABLE skill_swaps(slug TEXT PRIMARY KEY,old_key TEXT,new_key TEXT,backup TEXT)")
                    db.execute("INSERT INTO skill_swaps VALUES(?,?,?,?)",(slug,directory,"unused",backup))
            src.rename(dst)
            recover_swap(project,lease,slug)
            self.assertEqual((src/"SKILL.md").read_bytes(),MANIFEST)
            recover_swap(project,lease,slug)

    def test_t25_upgrade_conflict_and_preserving_uninstall(self):
        import local_github_skills as gh
        from dataclasses import replace
        with patch.object(gh,"download",return_value=snapshot(ROWS)):
            old=gh.read_selection(URL,"skills/x")
        new_pin="55"*20
        from local_skill_package import from_files
        files=dict(old.files,**{"extra.md":b"new","refs/LICENSE.txt":b"updated"})
        origin=dict(old.origin,commit=new_pin,files=[dict(path=k,sha256=hashlib.sha256(v).hexdigest(),size=len(v)) for k,v in files.items()])
        new=from_files(files,"new",origin)
        with patch.object(gh,"read_selection",return_value=old):
            preview=self.lib.github_preview(self.key,URL,"skills/x")
            self.lib.github_install(self.key,URL,"skills/x",preview["ticket"])
        target=self.folder/".agents/skills/spectrum"
        (target/"local.txt").write_text("user note")
        (target/"refs/LICENSE.txt").write_bytes(b"user edits")
        with patch.object(gh,"read_selection",return_value=new):
            proposal=self.lib.github_preview(self.key,URL,"skills/x")
            self.assertEqual(proposal["conflicts"],["refs/LICENSE.txt"])
            with self.assertRaises(ValueError):self.lib.github_install(self.key,URL,"skills/x",proposal["ticket"])
            self.assertEqual((target/"refs/LICENSE.txt").read_bytes(),b"user edits")
            (target/"refs/LICENSE.txt").write_bytes(old.files["refs/LICENSE.txt"])
            proposal=self.lib.github_preview(self.key,URL,"skills/x")
            self.lib.github_install(self.key,URL,"skills/x",proposal["ticket"])
            self.assertEqual((target/"extra.md").read_bytes(),b"new")
        self.lib.uninstall_project_skill(self.key,"spectrum",new_pin)
        self.assertEqual([p.name for p in target.iterdir()],["local.txt"])

    def test_wrong_commit_or_subdirectory_is_refused_before_write(self):
        for url,folder,rows,comment in [(URL,"skills/no",ROWS,PIN),(URL+"/skills/x","skills/xx",ROWS,PIN),(URL,"skills/x",ROWS,""),(URL,"skills/x",ROWS+[("skills/x/../other",b"bad")],PIN)]:
            with self.subTest(url=url,folder=folder),patch("local_github_skills.download",return_value=snapshot(rows,comment)),self.assertRaises(ValueError):
                self.lib.github_preview(self.key,url,folder)
        self.assertFalse((self.folder/".agents").exists())
    def test_case_root_name_and_exact_file_inventory(self):
        import local_github_skills as gh
        with patch.object(gh,"download",return_value=snapshot(ROWS)):
            reference=URL.replace("example/team","example/TEAM")
            self.assertEqual(["skills/x","skills/xx"],gh.list_skills(reference)["directories"])
            self.assertEqual([],gh.list_skills(URL+"/skills/missing")["directories"])
        for raw in [b"bad zip",snapshot(ROWS).replace(b"team-",b"TEAMX"),snapshot(ROWS,comment="aa"*20)]:
            with patch.object(gh,"download",return_value=raw),self.assertRaises(ValueError):gh.list_skills(URL)
        with patch.object(gh,"ENTRY_LIMIT",len(ROWS)-1),patch.object(gh,"download",return_value=snapshot(ROWS)),self.assertRaises(ValueError):
            gh.list_skills(URL)
        with patch.object(gh,"ENTRY_LIMIT",len(ROWS)),patch.object(gh,"download",return_value=snapshot(ROWS)):
            self.assertEqual(2,len(gh.list_skills(URL)["directories"]))

    def test_transport_size_and_redirect(self):
        import local_github_skills as gh
        from unittest.mock import Mock
        gh.download.cache_clear();self.addCleanup(gh.download.cache_clear)
        transport=Mock()
        with patch.object(gh,"build_opener",return_value=transport),patch.object(gh,"SNAPSHOT_LIMIT",4):
            transport.open.return_value=BytesIO(b"1234")
            self.assertEqual(b"1234",gh.download("example/team",PIN))
            req=transport.open.call_args.args[0]
            self.assertEqual("https://codeload.github.com/example/team/zip/"+PIN,req.full_url)
            transport.open.return_value=BytesIO(b"12345")
            with self.assertRaises(PackageError):gh.download("other/team",PIN)
            transport.open.side_effect=TimeoutError()
            with self.assertRaises(PackageError):gh.download("unavailable/team",PIN)
        with self.assertRaises(PackageError):gh.DirectSnapshot().redirect_request()

    def test_stale_preview_and_failed_publication(self):
        import local_skill_store as store
        original=snapshot(ROWS)
        with patch("local_github_skills.download",return_value=original):
            ticket=self.lib.github_preview(self.key,URL,"skills/x")["ticket"]
            other=self.lib.create("对照工程")["id"]
            with self.assertRaises(PermissionError):self.lib.github_install(other,URL,"skills/x",ticket)
            with patch.object(store,"publish",side_effect=OSError("unavailable")),self.assertRaises(OSError):
                self.lib.github_install(self.key,URL,"skills/x",ticket)
            with self.lib.selected(self.key) as (p,lease,_),p.transaction() as db:
                self.assertEqual([],db.execute("SELECT * FROM skill_origins").fetchall())
        with patch("local_github_skills.download",return_value=snapshot(ROWS+[("skills/x/other.txt",b"x")])),self.assertRaises(PermissionError):
            self.lib.github_install(self.key,URL,"skills/x",ticket)
        self.assertFalse((self.folder/".agents/skills/spectrum").exists())
        self.assertEqual([],list((self.folder/".sciauto").glob("install-*")))

    def test_root_skill_and_selected_member_constraints(self):
        import local_github_skills as gh
        with patch.object(gh,"download",return_value=snapshot([("SKILL.md",MANIFEST)])):
            self.assertEqual([""],gh.list_skills(URL)["directories"])
        with patch.object(gh,"download",return_value=snapshot([("SKILL.md",MANIFEST),("notes/",b"")])):
            self.assertEqual([""],gh.list_skills(URL)["directories"])
            self.assertEqual(["SKILL.md"],list(gh.read_selection(URL,"").files))
        import warnings
        with warnings.catch_warnings():
            warnings.simplefilter("ignore",UserWarning)
            duplicate=snapshot(ROWS+[ROWS[1]])
        with patch.object(gh,"download",return_value=duplicate),self.assertRaises(PackageError):
            gh.read_selection(URL,"skills/x")
        with patch.object(gh,"download",return_value=snapshot(ROWS+[("skills/x/CON.txt",b"bad")])),self.assertRaises(ValueError):
            gh.read_selection(URL,"skills/x")

    def test_preview_identity_uses_canonical_utf8_content(self):
        import local_github_skills as gh
        import json
        with patch.object(gh,"download",return_value=snapshot(ROWS+[("skills/x/颜色.txt",b"rgb")])):
            package=gh.read_selection(URL,"skills/x")
        canonical=json.dumps(dict(reversed(list(package.origin.items()))),ensure_ascii=False,sort_keys=True).encode("utf8")
        self.assertEqual(hashlib.sha256(canonical).hexdigest(),package.digest)

    def test_origin_reservation_and_cleanup_exclude_concurrent_writers(self):
        from contextlib import contextmanager,closing
        from types import SimpleNamespace
        import sqlite3
        import local_skill_origin as origin
        with self.lib.selected(self.key) as (project,lease,_),(self.root/"marker").open("wb") as marker:
            transaction=project.transaction
            @contextmanager
            def competing_writer(**options):
                with transaction(**options) as db,closing(sqlite3.connect(project.db,timeout=0)) as other:
                    with self.assertRaisesRegex(sqlite3.OperationalError,"locked"):other.execute("BEGIN IMMEDIATE")
                    yield db
            with patch.object(project,"transaction",side_effect=competing_writer),origin.prepared(project,lease,marker.fileno(),SimpleNamespace(origin={},slug="sample")):
                pass
            with transaction() as db:self.assertEqual(0,db.execute("SELECT count(*) FROM skill_origins").fetchone()[0])

    def test_repository_requests_accommodate_encoded_subdirectories(self):
        from local_server import request_limit
        import json
        path="/".join(["配"*44]*8)
        url=URL+"/"+__import__("urllib.parse",fromlist=["quote"]).quote(path)
        data={"project":self.key,"url":url,"directory":path,"ticket":"f"*64}
        length=len(json.dumps(data,ensure_ascii=False).encode())
        self.assertGreater(length,2048)
        self.assertLessEqual(length,request_limit(data.keys()))
        for keys,expected in (({"project","item"},8192),({"project","input"},65536),({"project"},2048)):
            self.assertEqual(expected,request_limit(keys))

    def test_only_fixed_public_github_urls(self):
        for url in [URL.replace(PIN,"main"),URL.replace("github.com","github.example"),URL+"?x",URL.replace("https://","http://"),URL.replace("github.com","name@github.com")]:
            with self.subTest(url=url),patch("local_github_skills.download") as download,self.assertRaises(PackageError):
                self.lib.github_list(self.key,url)
            download.assert_not_called()
