"""Changes to a reported result or its attribution need human review."""
import unittest

from workbench.academic_closures import (
    _extract_citation_keys_from_snippet,
    _verify_citations_and_equations,
    verify_selection_invariants,
)


class SelectionEvidenceTests(unittest.TestCase):
    def test_quantity_and_binding_changes_need_review(self):
        for old, new in [
            ("A=2, B=8", "A=8, B=2"),
            ("A=2, B=8", "B=2, A=8"),
            ("x=−3.1e-5", "x=3.1e-5"),
            ("p < .05", "p > .05"),
            (r"p \leq 0.01", r"p \geq 0.01"),
            ("5 mg/kg", "5 mg/L"),
            ("3.1mM", "3.1μM"),
            ("5mg", "6mg"),
            ("2 µg", "2 g"),
            ("5 ± 1", "5 + 1"),
            ("5 cm²", "5 cm³"),
            (r"2\,\mathrm{mg}", r"2\,\mathrm{g}"),
            ("10 毫克", "10 克"),
        ]:
            with self.subTest(old=old, new=new):
                ok, issues = verify_selection_invariants(None, old, new, action="polish")
                self.assertFalse(ok)
                self.assertTrue(issues)

    def test_explicit_change_only_covers_the_requested_value(self):
        for new in ["A=3, B=9", "A=4, B=8", "A=3 kg, B=8", "A=3, C=8"]:
            with self.subTest(new=new):
                self.assertFalse(verify_selection_invariants(
                    None, "A=2, B=8", new, instruction="将 2 改为 3"
                )[0])
        self.assertTrue(verify_selection_invariants(
            None, "A=2, B=8", "A=3, B=8", instruction="将 2 改为 3"
        )[0])

    def test_equivalent_notation_and_non_numeric_copyediting(self):
        for old, new in [
            ("A = 2 mg, p ≤ .05", r"A=2mg, p \leq .05"),
            ("2 µg", "2 μg"),
            ("The 12 subjects improved.", "All 12 participants improved."),
            (r"94.2\% of samples", "94.2% of samples"),
            (r"\cite{ref1, ref2}", r"\parencite{ref1,ref2}"),
        ]:
            with self.subTest(old=old, new=new):
                self.assertEqual(verify_selection_invariants(None, old, new), (True, []))

    def test_fix_and_explain_cannot_bypass_review(self):
        for action in ("explain", "fix_error"):
            self.assertFalse(verify_selection_invariants(None, "p < 0.05", "p < 0.5", action=action)[0])

    def test_citations_with_options_multiplicity_and_order(self):
        src = r"\parencite[see][p. 5]{Alpha, Beta} \citep*{Beta} \textcite{Zed}"
        self.assertEqual(_extract_citation_keys_from_snippet(src), ["Alpha", "Beta", "Beta", "Zed"])
        for old, new, path in [
            (src, src.replace("Alpha", "Gamma"), "paper.tex"),
            (src, src.replace(r"\citep*{Beta}", ""), "paper.tex"),
            (r"\cite{X} \cite{Y}", r"\cite{Y} \cite{X}", "paper.tex"),
            ("@Xu @Li", "@Xu", "paper.typ"),
            ("[@alpha.2024]", "[@alpha.2025]", "paper.md"),
        ]:
            with self.subTest(old=old, new=new):
                ok, issues = verify_selection_invariants(None, old, new, file_path=path)
                self.assertFalse(ok)
                self.assertIn("引文", " ".join(issues))

    def test_missing_bibliography_cannot_report_all_matched(self):
        _, note = _verify_citations_and_equations(None, r"\cite{Demo}", file_path="paper.tex")
        self.assertNotIn("全部匹配", note)
        self.assertIn(".bib", note)
