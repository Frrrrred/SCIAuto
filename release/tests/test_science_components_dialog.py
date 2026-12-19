"""Compile the production Windows bridge and exercise a private, offline helper fixture."""
import os
from pathlib import Path
import subprocess
import sys
import unittest

from release.desktop.windows_package import desktop_dependencies
from release.tests.test_local_setup_installer import _LayoutTempDir
from release.tests.webview_probe import compile_probe


@unittest.skipUnless(os.name == "nt", "Windows native setup")
class ScienceComponentsDialog(unittest.TestCase):
    def test_native_import_and_selection(self):
        with _LayoutTempDir() as temp:
            root = Path(temp)
            desktop = Path(__file__).resolve().parents[1] / "desktop" / "Desktop.cs"
            probe = compile_probe(root, "ScienceComponentsDialog", *desktop_dependencies(),
                                  desktop, entry="ScienceComponentsDialogTest")
            result = subprocess.run([probe, sys.executable, desktop.with_name("science_bundle.py")],
                                    cwd=root.parent, capture_output=True,
                                    timeout=60, creationflags=subprocess.CREATE_NO_WINDOW)
            self.assertEqual(result.returncode, 0, result.stderr.decode("utf-8", "replace"))
            self.assertIn(b"PASS", result.stdout)
