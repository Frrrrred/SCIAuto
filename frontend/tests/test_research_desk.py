from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from local_backend import Library
from workbench.project import Busy


class ResearchDesk(unittest.TestCase):
    def setUp(self):
        self.lib=Library(Path(self.enterContext(TemporaryDirectory())),[])
        self.project=self.lib.create("文献")
        key=self.project["id"]
        self.scope=(key,self.lib.new_chat(key)["id"])

    def test_different_sources_pages_and_exact_quotes(self):
        def put(name,contents,pages):
            path=Path(self.project["workdir"])/name
            path.write_bytes(contents)
            item=next(r for r in self.lib.members(self.scope[0],"")["items"] if r["name"]==name)
            with patch("local_research.engine",return_value={"pages":pages,"title":name,"author":"Team"}):
                return self.lib.index_paper(*self.scope,item)
        a=put("A.pdf",b"%PDF-first",["Background.","Calibration: 12 units."])
        b=put("B.pdf",b"%PDF-second",["Calibration: 21 units.","Discussion."])
        self.assertEqual(a["sha"],put("A copy.pdf",b"%PDF-first",["Background.","Calibration: 12 units."])["sha"])
        hits=self.lib.paper_search(*self.scope,"Calibration")["hits"]
        self.assertEqual({(a["sha"],2),(b["sha"],1)},{(h["sha"],h["page"]) for h in hits})
        chosen=next(h for h in hits if h["sha"]==a["sha"])
        reference=self.lib.paper_citation(*self.scope,chosen["sha"],2,chosen["start"],chosen["quote"],"tex")
        self.assertIn("12 units",reference["snippet"]);self.assertIn("p. 2",reference["snippet"])
        with self.assertRaises(ValueError):self.lib.paper_citation(*self.scope,a["sha"],2,chosen["start"],"Calibration: 21 units.","tex")
        with self.assertRaises(ValueError):self.lib.paper_citation(*self.scope,a["sha"],0,0,"Background.","tex")
        stranger=self.lib.new_chat(self.scope[0])["id"]
        self.assertEqual([],self.lib.paper_search(self.scope[0],stranger,"Calibration")["hits"])

    def test_revision_conflicts_diff_and_failure_preserves_last_pdf(self):
        first=self.lib.save_draft(*self.scope,"tex",0,"Initial\n")
        self.assertEqual(first,self.lib.save_draft(*self.scope,"tex",0,"Initial\n"))
        with self.assertRaises(Busy):self.lib.save_draft(*self.scope,"tex",0,"Different\n")
        second=self.lib.save_draft(*self.scope,"tex",1,"Second\n")
        state=self.lib.research_desk(*self.scope,"tex")
        self.assertEqual((2,"Second\n"),(state["rev"],state["source"]))
        history=self.lib.draft_diff(*self.scope,"tex",1,2)
        self.assertEqual(("Initial\n","Second\n"),(history["original"],history["modified"]))
        self.assertEqual(2,second["rev"])
        good={"ok":True,"pdf":"saved","sync":"private","engine":"fixture"}
        bad={"ok":False,"error":{"line":5,"message":"Undefined control sequence"}}
        with patch("local_research.engine",side_effect=[good,bad]):
            self.assertNotIn("sync",self.lib.compile_draft(*self.scope,"tex",1))
            self.assertFalse(self.lib.compile_draft(*self.scope,"tex",2)["ok"])
        state=self.lib.research_desk(*self.scope,"tex")
        self.assertEqual((1,5),(state["lastPdf"],state["error"]["line"]))
        self.assertEqual("saved",self.lib.saved_build(*self.scope,"tex",1)["pdf"])
        with self.assertRaises(ValueError):self.lib.manuscript_sync(*self.scope,2,5)


    def test_workspace_compare_and_save_keeps_external_edit(self):
        for kind, name in (("tex","main.tex"), ("typ","main.typ"), ("bib","references.bib")):
            with self.subTest(kind=kind):
                path=Path(self.project["workdir"])/name
                path.write_bytes(b"A\r\n")
                def read():
                    state=self.lib.research_desk(*self.scope, "typ" if kind=="typ" else "tex")
                    return state["bibtex"] if kind=="bib" else state
                def write(state, text):
                    payload={"source":text,"workspace":state.get("workspace")}
                    if kind=="bib":
                        return self.lib.bib_save(*self.scope,state["rev"],payload)
                    return self.lib.save_draft(*self.scope,kind,state["rev"],payload)
                a=read()
                self.assertEqual(a["source"].strip(),"A")
                self.assertEqual(write(a,"B\n")["rev"],1)
                b=read()
                path.write_bytes(b"C\r\n")
                with self.assertRaises(Busy):write(b,"D\n")
                self.assertEqual(path.read_bytes(),b"C\r\n")
                c=read()
                self.assertEqual((c["rev"],c["source"].strip()),(1,"C"))
                self.assertEqual(write(c,"D\n")["rev"],2)
                self.assertEqual(path.read_bytes(),b"D\r\n")

    def test_legacy_window_never_overwrites_external_file(self):
        path=Path(self.project["workdir"])/"paper.tex"
        path.write_bytes(b"A")
        self.lib.research_desk(*self.scope,"tex")
        self.lib.save_draft(*self.scope,"tex",0,"B")
        path.write_bytes(b"C")
        with self.assertRaises(Busy):
            self.lib.save_draft(*self.scope,"tex",1,"D")
        self.assertEqual(path.read_bytes(),b"C")

    def test_workspace_same_bytes_new_identity_and_disk_failure(self):
        folder=Path(self.project["workdir"])
        path=folder/"main.tex"
        path.write_bytes(b"A")
        old=self.lib.research_desk(*self.scope,"tex")
        (folder/"new").write_bytes(b"A")
        (folder/"new").replace(path)
        with self.assertRaises(Busy):
            self.lib.save_draft(*self.scope,"tex",0,{"source":"B","workspace":old.get("workspace")})
        current=self.lib.research_desk(*self.scope,"tex")
        args=(*self.scope,"tex",0,{"source":"B","workspace":current.get("workspace")})
        with patch("local_file_changes.write_checked",side_effect=OSError("injected I/O failure")):
            with self.assertRaises(OSError):self.lib.save_draft(*args)
        self.assertEqual((path.read_bytes(),self.lib.research_desk(*self.scope,"tex")["rev"]),(b"A",0))
        self.assertEqual(self.lib.save_draft(*args)["rev"],1)

    def test_database_failure_reverts_published_manuscript(self):
        path=Path(self.project["workdir"])/"main.typ"
        path.write_bytes(b"original")
        state=self.lib.research_desk(*self.scope,"typ")
        args=(*self.scope,"typ",0,{"source":"changed","workspace":state["workspace"]})
        with patch("local_round_log.source_saved",side_effect=RuntimeError("rejected transaction")):
            with self.assertRaises(RuntimeError):self.lib.save_draft(*args)
        self.assertEqual(path.read_bytes(),b"original")
        self.assertEqual(self.lib.research_desk(*self.scope,"typ")["rev"],0)
        self.assertEqual(self.lib.save_draft(*args)["rev"],1)

    def test_selected_workspace_member_and_missing_member(self):
        folder=Path(self.project["workdir"])
        (folder/"main.typ").write_text("preferred",encoding="utf8")
        (folder/"second.typ").write_text("selected",encoding="utf8")
        item=next(r for r in self.lib.members(self.scope[0],"")["items"] if r["name"]=="second.typ")
        opened=self.lib.import_draft(*self.scope,item,"typ")
        self.lib.save_draft(*self.scope,"typ",0,{"source":"new","workspace":opened["workspace"]})
        self.assertEqual((folder/"main.typ").read_bytes(),b"preferred")
        self.assertEqual((folder/"second.typ").read_bytes(),b"new")
        (folder/"second.typ").rename(folder/"renamed.typ")
        state=self.lib.research_desk(*self.scope,"typ")
        self.assertTrue(state["workspaceMissing"])
        with self.assertRaises(Busy):
            self.lib.save_draft(*self.scope,"typ",1,{"source":"D","workspace":state["workspace"]})
        self.assertEqual((folder/"renamed.typ").read_bytes(),b"new")

    def test_audio_batch_replays_identified_inputs(self):
        key=self.scope[0]
        (Path(self.project["workdir"])/"red.wav").write_bytes(b"fixture")
        item=next(r for r in self.lib.members(key,"")["items"] if r["name"]=="red.wav")
        with patch("local_research.engine",return_value={"clips":[{"text":"red"}]}) as engine:
            first=self.lib.batch_audio(*self.scope,[item])
            self.assertEqual(["red.wav"],first["paths"])
            self.assertEqual(first,self.lib.batch_audio(*self.scope,[item]))
            engine.assert_called_once()
        self.assertEqual(first,self.lib.research_desk(*self.scope,"tex")["batches"][0])
        with self.assertRaises(ValueError):self.lib.batch_audio(*self.scope,[])

    def test_repeated_terms_preserve_original_offsets(self):
        from local_research import locate, valid_point
        hits=list(locate(["one marker and another MARKER"],"Marker"))
        self.assertEqual([4,23],[h["offset"] for h in hits])
        for point in (0,65537,True,[1,-1,2],[1,float("nan"),0],[0,0,0]):self.assertFalse(valid_point(point))
        for point in (1,65536,[1,0,0]):self.assertTrue(valid_point(point))
