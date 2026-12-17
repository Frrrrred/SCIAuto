"""Synthetic receipts for the manuscript statistics gate. No submitted code is run."""
import hashlib
import json
import unittest
from unittest.mock import patch

from workbench import integrity_gates, manuscript_scope, release_gate


COUNTS = dict(proposedTrials=2, baselineTrials=1, totalBenchmarks=2, reportedBenchmarks=2)
SOURCE = "df = df.dropna()\nprint('excluded', len(df))"
TEXT = "Predefined endpoint."


def audit(src=SOURCE, meta=COUNTS, text=TEXT, **kwargs):
    return integrity_gates.audit_seven_failure_modes(
        code_text=src, manuscript_text=text, run_meta=meta, **kwargs)


def release(code, meta, name="analysis.py"):
    files = {name: code, "run.json": meta}
    manifest = dict(codePath=name, runMetaPath="run.json")
    inputs, version = manuscript_scope.supplemental_inputs(None, manifest, "abc", files.__getitem__)
    return release_gate.validate_manuscript_release_gate(
        None, manuscript_text=TEXT, integrity_inputs=inputs, manifest_sha=version,
        contributions=[dict(type="empirical_finding")])


class IntegrityCoverage(unittest.TestCase):
    def test_missing_empty_invalid_and_unrelated_code_never_pass(self):
        for src, state in [("", "missing"), ("  ", "empty"), ("# comment", "empty"),
                           ("def broken(", "syntax_error"), ("return 1", "syntax_error"),
                           ("pass", "no_signal"), ("x <- 1", "no_signal"), ("print(1)", "no_signal")]:
            with self.subTest(src=src):
                out = audit(src)
                self.assertFalse(out["passed"])
                self.assertFalse(out["inputCoverage"]["analysisCode"])
                self.assertEqual(out["inputStatus"]["analysisCode"]["state"], state)
                expected = "not_applicable" if state == "no_signal" else "unchecked"
                self.assertEqual(out["checks"]["train_test_split_leakage"], expected)

    def test_rule_applicability_is_separate_from_valid_python_and_findings(self):
        out = audit("raise RuntimeError('must never execute')\n" + SOURCE)
        self.assertTrue(out["passed"], out)
        self.assertEqual(out["inputStatus"]["analysisCode"]["parser"], "parsed")
        self.assertEqual(out["checks"]["silent_nan_or_inf_drop"], "checked")
        self.assertEqual(out["checks"]["train_test_split_leakage"], "not_applicable")
        out = audit("df = df.dropna()")
        self.assertTrue(all(out["inputCoverage"].values()))
        self.assertFalse(out["passed"])
        self.assertEqual(out["checks"]["silent_nan_or_inf_drop"], "failed")

    def test_comments_and_string_literals_do_not_supply_code_or_suppress_a_finding(self):
        for src in ("x=1 # np.random.seed(1)", "s='np.random.seed(1)'", "pass # roc_curve(y_test)", "np.random.seed(1)",
                    "foo(method='np.random.rand() seed=1')"):
            with self.subTest(src=src):
                self.assertEqual(audit(src)["inputStatus"]["analysisCode"]["state"], "no_signal")
        for src in ("np.random.rand() # seed=1", "np.random.rand()\nseed=None", "np.random.default_rng()"):
            with self.subTest(src=src):
                self.assertEqual(audit(src)["checks"]["seed_cherry_picking_or_missing_seed"], "failed")
        self.assertEqual(audit(SOURCE+" # fdr", text="We evaluated 4 hypotheses.")["assessment"], "failed")
        adjusted = audit(SOURCE+"\nmultipletests(ps, method='holm')", text="We tested 4 hypotheses.")
        self.assertEqual(adjusted["checks"]["uncontrolled_multiple_testing"], "checked")
        self.assertEqual(audit(code_language="R")["inputStatus"]["analysisCode"]["state"], "unsupported")
        broken = audit("def broken( # np.random.rand() roc_curve(y_test) argmax")
        self.assertEqual(broken["checks"]["seed_cherry_picking_or_missing_seed"], "unchecked")
        self.assertEqual(broken["checks"]["metric_threshold_posthoc_tuning"], "unchecked")

    def test_real_partition_must_precede_fitting_even_with_placeholder_names(self):
        step = "data = StandardScaler().fit_transform(data)\n"
        main = "def main():\n    train, test = train_test_split(data)"
        for prefix in ("", "train, test = None, None\n"):
            with self.subTest(prefix=prefix):
                result = audit(prefix + step + main)
                self.assertFalse(result["passed"])
                self.assertEqual(result["checks"]["train_test_split_leakage"], "failed")
        result = audit("def analyze(data):\n    return train_test_split(data)")
        self.assertTrue(result["passed"])
        self.assertEqual(result["checks"]["train_test_split_leakage"], "checked")
        nested = audit("train, test = train_test_split(StandardScaler().fit_transform(data))")
        self.assertEqual(nested["checks"]["train_test_split_leakage"], "failed")
        custom = audit(step + "train, test = custom_partition(data)\n" + SOURCE)
        self.assertEqual(custom["checks"]["train_test_split_leakage"], "failed")
        two_step = audit("scaler = StandardScaler()\nscaler.fit(data)\n" + main)
        self.assertEqual(two_step["checks"]["train_test_split_leakage"], "failed")
        after = audit("train, test = data[:80], data[80:]\ntrain = scaler.fit_transform(train)\n" + SOURCE)
        self.assertTrue(after["passed"])

    def test_bad_counts_are_not_silently_coerced(self):
        for key, value in [("proposedTrials", False), ("proposedTrials", 0), ("baselineTrials", "bad"),
                           ("baselineTrials", 0), ("baselineTrials", 1.5), ("reportedBenchmarks", None),
                           ("totalBenchmarks", -1), ("reportedBenchmarks", 3), ("reportedBenchmarks", -1)]:
            with self.subTest(key=key, value=value):
                out = audit(meta={**COUNTS, key: value})
                self.assertFalse(out["passed"])
                field = "baselineBudget" if key.endswith("Trials") else "benchmarkCoverage"
                self.assertEqual(out["inputStatus"][field]["state"], "invalid")
                self.assertFalse(out["inputCoverage"][field])
        out = audit(meta=dict(COUNTS, reportedBenchmarks=0))
        self.assertEqual(out["checks"]["selective_subset_reporting"], "failed")

    def test_names_and_descriptive_strings_alone_cannot_supply_statistical_evidence(self):
        for src in ("train, test = None, None", "training, latest = 1, 2"):
            with self.subTest(src=src):
                self.assertFalse(audit(src)["passed"])
        for src in ("df.dropna()\nnote='excluded'", "df.dropna()\nprint('dropped')"):
            with self.subTest(src=src):
                self.assertEqual(audit(src)["checks"]["silent_nan_or_inf_drop"], "failed")

    def test_independent_evidence_is_checked_even_with_bad_inputs(self):
        out = audit("def broken( # fdr", dict(COUNTS, baselineTrials="bad", reportedBenchmarks=1),
                    "We evaluated 4 hypotheses.")
        self.assertEqual(out["assessment"], "failed")
        self.assertEqual(out["checks"]["uncontrolled_multiple_testing"], "failed")
        self.assertEqual(out["checks"]["selective_subset_reporting"], "failed")
        self.assertEqual(out["checks"]["baseline_hyperparam_asymmetry"], "unchecked")
        self.assertEqual(out["inputStatus"]["analysisCode"]["line"], 1)

    def test_a_count_override_cannot_hide_a_finding_from_either_source(self):
        failing = dict(COUNTS, proposedTrials=13, reportedBenchmarks=1)
        for observed, supplied in [(failing, COUNTS), (COUNTS, failing), (failing, [])]:
            ledger = dict(trials=[], invalidLines=[], runMeta=observed)
            with self.subTest(supplied=supplied), patch.object(integrity_gates, "summarize_trials", return_value=ledger):
                out = audit(meta=supplied)
                self.assertFalse(out["passed"])
                self.assertEqual(out["checks"]["baseline_hyperparam_asymmetry"], "failed")
                self.assertEqual(out["checks"]["selective_subset_reporting"], "failed")
                self.assertEqual(out["inputStatus"]["baselineBudget"]["state"], "conflict" if supplied else "invalid")

    def test_non_python_paths_encoding_and_malformed_json_keep_auditable_receipts(self):
        for name, code, state in [("a.R", SOURCE.encode(), "unsupported"), ("a", SOURCE.encode(), "unsupported"),
                                  ("a.ipynb", b"{}", "unsupported"), ("a.py", b"\xff", "invalid_encoding"),
                                  ("a.py", b"", "empty"), ("a.py", b"def broken(", "syntax_error")]:
            with self.subTest(name=name, state=state):
                out = release(code, json.dumps(COUNTS).encode(), name)
                self.assertFalse(out["integrity"]["passed"])
                self.assertEqual(out["integrity"]["inputStatus"]["analysisCode"]["state"], state)
                self.assertIn("integrity_inputs_missing", {v["code"] for v in out["violations"]})
                self.assertEqual(out["integrity"]["sourceDigests"]["codePath"], hashlib.sha256(code).hexdigest())
        for raw in (b"null", b"[]", b"broken", b'{"x":1,"x":2}', b"\xff"):
            with self.subTest(raw=raw):
                out = release(b"df.dropna()", raw)["integrity"]
                self.assertEqual(out["inputStatus"]["baselineBudget"]["state"], "invalid")
                self.assertEqual(out["checks"]["silent_nan_or_inf_drop"], "failed")
                self.assertFalse(out["passed"])
