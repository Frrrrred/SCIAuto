"""Real desktop calls with isolated synthetic Python inputs and disposable local projects."""
import base64
from hashlib import sha256
import io
import json
from unittest import TestCase
from unittest.mock import patch
import zipfile

from frontend.tests import test_experiments
from release.tests.candidate_session import INPUT, program
from workbench import agent_tools, experiment_snapshot, turns


class Variants(TestCase):
    request = test_experiments.History.request
    call = test_experiments.History.call
    seed = test_experiments.History.seed

    def setUp(self):
        test_experiments.History.setUp(self)
        self.enterContext(patch.object(agent_tools, "_host_has_real_scancel", return_value=False))
        self.enterContext(patch("workbench.container_rpc.can_use_project_sandbox", return_value=False))
        self.changes = {"calculate":{"threshold":"2"}}

    def prepare(self):
        (self.root/"cases.json").write_bytes(INPUT)
        code = program("variant_run",3)["args"]["code"]
        raw = json.dumps(dict(metric="accuracy", unit="%", value=75.0, split="test", datasetPath="cases.json",
                              sample="fixed", independentUnit="case", uncertaintyRule="fixed cohort",
                              baseline="reference")).encode()
        spec = self.seed(source="cases.json",output="variant_run.json",code=code,output_bytes=raw)
        version = self.call("record",**spec)["item"]["id"]
        fork = self.call("fork",versionId=version,intent="c"*32)
        self.ids = {k:fork[k] for k in ("workflowId","workflowRevision","versionId")}
        self.source = spec
        self.original = raw

    def preview(self, changes=None, **extra):
        return self.call("variant-preview", **self.ids, changes=self.changes if changes is None else changes, **extra)

    def approval(self, plan):
        return dict(reviewId=plan["reviewId"],nodes=[n["id"] for n in plan["nodes"]])

    def dispatch(self, plan, changes=None, **extra):
        return self.call("variant-run", **self.ids, changes=self.changes if changes is None else changes,
                         approval=self.approval(plan), **extra)

    def facts(self):
        with self.lib.lane_reader(self.pid) as (project,_,_), project.transaction() as db:
            files = list((self.root/".sciauto"/"workflows").glob("*.json"))
            files.extend([self.root/"cases.json",self.root/"variant_run.json"])
            return ([(p.name,p.read_bytes(),p.stat().st_mtime_ns) for p in sorted(files)],
                    *[list(map(tuple,db.execute("SELECT * FROM "+table+" ORDER BY rowid")))
                      for table in ("experiment_versions","dag_operations","dag_attempts")])

    def test_conflict_seen_before_dispatch_and_rechecked_on_direct_node_call(self):
        self.prepare()
        before = self.facts()
        def rpc(action, **extra):
            args = dict(action=action,chat=self.chat,workflowId=self.ids["workflowId"],**extra)
            return self.request("POST","/local/lab-resources",dict(project=self.pid,op="r18-front",args=args))
        code, info = rpc("workflow-topology")
        self.assertEqual(code,200)
        self.assertEqual(info["outputProtection"],dict(blocked=True,paths=["variant_run.json"]))
        with patch.object(agent_tools,"execute_tool",side_effect=AssertionError("no dispatch")):
            for op in ("run_next_wave","resume_workflow"):
                code, info = rpc("workflow-node",nodeOp=op,workflowRevision=self.ids["workflowRevision"])
                self.assertEqual(code,409,info)
                self.assertEqual(info["code"],"experiment_protected")
        self.assertEqual(self.facts(),before)

    def test_real_copy_changes_only_parameter_preserves_files_and_binds_download(self):
        self.prepare()
        before = self.facts()
        with patch("subprocess.Popen",side_effect=AssertionError("no preview dispatch")):
            preview = self.preview()
        self.assertEqual(preview["recent"],[])
        plan = preview["plan"]
        self.assertEqual(plan["parameters"],[dict(node="calculate",name="threshold",kind="int",value="3")])
        self.assertEqual(plan["changes"],[dict(node="calculate",name="threshold",before="3",after="2")])
        self.assertEqual(plan["kept"],["read"])
        self.assertEqual(plan["protectedFiles"],["variant_run.json"])
        self.assertEqual(plan["nodes"][0]["code"],program("variant_run",2)["args"]["code"])
        self.assertEqual(before,self.facts())
        result = self.dispatch(plan)["result"]
        self.assertEqual(result["changes"],plan["changes"])
        self.assertEqual(result["cost"]["originalMs"],12)
        self.assertIs(type(result["cost"]["variantMs"]),int)
        metric, = result["metrics"]
        self.assertEqual((metric["metric"],metric["unit"]),("accuracy","%"))
        self.assertEqual([float(metric[k]) for k in ("before","after","delta")],[75,100,25])
        self.assertEqual(before,self.facts())
        self.dispatch(plan,status=409)
        self.assertEqual(self.preview({})["recent"],[result])
        blob = self.call("variant-result",**self.ids,resultId=result["id"])
        data = base64.b64decode(blob["base64"],validate=True)
        self.assertEqual(blob["sha256"],result["archiveSha256"])
        self.assertEqual(sha256(data).hexdigest(),result["archiveSha256"])
        with zipfile.ZipFile(io.BytesIO(data)) as z:
            self.assertEqual(z.read("before/variant_run.json"),self.original)
            self.assertEqual(json.loads(z.read("after/variant_run.json"))["value"],100)
            manifest = json.loads(z.read("manifest.json"))
            self.assertEqual({k:manifest[k] for k in self.ids},self.ids)
            self.assertEqual(manifest["changes"],plan["changes"])
            self.assertEqual(manifest["sourceWorkflowRevision"],self.source["workflowRevision"])
            self.assertEqual(manifest["inputs"],{"cases.json":sha256(INPUT).hexdigest()})
            self.assertEqual(manifest["steps"][0]["codeSha256"],sha256(plan["nodes"][0]["code"].encode()).hexdigest())
        self.assertEqual(before,self.facts())

    def test_missing_output_wrong_or_extra_execution_never_publishes(self):
        from workbench import workflow_recompute
        self.prepare()
        before = self.facts()
        execute = workflow_recompute.execute
        def bad_run(project, lease, source, prepared):
            originals, outputs = execute(project, lease, source, prepared)
            receipts = prepared["executions"]
            if defect == "missing":
                outputs.clear()
            elif defect == "wrong":
                receipts[0]["inputSha256"] = "0"*64
            else:
                receipts.append(receipts[0].copy())
            return originals, outputs
        with patch.object(workflow_recompute, "execute", side_effect=bad_run):
            for defect in ("missing", "wrong", "extra"):
                with self.subTest(defect=defect):
                    self.dispatch(self.preview()["plan"], status=409)
                    self.assertEqual(self.preview()["recent"], [])
                    self.assertEqual(self.facts(), before)

    def test_same_parameters_run_in_a_copy_and_keep_fresh_execution_receipt(self):
        self.prepare()
        before = self.facts()
        plan = self.preview({})["plan"]
        self.assertEqual(plan["changes"],[])
        self.assertEqual([n["id"] for n in plan["nodes"]],["read","calculate"])
        result = self.dispatch(plan,{})["result"]
        self.assertEqual(float(result["metrics"][0]["delta"]),0)
        self.assertEqual(before,self.facts())

    def test_approval_binds_parameters_scope_revision_and_order(self):
        self.prepare()
        with patch.object(agent_tools,"execute_tool",side_effect=AssertionError("unexpected run")):
            plan = self.preview()["plan"]
            self.dispatch(plan,{"calculate":{"threshold":"1"}},status=409)
            self.dispatch(plan,status=409)
            self.call("variant-run", **self.ids,changes=self.changes,approval={"reviewId":"f"*32,"nodes":[]},status=422)
            self.call("variant-run", **self.ids,changes=self.changes,approval={"reviewId":"f"*32,"nodes":["other"]},status=409)
            self.call("variant-preview",**(self.ids|dict(workflowRevision="b"*64)),changes={},status=409)
            self.call("variant-result",**self.ids,resultId="e"*32,status=404)
            self.call("variant-result",**self.ids,resultId="x",status=422)
            self.preview(executeNow=True,status=422)
            for changes in ([],None,{"calculate":{}},{"calculate":{"threshold":2}},{"bad":{"seed":"1"}},
                            {"calculate":{"threshold":"2.0"}},{"calculate":{"unknown":"1"}},{"read":{"seed":"1"}}):
                self.call("variant-preview",**self.ids,changes=changes,status=422)

    def test_stale_files_blind_locks_and_safe_mode_block_approval(self):
        self.prepare()
        plan = self.preview()["plan"]
        with patch.object(experiment_snapshot,"_locked",return_value=True):
            self.dispatch(plan,status=403)
        with patch.object(self.lib,"safe_mode",True,create=True):
            self.preview(status=403)
            self.dispatch(plan,status=403)
        (self.root/"cases.json").write_bytes(b"[1,2,3]")
        self.dispatch(plan,status=409)
        self.preview(status=409)
        with self.lib.lane_reader(self.pid) as (project,_,_), project.transaction() as db:
            self.assertFalse(turns.exists(db,"experiment_variants"))

    def test_file_drift_while_copy_runs_does_not_publish(self):
        from workbench import workflow_recompute as runs
        self.prepare()
        plan = self.preview()["plan"]
        execute = runs.execute
        def race(*a):
            value = execute(*a)
            (self.root/"cases.json").write_bytes(b"[4]")
            return value
        with patch.object(runs,"execute",side_effect=race):
            self.dispatch(plan,status=409)
        (self.root/"cases.json").write_bytes(INPUT)
        self.assertEqual(self.preview()["recent"],[])
        self.assertEqual((self.root/"variant_run.json").read_bytes(),self.original)

    def test_csv_can_be_rerun_without_inventing_a_metric_or_citation(self):
        code = ("from pathlib import Path\nthreshold = 3\nwith open('data.json') as f: f.read()\n"
                "Path('scores.csv').write_text(str(threshold), encoding='utf8')")
        spec = self.seed(code=code,output="scores.csv",output_bytes=b"3")
        version = self.call("record",**spec)["item"]["id"]
        fork = self.call("fork",versionId=version,intent="2"*32)
        self.ids = {k:fork[k] for k in ("workflowId","workflowRevision","versionId")}
        assessment = self.call("assess",**self.ids)
        self.assertEqual(assessment["status"],"unverified")
        self.assertIsNone(assessment["reviewId"])
        self.assertEqual(assessment["outputs"],[])
        self.assertEqual(assessment["copyEvidence"]["outputs"][0]["path"],"scores.csv")
        self.call("cite",**self.ids,purpose="reference",reviewId="3"*64,status=409)
        result = self.dispatch(self.preview()["plan"])["result"]
        self.assertEqual(result["metrics"],[])
        self.assertEqual(result["outputs"][0]["afterSha256"],sha256(b"2").hexdigest())
        self.assertEqual((self.root/"scores.csv").read_bytes(),b"3")

    def test_rejects_unsupported_approval_shapes_and_wrong_order(self):
        self.prepare()
        plan = self.preview({})["plan"]
        for bad in (None,{},{"nodes":[],"reviewId":"bad"},dict(self.approval(plan),extra=True)):
            self.call("variant-run",**self.ids,changes={},approval=bad,status=422)
        decision = self.approval(plan)
        decision["nodes"].reverse()
        self.call("variant-run",**self.ids,changes={},approval=decision,status=409)
        self.dispatch(plan,{},status=409)
        with patch("workbench.tool_permissions.sandbox_required",return_value=True):
            self.preview(status=409)

    def test_resubmitting_same_workflow_without_intent_preserves_recorded_revision(self):
        self.prepare()
        from workbench import dag_executor as dag
        state = dag.load_workflow_state(self.root,"example",include_relay=False)
        args = dict(action="workflow-create",chat=self.chat,workflowId="example",objective=state["objective"],
                    nodes=list(state["retryActions"].values()),executeNow=False)
        code, info = self.request("POST","/local/lab-resources",dict(project=self.pid,op="r18-front",args=args))
        self.assertEqual(code,200,info)
        self.assertTrue(info["replayed"])
        fresh = dag.load_workflow_state(self.root,"example",include_relay=False)
        self.assertEqual(dag.workflow_revision(fresh),self.source["workflowRevision"])
        self.assertTrue(self.call("check",versionId=self.ids["versionId"])["current"]["reusable"])
