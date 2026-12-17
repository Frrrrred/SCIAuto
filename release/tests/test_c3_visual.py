"""Exercise the shipped WebView2 shell offline, with synthetic C3 RPC responses."""
import os
from pathlib import Path
import shutil
import tempfile
import unittest

from release.tests.test_workbench_visual import HERE, SIZES, bundle, render


def capture(output, sizes=SIZES, cases=("mission", "health", "folders")):
    with tempfile.TemporaryDirectory() as directory:
        site = Path(directory) / "site"
        bundle(site)
        shutil.copyfile(HERE / "c3_probe.mjs", site / "workbench_probe.mjs")
        for case in cases:
            (site / "scenario.mjs").write_text(f"export default '{case}';", encoding="utf-8")
            yield case, render(site, output / case, sizes)


@unittest.skipUnless(os.name == "nt", "Native Windows WebView2")
class MissionVisual(unittest.TestCase):
    def test_paging_health_and_folder_controls(self):
        with tempfile.TemporaryDirectory() as directory:
            sizes = (SIZES[0], SIZES[2])
            for case, result in capture(Path(directory), sizes):
                with self.subTest(case=case):
                    self.assertEqual(result, [[w, h, scale, case, 252] for w, h, scale in sizes])
