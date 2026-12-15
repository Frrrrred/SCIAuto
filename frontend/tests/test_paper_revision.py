"""Only a currently verified manual link may change a saved manuscript literal."""
import base64
import hashlib
from unittest import TestCase
from unittest.mock import patch

from frontend.tests import test_workflow_publication as flow
from local_backend import Library
from sciauto.contracts import DomainError

BODY = '= Regression\r\nSlope = 2.00 and slope = 2. Same number 2.\r\n#image("chart.svg")\r\n#include "supp.typ"'
SUPP = 'Slope = 2.\n// slope = 2\nSlope = 2%.'


def build(text):
    return dict(ok=True, pdf=base64.b64encode(b"%PDF-1.7\n"+text.encode()+b"\n%%EOF\n").decode())


class Revision(TestCase):
    def setUp(self):
        c = self.case = flow.Publication()
        self.addCleanup(c.doCleanups)
        c.setUp()
        c.create()
        self.chart = c.accept(c.chart())
        package = c.desk()["package"]
        package["files"]["supp.typ"] = SUPP
        c.lib.save_draft(c.pid,c.chat,"typ",1,dict(source=BODY,package=package))
        args = dict(kind="typ",rev=2,names=["chart.svg"])
        with patch("local_research.compile_snapshot",return_value=build("baseline")):
            preview = c.release("paper-preview",**args)["preview"]
        self.assertEqual(preview["claims"]["count"],3)
        c.release("paper-apply",**args,reviewId=preview["reviewId"],pdfSha256=preview["pdfSha256"],
                  claimsChecked=True,claimBindings=[0,1,2])
        self.baseline = c.desk()
        self.protected = c.src.read_bytes(),c.output.read_bytes(),c.checkpoint.read_bytes()

    def options(self, rev=3):
        return self.case.release("revision-options",kind="typ",rev=rev)["options"]

    def prepare(self, indices, rev=3, mode="correct"):
        options = self.options(rev)
        params = dict(kind="typ", rev=rev, mode=mode, indices=indices, snapshotSha256=options["snapshotSha256"])
        with patch("local_research.compile_snapshot",return_value=build("revision "+str(rev))) as compiler:
            preview = self.case.release("revision-preview",**params)["preview"]
        self.assertEqual(compiler.call_count,1)
        self.assertEqual(self.case.desk()["rev"],rev)
        self.assertEqual(hashlib.sha256(base64.b64decode(preview["beforePdf"])).hexdigest(),preview["beforePdfSha256"])
        return preview, dict(**params,reviewId=preview["reviewId"],pdfSha256=preview["pdfSha256"],claimsChecked=True)

    def commit(self, params):
        with patch("local_research.compile_snapshot",side_effect=AssertionError("recompiled on confirmation")):
            return self.case.release("revision-apply",**params)["saved"]

    def links(self):
        c = self.case
        data = c.rpc(workflowRevision=c.revision,verifyFiles=True,includeImpact=True,resultsOnly=True)["impact"]
        self.assertFalse(data["partial"])
        return data["bindings"]

    def test_recalculate_columns_reopen_revise_again_and_undo_to_exact_original(self):
        c = self.case
        opt = self.options()
        self.assertEqual([item["literal"] for item in opt["items"]],["2.00","2","2"])
        self.assertIn("Slope = 2.00",opt["items"][0]["context"])
        self.assertIsNone(opt["undoRev"])
        first, args = self.prepare([0,2])
        self.assertEqual(first["beforePdf"],build("baseline")["pdf"])
        self.assertEqual([item["file"] for item in first["changes"]],["main.typ","supp.typ"])
        self.assertEqual(self.commit(args)["rev"],4)
        with self.assertRaises(DomainError):
            self.commit(args)
        c.lib = Library(c.home/"projects",[])
        self.assertEqual(c.desk()["source"],BODY.replace("2.00","3"))
        self.assertEqual(c.desk()["package"]["files"]["supp.typ"],SUPP.replace("2","3",1))
        rows = self.links()
        self.assertEqual([bool(r.get("corrected")) for r in rows],[True,False,True])
        self.assertEqual(rows[1]["column"],opt["items"][1]["column"]-3)
        self.assertEqual(rows[0]["inputs"],opt["items"][0]["inputs"])
        self.assertEqual(self.options(4)["undoIndices"],[0,2])
        second, args = self.prepare([1],4)
        self.assertEqual(second["changes"][0]["column"],rows[1]["column"])
        self.assertEqual(second["beforePdf"],first["pdf"])
        self.assertEqual(self.commit(args)["rev"],5)
        self.assertEqual(c.desk()["source"],BODY.replace("2.00","3").replace("slope = 2","slope = 3"))
        self.assertTrue(all(r["corrected"] for r in self.links()))
        for rev,target in ((5,4),(6,3)):
            self.assertEqual(self.options(rev)["undoRev"],target)
            back, args = self.prepare([],rev,"undo")
            self.assertEqual(back["mode"],"undo")
            self.assertEqual(self.commit(args)["rev"],rev+1)
        self.assertEqual(c.desk()["source"],self.baseline["source"])
        self.assertEqual(c.desk()["package"],self.baseline["package"])
        self.assertEqual(self.options(7)["undoIndices"],[])
        self.assertFalse(any(r.get("corrected") for r in self.links()))
        self.assertEqual(self.protected,(c.src.read_bytes(),c.output.read_bytes(),c.checkpoint.read_bytes()))
        versions = c.call("versions")["versions"]
        self.assertEqual([p["rev"] for p in versions[0]["papers"]],[7,6,5,4,3])

    def test_invalid_or_expired_selection_never_commits(self):
        c = self.case
        base = dict(kind="typ",rev=3,snapshotSha256=self.options()["snapshotSha256"],mode="correct")
        with patch("local_research.compile_snapshot",side_effect=AssertionError("invalid selection compiled")):
            for invalid in ([],[True],[-1],[3],[1,1],[2,0],["0"]):
                with self.subTest(indices=invalid),self.assertRaises(DomainError):
                    c.release("revision-preview",**base,indices=invalid)
            with self.assertRaises(DomainError):
                c.release("revision-preview",**(base|dict(mode="undo",indices=[])))
        for change in (dict(indices=[1]),dict(claimsChecked=False),dict(pdfSha256="0"*64),
                       dict(snapshotSha256="f"*64),dict(rev=2),dict(mode="undo")):
            _, args = self.prepare([0])
            with self.subTest(change=change),self.assertRaises(DomainError):
                self.commit(args|change)
        _, args = self.prepare([0])
        with patch("workbench.program_review.time.monotonic",return_value=1e14),self.assertRaises(DomainError):
            self.commit(args)
        self.assertEqual(c.desk()["rev"],3)

    def test_compiler_error_late_input_and_atomic_save_failure_preserve_baseline(self):
        c = self.case
        with patch("local_research.compile_snapshot",return_value=dict(ok=False,error="failed")),self.assertRaises(DomainError):
            c.release("revision-preview",kind="typ",rev=3,indices=[0],mode="correct",
                      snapshotSha256=self.options()["snapshotSha256"])
        _, args = self.prepare([0])
        with patch("local_manuscript_package.store_build",side_effect=ValueError("write failed")),self.assertRaises(DomainError):
            self.commit(args)
        self.assertEqual(self.options()["rev"],3)
        self.assertEqual(len(c.call("versions")["versions"][0]["papers"]),1)
        _, args = self.prepare([0])
        c.src.write_bytes(self.protected[0]+b"4,12\n")
        with self.assertRaises(DomainError):
            self.commit(args)
        c.src.write_bytes(self.protected[0])
        _, args = self.prepare([0])
        c.lib.save_draft(c.pid,c.chat,"typ",3,dict(source=BODY+"\nAuthor edit",package=self.baseline["package"]))
        with self.assertRaises(DomainError):
            self.commit(args)
        self.assertTrue(c.desk()["source"].endswith("Author edit"))

    def test_damaged_pdf_or_disk_manuscript_cannot_authorize_write(self):
        c = self.case
        _, args = self.prepare([0])
        disk=c.root/"main.typ"
        disk.write_bytes(b"private draft")
        with self.assertRaises(DomainError):
            self.commit(args)
        disk.rename(c.root/"manual.txt")
        _, args = self.prepare([0])
        with c.lib.selected(c.pid) as (project,_,_),project.transaction(write=True) as db:
            db.execute("UPDATE workflow_reviewed_papers SET pdf=x'00'")
        with self.assertRaises(DomainError):
            self.commit(args)
        self.assertEqual(c.desk()["rev"],3)

    def test_recheck_the_saved_version_before_commit_including_file_key_and_link_budget(self):
        import json
        import local_manuscript_package as packages
        c = self.case
        _,args = self.prepare([0])
        remaining = sum(len(json.dumps(r))+2 for r in self.links())
        with patch("local_claim_links.MAX_RESPONSE",remaining),self.assertRaises(DomainError):
            self.commit(args)
        self.assertEqual(c.desk()["rev"],3)
        _,args = self.prepare([0])
        original = packages.store_build
        def replaced(*a):
            original(*a)
            preserved = c.root/"safe.csv"
            c.output.rename(preserved)
            c.output.write_bytes(preserved.read_bytes())
        with patch.object(packages,"store_build",side_effect=replaced),self.assertRaises(DomainError):
            self.commit(args)
        self.assertEqual(c.desk()["rev"],3)
        self.assertEqual(len(c.call("versions")["versions"][0]["papers"]),1)

    def test_input_changed_during_compile_and_chart_edit_after_preview_are_rejected(self):
        c = self.case
        def interrupted(*a):
            c.src.write_bytes(self.protected[0]+b"4,12\n")
            return build("late")
        with patch("local_research.compile_snapshot",side_effect=interrupted),self.assertRaises(DomainError):
            c.release("revision-preview",kind="typ",rev=3,indices=[0],mode="correct",
                      snapshotSha256=self.options()["snapshotSha256"])
        c.src.write_bytes(self.protected[0])
        _,args=self.prepare([0])
        image=c.lib.vector_image(c.pid,self.chart["id"])
        c.lib.save_vector(c.pid,image["id"],image["version"],image["svg"].replace("#2563a5","red"))
        with self.assertRaises(DomainError):
            self.commit(args)
        self.assertEqual(c.desk()["rev"],3)


