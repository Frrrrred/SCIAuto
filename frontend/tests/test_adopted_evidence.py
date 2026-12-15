"""A later chart must still depend on the inputs that produced the adopted result."""
import hashlib
from os.path import normcase
import sqlite3
from types import SimpleNamespace
from unittest import TestCase
from unittest.mock import patch

import local_adopted_evidence as adopted
import local_result_versions as records
from workbench import file_evidence
from frontend.tests import test_result_versions as versions
from frontend.tests.test_selective_recompute import NEW, UPDATED


class AdoptedEvidence(TestCase):
    def setUp(self):
        case = self.case = versions.Versions()
        self.addCleanup(case.doCleanups)
        case.setUp()
        self.version = case.apply(case.review(case.sample()))
        self.image = case.plot()
        self.scope = case.pid, case.chat, self.image["id"], self.image["version"]

    def source(self):
        return self.case.lib.science_version(*self.scope)["sourceData"]

    def links(self):
        return self.case.rpc(verifyFiles=True, includeImpact=True, workflowRevision=self.case.revision)["impact"]

    def test_shared_bytes_are_hashed_once_per_summary_and_rechecked_on_the_next(self):
        original = hashlib.file_digest
        reads = []
        def counted(*args, **kwargs):
            result = original(*args, **kwargs)
            reads.append(result.hexdigest())
            return result
        with patch.object(hashlib, "file_digest", side_effect=counted):
            for attempt in range(2):
                reads.clear()
                if attempt:
                    self.case.src.write_bytes(UPDATED + b"4,13\n")
                data = self.case.rpc(verifyFiles=True, includeImpact=True, resultsOnly=True,
                                     workflowRevision=self.case.revision)["impact"]
                self.assertEqual(data["pendingNodes"], ["means", "verify"] if attempt else [])
                counts = {p.name:reads.count(hashlib.sha256(p.read_bytes()).hexdigest())
                          for p in (self.case.src, self.case.output, self.case.root/"unrelated.csv")}
                self.assertEqual(counts, {"series.csv":1, "means.csv":1, "unrelated.csv":1})

    def test_approved_branch_differences_remain_visible_but_only_new_edits_are_pending(self):
        initial = self.links()
        self.assertIn("means",initial["changedNodes"])
        self.assertEqual(initial["pendingNodes"],[])
        self.assertEqual(initial["bindings"],[])
        self.assertEqual(initial["steps"][0],dict(node="means",inputs=["series.csv"],outputs=["means.csv"]))
        self.case.src.write_bytes(UPDATED+b"4,12\n")
        changed = self.links()
        self.assertEqual(changed["pendingNodes"],["means","verify"])
        self.case.src.write_bytes(UPDATED)
        (self.case.root/"unrelated.csv").write_bytes(b"a,b\n2,4\n")
        other = self.links()
        self.assertEqual(other["pendingNodes"],["keep"])
        self.assertFalse(other["figures"][0]["affected"])

    def test_adopted_output_and_attached_plot_follow_later_input_edits(self):
        case = self.case
        case.save(self.image)
        self.assertEqual(self.source().get("upstream", {}).get("status"), "current")
        initial = self.links()
        self.assertFalse(initial["figures"][0]["affected"])
        self.assertEqual(initial["manuscripts"][0]["attachments"][0]["id"], self.image["id"])
        case.src.write_bytes(UPDATED + b"4,13\n")
        self.assertEqual(self.source()["status"], "current")
        self.assertEqual(self.source()["upstream"]["status"], "changed")
        attached = case.lib.science_attachment(*self.scope)
        self.assertEqual(attached["sourceData"]["upstream"]["status"], "changed")
        self.assertTrue(self.links()["figures"][0]["affected"])
        self.assertEqual(case.output.read_bytes(), NEW)
        self.assertEqual(case.checkpoint.read_bytes(), case.original)

    def test_identical_bytes_in_a_new_file_cannot_clear_a_review(self):
        case = self.case
        old = case.root / "untouched.csv"
        case.output.rename(old)
        case.output.write_bytes(old.read_bytes())
        data = self.links()
        self.assertEqual(data["pendingNodes"],["means","verify"])
        self.assertTrue(data["figures"][0]["affected"])
        self.assertNotEqual(self.source()["upstream"]["status"],"current")

    def test_rollback_does_not_clear_retired_plot_warning(self):
        case = self.case
        case.apply(case.review(self.version["id"], "restore"))
        self.assertEqual(self.source()["status"], "changed")
        self.assertTrue(self.links()["figures"][0]["affected"])
        case.output.write_bytes(NEW)
        self.assertNotEqual(self.source()["upstream"]["status"], "current")

    def test_adopted_table_loses_recompute_proof_when_its_archive_is_damaged(self):
        case = self.case
        case.src.write_bytes(UPDATED+b"4,13\n")
        verified = case.preview()
        self.assertEqual(verified["verifiedOutputs"]["means.csv"],self.version["files"][0]["afterSha256"])
        self.assertEqual(verified["outputBaselines"][0]["source"],"adopted")
        self.assertEqual(verified["outputBaselines"][0]["workingSha256"],self.version["files"][0]["afterSha256"])
        with case.lib.selected(case.pid) as (project,_,_),project.transaction(write=True) as db:
            db.execute("UPDATE workflow_comparisons SET bundle=x'00'")
        from sciauto.contracts import DomainError
        with self.assertRaisesRegex(DomainError,"采用记录"):
            case.preview()
        self.assertEqual(case.output.read_bytes(),NEW)
        self.assertEqual(case.checkpoint.read_bytes(),case.original)

    def test_corrupt_comparison_never_certifies_an_adopted_output(self):
        case = self.case
        with case.lib.selected(case.pid) as (project, _, _), project.transaction(write=True) as db:
            db.execute("UPDATE workflow_comparisons SET bundle=x'00'")
        self.assertEqual(self.source()["upstream"]["status"], "unverified")
        result = self.links()
        self.assertTrue(result["partial"])
        self.assertTrue(result["figures"][0]["affected"])

    def test_explicit_recheck_exceeds_automatic_inspection_budget(self):
        with patch("local_adopted_evidence.AUTO_HISTORY", 0):
            self.assertEqual(self.source()["upstream"]["status"], "unverified")
            checked = self.case.lib.science_attachment(*self.scope)
            self.assertEqual(checked["sourceData"]["upstream"]["status"], "current")

    def test_unrelated_kept_branch_does_not_invalidate_adopted_plot(self):
        (self.case.root / "unrelated.csv").write_bytes(b"x,y\n1,9\n")
        self.assertEqual(self.source()["upstream"]["status"], "current")
        self.assertFalse(self.links()["figures"][0]["affected"])

    def test_changed_checkpoint_cannot_confirm_original_adoption(self):
        self.case.rpc("workflow-node", nodeOp="rerun_node", node="means", executeNow=False)
        self.assertEqual(self.source()["upstream"]["status"], "unverified")


