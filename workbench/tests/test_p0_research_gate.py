import unittest
from types import SimpleNamespace
from workbench import pilot_judge, release_gate


class ResearchGateAcceptance(unittest.TestCase):
    def test_clock_does_not_release(self):
        r = pilot_judge.evaluate_pilot_run(elapsed_sec=1)
        self.assertNotEqual(r["step"],"pass")
        self.assertFalse(r["canContinue"])

    def test_t05_metric(self):
        from workbench.metric_evidence import compare_metric
        spec = dict(metric="accuracy", unit="fraction", split="holdout", datasetPath="data.csv", sample="v1",
                    independentUnit="patient", uncertaintyRule="fixed cohort", thresholdSource="protocol v1",
                    baseline="standard", direction="higher", expected=0.8, tolerance=0.02, continueRule="within")
        obs = dict(spec,value=0.82)
        self.assertEqual(compare_metric(spec,obs,"reproduction")["status"],"metric_match")
        self.assertEqual(compare_metric(spec,dict(obs,value=0.83),"reproduction")["status"],"metric_mismatch")
        self.assertEqual(compare_metric(spec,dict(obs,unit="percent"),"reproduction")["status"],"incomparable")

    def test_missing_inventory(self):
        r=release_gate.validate_manuscript_release_gate(None,manuscript_text="Paper")
        self.assertFalse(r["passed"])
        self.assertIn("claim_inventory_missing",[v["code"] for v in r["violations"]])
