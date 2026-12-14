from __future__ import annotations

import tempfile
import unittest
from pathlib import Path

from workbench import academic_closures, file_diff


class V9Stage4InlineEditAndSplitDiffTests(unittest.TestCase):
    def test_01_split_hunks_produce_aligned_columns_and_intraline_word_tokens(self):
        before = b"alpha = 0.10\nbeta = 1.25\ngamma = 3.0\n"
        after = b"alpha = 0.15\nbeta = 1.25\ngamma = 3.5\ndelta = 1.0\n"

        hk_list = file_diff.split_hunks(before, after, context_lines=2)
        self.assertEqual(len(hk_list), 1)
        hk = hk_list[0]
        self.assertIn("splitRows", hk)
        rows = hk["splitRows"]
        self.assertTrue(len(rows) >= 4)

        pair_row = rows[0]
        self.assertEqual(pair_row["leftLine"], 1)
        self.assertEqual(pair_row["rightLine"], 1)
        self.assertTrue(any(tok["changed"] and "0.10" in tok["text"] for tok in pair_row["leftTokens"]))
        self.assertTrue(any(tok["changed"] and "0.15" in tok["text"] for tok in pair_row["rightTokens"]))

        ctx_row = rows[1]
        self.assertEqual(ctx_row["kind"], "ctx")
        self.assertEqual(ctx_row["leftText"], "beta = 1.25")
        self.assertEqual(ctx_row["rightText"], "beta = 1.25")

    def test_02_inline_selection_transform_presets_and_custom_instruction_lock_invariants(self):
        with tempfile.TemporaryDirectory() as tmp:
            ws = Path(tmp)
            (ws / "references.bib").write_text(
                "@article{vaswani2017,\n  title={Attention Is All You Need},\n  year={2017}\n}\n",
                encoding="utf-8",
            )
            sample = (
                "Furthermore, it is important to note that our model delves into "
                "spectral relaxation — achieving 94.2% accuracy \\cite{vaswani2017}."
            )
            res = academic_closures.transform_inline_selection(
                ws,
                selected_text=sample,
                action="naturalize",
                file_path="main.tex",
            )
            self.assertTrue(res["ok"])
            self.assertTrue(res["changed"])
            self.assertNotIn("delves into", res["transformedText"])
            self.assertNotIn("Furthermore, it is important to note that", res["transformedText"])
            self.assertIn("94.2%", res["transformedText"])
            self.assertIn("\\cite{vaswani2017}", res["transformedText"])
            self.assertTrue(len(res["hunks"]) >= 1)

            # Fix broken LaTeX syntax
            broken_tex = "\\textbf{Signal SNR is $18.5 dB"
            fixed = academic_closures.transform_inline_selection(
                ws,
                selected_text=broken_tex,
                action="fix_error",
                file_path="main.tex",
                diagnostic="Missing $ inserted",
            )
            self.assertTrue(fixed["ok"])
            self.assertTrue(fixed["changed"])
            self.assertEqual(fixed["transformedText"].count("$") % 2, 0)
            self.assertEqual(fixed["transformedText"].count("{"), fixed["transformedText"].count("}"))

            # Custom localized instruction
            custom = academic_closures.transform_inline_selection(
                ws,
                selected_text="learning_rate = 1e-3",
                action="custom",
                instruction="将 1e-3 改为 5e-4",
                file_path="train.py",
            )
            self.assertTrue(custom["ok"])
            self.assertEqual(custom["transformedText"], "learning_rate = 5e-4")


if __name__ == "__main__":
    unittest.main()
