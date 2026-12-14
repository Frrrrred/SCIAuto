import unittest
from pathlib import Path
from tempfile import TemporaryDirectory

import local_bibtex as bib
from local_backend import Library
from workbench.project import Busy


class CitationKeys(unittest.TestCase):
    def test_structural_keys_and_raw_fields(self):
        raw = '''@comment{ @book{trap, title={hidden}} }
@preamble{"preface"}
@string(venue="Site")
@Book(Ab:2, title=venue # " (A) ", note={@article{inner, } and {nested}})
@article{Ab:20, title="nested {quoted} title"}'''
        self.assertEqual(["Ab:2","Ab:20"],list(bib.entries(raw)))
        self.assertEqual([{"key":"Ab:2","path":"r.bib"},{"key":"Ab:20","path":"r.bib"}],bib.index_files({"r.bib":raw}))

    def test_ambiguous_and_invalid_files(self):
        for value in ("@book{,}","@book{no, title={t}",'@misc{a b, x=2}',"@book{a,}@book{A,}"):
            with self.subTest(value=value), self.assertRaises(ValueError):
                bib.index_files({"x.bib":value})
        with self.assertRaisesRegex(ValueError,"r.bib，s.bib"):
            bib.index_files({"r.bib":"@misc{a,}","s.bib":"@misc{A,}"})
        with self.assertRaises(ValueError):
            bib.index_files([])

    def test_bounds(self):
        self.assertEqual([],bib.index_files({str(i):"" for i in range(64)}))
        with self.assertRaises(ValueError):
            bib.index_files({str(i):"" for i in range(65)})
        self.assertEqual([],list(bib.entries("é"*32768)))
        for bad in (None,"é"*32769):
            with self.assertRaises(ValueError):
                list(bib.entries(bad))


class ProjectBibtex(unittest.TestCase):
    def setUp(self):
        self.lib=Library(Path(self.enterContext(TemporaryDirectory())),[])
        self.a=self.lib.create("A")["id"]
        self.one=self.lib.new_chat(self.a)["id"]
        self.two=self.lib.new_chat(self.a)["id"]
        self.raw="@book{north, title={Northern atlas}}"

    def get(self,project,chat):
        return self.lib.research_desk(project,chat,"tex")["bibtex"]

    def save(self,base,raw):
        return self.lib.bib_save(self.a,self.one,base,raw)

    def test_project_scope_and_frozen_draft(self):
        self.assertEqual({"rev":0,"source":""},self.get(self.a,self.one))
        expected=self.save(0,self.raw)
        self.assertEqual(expected,self.get(self.a,self.two))
        self.assertEqual(expected,self.save(1,self.raw))
        self.assertEqual([dict(key="north",path="r.bib")],self.lib.bib_keys(self.a,self.two,{"r.bib":self.raw}))
        other=self.lib.create("B")["id"]
        self.assertEqual(0,self.get(other,self.lib.new_chat(other)["id"])["rev"])
        package=dict(folder="",entry="report.tex",files={"r.bib":self.raw})
        self.lib.save_draft(self.a,self.two,"tex",0,dict(source="draft",package=package))
        self.assertEqual(2,self.save(1,self.raw.replace("north","south"))["rev"])
        self.assertEqual(package,self.lib.research_desk(self.a,self.two,"tex")["package"])
        self.assertNotIn("bibtex",self.lib.research_desk(self.a,self.two,"typ"))

    def test_conflict_and_bad_input_are_atomic(self):
        expected=self.save(0,self.raw)
        for base in (True,0,2):
            with self.assertRaises(Busy):
                self.save(base,"")
        with self.assertRaisesRegex(ValueError,"重复"):
            self.save(1,self.raw+self.raw)
        self.assertEqual(expected,self.get(self.a,self.two))
        self.assertEqual({"rev":2,"source":""},self.save(1,""))
