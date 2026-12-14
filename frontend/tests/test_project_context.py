from workbench.tests.lease_fixtures import expire_fixture, grant_fixture, lease_fixture
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase
from local_backend import Library
import local_turns


class ProjectContextTests(TestCase):
    def setUp(self):
        self.root=Path(self.enterContext(TemporaryDirectory()))
        self.library=Library(self.root,[])
        self.key=self.library.create("观测")["id"]

    def test_scoped_instructions_are_consumed_and_not_repeated_in_personal_chat(self):
        personal=self.library.personal_id()
        self.library.save_agent_file("absent","中文输出")
        self.library.save_project_instructions(self.key,"absent","保留单位")
        self.assertEqual("保留单位",self.library.project_instructions(self.key)["content"])
        with self.library.selected(self.key) as (_,__,jobs):
            self.assertEqual("中文输出\n\n保留单位",jobs.read_instructions())
        with self.library.selected(personal) as (_,__,jobs):
            self.assertEqual("中文输出",jobs.read_instructions())
        other=self.library.create("另一工程")["id"]
        self.assertFalse(self.library.project_instructions(other)["exists"])

    def test_read_only_instruction_snapshot_and_revocation(self):
        import local_agent_file
        from workbench.project import Project
        self.library.save_project_instructions(self.key,"absent","单位")
        sid="S-1-5-21-1234-555-789-1001"
        with Project.open(self.root/"观测") as project:
            owner=project.enter()
            grant_fixture(project, owner,sid,"reader")
            reader=lease_fixture(project, sid)
            self.assertEqual("单位",local_agent_file.consume(project,reader)["content"])
            with self.assertRaises(PermissionError):
                local_agent_file.write(project,reader,"absent",b"no")
            expire_fixture(project, owner,sid)
            with self.assertRaises(PermissionError):local_agent_file.consume(project,reader)

    def test_skill_snapshot_reaches_wire_context_without_becoming_a_file_chip(self):
        folder=self.root/"观测"/".agents"/"skills"/"spectrum"
        folder.mkdir(parents=True)
        (folder/"SKILL.md").write_text("保留波长单位 nm",encoding="utf8")
        project=self.key
        selected=self.library.draft_skills(project)["items"][0]
        with self.library.selected(project) as (item,lease,_):
            args=item,lease,self.library.member_key,"@[skill:spectrum|光谱]"
            files,text=local_turns.context(*args,[{"skill":"spectrum","stamp":selected["stamp"]}])
            self.assertEqual([],files)
            self.assertIn("保留波长单位 nm",text)
            with self.assertRaises(PermissionError):
                local_turns.context(*args,[])
