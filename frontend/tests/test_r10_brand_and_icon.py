import pathlib as _sciauto_pathlib, sys as _sciauto_sys
_SCIAUTO_REPO_ROOT = _sciauto_pathlib.Path(__file__).resolve().parents[2]
if str(_SCIAUTO_REPO_ROOT) not in _sciauto_sys.path:
    _sciauto_sys.path.insert(0, str(_SCIAUTO_REPO_ROOT))
from frontend.tests._paths import FRONTEND_DIR as _FE_PATH, REPO_ROOT as _REPO_PATH  # noqa: E402
import hashlib
import os
from pathlib import Path
import re
import unittest

import local_assets
import renderer

REPO_ROOT = _REPO_PATH

# Legacy ClawsGO "GO" cartoon tray icon digest from R1-R9 baseline (must never reappear)
LEGACY_CLAWSGO_TRAY_ICO_SHA256 = hashlib.sha256(
    (Path(os.environ.get("SCIAUTO_TEST_RENDERER", renderer.DEFAULT_HOME)) / "src/favicon.ico").read_bytes()
).hexdigest() if (Path(os.environ.get("SCIAUTO_TEST_RENDERER", renderer.DEFAULT_HOME)) / "src/favicon.ico").is_file() else ""


class R10BrandAndIconTests(unittest.TestCase):
    def test_brand_logo_svg_and_icons_js_export_sciauto_emblem(self):
        svg_path = REPO_ROOT / "frontend/ui/brand-logo.svg"
        self.assertTrue(svg_path.is_file(), "frontend/ui/brand-logo.svg must exist")
        svg_text = svg_path.read_text(encoding="utf-8")
        self.assertIn("<svg", svg_text)
        self.assertNotIn("clawsgo", svg_text.lower())
        self.assertNotIn("sciauto science", svg_text.lower())

        icons_js = (REPO_ROOT / "frontend/ui/icons.js").read_text(encoding="utf-8")
        self.assertRegex(icons_js, r"export\s+(?:const|function)\s+SciAutoBrandSvg")

        shell_in = (REPO_ROOT / "frontend/ui/shell.in.js").read_text(encoding="utf-8")
        self.assertIn("SciAutoBrandSvg", shell_in)
        self.assertIn('"SCIAuto"', shell_in)

    def test_no_sciauto_science_in_active_source_and_built_site(self):
        # Active source files must unify "SCIAuto Science" -> "SCIAuto"
        for rel in (
            "frontend/ui/app.js",
            "frontend/local_assets.py",
            "frontend/local_desktop_view.py",
            "frontend/local_vectors.py",
            "tools/windows_test/ego_visit.py",
            "tools/windows_test/http_smoke.py",
            "tools/windows_test/resume_ego.ps1",
        ):
            text = (REPO_ROOT / rel).read_text(encoding="utf-8")
            if rel not in ("frontend/local_assets.py", "frontend/local_desktop_view.py"):
                self.assertIsNone(
                    re.search(r"sciauto\s+science", text, re.I),
                    f"Residual 'SCIAuto Science' found in {rel}",
                )

        home = Path(os.environ.get("SCIAUTO_TEST_RENDERER", renderer.DEFAULT_HOME))
        if not (home / "module-index.json").is_file():
            self.skipTest("Requires local renderer baseline")

        files = local_assets.product_files(home)
        self.assertIn(b"<title>SCIAuto</title>", files["index.html"])
        self.assertNotIn(b"SCIAuto Science", files["index.html"])
        self.assertIn(b'href="/favicon.svg"', files["index.html"])
        self.assertIn(b'href="/favicon.ico"', files["index.html"])
        self.assertIn(b'href="/app-icon.png"', files["index.html"])

        for asset_name in ("favicon.svg", "favicon.ico", "app-icon.png"):
            self.assertIn(asset_name, files, f"Built site must publish {asset_name}")

        # Built favicon.ico and app-icon.png must NOT match legacy ClawsGO "GO" icons
        orig_fav = (home / "src/favicon.ico").read_bytes()
        orig_png = (home / "src/app-icon.png").read_bytes()
        self.assertNotEqual(files["favicon.ico"], orig_fav)
        self.assertNotEqual(files["app-icon.png"], orig_png)
        self.assertTrue(files["favicon.ico"][:4] == b"\x00\x00\x01\x00", "favicon.ico must be valid ICO")
        self.assertTrue(files["app-icon.png"][:8] == b"\x89PNG\r\n\x1a\n", "app-icon.png must be valid PNG")

        # Zero "SCIAuto Science" or "ClawsGO" across every generated HTML/JS/CSS asset
        for name, data in files.items():
            if name.endswith((".js", ".html", ".css")):
                low = data.lower()
                self.assertNotIn(b"clawsgo", low, f"Legacy clawsgo string in {name}")
                self.assertIsNone(
                    re.search(rb"sciauto\s+science", low),
                    f"Ununified 'SCIAuto Science' string in {name}",
                )

    def test_native_tray_ico_and_executables_updated(self):
        tray_ico = REPO_ROOT / "release/SCIAutoTray.ico"
        self.assertTrue(tray_ico.is_file())
        raw = tray_ico.read_bytes()
        self.assertEqual(raw[:4], b"\x00\x00\x01\x00")
        # Legacy ClawsGO tray ico was 8861 bytes sha256 2630...; new multi-size SCIAuto ico must differ
        self.assertNotEqual(len(raw), 8861, "release/SCIAutoTray.ico must not be the old ClawsGO 8861-byte icon")
        self.assertTrue((REPO_ROOT / "release/desktop/Desktop.cs").is_file() or (REPO_ROOT / "release/SCIAutoTray.exe").is_file())
        self.assertTrue((REPO_ROOT / "release/desktop/Bootstrap.cs").is_file() or (REPO_ROOT / "release/SCIAutoNotify.exe").is_file())


if __name__ == "__main__":
    unittest.main()
