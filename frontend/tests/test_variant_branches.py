"""A real two-program handoff in a disposable desktop project, using real local scripts."""
import base64
from hashlib import sha256
from io import BytesIO
import json
from unittest import TestCase
from unittest.mock import patch
from zipfile import ZipFile

from frontend.tests import test_workflow_delivery as base
from sciauto.contracts import DomainError
from workbench import agent_tools


def operation(name, source, target, number, after):
    code = (f"from pathlib import Path\nthreshold = {number}\n"
            f"with open({source!r}) as data: value = int(data.read())\n"
            f"Path({target!r}).write_text(str(value * threshold), encoding='utf8')")
    return dict(id=name, tool="sciauto_run_python", inputs=[source], outputs=[target], after=after,
                args=dict(code=code, checkpoint_id=name, use_docker=False))


class Branches(TestCase):
    setUp = base.Delivery.setUp
    rpc = base.Delivery.rpc

    def baseline(self):
        (self.root/"input.csv").write_bytes(b"5")
        nodes = [operation("scale","input.csv","step.csv",3,[]),
                 operation("reduce","step.csv","out.csv",4,["scale"]),
                 dict(id="unrelated",tool="sciauto_read_file",args=dict(path="series.csv"))]
        self.rpc("workflow-create",nodes=nodes)
        reply = self.rpc("workflow-node",nodeOp="resume_workflow")
        for _ in range(2):
            review = reply["programReview"]
            approval = dict(reviewId=review["reviewId"],workflowRevision=review["workflowRevision"],
                            nodes=[n["id"] for n in review["nodes"]])
            reply = self.rpc("workflow-node",nodeOp="resume_workflow",programApproval=approval,
                             workflowRevision=review["workflowRevision"])
            if not reply.get("programReview"):
                break
        self.assertEqual(reply["topology"]["status"],"complete")
        version = self.rpc("workflow-experiment-record",workflowRevision=reply["topology"]["workflowRevision"])["item"]["id"]
        draft = self.experiment("fork",versionId=version,intent="f"*32)
        self.identity = {k:draft[k] for k in ("workflowId","workflowRevision","versionId")}

    def experiment(self, op, **args):
        request = dict(action="workflow-experiment-"+op, chat=self.chat, **args)
        return self.lib.lab_resources(self.pid,"r18-front",request)

    def derive(self, key, expected):
        changes = {key:{"threshold":"2"}}
        plan = self.experiment("variant-preview",**self.identity,changes=changes)["plan"]
        self.assertEqual([s["id"] for s in plan["nodes"]],expected)
        self.assertEqual(set(plan["kept"]),{"scale","reduce","unrelated"}-set(expected))
        self.assertEqual({p["node"] for p in plan["parameters"]},{"scale","reduce"})
        approval = dict(reviewId=plan["reviewId"],nodes=expected)
        result = self.experiment("variant-run",**self.identity,changes=changes,approval=approval)["result"]
        self.assertEqual(result["metrics"],[])
        receipt = self.experiment("variant-result",**self.identity,resultId=result["id"])
        bundle = base64.b64decode(receipt["base64"],validate=True)
        self.assertEqual(sha256(bundle).hexdigest(),result["archiveSha256"])
        with ZipFile(BytesIO(bundle)) as archive:
            manifest = json.loads(archive.read("manifest.json"))
            self.assertEqual([r["node"] for r in manifest["executions"]],expected)
            return {name:archive.read(name) for name in archive.namelist() if name.startswith(("before/","after/"))}

    def test_producer_edit_rebinds_consumer_and_consumer_edit_reuses_only_verified_parent(self):
        self.baseline()
        self.assertEqual(self.derive("scale",["scale","reduce"]),
                         {"before/step.csv":b"15","before/out.csv":b"60","after/step.csv":b"10","after/out.csv":b"40"})
        self.assertEqual(self.derive("reduce",["reduce"]),{"before/out.csv":b"60","after/out.csv":b"30"})
        for name,value in [("step.csv",b"15"),("out.csv",b"60"),("input.csv",b"5"),("series.csv",base.SOURCE)]:
            self.assertEqual((self.root/name).read_bytes(),value)

    def test_unreadable_history_blocks_the_view_and_dispatch_without_leaking_other_paths(self):
        self.baseline()
        with self.lib.lane_reader(self.pid) as (project,lease,_), project.transaction(write=True) as db:
            project.authorize(db,lease,"write")
            db.execute("UPDATE experiment_versions SET checksum=?",("0"*64,))
        args = {key:self.identity[key] for key in ("workflowId","workflowRevision")}
        def rpc(action, **extra):
            return self.lib.lab_resources(self.pid,"r18-front",dict(action=action,chat=self.chat,**args,**extra))
        view = rpc("workflow-topology")
        self.assertEqual(view["outputProtection"],dict(blocked=True,paths=[]))
        with patch.object(agent_tools,"execute_tool",side_effect=AssertionError("dispatched")):
            with self.assertRaises(DomainError) as failure:
                rpc("workflow-node",nodeOp="resume_workflow")
        self.assertEqual(failure.exception.code,"experiment_protection_unavailable")
        self.assertEqual((self.root/"out.csv").read_bytes(),b"60")
