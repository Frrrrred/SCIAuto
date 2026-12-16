"""Adopt an independent chart and compile the entire candidate before changing a saved manuscript."""
import base64
import hashlib
import importlib.util
import os
import shutil
from unittest import TestCase, skipUnless
from unittest.mock import patch

from frontend.tests import test_result_versions as versions, test_selective_recompute as flow
from local_backend import Library
from sciauto.contracts import DomainError


class Publication(TestCase):
    setUp = flow.Selective.setUp
    prepare = flow.Selective.prepare
    rpc = flow.Selective.rpc
    call = versions.Versions.call
    approve = flow.Selective.approve
    preview = flow.Selective.preview
    review = versions.Versions.review
    apply = versions.Versions.apply
    plot = flow.Selective.plot
    save = flow.Selective.save

    def create(self, edited=False, generated=False):
        self.prepare()
        self.image = self.plot()
        if edited:
            self.lib.save_vector(self.pid,self.image["id"],self.image["version"],
                                 self.image["svg"].replace("#2563a5","red"))
            self.image = self.lib.vector_image(self.pid, self.image["id"])
        if generated:
            name = "figure-" + self.image["id"] + "-" + self.image["version"] + ".svg"
            package = dict(folder="",entry="main.typ",files={name:base64.b64encode(self.image["svg"].encode()).decode()})
            self.lib.save_draft(self.pid,self.chat,"typ",0,dict(source=f'#image("{name}")',package=package))
        else:
            self.save(self.image)
        self.result = self.approve(self.preview())
        self.receipt = self.apply(self.review(self.result["id"]))
        self.version = self.receipt["id"]

    def release(self, action="publication", **args):
        return self.call(action,versionId=self.version,**args)

    def chart(self):
        return self.release()["publication"]["figures"][0]

    def accept(self,chart):
        return self.release("figure-apply",figureId=chart["id"],reviewId=chart["reviewId"])["figure"]

    def paper(self, **extra):
        return self.release("paper-preview",kind="typ",rev=1,names=["chart.svg"],**extra)["preview"]

    def publish(self, preview):
        return self.release("paper-apply",kind=preview["kind"],rev=preview["rev"],names=preview["names"],
                            reviewId=preview["reviewId"],pdfSha256=preview["pdfSha256"])["saved"]

    def desk(self):
        return self.lib.research_desk(self.pid,self.chat,"typ")

    @skipUnless(shutil.which("typst") and importlib.util.find_spec("pypdf"), "offline Typst and PDF reader required")
    def test_synthetic_series_through_full_typst_and_reopen(self):
        """Only the known, package-free test document is compiled by the local test adapter."""
        from workbench import manuscript_driver as driver
        self.create()
        original = self.desk()
        self.assertEqual(self.result["kept"], ["keep"])
        self.assertEqual(self.output.read_bytes(), flow.NEW)
        self.assertEqual(self.src.read_bytes(), flow.UPDATED)
        chart = self.accept(self.chart())
        self.assertNotEqual(chart["version"], self.image["version"])
        expected = self.result["comparison"]["figures"][0]["newSvg"]
        self.assertNotEqual(expected, original["package"]["files"]["chart.svg"])
        build = self.home/"synthetic-typeset"
        build.mkdir()

        def compile_fixture(method, args):
            self.assertEqual(method, "compile")
            self.assertEqual(args["source"], flow.impact.BODY)
            self.assertEqual(args["package"]["files"], {"chart.svg":expected,"references.bib":flow.impact.BIB})
            with patch.object(driver, "WORK", build):
                return driver.compile_source(args)

        with patch("local_research.engine", side_effect=compile_fixture) as engine:
            proof = self.paper()
            self.assertEqual(self.desk()["rev"],1)
            self.assertEqual(self.desk()["package"],original["package"])
            self.assertEqual(self.publish(proof)["rev"],2)
            engine.assert_called_once()
        rendered = driver.pages({"data":proof["pdf"]})["pages"]
        text = " ".join(rendered)
        self.assertIn("Study", text)
        self.assertIn("Local study", text)
        self.assertNotIn("@sample", text)
        self.lib = Library(self.home/"projects",[])
        self.assertEqual(self.desk()["package"]["files"]["chart.svg"], expected)
        self.assertEqual(self.lib.saved_build(self.pid,self.chat,"typ",2)["pdf"],proof["pdf"])
        self.assertEqual(hashlib.sha256((build/"main.pdf").read_bytes()).hexdigest(),proof["pdfSha256"])
        self.apply(self.review(self.version,"restore"))
        self.assertEqual(self.output.read_bytes(), flow.OLD)
        self.assertEqual(self.src.read_bytes(), flow.UPDATED)
        self.assertEqual(self.checkpoint.read_bytes(), self.original)

    def test_workflow_edit_during_chart_preview_prevents_review_ticket(self):
        import local_workflow_publication as publication
        self.create()
        with patch.object(publication, "_charts", versions.edit_after_read(self, publication._charts)), \
             patch.object(publication.program_review, "_issue", wraps=publication.program_review._issue) as issue:
            with self.assertRaisesRegex(DomainError, "流程版本"):
                self.chart()
            issue.assert_not_called()
        self.assertNotEqual(self.checkpoint.read_bytes(), self.original)

    @skipUnless(os.name == "nt", "Windows mandatory read sharing")
    def test_publication_hashes_once_per_read_and_again_before_commit(self):
        from tools.check_research_workflow import operation_counts
        self.create()
        with operation_counts(self) as counts:
            chart = self.chart()
            self.assertEqual(counts["evidenceHashes"], 3)
            self.accept(chart)
            # New request plus a fresh final check, even if sizes and times match.
            self.assertEqual(counts["evidenceHashes"], 9)

    def test_same_size_rewrite_with_restored_time_during_inspection_cannot_pass(self):
        from workbench import file_evidence, workflow_evidence
        self.create()
        original = workflow_evidence.inspect_files
        def race(*args):
            trace = original(*args)
            previous = self.src.stat()
            self.src.write_bytes(flow.UPDATED.replace(b"3,12", b"3,18"))
            os.utime(self.src, ns=(previous.st_atime_ns, previous.st_mtime_ns))
            return trace
        with patch.object(workflow_evidence, "inspect_files", race):
            if os.name == "nt":
                with self.assertRaises(PermissionError) as blocked:
                    self.chart()
                self.assertEqual(blocked.exception.filename, str(self.src))
                self.assertEqual(self.src.read_bytes(), flow.UPDATED)
            # Beyond the handle budget or on POSIX we must reread the actual content.
            with patch.object(file_evidence, "MAX_HELD_READS", 1), self.assertRaises(DomainError):
                self.chart()
            self.assertNotEqual(self.src.read_bytes(), flow.UPDATED)
        self.src.write_bytes(flow.UPDATED)
        self.assertEqual(self.chart()["status"], "update")

    def test_same_bytes_replacement_between_history_and_hashing_is_rejected(self):
        from workbench import workflow_evidence
        self.create()
        original = workflow_evidence.inspect_files
        def race(*args):
            old = self.root / "prior.csv"
            self.output.rename(old)
            self.output.write_bytes(old.read_bytes())
            return original(*args)
        with patch.object(workflow_evidence, "inspect_files", race), self.assertRaises(DomainError):
            self.chart()

    def test_late_change_rolls_back_adoption_and_rejects_reused_ticket(self):
        import local_workflow_publication as publication
        self.create()
        chart = self.chart()
        original = publication._new_chart
        def change(*args):
            result = original(*args)
            st = self.src.stat()
            self.src.write_bytes(flow.UPDATED.replace(b"3,12", b"3,18"))
            os.utime(self.src, ns=(st.st_atime_ns, st.st_mtime_ns))
            return result
        with patch.object(publication, "_new_chart", change), self.assertRaises(DomainError):
            self.accept(chart)
        self.src.write_bytes(flow.UPDATED)
        with self.assertRaises(DomainError):
            self.accept(chart)
        self.assertNotIn("adopted", self.chart())

    def test_duplicate_ticket_archive_and_rollback_protection(self):
        self.create()
        prior = self.chart()
        self.assertEqual(prior["status"],"update")
        with self.assertRaises(DomainError):
            self.release("figure-apply",figureId=prior["id"])
        active = self.accept(prior)
        self.assertNotEqual(active["id"],self.image["id"])
        with self.assertRaises(DomainError):
            self.accept(prior)
        self.lib=Library(self.home/"projects",[])
        self.assertEqual(self.chart()["adopted"]["id"],active["id"])
        old = self.lib.vector_image(self.pid,self.image["id"])
        self.assertEqual((old["version"],old["svg"]),(self.image["version"],self.image["svg"]))
        record = self.lib.science_version(self.pid,self.chat,active["id"],active["version"])
        self.assertEqual(record["svg"].encode(),base64.b64decode(prior["newSvg"]))
        self.assertEqual(record["sourceData"]["stats"]["slope"],"3")
        self.assertEqual(record["sourceData"]["sha256"],hashlib.sha256(flow.NEW).hexdigest())
        self.assertEqual(len(record["versions"]),2)
        self.assertEqual(self.desk()["rev"],1)
        self.apply(self.review(self.version,"restore"))
        with self.assertRaises(DomainError):
            self.release()

    def test_same_bytes_replacement_at_final_chart_or_paper_write_rolls_back(self):
        import local_workflow_publication as publication
        import local_manuscript_package as packages
        self.create()
        original = self.root / "approved.csv"
        def swap_during(write):
            def swap(*args):
                result = write(*args)
                self.output.rename(original)
                self.output.write_bytes(original.read_bytes())
                return result
            return swap
        chart = self.chart()
        with patch.object(publication, "_new_chart", swap_during(publication._new_chart)):
            with self.assertRaisesRegex(DomainError, "替换"):
                self.accept(chart)
        self.output.rename(self.root/"unexpected.csv")
        original.rename(self.output)
        self.assertNotIn("adopted", self.chart())
        self.accept(self.chart())
        with patch("local_research.compile_snapshot", return_value=dict(
                ok=True, pdf=base64.b64encode(b"%PDF-1.7\nfixture\n%%EOF\n").decode())):
            preview = self.paper()
        with patch.object(packages, "store_build", swap_during(packages.store_build)):
            with self.assertRaisesRegex(DomainError, "替换"):
                self.publish(preview)
        self.assertEqual(self.desk()["rev"], 1)
        self.assertFalse(self.call("versions")["versions"][0].get("reviewed"))

    def test_compile_preview_then_save_exact_pdf_and_restore_old_package_history(self):
        self.create()
        old = self.desk()
        with self.assertRaises(DomainError):
            self.paper()
        self.accept(self.chart())
        def compile_it(kind,source,package):
            self.assertEqual((kind,source),("typ",old["source"]))
            self.assertEqual(package["files"]["references.bib"],old["package"]["files"]["references.bib"])
            self.assertEqual(package["files"]["chart.svg"],self.result["comparison"]["figures"][0]["newSvg"])
            return dict(ok=True,pdf=base64.b64encode(b"%PDF-1.7\nfixture\n%%EOF\n").decode(),engine="fixture")
        with patch("local_research.compile_snapshot",side_effect=compile_it) as compiler:
            preview = self.paper()
            self.assertEqual(self.desk()["rev"],1)
            self.assertEqual(self.desk()["package"],old["package"])
            saved = self.publish(preview)
            self.assertEqual(saved["rev"],2)
            self.assertEqual(compiler.call_count,1)
            with self.assertRaises(DomainError):
                self.publish(preview)
        self.lib=Library(self.home/"projects",[])
        self.assertEqual(self.desk()["rev"],2)
        self.assertEqual(self.desk()["source"],old["source"])
        self.assertEqual(self.lib.saved_build(self.pid,self.chat,"typ",2)["pdf"],preview["pdf"])
        with self.lib.selected(self.pid) as (project,_,_),project.transaction() as db:
            import local_manuscript_package
            self.assertEqual(local_manuscript_package.lookup(db,self.chat,"typ",1),old["package"])

    def test_stale_data_stale_plot_and_tampered_pdf_cannot_write(self):
        self.create()
        chart = self.chart()
        self.src.write_bytes(flow.UPDATED+b"4,9\n")
        with self.assertRaises(DomainError):
            self.accept(chart)
        self.src.write_bytes(flow.UPDATED)
        active = self.accept(self.chart())
        build = dict(ok=True,pdf=base64.b64encode(b"%PDF-1.7\nfixture\n%%EOF\n").decode(),engine="fixture")
        with patch("local_research.compile_snapshot",return_value=build):
            preview = self.paper()
            with self.assertRaises(DomainError):
                self.publish(dict(preview,pdfSha256="a"*64))
            preview = self.paper()
        svg=self.lib.vector_image(self.pid,active["id"])["svg"]
        self.lib.save_vector(self.pid,active["id"],active["version"],svg.replace("#2563a5","red"))
        with self.assertRaises(DomainError):
            self.publish(preview)
        self.assertEqual(self.desk()["rev"],1)

    def test_compile_failure_and_concurrent_draft_never_commit(self):
        self.create()
        self.accept(self.chart())
        with patch("local_research.compile_snapshot",return_value=dict(ok=False,error=dict(message="offline error"))):
            with self.assertRaisesRegex(DomainError,"offline error"):
                self.paper()
        with patch("local_research.compile_snapshot",return_value=dict(ok=True,pdf="YWJj")):
            with self.assertRaises(DomainError):
                self.paper()
        def changed(*args):
            self.lib.save_draft(self.pid,self.chat,"typ",1,"A newer draft")
            return dict(ok=True,pdf=base64.b64encode(b"%PDF-1.7\nfixture\n%%EOF\n").decode())
        with patch("local_research.compile_snapshot",side_effect=changed),self.assertRaises(DomainError):
            self.paper()
        self.assertEqual(self.desk()["source"],"A newer draft")

    def test_edited_figure_can_only_branch_and_manual_attachment_is_protected(self):
        self.create(edited=True)
        item=self.chart()
        self.assertEqual(item["status"],"edited")
        self.accept(item)
        self.assertIn("red",self.lib.vector_image(self.pid,item["id"])["svg"])
        with self.assertRaises(DomainError):
            self.paper()

    def test_reviewed_pdf_survives_rebuild_restore_and_reopen(self):
        self.create()
        self.accept(self.chart())
        def build(raw):
            return dict(ok=True,pdf=base64.b64encode(b"%PDF-1.7\n"+raw+b"\n%%EOF\n").decode())
        with patch("local_research.compile_snapshot",return_value=build(b"reviewed")):
            proof = self.paper()
            self.publish(proof)
        with patch("local_research.compile_snapshot",return_value=build(b"rebuilt")):
            self.lib.compile_draft(self.pid,self.chat,"typ",2)
        self.assertNotEqual(self.lib.saved_build(self.pid,self.chat,"typ",2)["pdf"],proof["pdf"])
        self.apply(self.review(self.version,"restore"))
        self.lib = Library(self.home/"projects",[])
        item = self.call("versions")["versions"][1]
        record, = item["reviewed"]
        self.assertEqual(record,dict(kind="typ",rev=2,sha256=proof["pdfSha256"]))
        data = self.release("backup",reviewed=record)
        self.assertEqual(data["base64"],proof["pdf"])
        self.assertEqual(data["evidence"]["updates"],proof["updates"])
        for invalid in (dict(rev=1),dict(kind="tex"),dict(sha256="b"*64)):
            with self.assertRaises(DomainError):
                self.release("backup",reviewed=record|invalid)

    def test_edited_issue_does_not_block_another_chart(self):
        self.prepare()
        first = self.plot()
        second = self.plot(intent="b")
        result = self.approve(self.preview())
        self.version = self.apply(self.review(result["id"]))["id"]
        def charts():
            return {f["id"]:f for f in self.release()["publication"]["figures"]}
        active = self.accept(charts()[first["id"]])
        svg = self.lib.vector_image(self.pid,active["id"])["svg"]
        self.lib.save_vector(self.pid,active["id"],active["version"],svg.replace("#2563a5","red"))
        view = charts()
        self.assertEqual(view[first["id"]]["status"],"conflict")
        self.assertNotIn("reviewId",view[first["id"]])
        self.accept(view[second["id"]])

    def test_generated_references_in_examples_are_never_rewritten(self):
        self.create(generated=True)
        self.accept(self.chart())
        source = self.desk()["source"]
        name, = self.desk()["package"]["files"]
        for rev,example in enumerate(["\n`"+source+"`", "\n// "+source, "\n```\n"+source+"\n```"],1):
            self.lib.save_draft(self.pid,self.chat,"typ",rev,source+example)
            with patch("local_research.compile_snapshot",side_effect=AssertionError("ambiguous reference")):
                with self.assertRaises(DomainError):
                    self.release("paper-preview",kind="typ",rev=rev+1,names=[name])

    def test_unexpected_save_receipt_cannot_commit_a_build(self):
        self.create()
        self.accept(self.chart())
        build = dict(ok=True,pdf=base64.b64encode(b"%PDF-1.7\nfixture\n%%EOF\n").decode())
        with patch("local_research.compile_snapshot",return_value=build):
            for receipt in (dict(rev=1), dict(rev=3), dict(rev=2,workspace={"path":"other.typ"})):
                preview = self.paper()
                with patch("local_research.Desk.save_in",return_value=receipt),self.assertRaises(DomainError):
                    self.publish(preview)
                self.assertEqual(self.desk()["rev"],1)
                self.assertFalse(self.call("versions")["versions"][0].get("reviewed"))

    def test_generated_reference_and_failed_build_commit_are_atomic(self):
        self.create(generated=True)
        original = self.desk()
        chart = self.accept(self.chart())
        name, = original["package"]["files"]
        target = f"figure-{chart['id']}-{chart['version']}.svg"
        args = dict(kind="typ",rev=1,names=[name])
        build = dict(ok=True,pdf=base64.b64encode(b"%PDF-1.7\nfixture\n%%EOF\n").decode())
        with patch("local_research.compile_snapshot",return_value=build) as compiler:
            with self.assertRaises(DomainError):
                self.release("paper-preview",kind="typ",rev=1,names=[name,name])
            preview = self.release("paper-preview",**args)["preview"]
            self.assertTrue(preview["sourceChanged"])
            self.assertEqual(compiler.call_args.args[1], f'#image("{target}")')
            with patch("local_manuscript_package.store_build",side_effect=ValueError("interrupted")):
                with self.assertRaises((ValueError,DomainError)):
                    self.publish(preview)
            self.assertEqual(self.desk()["package"],original["package"])
            self.assertEqual(self.desk()["rev"],1)
            with self.assertRaises(DomainError):
                self.publish(preview)
            self.publish(self.release("paper-preview",**args)["preview"])
        self.assertEqual(self.desk()["source"],f'#image("{target}")')
        self.assertEqual(list(self.desk()["package"]["files"]),[target])

    def test_ambiguous_attachment_in_recompute_review_is_not_a_unique_source(self):
        self.prepare()
        image = self.plot()
        self.save(image)
        self.assertEqual(self.plot(intent="c")["svg"], image["svg"])
        impact = self.preview()["impact"]
        self.assertEqual(impact["papers"][0]["ambiguous"], ["chart.svg"])
        self.assertEqual(impact["attachmentScan"], {"batches":1,"checked":2,"total":2})

    def test_review_includes_affected_saved_attachment_and_expires_on_manuscript_change(self):
        self.prepare()
        self.image = self.plot()
        self.save(self.image)
        plan = self.preview()
        paper, = plan["impact"]["papers"]
        self.assertEqual((paper["kind"],paper["rev"],paper["attachments"]),("typ",1,["chart.svg"]))
        self.assertEqual(plan["impact"]["outputs"],["means.csv"])
        draft = self.desk()
        self.lib.save_draft(self.pid,self.chat,"typ",1,dict(source=draft["source"]+"\nUpdated.",package=draft["package"]))
        with self.assertRaises(DomainError):
            self.approve(plan)
        self.assertNotIn("lastRecompute",self.rpc())

    def test_second_cycle_uses_adopted_chart_and_current_attachment(self):
        self.create()
        new = self.accept(self.chart())
        with patch("local_research.compile_snapshot",return_value=dict(
                ok=True,pdf=base64.b64encode(b"%PDF-1.7\nfixture\n%%EOF\n").decode())):
            self.publish(self.paper())
        self.src.write_bytes(flow.UPDATED.replace(b"3,12",b"3,16"))
        plan = self.preview()
        self.assertEqual([f["id"] for f in plan["figures"]],[new["id"]])
        self.assertFalse(plan["figures"][0]["edited"])
        result = self.approve(plan)
        self.assertEqual(result["comparison"]["figures"][0]["status"],"changed")
        self.version = self.apply(self.review(result["id"]))["id"]
        view = self.release()["publication"]
        self.assertEqual(view["figures"][0]["status"],"update")
        self.assertEqual(view["manuscripts"][0]["attachments"][0]["status"],"update")
        self.assertNotEqual(new["id"],self.accept(view["figures"][0])["id"])

    def test_reverting_a_restore_does_not_revive_an_old_review(self):
        self.create()
        chart = self.chart()
        restore = self.apply(self.review(self.version,"restore"))
        self.apply(self.review(restore["id"],"restore"))
        self.assertEqual(self.output.read_bytes(),flow.NEW)
        with self.assertRaises(DomainError):
            self.accept(chart)

    def test_discovered_disk_source_and_timeout_never_write(self):
        self.create()
        self.accept(self.chart())
        build = dict(ok=True,pdf=base64.b64encode(b"%PDF-1.7\nfixture\n%%EOF\n").decode())
        with patch("local_research.compile_snapshot",return_value=build):
            preview = self.paper()
            with patch("workbench.program_review.time.monotonic",return_value=1e14):
                with self.assertRaises(DomainError):
                    self.publish(preview)
            self.assertEqual(self.desk()["rev"],1)
            preview = self.paper()
        disk = self.root / "main.typ"
        disk.write_bytes(b"local author draft")
        with self.assertRaises(DomainError):
            self.publish(preview)
        with patch("local_research.compile_snapshot",side_effect=AssertionError("linked disk source")):
            with self.assertRaises(DomainError):
                self.paper()
        self.assertEqual(disk.read_bytes(),b"local author draft")
        with self.lib.selected(self.pid) as (project,_,_),project.transaction() as db:
            self.assertEqual(db.execute("SELECT MAX(rev) FROM manuscripts WHERE chat=?",(self.chat,)).fetchone()[0],1)

    def test_claims_bind_exact_preview_lineage_and_acknowledgement(self):
        self.create()
        new = self.accept(self.chart())
        old = self.desk()
        package = old["package"]
        package["files"]["supp.typ"] = "Slope = 2."
        body = old["source"] + "\n回归斜率为 2.00。\n#include \"supp.typ\""
        self.lib.save_draft(self.pid,self.chat,"typ",1,dict(source=body,package=package))
        with patch("local_research.compile_snapshot",return_value=dict(
                ok=True,pdf=base64.b64encode(b"%PDF-1.7\nfixture\n%%EOF\n").decode())):
            preview = self.release("paper-preview",kind="typ",rev=2,names=["chart.svg"])["preview"]
        self.assertEqual(preview["claims"]["count"],2)
        self.assertEqual({h["file"] for h in preview["claims"]["hits"]},{"main.typ","supp.typ"})
        self.assertEqual(preview["updates"][0]["originalId"],self.image["id"])
        self.assertEqual(preview["updates"][0]["dataSha256"],hashlib.sha256(flow.NEW).hexdigest())
        with self.assertRaisesRegex(DomainError,"数值"):
            self.publish(preview)
        self.assertEqual(self.desk()["rev"],2)
        payload=dict(kind="typ",rev=2,names=["chart.svg"],reviewId=preview["reviewId"],
                     pdfSha256=preview["pdfSha256"],claimsChecked=True)
        for invalid in [[False],[0,0],[-1],[2],{"forged":"value"}]:
            with self.assertRaises(DomainError):
                self.release("paper-apply",claimBindings=invalid,**payload)
        self.release("paper-apply",claimBindings=[1],**payload)
        self.lib=Library(self.home/"projects",[])
        self.assertEqual(self.desk()["source"],body)
        row=self.call("versions")["versions"][0]
        self.assertEqual(row["charts"][0]["id"],new["id"])
        evidence=self.release("backup",reviewed=row["reviewed"][0])["evidence"]
        self.assertEqual(evidence["claims"]["count"],2)
        self.assertIs(evidence["claimsChecked"],True)
        binding, = evidence["bindings"]
        self.assertEqual((binding["file"],binding["line"],binding["column"]),("supp.typ",1,9))
        self.assertEqual((binding["metric"],binding["literal"],binding["after"]),("slope","2","3"))
        self.assertEqual(binding["adoptedId"],new["id"])
        self.assertEqual(binding["dataSha256"],hashlib.sha256(flow.NEW).hexdigest())
        self.assertEqual(row["papers"][0]["bindings"],[binding])
        self.assertEqual(evidence["resultId"],self.result["id"])
        self.assertEqual(evidence["archiveSha256"],self.result["archiveSha256"])
        self.assertEqual(row["papers"][0]["figures"][0]["id"],new["id"])
        self.assertEqual(row["papers"][0]["claimCount"],2)

    def test_legacy_review_is_readable_and_corrupt_evidence_never_authorizes_export(self):
        from local_result_versions import retain_pdf
        self.create()
        child = self.accept(self.chart())
        pdf = b"%PDF-1.4\narchived"
        digest = hashlib.sha256(pdf).hexdigest()
        change = dict(name="chart.svg",target="chart.svg",figureId=child["id"],version=child["version"],
                      oldSha256="1"*64,newSha256="2"*64)
        legacy = dict(versionId=self.version,pdfSha256=digest,snapshotSha256="a"*64,
                      baseRevision=1,updates=[change])
        with self.lib.selected(self.pid) as (project,_,_),project.transaction(write=True) as db:
            retain_pdf(db,self.version,"typ",2,legacy,pdf)
            mixed = dict(legacy,resultId="b"*32,archiveSha256=self.result["archiveSha256"])
            retain_pdf(db,self.version,"typ",3,mixed,pdf)
        self.lib = Library(self.home/"projects",[])
        row = self.call("versions")["versions"][0]
        damaged, paper = row["papers"]
        self.assertTrue(damaged["damaged"])
        self.assertIsNone(paper["claimCount"])
        self.assertIsNone(paper["figures"][0]["path"])
        selected, = row["reviewed"]
        with self.assertRaises(DomainError):
            self.release("backup",reviewed=dict(selected,rev=3))
        data = self.release("backup",reviewed=selected)
        self.assertEqual(base64.b64decode(data["base64"]),pdf)
        self.assertEqual(data["evidence"],legacy)
        with self.lib.selected(self.pid) as (project,_,_),project.transaction(write=True) as db:
            db.execute("UPDATE workflow_reviewed_papers SET evidence='{' WHERE adoption=?",(self.version,))
        row = self.call("versions")["versions"][0]
        self.assertEqual(row["reviewed"],[])
        self.assertTrue(row["papers"][0]["damaged"])
        with self.assertRaises(DomainError):
            self.release("backup",reviewed=selected)

    def test_verified_large_snapshot_can_recompute_without_changing_script_limits(self):
        with patch("workbench.tool_permissions.MAX_INSPECTED_SCRIPT_BYTES", 1024):
            self.check_series(1000)

    def test_reordered_observations_across_reopen(self):
        self.check_series(1000)

    def check_series(self,count,original_count=None,*,temporary=False):
        # The offline growth case is check_series(1_000_000, 100_000).
        original_count = original_count or count
        code = """from statistics import mean
import csv
with open('series.csv',encoding='utf-8') as f:
    reference=mean(int(r['value']) for r in csv.DictReader(f) if r['time']=='3')
updated=reference>7
with open('means.csv','w',encoding='utf8',newline='') as f:
    writer=csv.writer(f,lineterminator='\\n')
    writer.writerow(['response','time','id','group'] if updated else ['id','group','time','response'])
    for idx in (range({last},-1,-1) if updated else range({count})):
        sid=f'{{idx//4:06d}}'
        arm='AB'[idx%4//2]
        visit=idx%2
        value=reference if idx==39 else idx%17
        writer.writerow([value,visit,sid,arm] if updated else [sid,arm,visit,value])
""".format(last=count-1,count=original_count)
        self.prepare(code)
        original = self.output.read_bytes()
        result = self.approve(self.preview())
        self.lib = Library(self.home/"projects",[])
        def compare(**keys):
            return self.call("semantic",resultId=result["id"],path="means.csv",keys=keys,
                             temporaryIndex=temporary)["table"]
        ambiguous = compare(id="id")
        self.assertEqual(ambiguous["status"],"blocked")
        self.assertNotIn("changedRows",ambiguous)
        out = compare(id="id",group="group",time="time")
        self.assertEqual(out.get("indexMode","memory"),"temporary" if temporary else "memory")
        self.assertEqual(out["beforeSha256"],hashlib.sha256(original).hexdigest())
        self.assertEqual(out["afterSha256"],result["outputs"][0]["afterSha256"])
        self.assertEqual((out["matchedRows"],out["movedRows"]),(original_count,original_count))
        self.assertEqual((out["changedRows"],out["changedCells"],out["addedRows"],out["removedRows"]),
                         (1,1,count-original_count,0))
        self.assertEqual(out["changes"],[dict(key=["000009","B","1"],column="response",before="7",
                                              after="9",delta="2",beforeRow=40,afterRow=count-39)])
        self.assertEqual(self.output.read_bytes(),original)
        self.assertEqual(self.checkpoint.read_bytes(),self.original)
        return result, out

    def test_semantic_reentry_stops_before_opening_another_index_and_releases_after_error(self):
        self.create()
        args=dict(resultId=self.result["id"],path="means.csv",keys=dict(id="x"))
        def duplicate(*pos,**options):
            inspect.side_effect = AssertionError("allocated a second index")
            with self.assertRaisesRegex(DomainError,"正在核对"):
                self.call("semantic",**args)
            raise ValueError("synthetic failure")
        with patch("local_semantic_compare.inspect",side_effect=duplicate) as inspect:
            with self.assertRaises(DomainError):
                self.call("semantic",**args)
        self.assertEqual(self.call("semantic",**args)["table"]["matchedRows"],3)

    def test_semantic_inspection_is_scoped_to_the_archive_and_not_the_live_data(self):
        self.create()
        self.output.write_bytes(b"unsafe\nvalue\n")
        args=dict(resultId=self.result["id"],path="means.csv",keys=dict(id="x"))
        compared=self.call("semantic",**args)["table"]
        self.assertEqual((compared["matchedRows"],compared["changedCells"]),(3,1))
        for change in (dict(path="../means.csv"),dict(path="series.csv"),dict(resultId="b"*32)):
            with self.assertRaises(DomainError):
                self.call("semantic",**(args|change))
