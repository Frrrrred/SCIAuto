"""Rehearse safe copy execution on disposable local scientific data."""
import hashlib
from io import BytesIO
import base64
import json
from unittest import TestCase
from unittest.mock import patch
from zipfile import ZipFile

from frontend.tests import test_experiment_variant as base
from workbench import agent_tools


class LargeCopy(TestCase):
    setUp = base.Variants.setUp
    request = base.Variants.request
    seed = base.Variants.seed
    call = base.Variants.call
    approval = base.Variants.approval
    dispatch = base.Variants.dispatch
    preview = base.Variants.preview
    prepare = base.Variants.prepare

    def derived(self, code, payload=b"3"):
        spec = self.seed(source="series.csv",code=code,output="scores.csv",output_bytes=payload)
        saved = self.call("record",**spec)["item"]["id"]
        fork = self.call("fork",versionId=saved,intent="a"*32)
        self.ids = {k:fork[k] for k in ("workflowId","workflowRevision","versionId")}

    def run_original(self, code):
        def rpc(action, **extra):
            request = dict(action=action,chat=self.chat,workflowId="large",**extra)
            return self.lib.lab_resources(self.pid,"r18-front",request)
        nodes = [dict(id="calculate",tool="sciauto_run_python",inputs=["series.csv"],outputs=["scores.csv"],
                      args=dict(code=code,checkpoint_id="score",use_docker=False)),
                 dict(id="verify",tool="sciauto_read_file",after=["calculate"],args=dict(path="scores.csv"))]
        rpc("workflow-create",nodes=nodes)
        review = rpc("workflow-node",nodeOp="resume_workflow")["programReview"]
        decision = dict(reviewId=review["reviewId"],workflowRevision=review["workflowRevision"],nodes=["calculate"])
        run = rpc("workflow-node",nodeOp="resume_workflow",programApproval=decision,
                  workflowRevision=review["workflowRevision"])["topology"]
        self.assertEqual(run["status"],"complete",run)
        saved = rpc("workflow-experiment-record",workflowRevision=run["workflowRevision"])["item"]["id"]
        fork = self.call("fork",versionId=saved,intent="f"*32)
        self.ids = {k:fork[k] for k in ("workflowId","workflowRevision","versionId")}

    def test_over_32_mib_table_is_streamed_and_never_embedded_in_result(self):
        source = self.root/"series.csv"
        row = b"1.23456789012345,2.34567890123456,3.45678901234567,4.56789012345678\n"
        block = row * 4096
        with source.open("xb") as stream:
            stream.write(b"a,b,c,d\n")
            for _ in range(121):
                stream.write(block)
        size = source.stat().st_size
        self.assertGreater(size,32<<20)
        with source.open("rb") as f:
            expected = hashlib.file_digest(f,"sha256").hexdigest()
        code = ("from pathlib import Path\nthreshold = 3\nwith open('series.csv','rb') as f:\n"
                "    next(f)\n    hits = sum(float(row.split(b',')[1]) > threshold for row in f)\n"
                "Path('scores.csv').write_text(str(hits), encoding='utf8')")
        self.run_original(code)
        with patch.object(agent_tools,"execute_tool",side_effect=AssertionError("preview ran code")):
            plan = self.preview()["plan"]
        self.assertEqual(plan["isolation"],dict(schemaVersion=1,policy="declared-local-v1",digest="sha256",
                         inputBytes=size,originalBytes=1,chunkBytes=1<<20))
        self.assertEqual(plan["bytes"],size+1)
        self.assertEqual(plan["largeReferences"],["series.csv"])
        result = self.dispatch(plan)["result"]
        self.assertEqual(result["environment"],plan["environment"])
        self.assertEqual(result["isolation"],plan["isolation"])
        archive = self.call("variant-result",**self.ids,resultId=result["id"])
        raw = base64.b64decode(archive["base64"],validate=True)
        self.assertLess(len(raw),65536)
        with ZipFile(BytesIO(raw)) as z:
            manifest = json.loads(z.read("manifest.json"))
            self.assertEqual(manifest["environment"],plan["environment"])
            self.assertEqual(manifest["isolation"],plan["isolation"])
            self.assertEqual(manifest["inputs"],{"series.csv":expected})
            self.assertEqual(z.read("before/scores.csv"),b"0")
            self.assertEqual(z.read("after/scores.csv"),str(4096*121).encode())
        with source.open("rb") as f:
            self.assertEqual(hashlib.file_digest(f,"sha256").hexdigest(),expected)
        self.assertEqual((self.root/"scores.csv").read_bytes(),b"0")
        print("verified source bytes",size,"SHA256",expected,"ZIP bytes",len(raw))

    def test_local_environment_change_rejects_old_approval_before_execution(self):
        import os
        self.prepare()
        with patch.dict(os.environ, CUDA_VISIBLE_DEVICES=""):
            plan = self.preview()["plan"]
        with patch.dict(os.environ, CUDA_VISIBLE_DEVICES="0"), patch.object(
                agent_tools,"execute_tool",side_effect=AssertionError("stale approval")):
            self.dispatch(plan,status=409)
        self.assertEqual(self.preview()["recent"],[])

    def test_environment_drift_during_execution_discards_completed_outputs(self):
        import os
        from workbench import workflow_recompute as runs
        self.prepare()
        execute = runs._execute
        def changed(*args):
            result = execute(*args)
            os.environ["CUDA_VISIBLE_DEVICES"] = "0"
            return result
        with patch.dict(os.environ,CUDA_VISIBLE_DEVICES=""), patch.object(runs,"_execute",side_effect=changed):
            failed = self.dispatch(self.preview()["plan"],status=409)
            self.assertIn("CUDA",failed["error"])
        self.assertEqual(self.preview()["recent"],[])
        self.assertEqual((self.root/"variant_run.json").read_bytes(),self.original)

    def test_attempted_undeclared_write_cannot_be_caught_and_published(self):
        (self.root/"series.csv").write_bytes(b"a,b\n1,2\n")
        code = ("from pathlib import Path\nthreshold = 3\nwith open('series.csv') as f: f.read()\n"
                "try:\n    Path('unapproved.txt').write_text('other')\nexcept Exception: pass\n"
                "Path('scores.csv').write_text(str(threshold),encoding='utf8')")
        self.derived(code)
        failure = self.dispatch(self.preview()["plan"],status=409)
        self.assertIn("未授权",failure["error"])
        self.assertEqual(self.preview()["recent"],[])
        self.assertFalse((self.root/"unapproved.txt").exists())
        self.assertEqual((self.root/"scores.csv").read_bytes(),b"3")
