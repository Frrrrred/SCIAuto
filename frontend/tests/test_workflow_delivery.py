"""Offline desktop flow from a declared input and an approved script to a portable plot."""
import base64
import hashlib
import io
import json
import os
import subprocess
import sys
from pathlib import Path
import tempfile
from unittest import TestCase
from unittest.mock import patch
import zipfile

from local_backend import Library
from workbench import agent_tools, dag_executor as dag, research_contracts


SOURCE = b"time,value\n1,2\n1,4\n2,4\n2,6\n3,6\n3,8\n"
CODE = """from pathlib import Path
import csv
from statistics import mean
groups = {}
with open('series.csv', encoding='utf-8') as src:
    for row in csv.DictReader(src):
        groups.setdefault(int(row['time']), []).append(int(row['value']))
with open('means.csv', 'w', encoding='utf-8', newline='') as dest:
    csv.writer(dest,lineterminator='\\n').writerows([['x','y']] + [[t,mean(v)] for t,v in sorted(groups.items())])
print('private output not part of the verification manifest')
"""


class Delivery(TestCase):
    def setUp(self):
        self.home=Path(self.enterContext(tempfile.TemporaryDirectory())).resolve()
        self.enterContext(patch.dict(os.environ, SCIAUTO_BLIND_VAULT_DIR=str(self.home/"vault")))
        self.enterContext(patch.object(agent_tools,"_host_has_real_scancel",return_value=False))
        self.enterContext(patch("workbench.container_rpc.can_use_project_sandbox",return_value=False))
        self.lib=Library(self.home/"projects",[])
        created=self.lib.create("时序统计")
        self.pid=created["id"]
        self.root=Path(created["workdir"])
        self.chat=self.lib.new_chat(self.pid)["id"]
        self.src=self.root/"series.csv"
        self.src.write_bytes(SOURCE)
        self.output=self.root/"means.csv"

    def rpc(self, action="workflow-topology", **extra):
        return self.lib.lab_resources(self.pid,"r18-front",dict(action=action,chat=self.chat,workflowId="series",**extra))

    def run_analysis(self):
        nodes=[dict(id="means",tool="sciauto_run_python",inputs=["series.csv"],outputs=["means.csv"],
                    args=dict(code=CODE,checkpoint_id="average",use_docker=False)),
               dict(id="verify",after=["means"],tool="sciauto_read_file",args=dict(path="means.csv"))]
        self.rpc("workflow-create",nodes=nodes)
        review=self.rpc("workflow-node",nodeOp="resume_workflow")["programReview"]
        revision=review["workflowRevision"]
        approval=dict(reviewId=review["reviewId"],workflowRevision=revision,nodes=["means"])
        return self.rpc("workflow-node",nodeOp="resume_workflow",workflowRevision=revision,programApproval=approval)["topology"]

    def simple_flow(self):
        nodes=[dict(id="input",tool="sciauto_read_file",args={"path":"series.csv"}),
               dict(id="check",after=["input"],tool="sciauto_read_file",args={"path":"series.csv"})]
        self.rpc("workflow-create",nodes=nodes)
        result=self.rpc("workflow-node",nodeOp="resume_workflow")
        self.assertEqual(result["topology"]["status"],"complete",result)

    def test_approved_script_reopens_and_exports_the_matching_data_and_editable_figure(self):
        flow=self.run_analysis()
        self.assertEqual(flow["status"],"complete",flow)
        self.assertEqual(self.output.read_bytes(),b"x,y\n1,3\n2,5\n3,7\n")
        self.assertEqual(self.src.read_bytes(),SOURCE)
        self.lib=Library(self.home/"projects",[])
        item=next(x for x in self.lib.members(self.pid,"")["items"] if x["name"]=="means.csv")
        meta=self.lib.data_fields(self.pid,self.chat,item)
        result=self.lib.data_figure(self.pid,self.chat,item,meta["sha256"],"f"*32,
                    dict(x="x",y="y",xUnit="s",yUnit="m",method="ols"))
        self.assertEqual([result["stats"][k] for k in ("slope","intercept")],["2","1"])
        image=self.lib.vector_image(self.pid,result["id"])
        package=self.lib.figure_package(self.pid,self.chat,result["id"],image["version"])
        with zipfile.ZipFile(io.BytesIO(base64.b64decode(package["base64"]))) as archive:
            manifest=json.loads(archive.read("manifest.json"))
            # Only run the locally generated built-in renderer from this synthetic project.
            from workbench.figure_archive import driver
            self.assertEqual(archive.read("render.py"),driver(manifest["recipe"]).encode())
            replay=subprocess.run([sys.executable,"-I","-B","-c",archive.read("render.py").decode()],
                                  input=archive.read("input.json"),capture_output=True,cwd=self.home,timeout=15)
            self.assertEqual(replay.returncode,0,replay.stderr)
            self.assertEqual(json.loads(replay.stdout)["svg"],image["svg"])
            self.assertEqual(manifest["analysis"]["statistics"],result["stats"])
            self.assertEqual(archive.read("original.csv"),self.output.read_bytes())
            self.assertEqual(archive.read("figure.svg"),image["svg"].encode())
            for name,sha in manifest["files"].items():
                self.assertEqual(hashlib.sha256(archive.read(name)).hexdigest(),sha)
        report=self.rpc()["evidence"]
        self.assertEqual(report["status"],"verified")
        producer=next(node for node in report["nodes"] if node["id"]=="means")
        self.assertEqual(producer["inputs"]["series.csv"],hashlib.sha256(SOURCE).hexdigest())
        self.assertEqual(producer["outputs"]["means.csv"],manifest["files"]["original.csv"])
        self.assertEqual(producer["runtime"]["transport"],"host")
        self.assertEqual(producer["codeSha256"],hashlib.sha256(CODE.encode()).hexdigest())
        self.assertNotIn("private output",json.dumps(report))
        (self.root/"analysis.figure").write_bytes(base64.b64decode(package["base64"]))
        (self.root/"run.json").write_text(json.dumps(report),encoding="utf8")
        snapshot=research_contracts.export_evidence_bundle(self.root,"release.zip")
        self.assertFalse(snapshot["scientificVerified"])
        self.assertTrue(research_contracts.verify_evidence_bundle(self.root/"release.zip")["ok"])
        with zipfile.ZipFile(self.root/"release.zip") as package_zip:
            for rel in ("analysis.figure","run.json","series.csv","means.csv"):
                self.assertEqual(package_zip.read("workspace/"+rel),(self.root/rel).read_bytes())
        self.output.write_bytes(b"changed")
        self.assertEqual(self.rpc()["evidence"]["changedNodes"],["means","verify"])

    def test_recheck_changed_input_is_read_only_and_never_reruns(self):
        self.simple_flow()
        state=self.root/".sciauto/workflows/series.json"
        before=state.read_bytes()
        prior=self.rpc()
        self.src.write_bytes(SOURCE.replace(b"2,6",b"2,9"))
        with patch.object(agent_tools,"execute_tool",side_effect=AssertionError("unexpected replay")):
            current=self.rpc(verifyFiles=True)
        self.assertEqual(current["workflowRevision"],prior["workflowRevision"])
        self.assertEqual(current["evidence"]["status"],"changed")
        self.assertEqual(current["evidence"]["changedNodes"],["input","check"])
        self.assertEqual(state.read_bytes(),before)

    def test_a_large_dependency_is_deferred_then_read_once_for_two_nodes(self):
        from workbench import file_evidence
        self.simple_flow()
        with patch.object(file_evidence,"AUTO_BYTES",1), patch.object(hashlib,"file_digest",wraps=hashlib.file_digest) as digest:
            summary=self.rpc()
            self.assertEqual(summary["evidence"]["status"],"deferred")
            digest.assert_not_called()
            full=self.rpc(verifyFiles=True,workflowRevision=summary["workflowRevision"])
            self.assertEqual(full["evidence"]["status"],"verified")
            self.assertEqual(digest.call_count,1)

    def test_blind_lock_after_execution_prevents_reading_or_exporting_the_digest(self):
        self.simple_flow()
        from workbench import hooks
        with patch.object(hooks,"_list_blind_locks_readonly",return_value=["series.csv"]):
            report=self.rpc(verifyFiles=True)["evidence"]
        self.assertEqual(report["status"],"unverified")
        self.assertNotIn(hashlib.sha256(SOURCE).hexdigest(),json.dumps(report))

    def test_nested_project_created_after_execution_needs_separate_authority(self):
        folder=self.root/"trial"
        folder.mkdir()
        (folder/"series.csv").write_bytes(SOURCE)
        self.rpc("workflow-create",nodes=[
            dict(id="input",tool="sciauto_read_file",args={"path":"trial/series.csv"}),
            dict(id="check",tool="sciauto_read_file",args={"path":"series.csv"},after=["input"])])
        self.assertEqual(self.rpc("workflow-node",nodeOp="resume_workflow")["topology"]["status"],"complete")
        (folder/".sciauto").mkdir()
        self.assertEqual(self.rpc(verifyFiles=True)["evidence"]["status"],"unverified")

    def test_conflicting_tool_identity_cannot_be_verified_against_an_old_attempt(self):
        self.simple_flow()
        state=dag.load_workflow_state(self.root,"series")
        state["tasks"]["input"]["tool"]="sciauto_project_info"
        dag.save_workflow_state(self.root,state)
        self.assertEqual(self.rpc()["evidence"]["status"],"unverified")

    def test_changed_database_receipt_does_not_validate_from_a_cached_event(self):
        self.simple_flow()
        with self.lib.selected(self.pid) as (project,lease,_):
            with project.transaction(write=True) as db:
                db.execute("UPDATE dag_operations SET result='{}' WHERE node='input'")
        self.assertEqual(self.rpc()["evidence"]["status"],"unverified")

    def test_missing_receipt_is_not_verified_from_a_complete_badge(self):
        self.simple_flow()
        state=dag.load_workflow_state(self.root,"series")
        state["nodeReceipts"].pop("input")
        dag.save_workflow_state(self.root,state)
        self.assertEqual(self.rpc()["evidence"]["status"],"unverified")

    def test_running_and_inspecting_share_the_same_checked_topology(self):
        run=self.run_analysis()
        inspected=self.rpc("workflow-node",nodeOp="inspect",node="means")["topology"]
        version=self.rpc()["workflowRevision"]
        for view in (run,inspected):
            self.assertEqual(view["workflowRevision"],version)
            self.assertEqual(view["evidence"]["status"],"verified")

    def test_corrupt_receipt_leaves_the_history_readable_but_unverified(self):
        self.simple_flow()
        state=dag.load_workflow_state(self.root,"series")
        state["nodeReceipts"]["input"]=None
        dag.save_workflow_state(self.root,state)
        self.assertEqual(self.rpc()["evidence"]["status"],"unverified")

    def test_a_file_replaced_between_waves_is_not_an_approved_input(self):
        project=dag._project_node
        def replace(state,ctx,step,result,child):
            blocked=project(state,ctx,step,result,child)
            if step["id"]=="means":
                self.output.write_bytes(b"x,y\n1,99\n")
            return blocked
        with patch.object(dag,"_project_node",side_effect=replace), patch.object(
                agent_tools,"execute_tool",wraps=agent_tools.execute_tool) as calls:
            flow=self.run_analysis()
        self.assertNotEqual(flow["status"],"complete")
        self.assertEqual(calls.call_count,1)
        self.assertNotIn("verify",dag.load_workflow_state(self.root,"series")["done"])

    def test_a_changed_output_cannot_contradict_a_producer_receipt(self):
        original=agent_tools.execute_tool
        def replace(ctx,name,args):
            response=original(ctx,name,args)
            if name=="sciauto_run_python":
                actual=json.loads(response)
                self.assertTrue(actual["ok"])
                actual["outputDigests"]={"means.csv":hashlib.sha256(self.output.read_bytes()).hexdigest()}
                self.output.write_bytes(b"x,y\n1,99\n")
                return json.dumps(actual)
            return response
        with patch.object(agent_tools,"execute_tool",side_effect=replace) as calls:
            flow=self.run_analysis()
        self.assertNotEqual(flow["status"],"complete")
        self.assertEqual(calls.call_count,1)
        state=dag.load_workflow_state(self.root,"series")
        self.assertNotIn("means",state["done"])
        self.assertIn("输出",state["nodeReceipts"]["means"]["error"])

    def test_a_late_input_edit_blocks_downstream_execution(self):
        original=agent_tools.execute_tool
        def change(ctx,name,args):
            response=original(ctx,name,args)
            if name=="sciauto_run_python":
                self.src.write_bytes(SOURCE+b"4,20\n")
            return response
        with patch.object(agent_tools,"execute_tool",side_effect=change) as calls:
            flow=self.run_analysis()
        self.assertNotEqual(flow["status"],"complete")
        self.assertEqual(calls.call_count,1)
        saved=dag.load_workflow_state(self.root,"series")
        self.assertNotIn("verify",saved["done"])
        self.assertIn("输入",saved["nodeReceipts"]["means"]["error"])
