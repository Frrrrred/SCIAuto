"""Verify archive meaning as well as file bytes, using local synthetic projects."""
import hashlib
import json
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase
import zipfile

from workbench import research_contracts as rf


class DeliveryManifest(TestCase):
    def setUp(self):
        self.root=Path(self.enterContext(TemporaryDirectory())).resolve()
        self.path=self.root/"review.zip"
        (self.root/"estimate.txt").write_bytes(b"4")
        self.report=rf.export_evidence_bundle(self.root,self.path.name)
        with zipfile.ZipFile(self.path) as z:
            self.meta=json.loads(z.read("manifest.json"))

    def verify(self,meta):
        candidate=self.root/"candidate.zip"
        with zipfile.ZipFile(candidate,"w") as z:
            z.writestr("manifest.json",json.dumps(meta) if isinstance(meta,dict) else meta)
            z.writestr("workspace/estimate.txt",b"4")
        return rf.verify_evidence_bundle(candidate)

    def test_a_snapshot_cannot_be_relabelled_as_an_executed_scientific_run(self):
        self.assertTrue(rf.verify_evidence_bundle(self.path)["ok"])
        for patch in ({"kind":"run-bundle"},{"schemaVersion":3},{"schemaVersion":2.0},{"fileCount":True},
                      {"runRecordSha256":"0"*64},{"runRecord":{}},{"runRecord":None,"runRecordSha256":"0"*64},
                      {"files":[self.meta["files"][0]|{"bytes":True}]}):
            with self.subTest(patch=patch):
                self.assertFalse(self.verify(self.meta|patch)["ok"])
        ambiguous='{"kind":"run-bundle",'+json.dumps(self.meta)[1:]
        self.assertFalse(self.verify(ambiguous)["ok"])

    def test_a_valid_run_can_be_bound_to_the_expected_record(self):
        record={"run":"experiment","contract":"workflow","required":[
            {"path":"estimate.txt","sha":hashlib.sha256(b"4").hexdigest()}]}
        report=rf.export_evidence_bundle(self.root,"run.zip","workflow",run_record=record)
        self.assertTrue(report["selfVerified"])
        verify=rf.verify_evidence_bundle
        self.assertTrue(verify(self.root/"run.zip",expected_record=record)["ok"])
        self.assertFalse(verify(self.root/"run.zip",expected_record=record|{"run":"another"})["ok"])
        altered=record|{"contract":"another"}
        meta=self.meta|dict(kind="run-bundle",runRecord=altered,runRecordSha256=rf._record_digest(altered))
        self.assertFalse(self.verify(meta)["ok"])

    def test_an_archived_original_keeps_its_versioned_path_and_needs_a_run_id(self):
        sha=hashlib.sha256(b"4").hexdigest()
        path="inputs/"+sha+"/estimate.txt"
        rows=[dict(path=path,sha256=sha,bytes=1)]
        original=dict(path="estimate.txt",sha=sha,archivePath=path)
        for run in ("experiment",None,""):
            record=dict(run=run,required=[original])
            meta=self.meta|dict(kind="run-bundle",runRecord=record,runRecordSha256=rf._record_digest(record),
                                files=rows,bundleDigest=rf._compute_bundle_digest(rows))
            candidate=self.root/"original.zip"
            with zipfile.ZipFile(candidate,"w") as z:
                z.writestr("manifest.json",json.dumps(meta))
                z.writestr(path,b"4")
            self.assertEqual(rf.verify_evidence_bundle(candidate)["ok"],bool(run))

    def test_required_items_must_describe_this_exact_run_and_its_files(self):
        sha=hashlib.sha256(b"4").hexdigest()
        for required in (None,[],[None],[{"path":"elsewhere","sha":sha,"archivePath":"workspace/estimate.txt"}],
                         [{"path":"estimate.txt","sha":sha,"archivePath":[]}]):
            with self.subTest(required=required):
                record={"run":"experiment","required":required}
                meta=self.meta|dict(kind="run-bundle",runRecord=record,runRecordSha256=rf._record_digest(record))
                self.assertFalse(self.verify(meta)["ok"])

    def test_disposable_caches_and_private_resume_state_stay_out_of_project_snapshot(self):
        for rel in (".sciauto-progress/run.bin",".sciauto-progress-old.bin","src/__pycache__/analysis.pyc",
                    ".venv/pyvenv.cfg",".venv/Lib/site-packages/extra.py","src/analysis.py"):
            path=self.root/rel
            path.parent.mkdir(parents=True,exist_ok=True)
            path.write_bytes(b"synthetic")
        report=rf.export_evidence_bundle(self.root,self.path.name)
        self.assertTrue(report["selfVerified"])
        with zipfile.ZipFile(self.path) as z:
            self.assertEqual(set(z.namelist()),{"manifest.json","workspace/estimate.txt","workspace/src/analysis.py"})
        self.assertTrue({".venv/",".sciauto-progress/","src/__pycache__/"} <= {r["path"] for r in report["omitted"]})
