"""Exercise the production rail and search in an isolated, offline WebView2."""
import os
from pathlib import Path
import shutil
import tempfile
import unittest

from release.tests.test_workbench_visual import HERE, SIZES, bundle, render


def capture(output, sizes=SIZES):
    with tempfile.TemporaryDirectory() as directory:
        site = Path(directory) / "site"
        bundle(site)
        shutil.copyfile(HERE / "rail_probe.mjs", site / "workbench_probe.mjs")
        return render(site, output, sizes)


@unittest.skipUnless(os.name == "nt", "Native Windows WebView2")
class RailVisual(unittest.TestCase):
    def test_keyboard_selection_and_long_names(self):
        with tempfile.TemporaryDirectory() as directory:
            sizes = (SIZES[0], SIZES[2])
            rows = capture(Path(directory), sizes)
            self.assertEqual(rows, [[w, h, scale, "p36", "shared", "failed", 252]
                                    for w, h, scale in sizes])
