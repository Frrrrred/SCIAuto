"""Same-chat, version-bound, read-only numerical links from a retained manuscript."""
import base64
import hashlib
from unittest import TestCase
from unittest.mock import patch

import local_adopted_evidence as adopted
import local_research_impact as impact
from frontend.tests import test_workflow_publication as flow


class ClaimLinks(TestCase):
    def setUp(self):
        case = self.case = flow.Publication()
        self.addCleanup(case.doCleanups)
        case.setUp()
        case.create()
        self.new = case.accept(case.chart())
        draft = case.desk()
        draft["package"]["files"]["supp.typ"] = "Slope = 2."
        body = draft["source"] + "\nPrivate note. Slope = 2.00.\nSlope = 2.\n#include \"supp.typ\""
        case.lib.save_draft(case.pid,case.chat,"typ",1,dict(source=body,package=draft["package"]))
        args = dict(kind="typ",rev=2,names=["chart.svg"])
        fixture = base64.b64encode(b"%PDF-1.7\nfixture\n%%EOF\n").decode()
        with patch("local_research.compile_snapshot",return_value=dict(ok=True,pdf=fixture)):
            preview = case.release("paper-preview",**args)["preview"]
        self.assertEqual(preview["claims"]["count"],3)
        case.release("paper-apply",**args,reviewId=preview["reviewId"],pdfSha256=preview["pdfSha256"],
                     claimsChecked=True,claimBindings=[0,2])
        self.figures = [dict(id=self.new["id"],path="means.csv",version=self.new["version"],role="output")]
        project,_,_ = self.enterContext(case.lib.selected(case.pid))
        self.db = self.enterContext(project.transaction(write=True))
        self.docs, dropped = impact._manuscripts(self.db,case.chat,self.figures)
        self.assertFalse(dropped)
        self.assertEqual(len(self.docs),1)

    def links(self, **override):
        import local_claim_links
        c = self.case
        args = dict(chat=c.chat,workflow="series",revision=c.revision,manuscripts=self.docs,figures=self.figures)
        return local_claim_links.for_manuscripts(self.db,**(args|override))

    def test_selected_only_no_project_text_no_writes_one_archive_read(self):
        changes = self.db.total_changes
        with patch.object(adopted,"_archive",wraps=adopted._archive) as archive:
            links, partial = self.links()
        self.assertFalse(partial)
        self.assertEqual(archive.call_count,1)
        self.assertEqual(self.db.total_changes,changes)
        self.assertEqual([row["file"] for row in links],["main.typ","supp.typ"])
        self.assertEqual(links[1],dict(kind="typ",rev=3,file="supp.typ",line=1,column=9,
            metric="slope",literal="2",after="3",path="means.csv",figureId=self.new["id"],
            versionId=self.case.version,resultId=self.case.result["id"],
            dataSha256=hashlib.sha256(self.case.output.read_bytes()).hexdigest(),
            inputs={"series.csv":hashlib.sha256(self.case.src.read_bytes()).hexdigest()}))
        self.assertEqual(self.docs[0]["numericReview"],dict(unlinked=1,partial=False))
        self.assertNotIn("Private",str(links))
        for key in ("chat","workflow","revision"):
            self.assertEqual(self.links(**{key:"elsewhere"})[0],[])

    def test_inputs_exclude_independent_branches_and_keep_exact_intermediates(self):
        import local_claim_links
        steps = [dict(inputs=["a"],outputs=["x"]),dict(inputs=["b"],outputs=["y"]),
                 dict(inputs=["x","c"],outputs=["z"]),dict(inputs=["z"],outputs=[])]
        roots = local_claim_links._roots(dict(inputs={"a":"A","b":"B","c":"C"},steps=steps))
        self.assertEqual(roots["z"],{"a":"A","c":"C"})

    def test_corruption_ambiguity_and_budget_never_return_a_binding(self):
        import local_claim_links
        for statement in ("UPDATE workflow_comparisons SET bundle=x'00'",
                          "UPDATE workflow_versions SET status='pending'",
                          "UPDATE workflow_chart_versions SET image='unrelated'",
                          "UPDATE workflow_reviewed_papers SET stamp='damaged'",
                          "UPDATE workflow_reviewed_papers SET pdf=x'00'",
                          "UPDATE manuscripts SET source='different' WHERE rev=3",
                          "UPDATE data_figures SET source=(SELECT source FROM data_figures ORDER BY rowid LIMIT 1)",
                          "UPDATE manuscript_packages SET data='{}' WHERE rev=3"):
            with self.subTest(statement=statement):
                self.db.execute("SAVEPOINT broken")
                self.db.execute(statement)
                self.assertEqual(self.links(),([],True))
                self.db.execute("ROLLBACK TO broken")
                self.db.execute("RELEASE broken")
        rival = dict(self.docs[0]["attachments"][0],id="4"*32)
        ambiguous = dict(self.docs[0],attachments=[*self.docs[0]["attachments"],rival])
        self.assertEqual(self.links(manuscripts=[ambiguous]),([],True))
        outside = dict(self.docs[0], attachments=[dict(self.docs[0]["attachments"][0], ambiguous=True)])
        self.assertEqual(self.links(manuscripts=[outside]), ([], True))
        for limit in ("ARCHIVE_LIMIT","MAX_RESPONSE","MAX_SNAPSHOT","MAX_PROOF"):
            with self.subTest(limit=limit), patch.object(local_claim_links,limit,1):
                self.assertEqual(self.links(),([],True))
        self.assertEqual(self.links(figures=[]),([],True))
        self.assertEqual(len(self.links()[0]),2)
