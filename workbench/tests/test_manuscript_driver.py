import unittest
from workbench.manuscript_driver import diagnostic,position


class ManuscriptPositions(unittest.TestCase):
    def test_inverse_uses_line_and_file_from_same_record(self):
        output="Input:/tmp/sciauto/main.tex\nLine:8\nInput:/tex/other.tex\nLine:77\n"
        self.assertEqual({"Line":8},position(output,("Line",)))
        with self.assertRaises(ValueError):position("Input:other.tex\nLine:77",("Line",))

    def test_only_tex_compilation_uses_hyperref_image(self):
        from workbench.research_engine import image_for, COMPILER, TEX_LINKS, OCR
        self.assertEqual(TEX_LINKS,image_for("compile",{"kind":"tex"}))
        self.assertEqual(COMPILER,image_for("compile",{"kind":"typ"}))
        self.assertEqual(COMPILER,image_for("sync",{"kind":"tex"}))
        self.assertEqual(OCR,image_for("blocks",{}))

    def test_final_tex_log_rejects_missing_and_duplicate_labels(self):
        from types import SimpleNamespace
        from unittest.mock import patch
        from workbench.manuscript_driver import latex
        for msg in ["Reference `fig:x' on page 1 undefined on input line 3.","Label `fig:x' multiply defined."]:
            warn="LaTeX Warning: "+msg
            with self.subTest(msg=msg),patch("workbench.manuscript_driver.call",return_value=SimpleNamespace(returncode=0,stdout=warn)),patch("workbench.manuscript_driver.latex_steps",return_value=[["xelatex"]]):
                result=latex("main.tex",{"main.tex"})
            self.assertFalse(result["ok"])
            self.assertEqual(warn,result["error"]["message"])

    def test_forward_selection_and_plain_diagnostic(self):
        output="Page:2\nx:10\ny:20\nW:4\nH:3\nPage:4\nx:8\ny:7\nW:1\nH:2\n"
        self.assertEqual(2,position(output,("Page","x","y","W","H"))["Page"])
        self.assertEqual(5,diagnostic("./main.tex:5: Undefined control sequence.\n")["line"])
        self.assertIsNone(diagnostic("no source line")["line"])

    def test_diagnostic_and_inverse_preserve_nested_file(self):
        names={"main.tex","a/part.tex","b/part.tex"}
        problem=diagnostic("./b/part.tex:4: Undefined control sequence.\n",names)
        self.assertEqual(("b/part.tex",4),(problem["file"],problem["line"]))
        self.assertEqual({"file":"a/part.tex","Line":3},position("Input:/tmp/sciauto/a/part.tex\nLine:3",("Line",),names))

    def test_package_materializes_binary_and_bibliography_passes(self):
        from pathlib import Path
        from tempfile import TemporaryDirectory
        from unittest.mock import patch
        from workbench.manuscript_driver import write_manuscript,latex_steps
        with TemporaryDirectory() as folder,patch("workbench.manuscript_driver.WORK",Path(folder)):
            entry,names=write_manuscript({"kind":"tex","source":"root","package":{"entry":"book.tex","files":{"a/part.tex":"part","a/plot.png":"AQI="}}})
            self.assertEqual(("book.tex",{"book.tex","a/part.tex","a/plot.png"}),(entry,names))
            self.assertEqual(b"\x01\x02",(Path(folder)/"a/plot.png").read_bytes())
            self.assertEqual("part",(Path(folder)/"a/part.tex").read_text("utf8"))
            self.assertEqual([["x"],["x"]],list(latex_steps(["x"])))
            (Path(folder)/"main.aux").write_text(r"\bibdata{refs/catalog}")
            self.assertEqual([["x"],["bibtex","main"],["x"],["x"]],list(latex_steps(["x"])))

    def test_synctex_queries_real_file_names_and_maps_matching_record(self):
        from pathlib import Path
        from tempfile import TemporaryDirectory
        from types import SimpleNamespace
        from unittest.mock import patch
        from workbench.manuscript_driver import synctex
        package={"entry":"book.tex","files":{"child/part.tex":"data"}}
        args=dict(pdf="YQ==",sync="Yg==",source="root",package=package,file="child/part.tex")
        with TemporaryDirectory() as folder,patch("workbench.manuscript_driver.WORK",Path(folder)):
            result=SimpleNamespace(stdout="Page:1\nx:0\ny:2\nW:3\nH:4")
            with patch("workbench.manuscript_driver.call",return_value=result) as call:
                self.assertEqual(1,synctex(args|{"point":2})["Page"])
                self.assertIn("child/part.tex",call.call_args.args[0][3])
                result.stdout="Input:child/part.tex\nLine:2"
                self.assertEqual({"Line":2,"file":"child/part.tex"},synctex(args|{"point":[1,2,3]}))

    def test_bibliography_error_location_and_missing_citation(self):
        from types import SimpleNamespace
        from unittest.mock import patch
        from workbench.manuscript_driver import latex
        names={"main.tex","refs/catalog.bib","chap/part.tex"}
        error=diagnostic('I was expecting an "="---line 3 of file refs/catalog.bib\n',names)
        self.assertEqual(("refs/catalog.bib",3),(error["file"],error["line"]))
        self.assertEqual("chap/part.tex",diagnostic("./chap/./part.tex:3: Failure\n",names)["file"])
        missing=SimpleNamespace(returncode=0,stdout="LaTeX Warning: Citation 'absent' on page 1 undefined on input line 7.")
        with patch("workbench.manuscript_driver.call",return_value=missing),patch("workbench.manuscript_driver.latex_steps",return_value=[["xelatex"]]):
            result=latex("main.tex",names)
        self.assertFalse(result["ok"])
        self.assertIn("absent",result["error"]["message"])
