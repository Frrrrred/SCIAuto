"""A compiled revision and its directly cited sources must survive a Studio reopen."""
from base64 import b64encode
from hashlib import sha256
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import patch

from local_backend import Library
from workbench import agent_tools, container_rpc, research_engine

PDF = b"%PDF-1.7\nSynthetic\n%%EOF\n"
BIB = "@book{abc,title={Frozen Trial},year={2024}}"


class ManuscriptDelivery(TestCase):
    def setUp(self):
        self.home = Path(self.enterContext(TemporaryDirectory()))
        self.lib = Library(self.home, [])
        project = self.lib.create("Study")
        self.root = Path(project["workdir"])
        self.chat = self.lib.new_chat(project["id"])["id"]
        self.scope = project["id"], self.chat
        self.ctx = agent_tools.ToolContext(self.root,self.chat,"sample")
        self.pdf = self.root/"main.pdf"
        self.pdf.write_bytes(b"previous edition")
        (self.root/"references.bib").write_text(BIB,encoding="utf8")
        (self.root/"unrelated.bib").write_text("private",encoding="utf8")
        self.enterContext(patch.object(container_rpc,"can_use_project_sandbox",return_value=True))
        self.rpc=self.enterContext(patch.object(container_rpc,"try_project_sandbox_exec",
                return_value={"ok":True,"exitCode":0,"steps":["xelatex"],"pdfBase64":b64encode(PDF).decode()}))

    def compile(self,kind="tex",source=r"\cite{abc}\bibliography{references}"):
        (self.root/("main."+kind)).write_bytes(source.encode())
        return agent_tools._tool_compile_manuscript(self.ctx,{"kind":kind})

    def test_agent_revision_reopens_with_frozen_cited_library_only(self):
        for kind,source in (("tex",r"\cite{abc}\bibliography{references}"),
                            ("typ",'Study @abc. #bibliography("references.bib")')):
            result=self.compile(kind,source)
            self.assertTrue(result["ok"],result)
            self.assertEqual(result["sourceSha256"],sha256(source.encode()).hexdigest())
            self.assertEqual(result["pdfSha256"],sha256(PDF).hexdigest())
            self.assertEqual(result["bibliographySha256"],{"references.bib":sha256(BIB.encode()).hexdigest()})
        with self.lib.selected(self.scope[0]) as (project,lease,_), project.transaction(write=True) as db:
            agent_tools.apply_artifacts(db,self.chat,"sample",lease,manuscripts=self.ctx.manuscripts)
        (self.root/"references.bib").write_text("@book{other,title={Different}}")
        reopened=Library(self.home,[])
        for kind in ("tex","typ"):
            desk=reopened.research_desk(*self.scope,kind)
            self.assertEqual(desk["package"]["files"],{"references.bib":BIB})
            self.assertEqual(desk["lastPdf"],1)
            with patch("local_research.engine",return_value={"ok":True,"pdf":b64encode(PDF).decode()}) as replay:
                reopened.compile_draft(*self.scope,kind,1)
                self.assertEqual(replay.call_args.args[1]["package"]["files"],{"references.bib":BIB})

    def test_legacy_sandbox_must_publish_new_matching_bytes(self):
        del self.rpc.return_value["steps"]
        def build(*args,**kwargs):
            self.pdf.write_bytes(PDF)
            return self.rpc.return_value
        self.rpc.side_effect=build
        self.assertTrue(self.compile()["ok"])
        self.rpc.side_effect=None
        stale=self.compile()
        self.assertFalse(stale["ok"])
        self.assertIsNone(stale["pdfPath"])
        self.assertEqual(self.pdf.read_bytes(),PDF)
        self.assertEqual(len(self.ctx.manuscripts),1)

    def test_during_build_edits_never_publish_as_current(self):
        for name in ("references.bib","main.tex","main.pdf"):
            with self.subTest(name=name):
                def build(*args,**kwargs):
                    (self.root/name).write_bytes(b"new edition")
                    return self.rpc.return_value
                self.rpc.side_effect=build
                result=self.compile()
                self.assertFalse(result["ok"])
                self.assertIn("变化",result["error"])
                self.assertIsNone(result["pdfPath"])
                self.assertEqual(self.pdf.read_bytes(),b"new edition" if name=="main.pdf" else b"previous edition")
                self.assertEqual(self.ctx.manuscripts,[])

    def test_uncertain_or_failed_sandbox_never_causes_a_second_build(self):
        with patch.object(research_engine,"run",return_value={"ok":True,"pdf":b64encode(PDF).decode()}) as fallback:
            for reply in [None,{},{"ok":False,"exitCode":1,"stderr":"unknown citation"},
                          {"ok":True,"exitCode":1,"pdfBase64":b64encode(PDF).decode()},
                          {"ok":True,"effectState":"effect_unknown","pdfBase64":b64encode(PDF).decode()}]:
                with self.subTest(reply=reply):
                    self.rpc.return_value=reply
                    result=self.compile()
                    self.assertFalse(result["ok"])
                    self.assertIsNone(result["pdfPath"])
                    self.assertEqual(self.pdf.read_bytes(),b"previous edition")
            fallback.assert_not_called()
