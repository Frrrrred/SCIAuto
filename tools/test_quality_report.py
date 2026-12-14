"""The report must score the source that the tests actually exercised."""
import shutil
import tempfile
import unittest
from pathlib import Path

from tools.quality_report import score, summarize, verify_python, write_index


class QualityReportTests(unittest.TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.out = self.root / "report"
        self.out.mkdir()
        (self.root / "a.py").write_text("def choose(x):\n    if x:\n        return 1\n    return 2\n")
        self.record = "SF:a.py\nDA:1,1\nDA:2,1\nDA:3,1\nDA:4,0\nLF:4\nLH:3\nend_of_record\n"

    def test_empty_repeated_or_unrelated_source_never_becomes_a_zero_score(self):
        for bad in ("", self.record * 2, self.record.replace("a.py", "../a.py"),
                    self.record.replace("a.py", "missing.py")):
            with self.subTest(bad=bad), self.assertRaises(ValueError):
                score(self.root, self.out, bad)

    @unittest.skipUnless(shutil.which("crapper"), "requires crapper")
    def test_real_scoring_prefers_branch_counts_and_falls_back_to_lines(self):
        scores = score(self.root, self.out, self.record)
        self.assertEqual(scores[0]["coverage"], 75)
        self.assertAlmostEqual(scores[0]["crap"], 2.0625)
        branches = "BRDA:2,0,0,1\nBRDA:2,0,1,0\nBRF:2\nBRH:1\n"
        rows = score(self.root, self.out, self.record.replace("LF:", branches + "LF:"))
        self.assertEqual((rows[0]["coverage"], rows[0]["crap"]), (50, 2.5))
        self.assertFalse((self.root / ".metrics").exists())

    def test_different_sources_or_counts_cannot_be_scored_as_the_same_run(self):
        raw = self.record.replace("LF:", "BRF:2\nBRH:1\nLF:")
        counts = dict(num_statements=4, covered_lines=3, num_branches=2, covered_branches=1)
        data = {"files": {"a.py": {"summary": counts}}, "totals": counts}
        verify_python(raw, data)
        for altered in ("SF:a.py", "LH:3", "BRH:1", "LF:4", "BRF:2"):
            with self.subTest(altered=altered), self.assertRaises(ValueError):
                verify_python(raw.replace(altered, altered + "0"), data)

    def test_file_swaps_do_not_cancel_out_in_project_totals(self):
        def counts(hits):
            return dict(num_statements=4, covered_lines=hits, num_branches=2, covered_branches=1)

        raw = self.record.replace("LF:", "BRF:2\nBRH:1\nLF:")
        other = raw.replace("a.py", "b.py").replace("LH:3", "LH:4").replace("DA:4,0", "DA:4,1")
        data = {"files": {"a.py": {"summary": counts(4)}, "b.py": {"summary": counts(3)}},
                "totals": {key: value + counts(4)[key] for key, value in counts(3).items()}}
        with self.assertRaisesRegex(ValueError, r"a\.py"):
            verify_python(raw + other, data)

    def test_input_edits_with_unchanged_line_counts_invalidate_a_run(self):
        from tools.quality_report import input_hashes, check_inputs
        frontend = self.root / "frontend"
        frontend.mkdir()
        (self.root / "tools").mkdir()
        (self.root / "tools/frontend_coverage.mjs").write_text("")
        (self.root / "tools/quality_report.py").write_text("")
        js = frontend / "sample.js"
        js.write_text("return 1")
        before = input_hashes(self.root, "javascript")
        check_inputs(self.root, "javascript", before)
        js.write_text("return 2")
        with self.assertRaisesRegex(ValueError, "sample.js"):
            check_inputs(self.root, "javascript", before)
        js.write_text("return 1")
        (frontend / "test_new.mjs").write_text("")
        with self.assertRaisesRegex(ValueError, "test_new.mjs"):
            check_inputs(self.root, "javascript", before)

    def test_index_embeds_only_selected_data_and_escapes_script_endings(self):
        name = "</script><title>unsafe</title>"
        write_index(self.out, {"python": {"functions": 1}}, {"python": [{"name": name}]})
        html = (self.out / "index.html").read_text(encoding="utf8")
        self.assertNotIn(name, html)
        self.assertIn(r"\u003c/script>", html)
        self.assertNotIn("@@RESULTS@@", html)

    def test_missing_branch_data_is_unknown_and_not_zero(self):
        totals = summarize(self.record)
        self.assertIsNone(totals["branches"])
        self.assertIsNone(totals["taken"])

    def test_branch_and_line_totals_use_their_own_denominators(self):
        totals = summarize(self.record + "SF:b.py\nLF:1\nLH:0\nBRF:3\nBRH:1\nend_of_record\n")
        self.assertEqual(totals, dict(files=2, lines=5, covered=3, branches=3, taken=1))
