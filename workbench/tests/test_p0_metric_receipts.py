"""Scientific gates over a measured step, an archived run and its current grant."""
import hashlib
import json
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace

from workbench import metric_evidence, research_contracts, researchflow_evidence
from workbench.project import Project


class MetricReceipts(unittest.TestCase):
    def setUp(self):
        folder = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.project = Project.create(folder / "study")
        self.addCleanup(self.project.close)
        self.root = self.project.path
        self.lease = self.project.enter()
        self.ctx = SimpleNamespace(project_path=self.root, chat_id="original", lease=self.lease,
                                   guard=lambda: self.project.check(self.lease))
        self.spec = dict(metric="mean", unit="point", split="validation", datasetPath="data.json",
                         sample="fixed", independentUnit="row", uncertaintyRule="fixed cohort",
                         thresholdSource="protocol.json", baseline="reference", direction="higher",
                         expected=0.8, tolerance=0.02, continueRule="within")
        self.ref = dict(run="study", step="measure", call="call1", protocol="protocol.json",
                        measurement="measurement.json")
        with self.project.transaction(write=True) as db:
            db.executemany("INSERT INTO chats VALUES(?,?,NULL,NULL)", [(c,self.lease.sid) for c in ("original","child","outside")])
            db.execute("CREATE TABLE IF NOT EXISTS research_goals(id,chat,actor,generation,state)")
            db.execute("CREATE TABLE IF NOT EXISTS clean_handoffs(chat,source)")
            db.execute("INSERT INTO clean_handoffs VALUES('child','original')")
        self.code = """import json
from pathlib import Path
p = Path
spec = json.loads(p('protocol.json').read_text())
rows = json.loads(p('data.json').read_text())
value = sum(rows)/len(rows)/100
p('measurement.json').write_text(json.dumps(dict(spec,value=value,unit=rows and spec['unit'])))
"""
        self.target = "sciauto_run_python:sha256:" + hashlib.sha256(self.code.encode()).hexdigest()

    def measured(self,rows,*,archive,run_id="study"):
        for name,value in (("protocol.json",self.spec),("data.json",rows)):
            (self.root/name).write_text(json.dumps(value), encoding="utf8")
        inputs = [researchflow_evidence.inspect_file(self.root,p) for p in ("protocol.json","data.json")]
        state = dict(id=run_id,objective="Compare the measured mean",inputs=inputs,events=[],
                     spec={"contract":"reproduction"},status="running",done=["measure"])
        run = subprocess.run([sys.executable,"-IB","-c",self.code],cwd=self.root,capture_output=True,check=True)
        result = dict(ok=run.returncode==0,exitCode=run.returncode)
        out = researchflow_evidence.inspect_file(self.root,"measurement.json")
        change = dict(path=out["path"],newsha=out["sha"])
        step = dict(id="measure", tool="sciauto_run_python")
        researchflow_evidence.tool_receipt(state,step,"call1",SimpleNamespace(file_changes=[change]),result)
        detail = dict(**step,call="call1",result=result,args={"code":self.code},
                      executionInputs={r["path"]:r["sha"] for r in inputs})
        state["events"] = [dict(kind="工具",detail=detail)]
        if archive:
            review = researchflow_evidence.review_record(state,{"id":"reproduction","reviewers":[]},["measure"])
            record = researchflow_evidence.run_record(self.root,state,["measure"],out,review)
            bundle = research_contracts.export_evidence_bundle(self.root,f"releases/{run_id}-receipt.zip","reproduction",run_record=record)
            state.update(status="complete",outputs={"evidenceBundle":bundle})
        with self.project.transaction(write=True) as db:
            db.execute("DELETE FROM research_goals WHERE id=?",(run_id,))
            db.execute("INSERT INTO research_goals VALUES(?,?,?,?,?)",
                       (run_id,"original",self.lease.sid,self.lease.generation,json.dumps(state)))

    def assess(self,purpose,**fields):
        return metric_evidence.assessment(self.ctx,self.ref|fields,purpose,target=self.target)

    def test_t04_outer_job_running_and_missing_measurement(self):
        self.measured([81,83],archive=False)
        self.assertEqual(self.assess("pilot")["decision"],"continue")
        self.assertEqual(self.assess("pilot",measurement="absent.json")["status"],"executed_unassessed")
        self.assertEqual(self.assess("reproduction")["status"],"evidence_insufficient")
        self.measured([71,71],archive=False)
        self.assertEqual(self.assess("pilot")["decision"],"stop")

    def test_baseline_identity_and_version_bind_measured_steps(self):
        original = self.code
        self.spec["baselineVersion"] = "v1"
        for expression, expected in [("baseline='other'", "incomparable"),
                                     ("baselineVersion='v2'", "incomparable"),
                                     ("baseline=None", "evidence_insufficient"),
                                     ("baselineVersion=None", "evidence_insufficient"),
                                     ("baselineVersion=True", "evidence_insufficient"),
                                     ("baseline='reference'", "metric_match")]:
            with self.subTest(expression=expression):
                self.code = original.replace("dict(spec,value=value", "dict(spec," + expression + ",value=value")
                self.target = "sciauto_run_python:sha256:" + hashlib.sha256(self.code.encode()).hexdigest()
                self.measured([81,83], archive=True)
                self.assertEqual(self.assess("pilot")["status"], expected)
                self.assert_entry_agreement(expected)
                from workbench import release_gate, study_records
                claim = {"id":"measurement", "tier":"verified_experiment", "text":"Measured score.", "evidence":self.ref}
                gate = release_gate.validate_manuscript_release_gate(self.root, manuscript_text="Measured score.",
                    claim_inventory=[claim], evidence_resolver=lambda ref: metric_evidence.assessment(self.ctx,ref,"reproduction"))
                reasons = [row["code"] for row in gate["violations"]]
                self.assertEqual("experiment_evidence_missing" in reasons, expected != "metric_match")
                study = study_records.evaluate(self.ctx, {"task":"Compare measured score","mechanisms":["baseline comparison"],"observations":[self.ref]})
                self.assertEqual(study["observations"][0]["status"], expected)
                self.assertEqual(study["support"], "exploratory")

    def test_t19_actual_repeated_runs_and_changed_comparator(self):
        from workbench import study_records
        self.measured([81,83],archive=True)
        self.measured([81,83],archive=True,run_id="second")
        study = dict(task="Compare measured score", mechanisms=["baseline comparison"],
                     observations=[self.ref,dict(self.ref,run="second")])
        self.assertEqual(study_records.evaluate(self.ctx,study)["support"], "replicated")
        self.code=self.code.replace("dict(spec,value=value","dict(spec,baseline='other',value=value")
        self.measured([81,83],archive=True,run_id="second")
        out=study_records.evaluate(self.ctx,study)
        self.assertEqual(out["support"],"exploratory")
        self.assertEqual(out["observations"][1]["status"],"incomparable")

    def test_t05_closed_run_with_current_inputs_and_target(self):
        self.measured([81,83],archive=True)
        self.assertEqual(self.assess("reproduction")["delta"],"0.02")
        self.target = "python unrelated.py"
        self.assertEqual(self.assess("reproduction")["status"],"incomparable")
        self.target = "sciauto_run_python:sha256:" + hashlib.sha256(self.code.encode()).hexdigest()
        self.measured([84,84],archive=True)
        self.assertEqual(self.assess("reproduction")["status"],"metric_mismatch")
        (self.root/"data.json").write_text("[]")
        self.assertEqual(self.assess("reproduction")["status"],"evidence_stale")

    def test_t05_same_dataset_through_frontend_and_tool(self):
        original = self.code
        versions = set()
        for expression, unit, expected in [("value", "point", "metric_match"), ("value+0.1", "point", "metric_mismatch"), ("value", "percent", "incomparable")]:
            with self.subTest(expected=expected):
                self.code = original.replace("value=value,unit=rows and spec['unit']", f"value={expression},unit={unit!r}")
                self.target = "sciauto_run_python:sha256:" + hashlib.sha256(self.code.encode()).hexdigest()
                self.measured([81,83],archive=True)
                versions.add(tuple(hashlib.sha256((self.root/p).read_bytes()).hexdigest() for p in ("data.json","protocol.json")))
                self.assert_entry_agreement(expected)
        self.assertEqual(len(versions),1)

    def assert_entry_agreement(self,expected):
        import local_lab_rpc
        from contextlib import nullcontext
        from workbench import agent_tools
        host=SimpleNamespace(_home_target_key=lambda key:key,
                             selected=lambda key:nullcontext((self.project,self.lease,None)))
        ctx=agent_tools.ToolContext(project_path=self.root,chat_id="original",job_id="",lease=self.lease,guard=self.ctx.guard)
        args=dict(lane="reproduce",target_command=self.target,evidence=self.ref)
        tool=research_contracts._tool_rigor_repro_audit(ctx,args)
        ui=local_lab_rpc.handle_r16_resource(host,self.project.id,"r16-academic",
            dict(action="rigor-repro",apply=True,runId="study",chat="original",targetCommand=self.target,evidence=self.ref))
        self.assertEqual(ui["metricStatus"],expected)
        self.assertEqual(tool["evidence"],ui["evidence"])
        self.assertEqual(json.loads((self.root/ui["directory"]/"METRIC_EVIDENCE.json").read_text("utf8")),tool["evidence"])
        self.assertEqual(json.loads((self.root/tool["outputDir"]/"status.json").read_text("utf8"))["evidence"],ui["evidence"])

    def test_t06_t07_release_paths_share_authorized_frozen_protocol(self):
        from contextlib import nullcontext
        from frontend.rpc.evolution_rpc import _handle_release_gate
        from workbench.scientific_engines_pack import _h_release
        self.spec.update(studyType="theory",noFiguresReason="Finite sum proof.")
        self.measured([81,83],archive=False)
        manuscript = "## Abstract\nA finite sum is finite.\n## Proof\nLemma A. A finite sum is finite."
        (self.root/"paper.md").write_text(manuscript, "utf8")
        digest = hashlib.sha256((self.root/"paper.md").read_bytes()).hexdigest()
        claim = dict(id="c",tier="analytical_derivation",text="A finite sum is finite.",
                     evidence=dict(path="paper.md",sha256=digest,locator="Lemma A."))
        host = SimpleNamespace(_home_target_key=lambda k:k, selected=lambda k:nullcontext((self.project,self.lease,None)))
        protocol = dict(run="study",path="protocol.json",sha256=hashlib.sha256((self.root/"protocol.json").read_bytes()).hexdigest())
        manifest_path = self.root/"release.json"
        historical = {"passed":True,"manuscriptPath":"paper.md"}
        manifest_path.write_text(json.dumps(historical),"utf8")
        (self.root/"history.json").write_bytes(manifest_path.read_bytes())
        for valid, manifest in [(False,historical),(False,dict(historical,protocol={k:v for k,v in protocol.items() if k!="run"},claimInventory=[claim],contributions=[dict(type="theory",claimIds=["c"])])),
                                (True,dict(historical,protocol=protocol,claimInventory=[claim],contributions=[dict(type="theory",claimIds=["c"])]))]:
            with self.subTest(valid=valid,protocol=manifest.get("protocol")):
                manifest_path.write_text(json.dumps(manifest),"utf8")
                ui = _handle_release_gate(host,self.project.id,dict(manifestPath="release.json",chat="original"))
                tool = _h_release(self.ctx,dict(manuscript_text=manuscript,claim_inventory=manifest.get("claimInventory"),
                                        protocol=manifest.get("protocol"),contributions=manifest.get("contributions")))
                state=dict(manifest,id="release1",done=["write"],manuscriptText=manuscript,
                           contractArtifacts={"paper.md":dict(run="release1",step="write",call="w",sha=digest)})
                contract=research_contracts.validate_contract_completion(self.root,"release",state,
                                      protocol_resolver=lambda ref:metric_evidence.frozen_protocol(self.ctx,ref))
                self.assertEqual([ui["passed"],tool["passed"],contract["ok"]],[valid]*3,(ui["violations"],contract["missing"]))
                self.assertEqual(json.loads((self.root/"history.json").read_text()),historical)

    def test_t07_lineage_and_revocation(self):
        self.measured([80,80],archive=True)
        self.ctx.chat_id = "outside"
        with self.assertRaises(PermissionError):
            self.assess("reproduction")
        self.ctx.chat_id = "child"
        self.assertTrue(self.assess("reproduction")["resultMatch"])
        with self.project.transaction(write=True) as db:
            db.execute("UPDATE grants SET generation=generation+1 WHERE sid=?",(self.lease.sid,))
        with self.assertRaises(PermissionError):
            self.assess("reproduction")
