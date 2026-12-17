"""Exercise the public submission gate against local, versioned evidence."""
import hashlib
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from workbench import manuscript_scope, release_gate


class SubmissionEvidence(unittest.TestCase):
    def setUp(self):
        self.ws = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.text = "The proof establishes a finite bound."
        self.ref = dict(self.save("proof.md", b"Lemma 1. Finite sums stay finite."), locator="Lemma 1.")
        self.claim = dict(id="c", text=self.text, tier="analytical_derivation", evidence=self.ref)
        self.fig = self.save("graph.svg", b'<svg><circle r="3"/></svg>')

    def save(self, name, raw):
        (self.ws / name).write_bytes(raw)
        return dict(path=name, sha256=hashlib.sha256(raw).hexdigest())

    def gate(self, **changes):
        args = dict(manuscript_text=self.text, claim_inventory=[self.claim], figures_manifest=[self.fig],
                    contributions=[dict(type="theory", claimIds=["c"])])
        return release_gate.validate_manuscript_release_gate(self.ws, **(args | changes))

    def blocked(self, result, code):
        self.assertFalse(result["passed"])
        self.assertIn(code, [e["code"] for e in result["violations"]])

    def test_frozen_waiver_needs_a_written_reason_and_matching_protocol(self):
        for reason in ("No diagrams needed.", True, ["automatic"], "  ", 42):
            with self.subTest(reason=reason):
                raw = json.dumps(dict(studyType="theory", noFiguresReason=reason)).encode()
                args = dict(figures_manifest=[], protocol=self.save("study.json", raw))
                result = self.gate(**args, protocol_resolver=lambda _: True)
                if reason == "No diagrams needed.":
                    self.assertTrue(result["passed"])
                    self.assertTrue(result["coverage"]["figuresNotApplicable"])
                    self.blocked(self.gate(**args, protocol_resolver=lambda _: False), "figure_inventory_missing")
                    self.save("study.json", raw + b" ")
                    self.blocked(self.gate(**args, protocol_resolver=lambda _: True), "figure_inventory_missing")
                else:
                    self.blocked(result, "figure_inventory_missing")
                    self.assertFalse(result["coverage"]["figuresNotApplicable"])

    def test_proof_requires_nonblank_textual_locator(self):
        self.assertTrue(self.gate()["passed"])
        for locator in (" ", 1, "missing", None, ["Lemma 1."]):
            with self.subTest(locator=locator):
                claim = dict(self.claim, evidence=dict(self.ref, locator=locator))
                self.blocked(self.gate(claim_inventory=[claim]), "claim_source_missing")

    def test_experimental_method_cannot_pass_without_applicable_statistics(self):
        text = "Our ablation outperforms the baseline."
        args = dict(manuscript_text=text, contributions=[dict(type="new_method", claimIds=["c"])],
                    claim_inventory=[dict(self.claim, text=text, tier="verified_experiment", evidence={"run":"a"})],
                    evidence_resolver=lambda _: {"status":"metric_match","resultMatch":True})
        meta = dict(proposedTrials=1, baselineTrials=1, totalBenchmarks=1, reportedBenchmarks=1)
        for inputs in ({}, dict(codePath=b"pass", runMetaPath=json.dumps(meta).encode())):
            self.blocked(self.gate(**args, integrity_inputs=inputs), "integrity_inputs_missing")
        ok = self.gate(**args, integrity_inputs=dict(codePath=b"train_test_split(data)", runMetaPath=json.dumps(meta).encode()))
        self.assertTrue(ok["passed"], ok["violations"])

    def test_proof_in_manuscript_cannot_be_verified_against_a_different_draft(self):
        old = self.save("paper.md", (self.text + "\n## Appendix\nLemma 1.").encode())
        staged = (self.text + "\n## Revised").encode()
        claim = dict(self.claim, evidence=dict(old, locator="Lemma 1."))
        reads = {"paper.md": staged, "graph.svg": (self.ws / "graph.svg").read_bytes()}
        report = self.gate(manuscript_path="paper.md", claim_inventory=[claim], document_reader=reads.__getitem__)
        self.blocked(report, "claim_source_missing")
        current = dict(old, sha256=hashlib.sha256(staged).hexdigest(), locator="Revised")
        self.assertTrue(self.gate(manuscript_path="paper.md", claim_inventory=[dict(claim, evidence=current)],
                                  document_reader=reads.__getitem__)["passed"])

    def test_only_reasoned_exclusions_complete_body_review(self):
        sentence = "An additional assertion needs review."
        subject = "passage:" + manuscript_scope.identity(sentence)
        for decision, reason, accepted in (("excluded", "Background only.", True),
                                            ("excluded", " ", False), ("supports", "Different scope.", False)):
            with self.subTest(decision=decision, reason=reason):
                row = dict(subject=subject, reason=reason, decision=decision)
                with patch.object(manuscript_scope, "reviews", return_value=[row]):
                    result = self.gate(manuscript_text=self.text + " " + sentence)
                self.assertEqual(result["passed"], accepted)
                self.assertEqual(result["bodyReview"]["pending"], [] if accepted else [sentence])

    def test_malformed_experiment_response_does_not_abort_or_approve(self):
        claim = dict(self.claim, tier="verified_experiment", evidence={"run": "a"})
        for response in (None, {}, {"status": ["metric_match"]}, {"status": "evidence_stale"},
                         {"status": "metric_mismatch"}, {"status": "metric_match", "resultMatch": False}):
            with self.subTest(response=response):
                result = self.gate(claim_inventory=[claim], evidence_resolver=lambda _: response)
                self.blocked(result, "experiment_evidence_missing")
        for status in ("metric_match", "metric_mismatch"):
            report = self.gate(claim_inventory=[dict(claim, evidenceStatus=status)],
                               evidence_resolver=lambda _: {"status": status, "resultMatch": status == "metric_match"})
            self.assertTrue(report["passed"], report["violations"])

    def test_claim_inventory_and_tier_checks_remain_independent(self):
        claims = [None, self.claim, dict(self.claim, text="", tier="other"),
                  dict(id="d", tier="bounded_assumption", text="Missing", figures=["unknown.svg"])]
        report = self.gate(claim_inventory=claims, contributions=[None, dict(type="theory", claimIds=["x"])])
        self.assertEqual(report["checkedClaims"], 4)
        self.assertEqual(report["coverage"]["checkedClaims"], 2)
        for code in ("invalid_claim", "claim_id_invalid", "claim_text_missing", "invalid_claim_tier",
                     "claim_text_unbound", "claim_figure_missing", "invalid_contribution", "contribution_claim_missing"):
            self.blocked(report, code)

    def test_supported_literature_requires_both_a_located_source_and_a_review(self):
        ref = self.save("study.txt", b"DOI: 10.1/p\nResults\nA finite bound follows.")
        ref.update(paperId="10.1/p", quote="A finite bound follows.")
        claim = dict(self.claim, tier="verified_literature", evidence=ref)
        for decision in ("contradicts", "uncertain", "supports"):
            row = dict(subject="claim:c", decision=decision, reason="Read the result.")
            with patch.object(manuscript_scope, "reviews", return_value=[row]):
                self.assertEqual(self.gate(claim_inventory=[claim])["passed"], decision == "supports")
                broken = dict(claim, evidence=dict(ref, sha256="0" * 64))
                self.blocked(self.gate(claim_inventory=[broken]), "literature_relation_unverified")

    def test_missing_stale_and_denied_figure_versions_are_not_interchangeable(self):
        claim = dict(self.claim, figures=["graph.svg"])
        args = dict(figures_manifest=[dict(self.fig, mtimeNs="0")], claim_inventory=[claim])
        self.assertTrue(self.gate(**args)["passed"])
        self.save("graph.svg", b'<svg><circle r="4"/></svg>')
        stale = self.gate(**args)
        for code in ("figure_mtime_stale", "figure_sha256_stale", "claim_figure_stale"):
            self.blocked(stale, code)
        self.blocked(self.gate(**args, document_reader=lambda _: None), "figure_path_invalid")
        missing = self.gate(figures_manifest=[dict(self.fig, path="missing.svg")])
        self.blocked(missing, "figure_missing")
        self.assertEqual(missing["checkedFigures"], 0)