class ReceiptChecks(TestCase):
    def test_history_filters_scope_matches_only_exact_bytes_and_respects_read_budget(self):
        db = sqlite3.connect(":memory:")
        self.addCleanup(db.close)
        db.row_factory = sqlite3.Row
        scope = "chat", "series", "f"*64
        row = dict(path="Data.csv", beforeSha256="old", afterSha256="new")
        key = records.stage(db, scope, dict(intent="adopt", sourceId="a"*32, files=[row]), {"Data.csv":b"old"})
        size = db.execute("SELECT length(summary) FROM workflow_versions").fetchone()[0]
        identity = normcase("Data.csv"), "new"
        def view(remaining=size, chat="chat", selected=identity, workflow="series"):
            return adopted.history(db, chat, SimpleNamespace(remaining=remaining), identity=selected, workflow=workflow)
        self.assertEqual(view(), {("series", identity):None})
        db.execute("UPDATE workflow_versions SET status='done'")
        self.assertEqual(view()[("series", identity)]["id"], key)
        self.assertEqual(view(selected=None), view(None))
        self.assertFalse(view(chat="other"))
        self.assertFalse(view(workflow="other"))
        self.assertFalse(view(selected=("Data.csv", "old")))
        with self.assertRaises(file_evidence.Deferred):
            view(size-1)
        db.execute("UPDATE workflow_versions SET status='conflict'")
        self.assertFalse(view())
        db.execute("UPDATE workflow_versions SET status='done'")
        records.stage(db, ("chat","second","c"*64), dict(intent="adopt",sourceId="b"*32,files=[row]),
                      {"Data.csv":b"old"})
        self.assertEqual(view(None), {("series",identity):None})

    def test_omitted_input_and_changed_archive_identity_fail_closed(self):
        row = dict(path="a.csv", beforeSha256="old", afterSha256="new")
        record = dict(files=[row])
        result = dict(nodes=["a"], outputs=[row])
        step = dict(id="a", inputs=["input.csv"], outputs=["a.csv"])
        trace = dict(rows=[dict(id="a", inputs={"input.csv":"start"}, outputs={"a.csv":"old"})])
        manifest = dict(steps=[step], inputs={"input.csv":"latest"}, previousOutputs={"a.csv":"old"},
                        files={"after/a.csv":"new"})
        self.assertEqual(adopted._identities(record, result, manifest, trace), {"input.csv":"latest", "a.csv":"new"})
        for modification in (dict(inputs={}), dict(previousOutputs={}), dict(steps=[dict(step, inputs=[])]),
                             dict(steps=[dict(step, outputs=[])]), dict(files={"after/a.csv":"other"})):
            with self.assertRaises(file_evidence.Deferred):
                adopted._identities(record, result, manifest | modification, trace)
        with self.assertRaises(file_evidence.Deferred):
            adopted._identities(dict(files=[]), result, manifest, trace)


