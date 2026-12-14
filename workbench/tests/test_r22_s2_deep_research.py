"""R22 Stage 2: deep research verification must use independent evidence, never the excerpt a claim was cut from."""
from __future__ import annotations

from pathlib import Path
import sys
import tempfile
import unittest

REPO = Path(__file__).resolve().parents[2]
if str(REPO) not in sys.path:
    sys.path.insert(0, str(REPO))

from workbench import deep_research_pipeline, integrity_gates  # noqa: E402

AGREE_A = {
    "title": "Lithium doping of garnet electrolytes",
    "doi": "10.1000/garnet.a",
    "year": 2022,
    "abstract": "Lithium doping increases the ionic conductivity of garnet solid electrolytes by 40% at room temperature.",
}
AGREE_B = {
    "title": "Aliovalent substitution in LLZO garnets",
    "doi": "10.1000/garnet.b",
    "year": 2023,
    "abstract": "We find that lithium doping increases ionic conductivity in garnet solid electrolytes across five compositions.",
}
CONTRA_C = {
    "title": "Grain boundary limits in doped garnets",
    "doi": "10.1000/garnet.c",
    "year": 2024,
    "abstract": "Excess lithium doping decreases the ionic conductivity of garnet solid electrolytes because of grain boundary phases.",
}
UNRELATED = {
    "title": "Cryo-EM motion correction",
    "doi": "10.1000/cryo",
    "year": 2021,
    "abstract": "Patch-based motion correction improves cryo-EM map resolution to 2.1 angstrom.",
}


