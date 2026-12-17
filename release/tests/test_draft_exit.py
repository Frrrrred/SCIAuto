"""The native host must not dispose an edited document without a decision."""
import os
from pathlib import Path
import shutil
import subprocess
import unittest

from release.desktop.windows_package import desktop_dependencies
from release.tests.test_local_setup_installer import _InstallerTempDir
from release.tests.webview_probe import compile_probe


@unittest.skipUnless(os.name == "nt", "Native Windows WebView2")
class DraftExit(unittest.TestCase):
    def test_window_exit_and_hide(self):
        repo = Path(__file__).resolve().parents[2]
        with _InstallerTempDir() as folder:
            root = Path(folder)
            exe = compile_probe(root, "DraftExit", *desktop_dependencies(),
                                repo / "release/desktop/Desktop.cs", entry="DraftExitTest")
            shell = repo / "frontend/open_shell"
            shutil.copyfile(shell / "store/window-drafts.js", root / "window-drafts.js")
            shutil.copyfile(shell / "jsx-runtime.js", root / "sciauto-jsx-runtime.js")
            result = subprocess.run([exe], cwd=root, capture_output=True, timeout=30,
                                    creationflags=subprocess.CREATE_NO_WINDOW)
            self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
            self.assertIn(b"PASS", result.stdout)