class RetainedParent(TestCase):
    def test_later_change_to_kept_producer_invalidates_adopted_child(self):
        from frontend.tests.test_workflow_delivery import SOURCE
        case = versions.Versions()
        self.addCleanup(case.doCleanups)
        case.setUp()
        correction = case.root / "correction.txt"
        correction.write_bytes(b"0")
        case.two_scripts(dict(id="adjust", tool="sciauto_run_python", after=["means"],
            inputs=["means.csv", "correction.txt"], outputs=["adjusted.csv"],
            args=dict(checkpoint_id="adjust", use_docker=False,
                code="import csv\ndelta=int(open('correction.txt').read())\n"
                     "rows=csv.DictReader(open('means.csv'))\n"
                     "with open('adjusted.csv','w',newline='') as out:\n"
                     "    csv.writer(out).writerows([['x','y']]+[[row['x'],int(row['y'])+delta] for row in rows])")))
        case.src.write_bytes(SOURCE)
        correction.write_bytes(b"2")
        result = case.approve(case.preview())
        self.assertEqual(result["kept"], ["means"])
        version = case.apply(case.review(result["id"]))["id"]
        case.call("publication",versionId=version)
        image = case.plot("adjusted.csv")
        def status():
            reply = case.lib.science_version(case.pid, case.chat, image["id"], image["version"])
            return reply["sourceData"]["upstream"]["status"]
        self.assertEqual(status(), "current")
        case.src.write_bytes(UPDATED)
        from sciauto.contracts import DomainError
        with self.assertRaises(DomainError):
            case.call("publication",versionId=version)
        self.assertEqual(status(), "changed")
        links = case.rpc(verifyFiles=True, includeImpact=True, workflowRevision=case.revision)["impact"]
        self.assertTrue(links["figures"][0]["affected"])
