"""Run-bound ResearchFlow completion and portable archive regression cases."""
import hashlib
import json
import tempfile
import unittest
import zipfile
from pathlib import Path
from unittest.mock import patch

import local_goals
from workbench import research_contracts as rf


class ContractRuns(unittest.TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.state = dict(id="run-1", inputs=[], contractArtifacts={}, events=[], done=["write","review"], tasks={"write":{},"review":{}},
                          spec={}, objective="check measured samples", outputs={}, status="running")

    def artifact(self, path, data):
        target = self.root / path
        target.write_bytes(data)
        self.state["contractArtifacts"][path] = dict(path=path, sha=hashlib.sha256(data).hexdigest(), step="write", call="call-1", run="run-1")

    def test_each_contract_requires_its_own_nonempty_current_outputs(self):
        for cid, spec in rf.RESEARCHFLOW_CONTRACTS.items():
            with self.subTest(contract=cid):
                self.state["contractArtifacts"] = {}
                names = ["measurement" + spec["requiredAnySuffix"][0]]
                if spec["requiredManuscriptSuffix"]:
                    names.append("manuscript" + spec["requiredManuscriptSuffix"][0])
                for name in names: (self.root/name).write_bytes(b"unrelated old file")
                def passed(): return rf.validate_contract_completion(self.root,cid,self.state)["ok"]
                self.assertFalse(passed())
                for name in names: self.artifact(name,b"")
                self.assertFalse(passed())
                for name in names: self.artifact(name,b"null effect in 12 samples")
                self.assertTrue(passed())
                (self.root/names[0]).write_bytes(b"changed after tool")
                self.assertFalse(passed())

    def test_release_rejects_ambiguous_fields_in_hash_verified_manifest(self):
        from types import SimpleNamespace
        self.state["spec"] = {"contract":"release", "releaseManifest":"review.json"}
        self.state["events"] = [{"kind":"工具","detail":{"id":name,"result":{"ok":True}}}
                                for name in self.state["done"]]
        raw = b'{"manuscriptPath":"a.tex","manuscriptPath":"b.tex"}'
        with patch.object(local_goals, "_staged_reader", return_value=lambda path: raw), \
             patch("workbench.researchflow_evidence.versions", return_value={"review.json":hashlib.sha256(raw).hexdigest()}):
            with self.assertRaisesRegex(ValueError,"重复"):
                local_goals._finish_agent_goal(SimpleNamespace(project=SimpleNamespace(path=self.root)),
                                               self.state,dict(summary="test",evidence=["write","review"]))

    def test_finish_fails_closed_on_export(self):
        from types import SimpleNamespace
        self.artifact("data.md",b"observations")
        self.state["spec"]["contract"]="design"
        self.state["events"] = [
            {"kind":"工具","detail":{"id":"write","tool":"sciauto_write_file","result":{"ok":True}}},
            {"kind":"工具","detail":{"id":"review","tool":"sciauto_specialist_review","result":{"ok":True,"results":[{
                "ok":True,"readOnlyDb":True,"evidencePolicyPassed":True,"delegateId":"one","specialistId":"research-methods",
                "summary":"data.md:L1","inputVersions":{"data.md":self.state["contractArtifacts"]["data.md"]["sha"]}}]}}}]
        def publish(project,name,text):
            (project.path/name).write_bytes(text.encode())
            return {"path":name,"sha":hashlib.sha256(text.encode()).hexdigest()}
        with patch.object(rf,"export_evidence_bundle",side_effect=OSError("disk full")) as export, patch.object(local_goals.files,"publish",side_effect=publish):
            with self.assertRaisesRegex(OSError,"disk full"):
                local_goals._finish_agent_goal(SimpleNamespace(project=SimpleNamespace(path=self.root)), self.state,dict(summary="test",evidence=["write","review"]))
            export.assert_called_once()
        self.assertEqual(self.state["status"],"running")
        self.assertNotIn("evidenceBundle",self.state["outputs"])

    def test_current_review_cannot_follow_changed_source(self):
        from workbench.researchflow_evidence import review_record
        self.artifact("data.md",b"old")
        source = self.state["contractArtifacts"]["data.md"]["sha"]
        self.state["events"]=[{"kind":"工具","detail":{"tool":"sciauto_specialist_review","id":"review","result":{
            "results":[dict(ok=True,evidencePolicyPassed=True,readOnlyDb=True,delegateId="a",specialistId="research-methods",
                            summary="data.md:L1 null effect",inputVersions={"data.md":source})]}}}]
        self.assertEqual(len(review_record(self.state,rf.RESEARCHFLOW_CONTRACTS["design"],["review"])["reviews"]),1)
        self.artifact("data.md",b"revised")
        with self.assertRaisesRegex(ValueError,"独立评审"):
            review_record(self.state,rf.RESEARCHFLOW_CONTRACTS["design"],["review"])

    def test_partial_review_retains_other_opinions_and_negative_findings(self):
        from test_r8_researchflow import TestR8ResearchFlow
        fixture = TestR8ResearchFlow()
        self.addCleanup(fixture.doCleanups)
        fixture.setUp()
        ctx = fixture.ctx
        (ctx.project_path/"observations.txt").write_text("negative finding",encoding="utf8")
        def model(body):
            prose = body["messages"][0]["content"]
            self.assertIn("negative finding",prose)
            if rf.SPECIALIST_ROLES["research-methods"]["role"] in prose:
                raise RuntimeError("fixture: methods unavailable")
            return "end_turn",[{"type":"text","text":"observations.txt:L1 negative finding retained"}]
        ctx.request_fn = model
        out=rf._tool_specialist_review(ctx,{"paths":["observations.txt"],"specialists":["all"]})
        self.assertFalse(out["ok"])
        self.assertEqual(len(out["results"]),5)
        self.assertEqual(len(ctx.delegations),4)
        self.assertEqual([r["specialistId"] for r in out["results"] if not r["ok"]],["research-methods"])
        self.assertTrue(all("negative finding" in r["summary"] for r in out["results"] if r["ok"]))

    def test_incomplete_idea_and_unscheduled_search(self):
        from workbench import agent_tools
        ctx=agent_tools.ToolContext(self.root,"chat","idea")
        args=dict(title="量表",claim="响应用时与议题相关",independent_unit="受访者")
        with patch.object(agent_tools,"_tool_literature_search",side_effect=AssertionError("unrequested search")):
            result=rf._tool_idea_challenger(ctx,args)
        self.assertEqual((result["designStatus"],result["searchStatus"],result["mve"]["resultStatus"]),("needs_input","not_run","not_run"))
        self.assertIn("measurement",result["missingFields"])
        self.assertIsNone(result["mve"]["discriminatingControl"])

    def test_snapshot_cannot_replace_sealed_run(self):
        with self.assertRaisesRegex(ValueError,"科研运行"):
            rf.export_evidence_bundle(self.root,"releases/goal-old-evidence-v2.zip")

    def test_chinese_ideas_preserve_search_failure_and_no_hit_as_distinct(self):
        from workbench import agent_tools
        ctx = agent_tools.ToolContext(self.root,"chat","one")
        snapshots = []
        for claim,lit in (("第一项主张",{"ok":False,"papers":[],"warnings":["source unavailable"]}),
                          ("第二项主张",{"ok":False,"papers":[],"warnings":[]})):
            with patch.object(agent_tools,"_tool_literature_search",return_value=lit):
                result=rf._tool_idea_challenger(ctx,{"title":"选题","claim":claim,"domain_query":"explicit test query"})
            self.assertEqual(result["mve"]["resultStatus"],"not_run")
            snapshots.append(result)
        self.assertEqual([r["searchStatus"] for r in snapshots],["unavailable","no_matches"])
        self.assertNotEqual(snapshots[0]["reportPath"],snapshots[1]["reportPath"])
        self.assertTrue(all((self.root/r["reportPath"]).is_file() for r in snapshots))

    def test_failed_archive_registration_restores_exact_previous_bytes(self):
        from workbench import agent_tools
        (self.root/"script.py").write_bytes(b"print(0)")
        target=self.root/"evidence.zip"
        target.write_bytes(b"previous archive bytes")
        ctx=agent_tools.ToolContext(self.root,"chat","one")
        with patch.object(agent_tools,"_record_file_change",side_effect=RuntimeError("registration failed")):
            with self.assertRaisesRegex(RuntimeError,"registration failed"):
                rf._tool_export_repro_bundle(ctx,{"output_path":"evidence.zip"})
        self.assertEqual(target.read_bytes(),b"previous archive bytes")
        self.assertEqual(ctx.file_changes,[])

    def test_receipt_distinguishes_same_files_different_run(self):
        (self.root/"test.py").write_bytes(b"print(0)")
        sha=hashlib.sha256(b"print(0)").hexdigest()
        target = self.root/"delivery.zip"
        for run in ("first","second"):
            receipt=rf.export_evidence_bundle(self.root,"delivery.zip",run_record={"run":run,"required":[{"path":"test.py","sha":sha}]})
            if run=="first": original=receipt["runEvidenceDigest"]
        self.assertNotEqual(original,receipt["runEvidenceDigest"])
        self.assertFalse(rf.verify_evidence_bundle(target,expected_run_digest=original)["ok"])
        self.assertTrue(rf.verify_evidence_bundle(target,expected_run_digest=receipt["runEvidenceDigest"])["ok"])
    def test_archive_missing_required_item_preserves_previous(self):
        path=self.root/"previous.zip"
        path.write_bytes(b"previous successful version")
        with self.assertRaisesRegex(ValueError,"missing.dat"):
            rf.export_evidence_bundle(self.root,"previous.zip",run_record={"run":"a","required":[{"path":"missing.dat","sha":"0"*64}]})
        self.assertEqual(path.read_bytes(),b"previous successful version")
