import json
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import patch

from local_backend import Library
from workbench import manuscript_driver as driver
from workbench.project import Busy


class CleanManuscript(TestCase):
    def setUp(self):
        self.lib = Library(Path(self.enterContext(TemporaryDirectory())), [])
        project = self.lib.create("清理")
        self.scope = project["id"], self.lib.new_chat(project["id"])["id"]
        self.lib.save_draft(*self.scope, "tex", 0, "station")
        self.output = {"ok": True, "pdf": "PDF", "sync": "map", "engine": "test",
                       "sandbox": {"container": "build-a", "image": "image-id"},
                       "workspace": {"initialFiles": 0, "outputs": ["main.aux"]}}

    def clean(self):
        return self.lib.clean_draft(*self.scope, "tex", 1)

    def state(self):
        return self.lib.research_desk(*self.scope, "tex")

    def test_clean_rebuild_seals_each_attempt_without_creating_a_source_revision(self):
        with patch("local_research.engine", return_value=self.output) as build:
            self.clean()
            self.clean()
            self.assertTrue(build.call_args.args[1]["clean"])
        state = self.state()
        self.assertEqual([1], state["versions"])
        self.assertEqual(2,len(state["cleanRuns"]))
        last,first = state["cleanRuns"]
        self.assertGreater(last["id"],first["id"])
        self.assertEqual((1,True,"build-a"),(last["rev"],last["ok"],last["sandbox"]["container"]))
        self.assertNotIn("pdf",last)
        self.assertNotIn("sync",last)
        with patch("local_research.engine",return_value=self.output) as regular:
            self.lib.compile_draft(*self.scope,"tex",1)
            self.assertFalse(regular.call_args.args[1].get("clean",False))
        self.assertEqual(state["cleanRuns"],self.state()["cleanRuns"])

    def test_failed_clean_keeps_pdf_and_records_failure(self):
        with patch("local_research.engine",return_value=self.output):
            self.lib.compile_draft(*self.scope,"tex",1)
        with patch("local_research.engine",return_value={"ok":False,"error":{"line":3,"message":"test failure"}}):
            self.assertFalse(self.clean()["ok"])
        self.assertEqual("PDF",self.lib.saved_build(*self.scope,"tex",1)["pdf"])
        self.assertEqual("test failure",self.state()["cleanRuns"][0]["error"]["message"])

    def test_wrong_format_and_active_attempt_are_rejected(self):
        with self.assertRaises(ValueError):
            self.lib.clean_draft(*self.scope,"typ",1)
        def regular_engine(*unused):
            with self.assertRaises(Busy):
                self.clean()
            return self.output
        with patch("local_research.engine",side_effect=regular_engine):
            self.lib.compile_draft(*self.scope,"tex",1)
        self.assertEqual([],self.state()["cleanRuns"])

    def test_workdir_must_be_empty_before_writing_sources(self):
        with TemporaryDirectory() as tmp,patch.object(driver,"WORK",Path(tmp)):
            original=Path(tmp)/"main.aux"
            original.write_bytes(b"preserve me")
            with self.assertRaisesRegex(ValueError,"临时目录"):
                driver.compile_source({"kind":"tex","clean":True,"source":"test"})
            self.assertEqual(b"preserve me",original.read_bytes())
            self.assertEqual([original],list(Path(tmp).iterdir()))

    def test_empty_workspace_records_only_generated_files(self):
        with TemporaryDirectory() as tmp,patch.object(driver,"WORK",Path(tmp)):
            def latex(entry,names):
                self.assertEqual(("paper.tex",{"paper.tex","main.pdf"}),(entry,names))
                self.assertEqual("source", (driver.WORK/entry).read_text())
                (driver.WORK/"main.aux").write_bytes(b"generated")
                return {"ok":True}
            with patch.object(driver,"latex",side_effect=latex):
                result=driver.compile_source({"kind":"tex","clean":True,"source":"source",
                    "package":{"entry":"paper.tex","files":{"main.pdf":"b3JpZ2luYWw="}}})
            self.assertEqual({"initialFiles":0,"outputs":["main.aux"]},result["workspace"])
            self.assertEqual(b"original",(driver.WORK/"main.pdf").read_bytes())

    def test_clean_driver_rejects_non_latex_in_empty_workdir(self):
        with TemporaryDirectory() as tmp,patch.object(driver,"WORK",Path(tmp)),self.assertRaisesRegex(ValueError,"LaTeX"):
            driver.compile_source({"kind":"typ","clean":True,"source":"text"})
