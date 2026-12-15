"""Typeset via a private build, with controlled compiler outputs and no services."""
from base64 import b64decode
from pathlib import Path
from subprocess import CompletedProcess
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import patch

from docker import sandbox_runner as runner

PDF = b"%PDF-1.7\ncurrent edition\n%%EOF\n"


class TypesetDelivery(TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(TemporaryDirectory())).resolve()
        (self.root/"sample.tex").write_text(r"\cite{abc}\bibliography{references}")
        (self.root/"sample.typ").write_text("Hello")
        (self.root/"references.bib").write_text("@book{abc, title={A}}")
        self.previous = self.root/"sample.pdf"
        self.previous.write_bytes(b"%PDF-1.7\nprevious edition\n%%EOF\n")
        self.old = self.previous.read_bytes()
        self.enterContext(patch.object(runner,"_ensure_tmp_cache_dir"))
        self.enterContext(patch.object(runner,"_resolve_sandbox_exec_identity",return_value=None))
        self.binaries={"typst","xelatex","bibtex","biber"}
        self.enterContext(patch.object(runner.shutil,"which",side_effect=lambda name:name if name in self.binaries else None))

    def compile(self,child,kind="tex"):
        with patch.object(runner,"_run_child_subprocess",side_effect=child):
            return runner._run_typeset(self.root, "sample."+kind, "typeset_"+kind, 90,"typesetter")

    def test_zero_exit_never_reuses_a_previous_pdf(self):
        for kind in ("tex","typ"):
            with self.subTest(kind=kind):
                result=self.compile(lambda cmd,**kw:CompletedProcess(cmd,0,b"",b""),kind)
                self.assertFalse(result["ok"])
                self.assertNotEqual(result["exitCode"],0)
                self.assertFalse(result["pdfBase64"])
                self.assertEqual(self.previous.read_bytes(),self.old)

    def test_truncated_or_malformed_pdf_is_rejected(self):
        for raw in (b"%PDF-1.7\npartial", b"not pdf\n%%EOF"):
            def child(cmd,**kwargs):
                Path(cmd[-1]).write_bytes(raw)
                return CompletedProcess(cmd,0,b"",b"")
            result=self.compile(child,"typ")
            self.assertFalse(result["ok"])
            self.assertFalse(result["pdfBase64"])

    def test_typst_uses_an_isolated_output_before_publication(self):
        def child(cmd,**kwargs):
            Path(cmd[-1]).write_bytes(PDF)
            return CompletedProcess(cmd,0,b"",b"")
        result=self.compile(child,"typ")
        self.assertTrue(result["ok"])
        self.assertEqual(b64decode(result["pdfBase64"]),PDF)
        self.assertEqual(self.previous.read_bytes(),self.old)

    def tex(self,backend,*,problem=b""):
        steps=[]
        def child(cmd,*,cwd,env,timeout_sec):
            steps.append(cmd[0])
            if cmd[0]=="xelatex":
                directory=Path(cmd[cmd.index("-output-directory")+1])
                stem=next((arg.split("=",1)[1] for arg in cmd if arg.startswith("-jobname=")),"sample")
                if backend=="biber":
                    (directory/(stem+".bcf")).write_bytes(b"biblatex")
                else:
                    (directory/(stem+".aux")).write_bytes(b"\\bibdata{references}")
                (directory/(stem+".pdf")).write_bytes(PDF)
                return CompletedProcess(cmd,0,problem,b"")
            (cwd/(cmd[-1]+".bbl")).write_bytes(b"\\bibitem{abc} A")
            return CompletedProcess(cmd,0,b"",b"")
        result=self.compile(child)
        return result,steps

    def test_xelatex_only_repeats_plain_documents_on_requested_rerun(self):
        for hint,passes in ((b"",1),(b"LaTeX Warning: Rerun to get cross-references right.",2)):
            def child(cmd,**kwargs):
                out=Path(cmd[cmd.index("-output-directory")+1])
                job=next(arg.split("=",1)[1] for arg in cmd if arg.startswith("-jobname="))
                (out/(job+".pdf")).write_bytes(PDF)
                return CompletedProcess(cmd,0,hint,b"")
            result=self.compile(child)
            self.assertTrue(result["ok"])
            self.assertEqual(result["steps"],["xelatex"]*passes)

    def test_both_bibliography_backends_run_before_final_passes(self):
        for backend in ("biber","bibtex"):
            with self.subTest(backend=backend):
                result,steps=self.tex(backend)
                self.assertEqual(steps,["xelatex",backend,"xelatex","xelatex"])
                self.assertTrue(result["ok"],result)
                self.assertEqual(b64decode(result["pdfBase64"]),PDF)
                self.assertEqual(self.previous.read_bytes(),self.old)

    def test_missing_dependency_or_undefined_citation_preserves_previous_pdf(self):
        self.binaries.remove("biber")
        (self.root/"sample.bbl").write_bytes(b"old")
        for result,_ in (self.tex("biber"), self.tex("bibtex",problem=b"LaTeX Warning: There were undefined references.")):
            self.assertFalse(result["ok"])
            self.assertFalse(result["pdfBase64"])
        self.assertEqual(self.previous.read_bytes(),self.old)
        self.assertEqual((self.root/"sample.bbl").read_bytes(),b"old")