class ContextGuard(TestCase):
    def test_legacy_bindings_can_be_read_but_code_ratio_and_expressions_require_manual_editing(self):
        import local_claim_edits as edits
        for kind,line in [("typ","#let slope = 2 * x"),("typ","Slope = 2:1"),
                          ("typ","Slope = 2 * x"),("tex",r"\verb|slope = 2|"),
                          ("tex",r"\newcommand{\textitem}{slope = 2}"),("typ","Slope = 2 + x")]:
            name="main."+kind
            package=dict(entry=name,files={})
            hit=dict(file=name,line=1,column=line.index("2")+1,literal="2",after="3")
            with self.subTest(line=line):
                self.assertEqual(edits.rebuild(kind,(line,package,[hit]),[])[0],line)
                self.assertTrue(edits.options(kind,line,package,[hit])[0]["manualReason"])
                with self.assertRaises(ValueError):
                    edits.rebuild(kind,(line,package,[hit]),[0])

    def test_multilingual_caption_table_and_unicode_preserve_original_spacing(self):
        import local_claim_edits as edits
        for kind,line in [("tex",r"\caption{斜率为 2。}"),("typ","#table(columns: 2, [Slope], [2])"),
                          ("typ","试验组 🧪 Slope = 2.\r\n")]:
            name="main."+kind
            hit=dict(file=name,line=1,column=line.rindex("2")+1,literal="2",after="-0.715")
            data=edits.rebuild(kind,(line,dict(entry=name,files={}),[hit]),[0])
            self.assertEqual(data[0],line[:line.rindex("2")]+"-0.715"+line[line.rindex("2")+1:])