class R22DeepResearchTests(unittest.TestCase):
    def _run(self, papers, **kw):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        return Path(tmp.name), deep_research_pipeline.run_deep_research_synthesis(Path(tmp.name), topic="garnet conductivity", raw_papers=papers, **kw)

    def _statuses(self, res):
        return {row["citeKey"]: row["status"] for row in res["groundingReport"]["items"]}

    def test_01_single_source_is_never_reported_as_supported(self):
        _, res = self._run([AGREE_A])
        statuses = set(self._statuses(res).values())
        self.assertEqual({"single_source"}, statuses)
        self.assertEqual(0, res["groundingReport"]["corroboratedClaims"])

    def test_02_two_agreeing_independent_papers_corroborate(self):
        _, res = self._run([AGREE_A, AGREE_B])
        statuses = self._statuses(res)
        self.assertIn("corroborated", statuses.values(), res["groundingReport"]["items"])
        row = next(r for r in res["groundingReport"]["items"] if r["status"] == "corroborated")
        self.assertTrue(row["supportingSources"])
        self.assertNotIn(row["citeKey"], {s["key"] for s in row["supportingSources"]}, "origin cannot support itself")

    def test_03_opposite_direction_is_flagged_as_contradiction(self):
        _, res = self._run([AGREE_A, CONTRA_C])
        self.assertIn("contradicted", self._statuses(res).values())
        self.assertTrue(res["contradictions"], "contradiction ledger must record the conflicting pair")
        pair = res["contradictions"][0]
        self.assertEqual({"P01", "P02"}, {pair["claimKey"], pair["againstKey"]})

    def test_04_unrelated_papers_do_not_corroborate_each_other(self):
        _, res = self._run([AGREE_A, UNRELATED])
        self.assertEqual({"single_source"}, set(self._statuses(res).values()))

    def test_05_ledger_written_and_semantic_synthesis_flag_reported(self):
        ws, res = self._run([AGREE_A, AGREE_B, CONTRA_C])
        ledger = (ws / res["topicLedgerPath"]).read_text(encoding="utf-8")
        self.assertIn("Contradictions", ledger)
        self.assertFalse(res["semanticSynthesis"])

    def test_06_model_written_sentences_are_checked_one_by_one(self):
        def fake_model(body):
            text = (
                "Lithium doping increases the ionic conductivity of garnet electrolytes.\n"
                "Garnet electrolytes are fully stable against water for ten years."
            )
            return "end_turn", [{"type": "text", "text": text}]

        _, res = self._run([AGREE_A, AGREE_B], request_fn=fake_model)
        self.assertTrue(res["semanticSynthesis"])
        sents = res["synthesis"]["sentences"]
        self.assertEqual(2, len(sents))
        self.assertEqual("supported", sents[0]["status"])
        self.assertTrue(sents[0]["citeKeys"])
        self.assertEqual("unsupported", sents[1]["status"])
        self.assertEqual([], sents[1]["citeKeys"])

    def test_model_must_ground_each_quantity_in_the_cited_sentence(self):
        claim = AGREE_A["abstract"]
        invented = claim.replace("40%", "94%")
        def model(_):
            text = f"{claim} {invented}\n{claim.replace('40%', '40 ms')}"
            return "end_turn", [{"type": "text", "text": text}]

        ws, result = self._run([AGREE_A], request_fn=model)
        synthesis = result["synthesis"]
        self.assertEqual([("supported", ["P01"]), ("unsupported", []), ("unsupported", [])],
                         [(row["status"], row["citeKeys"]) for row in synthesis["sentences"]])
        self.assertEqual(synthesis["unsupportedCount"], 2)
        ledger = (ws / result["ledgerVersionPath"]).read_text(encoding="utf8")
        self.assertIn(f"{invented} — `unsupported`", ledger)

    def test_model_list_markers_do_not_remove_leading_decimals_or_minus_signs(self):
        claims = ["40.5% of garnet samples were transparent.", "-40 °C was the starting temperature."]
        def model(_):
            return "end_turn", [{"type": "text", "text": "\n".join([*claims, "1. " + claims[0]])}]

        _, result = self._run([AGREE_A], request_fn=model)
        self.assertEqual([*claims, claims[0]], [row["sentence"] for row in result["synthesis"]["sentences"]])

    def test_short_adjacent_chinese_claims_are_not_omitted_or_joined(self):
        sentence = "薄膜涂层使镜片的光学透射率提高了40％。"
        def model(_):
            return "end_turn", [{"type": "text", "text": sentence + "增益为90%。"}]

        _, result = self._run([dict(AGREE_A, abstract=sentence)], request_fn=model)
        self.assertEqual([("supported", ["P01"]), ("unsupported", [])],
                         [(row["status"], row["citeKeys"]) for row in result["synthesis"]["sentences"]])

    def test_short_complete_sentence_at_minimum_length_remains_evidence(self):
        sentence = "电解质导电性能提升5%。"
        result = integrity_gates.assess_independent_corroboration(
            sentence, origin_key="P01", sources=[{"key": "P02", "text": sentence}])
        self.assertEqual(result["status"], "corroborated")

    def test_mixed_evidence_prioritizes_disagreement_over_an_exact_match(self):
        claim = AGREE_A["abstract"]
        for text in [claim + " " + CONTRA_C["abstract"], CONTRA_C["abstract"] + " " + claim]:
            result = integrity_gates.assess_independent_corroboration(
                claim, origin_key="P01", sources=[{"key": "P02", "text": text}])
            self.assertEqual(result["status"], "contradicted")
            self.assertEqual(result["supporting"], [])
            self.assertEqual(result["contradicting"][0]["sentence"], CONTRA_C["abstract"])

    def test_similar_direction_alone_does_not_verify_a_measured_effect(self):
        _, result = self._run([AGREE_A, AGREE_B])
        self.assertEqual({"P01": "single_source", "P02": "corroborated"}, self._statuses(result))

    def test_numeric_attestation_keeps_sign_magnitude_and_units(self):
        verify = integrity_gates.verify_claim_source_entailment
        for claim, excerpt, expected in [
            ("40%", "", "weak_or_unsupported"),
            ("40%", "40 ms", "contradicted_numeric"),
            ("40％", "40%", "supported"),
            ("40 mg/L", "40 mg", "contradicted_numeric"),
            ("40 μm", "40 µm", "supported"),
            ("2024 MPa", "2024 GPa", "contradicted_numeric"),
            ("1.2e-3 s", "1.2e-4 s", "contradicted_numeric"),
            ("−40 °C", "40 °C", "contradicted_numeric"),
            ("40.0 %", "40%", "supported"),
        ]:
            with self.subTest(claim=claim, excerpt=excerpt):
                result = verify(citation_key="P01", locator="Abstract",
                                claim=f"The measured effect reached {claim}.",
                                source_excerpt=f"The measured effect reached {excerpt}.")
                self.assertEqual(expected, result["status"])

    def test_disk_excerpt_cannot_pool_numbers_from_unrelated_sentences(self):
        claim = "The coating increased optical transmission by 40%."
        with tempfile.TemporaryDirectory() as td:
            source = Path(td) / "article.txt"
            def verify():
                return integrity_gates.verify_claim_source_entailment(
                    citation_key="P01", claim=claim, source_excerpt=claim,
                    locator="Results", workspace=td, source_path=source.name)

            source.write_text(claim.replace("optical ", "optical\n"), encoding="utf8")
            from hashlib import sha256
            verified = verify()
            self.assertTrue(verified["onDiskVerified"])
            self.assertEqual(verified["sourceSha256"], sha256(source.read_bytes()).hexdigest())
            source.write_text(claim.replace("40%", "14%") + " The control used 40% less material.", encoding="utf8")
            changed = verify()
            self.assertEqual(changed["status"], "contradicted_ungrounded_excerpt")
            self.assertNotEqual(changed["sourceSha256"], verified["sourceSha256"])

    def test_verbatim_match_cannot_cut_off_a_leading_digit_or_sign(self):
        claim = "40% of samples showed optical transmission."
        with tempfile.TemporaryDirectory() as td:
            source = Path(td) / "article.txt"
            for prefix in ("1", "-", "0."):
                source.write_text(prefix + claim, encoding="utf8")
                result = integrity_gates.verify_claim_source_entailment(
                    citation_key="P01", claim=claim, source_excerpt=claim, locator="Results",
                    workspace=td, source_path=source.name)
                self.assertFalse(result["onDiskVerified"])

    def test_contrary_effects_and_missing_claims_cannot_be_approved_by_model(self):
        from unittest.mock import Mock
        model = Mock(return_value=("end_turn", [{"type": "text", "text": '{"verdict":"supported"}'}]))
        for claim, expected in [("", "weak_or_unsupported"),
                                (AGREE_A["abstract"].replace("increases", "decreases"), "contradicted_polarity")]:
            result = integrity_gates.verify_claim_source_entailment(
                citation_key="P01", claim=claim, source_excerpt=AGREE_A["abstract"],
                locator="Results", request_fn=model)
            self.assertEqual(result["status"], expected)
        model.assert_not_called()

    def test_optional_semantic_review_keeps_the_lexical_fallback(self):
        from unittest.mock import Mock
        args = dict(citation_key="P01", claim=AGREE_A["abstract"], source_excerpt=AGREE_A["abstract"], locator="Abstract")
        for verdict, expected in [("supported", "supported"), ("contradicted", "contradicted_polarity"),
                                  ("unsupported", "weak_or_unsupported")]:
            model = Mock(return_value=("end_turn", [{"type": "text", "text": '{"verdict":"' + verdict + '"}'}]))
            self.assertEqual(integrity_gates.verify_claim_source_entailment(**args, request_fn=model)["status"], expected)
            model.assert_called_once()
        failed = Mock(side_effect=TimeoutError("fixture timeout"))
        self.assertEqual(integrity_gates.verify_claim_source_entailment(**args, request_fn=failed)["status"], "supported")

    def test_quantities_in_a_different_sentence_are_not_claim_evidence(self):
        claim = "The coating increased optical transmission by 40%."
        other = "The control used 40% less material."
        for sentence, expected in [(claim, "supported"), (claim.replace("40%", "14%"), "weak_or_unsupported")]:
            result = integrity_gates.verify_claim_source_entailment(
                citation_key="P01", claim=claim, source_excerpt=sentence + " " + other, locator="Results")
            self.assertEqual(result["status"], expected)

    def test_explicit_source_requires_a_workspace(self):
        claim = AGREE_A["abstract"]
        result = integrity_gates.verify_claim_source_entailment(
            citation_key="P01", claim=claim, source_excerpt=claim, locator="Results", source_path="missing.pdf")
        self.assertEqual(result["status"], "unverified_missing_excerpt")
        self.assertFalse(result["onDiskVerified"])

    def test_pdf_preview_is_not_a_verbatim_source_when_text_is_missing(self):
        from unittest.mock import patch
        claim = AGREE_A["abstract"]
        with tempfile.TemporaryDirectory() as td:
            source = Path(td) / "preview.pdf"
            source.write_bytes(b"%PDF-test")
            with patch("workbench.agent_tools._read_pdf_file", return_value={"title": claim, "excerpts": []}):
                result = integrity_gates.verify_claim_source_entailment(
                    citation_key="P01", claim=claim, source_excerpt=claim,
                    locator="Results", workspace=td, source_path=source.name)
            self.assertEqual(result["status"], "unverified_missing_excerpt")
            self.assertFalse(result["onDiskVerified"])

    def test_mcp_metadata_alone_cannot_verify_an_unsupported_claim(self):
        from workbench.research_mcp_server import dispatch_research_mcp_tool
        def verify(**kw):
            return dispatch_research_mcp_tool(
                "citation_verify", dict(entry={"doi": AGREE_A["doi"]}, **kw),
                fetch_fn=lambda url: {"message": {"title": [AGREE_A["title"]], "DOI": AGREE_A["doi"]}})

        self.assertTrue(verify()["verified"])
        cited = dict(locator="Abstract", source_excerpt=AGREE_A["abstract"])
        self.assertTrue(verify(claim=AGREE_A["abstract"], **cited)["verified"])
        failed = verify(claim=AGREE_A["abstract"].replace("40%", "94%"), **cited)
        self.assertEqual(failed["claimEntailment"]["status"], "contradicted_numeric")
        self.assertFalse(failed["verified"])
        self.assertTrue(failed["metadataVerified"])
        self.assertIn("contradicted_numeric", failed["error"])

    def test_07_corroboration_helper_rejects_self_support(self):
        out = integrity_gates.assess_independent_corroboration(
            AGREE_A["abstract"],
            origin_key="P01",
            sources=[{"key": "P01", "text": AGREE_A["abstract"]}],
        )
        self.assertEqual("single_source", out["status"])


if __name__ == "__main__":
    unittest.main()
