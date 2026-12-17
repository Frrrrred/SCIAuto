"""Offline desktop checks of the production shell with synthetic run receipts."""
from pathlib import Path
import os
import shutil
import tempfile
import unittest

from release.tests.test_workbench_visual import HERE, SIZES, bundle, render


def capture(output, sizes=SIZES, cases=("patrol", "memory", "remote")):
    with tempfile.TemporaryDirectory() as directory:
        site = Path(directory) / "site"
        bundle(site)
        shutil.copyfile(HERE / "c2_probe.mjs", site / "workbench_probe.mjs")
        for case in cases:
            (site / "scenario.mjs").write_text(f"export default '{case}';", encoding="utf-8")
            yield case, render(site, output / case, sizes)


@unittest.skipUnless(os.name == "nt", "Native Windows WebView2")
class VerificationVisual(unittest.TestCase):
    def test_patrol_memory_and_remote_receipts(self):
        with tempfile.TemporaryDirectory() as directory:
            sizes = (SIZES[0], SIZES[2])
            for case, result in capture(Path(directory), sizes):
                with self.subTest(case=case):
                    self.assertEqual(result, [[w, h, scale, case, 252] for w, h, scale in sizes])
