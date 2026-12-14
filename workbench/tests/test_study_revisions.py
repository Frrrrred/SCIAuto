import hashlib
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace

from workbench import academic_closures, hypothesis_tree, neighbour_matrix, research_planning_pack


class StudyRevisions(unittest.TestCase):
    def setUp(self):
        self.root=Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.ctx=SimpleNamespace(project_path=self.root,guard=lambda:None)
        self.ref={"path":"methods.md","paperId":"10.1000/example","quote":"Separate measurements split independent rows."}
        p=self.root/"methods.md"
        p.write_text("DOI: 10.1000/example\n\nMethods\n"+self.ref["quote"],encoding="utf8")
        self.ref["sha256"]=hashlib.sha256(p.read_bytes()).hexdigest()

    def test_t19_evidence_revision_and_design_dependencies(self):
        spec=dict(id="failure",failureCondition="Collapsed estimates",mechanisms=["split"],task="measurements",
                  prediction="A changes before B",alternative="B changes first",minimalExperiment="Compare the two time points",
                  ablation=self.ref,neighbours=[dict(title="Methods",doi=self.ref["paperId"],abstract="split measurements")])
        act=research_planning_pack._h_study
        first=act(self.ctx,dict(action="save",study=spec,expectedRevision=0))
        self.assertEqual(first["matrix"][0]["verification"],"neighbour_unverified")
        spec["neighbours"][0]["source"]=self.ref
        second=act(self.ctx,dict(action="save",study=spec,expectedRevision=1))
        self.assertEqual(second["matrix"][0]["verification"],"verified")
        self.assertEqual(second["support"],"exploratory")
        self.assertNotEqual(first["contributions"]["primary"]["version"],second["contributions"]["primary"]["version"])
        (self.root/"methods.md").write_text("corrected")
        reopened=act(self.ctx,dict(action="read",id="failure"))
        self.assertEqual(reopened["contributionState"],"needs_evidence")
        self.assertEqual(len(reopened["history"]),2)
        with self.assertRaises(ValueError):act(self.ctx,dict(action="save",study=spec,expectedRevision=1))

    def test_t19_changed_neighbour_and_removed_ablation_invalidate_contribution(self):
        from workbench import study_records
        base=dict(id="calibration",task="measurements",mechanisms=["split"],failureCondition="bias",prediction="earlier peaks",
                  alternative="late peaks",minimalExperiment="two timepoints",ablation=self.ref,
                  neighbours=[dict(title="First",doi=self.ref["paperId"],source=self.ref)])
        entries=[]
        def save(spec):
            result=study_records.operate(self.ctx,dict(action="save",study=spec,expectedRevision=len(entries)))
            entries.append(result["revision"])
            return result
        original=save(base)
        replacement="10.1000/second"
        text=("DOI: "+replacement+"\nMethods\n"+self.ref["quote"]).encode()
        (self.root/"second.md").write_bytes(text)
        ref=dict(self.ref,path="second.md",paperId=replacement,sha256=hashlib.sha256(text).hexdigest())
        updated=dict(base,neighbours=[dict(title="Second",doi=replacement,source=ref)])
        changed=save(updated)
        self.assertEqual(changed["contributions"]["primary"]["state"],"needs_revisit")
        self.assertEqual(changed["contributions"]["primary"]["previousVersion"],original["contributions"]["primary"]["version"])
        removed=save(dict(updated,ablation=None))
        self.assertIn("ablation",removed["missing"])
        self.assertEqual(len(removed["history"]),3)

    def test_t19_replications_group_by_frozen_protocol(self):
        from unittest.mock import patch
        from workbench import study_records
        study=dict(mechanisms=["split"],task="measure",observations=[{},{}])
        m=dict(resultMatch=True,run="first",observationSha="same",protocolSha="p",inputVersions={"data":"one"})
        def check(second):
            with patch.object(study_records.metric_evidence,"assessment",side_effect=[m,dict(m,**second)]):
                return study_records.evaluate(self.ctx,study)["support"]
        self.assertEqual(check({"run":"second"}),"replicated")
        self.assertEqual(check({"run":"second","protocolSha":"other"}),"exploratory")
        self.assertEqual(check({"run":"first"}),"exploratory")
        self.assertIsNone(study_records.located_source(self.root,dict(self.ref,paperId="fiction"),"fiction"))

    def test_t20_versioned_review_and_rule_disagreement(self):
        from workbench.sr_screener import run_systematic_screening
        legacy=dict(protocol="scholar-5/v1",paperId=self.ref["paperId"],dimensions=[{"id":"novelty","score":3}])
        rows=academic_closures.build_paper_card(self.root,title="Paper",abstract_or_notes="A method",paper_id=self.ref["paperId"],
            historical=legacy,assessments={"novelty":dict(score=4,source=self.ref),"baseline_fairness":{"notApplicable":"theory"}})["scholarRubric"]
        dims={d["id"]:d for d in rows["dimensions"]}
        self.assertEqual(dims["novelty"]["historical"]["score"],3)
        self.assertEqual(dims["novelty"]["source"]["path"],"methods.md")
        self.assertEqual(dims["baseline_fairness"]["evidenceStatus"],"not_applicable")
        self.assertEqual(dims["statistical_inference"]["evidenceStatus"],"missing")
        screen=run_systematic_screening(ris_or_csv_text="title,doi\nStudy,10.1000/example",inclusion_keywords=[],
            rule_sets=[{"include":["study"]},{"include":["another"]}])
        self.assertEqual(screen["independentReviewers"],0)
        self.assertEqual(screen["records"][0]["decision"],"conflict_needs_adjudication")

    def test_default_capacity_is_shared_when_resource_is_omitted(self):
        from workbench.submission_calendar import plan
        args=dict(deadline="2027-01-02T12:00:00Z", as_of="2027-01-01T00:00:00Z", timezone_name="UTC",
                  capacity={"default":8,"second":8}, team_size=1, feedback_days=0,buffer_days=0)
        for first, second, days in [({}, {}, 2), ({"resource":"default"}, {}, 2), ({},{"resource":"second"},1)]:
            tasks=[dict(id="a",hours=8,**first),dict(id="b",hours=8,**second)]
            self.assertEqual(plan(tasks=tasks,**args)["requiredDays"],days)

    def test_t22_resources_changed_and_unsourced_date(self):
        from workbench import submission_calendar
        inputs=dict(deadline="2026-12-22",as_of="2026-12-01T00:00:00",timezone_name="Asia/Shanghai",capacity={"author":8},
                    feedback_days=1,buffer_days=1,tasks=[dict(id="a",hours=8,resource="author"),dict(id="b",hours=16,resource="author")],
                    alternatives=[dict(tier="match",venue="Conference",date="2027-02-19")])
        out=submission_calendar.plan(**inputs)
        self.assertEqual(out["criticalPath"]["criticalPath"],["a","b"])
        self.assertEqual(out["requiredDays"],5)
        self.assertIsNone(out["tierPortfolio"][1]["officialDeadline"])
        out2=submission_calendar.plan(**dict(inputs,timezone_name="America/New_York",capacity={"author":4}))
        self.assertEqual(out2["requiredDays"],8)
        self.assertNotEqual(out["deadlineUtc"],out2["deadlineUtc"])

    def test_t21_hypothesis_restatement_correction(self):
        t=hypothesis_tree.HypothesisThoughtTree(self.root)
        source=lambda id:dict(messageId=id,quote="original message "+id)
        a=t.add_node(title="A",source=source("a"))
        b=t.add_node(title="B",parent_id=a["id"],source=source("b"))
        alt=t.add_node(title="Restated A",source=source("c"))
        t.restate(a["id"],alt["id"])
        t.transition_node(a["id"],new_state="falsified",evidence="negative result")
        t.transition_node(a["id"],new_state="investigating",evidence="corrected calibration")
        data=t.snapshot()
        self.assertEqual(len(data["nodes"]),2)
        self.assertEqual(next(n["state"] for n in data["nodes"] if n["id"]==b["id"]),"needs_revisit")
        self.assertIn("negative result",str(data["history"]))
        self.assertIn("original message c",str(data))
        self.assertIn(b["id"],data["dependents"][a["id"]])
