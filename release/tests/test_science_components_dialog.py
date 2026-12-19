"""Compile the production Windows bridge and exercise a private, offline helper fixture."""
import json
import os
from pathlib import Path
import subprocess
import sys
import unittest

from release.desktop.windows_package import desktop_dependencies
from release.desktop import science_bundle
from release.tests.test_science_bundle import wheel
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
            wheels, kit = root / "wheels", root / "自定义 组件"
            wheels.mkdir()
            for name in science_bundle.SCIENCE:
                wheel(wheels, name)
            science_bundle.export_bundle(wheels, kit, trusted=True)
            raw = (kit / science_bundle.LOCK).read_bytes()
            portable = science_bundle._portable(json.loads(raw), science_bundle._sha(raw))
            (root / "受管依赖.json").write_bytes(science_bundle._encoded(portable))
            proof = kit.with_name(kit.name + science_bundle.VERIFICATION_SUFFIX)
            result = subprocess.run([probe, sys.executable, desktop.with_name("science_bundle.py"), kit, proof],
                                    cwd=root.parent, capture_output=True,
                                    timeout=150, creationflags=subprocess.CREATE_NO_WINDOW)
            self.assertEqual(result.returncode, 0, result.stderr.decode("utf-8", "replace"))
            self.assertIn(b"PASS", result.stdout)
