"""Verify host package lifecycle and project-local resolution across two projects."""
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase
from test_skill_install import archive
from local_backend import Library

def bundle(tag):
    data=f"---\nname: calibration\nversion: {tag}\n---\n{tag}\n"
    return archive([("SKILL.md",data),("refs/gain.txt",tag)])

class HostSkillTests(TestCase):
    def setUp(self):
        self.lib=Library(Path(self.enterContext(TemporaryDirectory())),[])
        self.a,self.b=[self.lib.create(name)["id"] for name in ("east","west")]

    def publish(self,key,tag):
        data=bundle(tag)
        preview=self.lib.inspect_host_skill(key,data)
        return self.lib.install_host_skill(key,data,preview["ticket"])

    def current(self,key):
        return self.lib.draft_skills(key)["items"][0]

    def test_update_override_and_uninstall(self):
        self.publish(self.a,"one")
        for key in (self.a,self.b):
            row=self.current(key)
            self.assertEqual(("host","one"),(row["scope"],row["version"]))
            detail=self.lib.lab_detail(key,row["slug"],row["stamp"])
            file=next(item for item in detail["files"] if item["name"]=="gain.txt")
            self.assertEqual("one",self.lib.lab_file(key,row["slug"],row["stamp"],file)["text"])
        data=bundle("custom");preview=self.lib.inspect_skill(self.a,data)
        self.lib.install_skill(self.a,data,preview["ticket"])
        first=self.current(self.b);self.publish(self.a,"two")
        with self.assertRaises(PermissionError):self.lib.lab_detail(self.b,"calibration",first["stamp"])
        self.assertEqual(("custom","two"),(self.current(self.a)["version"],self.current(self.b)["version"]))
        item=self.lib.lab_catalog(self.a)["hostSkills"][0]
        self.lib.remove_host_skill(self.a,item["slug"],item["revision"])
        self.assertEqual([],self.lib.draft_skills(self.b)["items"])
        self.assertEqual("project",self.current(self.a)["scope"])

    def test_missing_manifest_and_disabled_override_do_not_expose_host(self):
        self.publish(self.a,"host")
        data=archive([("SKILL.md","---\nname: calibration\nscope: team\n---\nteam-only")])
        self.lib.install_skill(self.a,data,self.lib.inspect_skill(self.a,data)["ticket"])
        self.assertEqual([],self.lib.draft_skills(self.a)["items"])
        self.assertEqual([],self.lib.lab_catalog(self.a)["items"])
        with self.lib.selected(self.a) as (project,lease,_):
            import local_home
            text="@[skill:calibration|calibration]"
            files=[dict(skill="calibration",stamp="retired")]
            with self.assertRaises(PermissionError):
                local_home.prepare_turn(project,lease,self.lib.member_key,text,None,files,library=self.lib)
            (project.path/".agents/skills/calibration/SKILL.md").unlink()
        self.assertEqual([],self.lib.draft_skills(self.a)["items"])
        self.assertEqual("host",self.current(self.b)["scope"])

    def test_source_history_is_bound_to_job_and_follows_forks(self):
        import sqlite3
        from workbench import skill_sources
        from contextlib import closing
        with closing(sqlite3.connect(":memory:")) as db:
            db.execute("CREATE TABLE chats(id TEXT PRIMARY KEY,actor TEXT)")
            db.execute("INSERT INTO chats VALUES('east','me'),('west','me'),('branch','me')")
            db.execute("CREATE TABLE jobs(id TEXT PRIMARY KEY,chat TEXT,actor TEXT)")
            db.execute("INSERT INTO jobs VALUES('one','east','me'),('two','west','me')")
            msg=[dict(role="user",turn="one"),dict(role="assistant",turn="one"),dict(role="assistant",turn="two")]
            skill_sources.decorate(db,"east",msg)
            source=[dict(slug="calibration",scope="host",version="one",source="a"*64)]
            skill_sources.record(db,"one",source);skill_sources.record(db,"two",[])
            db.execute("CREATE TABLE fork_jobs(job TEXT,branch TEXT)")
            db.execute("INSERT INTO fork_jobs VALUES('one','branch')")
            skill_sources.decorate(db,"branch",msg)
            self.assertEqual(source,msg[1]["skillSources"])
            self.assertNotIn("skillSources",msg[0]);self.assertNotIn("skillSources",msg[2])

    def test_tickets_bind_scope_project_and_host_revision(self):
        data=bundle("one");ticket=self.lib.inspect_host_skill(self.a,data)["ticket"]
        for key,api in [(self.b,self.lib.install_host_skill),(self.a,self.lib.install_skill)]:
            with self.assertRaises(PermissionError):api(key,data,ticket)
        self.lib.install_host_skill(self.a,data,ticket)
        with self.assertRaises(PermissionError):self.lib.install_host_skill(self.a,data,ticket)
        self.assertTrue(self.lib.inspect_host_skill(self.b,data)["replaces"])
        self.lib.remove_host_skill(self.b,"calibration",1)
        self.assertFalse(self.lib.inspect_host_skill(self.b,data)["replaces"])
        with self.assertRaises(PermissionError):self.lib.install_host_skill(self.a,data,ticket)
        self.publish(self.a,"one")
        with self.assertRaises(PermissionError):self.lib.remove_host_skill(self.a,"calibration",1)
