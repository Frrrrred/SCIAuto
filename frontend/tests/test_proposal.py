from pathlib import Path
from uuid import uuid4
import tempfile,unittest
from unittest.mock import patch
from local_backend import Library
from workbench.project import Busy

class Proposal(unittest.TestCase):
    def setUp(self):
        self.lib=Library(Path(self.enterContext(tempfile.TemporaryDirectory())),[])
        p=self.lib.create("proposal");self.path=Path(p["workdir"])
        self.scope=p["id"],self.lib.new_chat(p["id"])["id"]
        self.text="= Pilot\n\nFirst paragraph.\n\nSecond paragraph.\n"
        self.lib.save_draft(*self.scope,"typ",0,self.text)
        self.raw=b"Notes.\r\nUse pairs.\r\nKeep site fixed.\r\n"
        (self.path/"mentor.txt").write_bytes(self.raw)
        item=next(x for x in self.lib.members(p["id"],"")["items"] if x["name"]=="mentor.txt")
        self.spec={"type":"file","category":"导师反馈","item":item,"first":2,"last":3,"sha":__import__("hashlib").sha256(self.raw).hexdigest()}
    def view(self,rev):return self.lib.proposal_view(*self.scope,"typ",rev,"")
    def bind(self,rev,idx,spec=None,note="Applied a within-site comparison."):
        return self.lib.proposal_bind(*self.scope,"typ",rev,"main.typ",idx,spec or self.spec,note)
    def test_reorder_and_change_then_confirm(self):
        self.assertEqual(["First paragraph.","Second paragraph."],[r["text"] for r in self.view(1)["rows"]])
        self.assertEqual(2,self.bind(1,1)["rev"])
        old=self.view(2)["rows"][1]["refs"][0];self.assertTrue(old["valid"])
        source=self.lib.research_desk(*self.scope,"typ")["source"]
        self.assertIn("Use pairs.",source)
        moved=source.replace("First paragraph.\n\n","").replace("Second paragraph.","Edited claim.")+"\nFirst paragraph.\n"
        self.lib.save_draft(*self.scope,"typ",2,moved)
        self.assertFalse(self.view(3)["rows"][0]["refs"][0]["valid"])
        with patch("local_research.engine",side_effect=AssertionError("unexpected compiler")):
            self.assertFalse(self.lib.compile_draft(*self.scope,"typ",3)["ok"])
        (self.path/"mentor.txt").write_bytes(b"new external note")
        ref=self.lib.proposal_open(*self.scope,"typ",2,"main.typ",1,old["id"])
        self.assertEqual(self.raw.decode(),ref["original"])
        self.assertEqual(4,self.bind(3,0,{"type":"renew","id":old["id"]})["rev"])
        self.assertTrue(self.view(4)["rows"][0]["refs"][0]["valid"])
        self.assertTrue(self.view(2)["rows"][1]["refs"][0]["valid"])
        with self.assertRaises((KeyError,ValueError)):self.lib.proposal_open(*self.scope,"typ",4,"main.typ",1,old["id"])
    def test_wrong_version_invalid_range_and_cross_chat(self):
        self.bind(1,0)
        with self.assertRaises(Busy):self.bind(1,1)
        with self.assertRaises(ValueError):self.bind(2,0,self.spec|{"last":8})
        with self.assertRaises(ValueError):self.bind(2,1,self.spec|{"first":True})
        other=self.lib.new_chat(self.scope[0])["id"]
        with self.assertRaises(KeyError):self.lib.proposal_view(self.scope[0],other,"typ",2,"main.typ")

    def test_preview_must_match_bound_file_and_reject_invalid_inputs(self):
        def fails(spec): 
            with self.assertRaises((ValueError,KeyError,Busy)):self.bind(1,1,spec)
        for changes in ({"sha":"outdated"},{"first":0},{"first":3,"last":2},{"category":"other"},{"type":"unknown"},{"type":"renew","id":"unknown"}):
            fails(self.spec|changes)
        with self.assertRaises(ValueError):self.bind(1,True)
        with self.assertRaises(ValueError):self.bind(1,0,note=" ")
        self.bind(1,1)
        self.assertEqual(2,self.bind(2,1)["rev"])
        self.assertEqual(1,len(self.view(2)["rows"][1]["refs"]))
        with self.assertRaises(ValueError):self.lib.proposal_view(*self.scope,"typ",2,"else.typ")

    def test_exact_quote_and_origin(self):
        import base64
        pdf=b"%PDF-example"
        (self.path/"study.pdf").write_bytes(pdf)
        item=next(x for x in self.lib.members(self.scope[0],"")["items"] if x["name"]=="study.pdf")
        with patch("local_research.engine",return_value={"pages":["Background.","Within-site comparison."],"title":"Study","author":"Lab"}):
            entry=self.lib.index_paper(*self.scope,item)
        spec=dict(type="paper",sha=entry["sha"],page=2,start=0,quote="Within-site comparison.")
        with self.assertRaises(ValueError):self.bind(1,0,spec|{"quote":"Different."})
        self.bind(1,0,spec)
        ref=self.view(2)["rows"][0]["refs"][0]
        opened=self.lib.proposal_open(*self.scope,"typ",2,"main.typ",0,ref["id"])
        self.assertEqual((pdf,2,0,spec["quote"]),(base64.b64decode(opened["pdf"]),opened["page"],opened["start"],opened["quote"]))
        self.assertTrue(ref["valid"])

    def test_member_source_and_tampered_markup(self):
        main=r"\input{body}"
        package={"entry":"main.tex","folder":"","files":{"body.tex":"Same.\r\n\r\nSame.\r\n"}}
        self.lib.save_draft(*self.scope,"tex",0,{"source":main,"package":package})
        self.lib.proposal_bind(*self.scope,"tex",1,"body.tex",1,self.spec,"Use 50% of A&B.")
        state=self.lib.research_desk(*self.scope,"tex");self.assertEqual(main,state["source"])
        src=state["package"]["files"]["body.tex"];self.assertIn(r"50\% of A\&B.",src)
        self.assertEqual(4,src.count("\r\n"))
        rows=self.lib.proposal_view(*self.scope,"tex",2,"body.tex")["rows"]
        self.assertFalse(rows[0]["refs"]);self.assertTrue(rows[1]["refs"][0]["valid"])
        for i,modified in enumerate((src.replace("Use pairs.","Discard pairs."),src.rstrip()[:-3]),start=3):
            pkg=package|{"files":{"body.tex":modified}}
            self.lib.save_draft(*self.scope,"tex",i-1,{"source":main,"package":pkg})
            with patch("local_research.engine",side_effect=AssertionError("compiler called")):
                issue=self.lib.compile_draft(*self.scope,"tex",i)["error"]
            self.assertEqual(("body.tex",4),(issue["file"],issue["line"]))

    def test_headings_adjacent_to_prose(self):
        from local_proposal_text import blocks
        tex="\\begin{document}\n\\section{Method}\nSame line.\n\\section{Results}\nActual result.\n\\end{document}"
        typ="= Method\nSame line.\n== Results\nActual result."
        for kind,src in (("tex",tex),("typ",typ)):
            self.assertEqual(["Same line.","Actual result."],[r["text"] for r in blocks(src,kind)])
