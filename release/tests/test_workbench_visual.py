"""Render the shipped workbench in a temporary WebView2 profile without a backend."""
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import unittest

from release.tests.test_local_setup_installer import _InstallerTempDir
from release.tests.webview_probe import compile_probe

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[1]
SIZES = [(1280, 720, 1), (1366, 768, 1), (1536, 864, 1.25), (1920, 1080, 1.5), (2560, 1440, 1)]


def bundle(site, source=ROOT):
    # Use a fresh interpreter for the reference checkout to avoid the current module cache.
    subprocess.run([sys.executable, "-B", "-X", "utf8", "-c", """
from pathlib import Path
import sys
import local_assets
site = Path(sys.argv[1])
for name, data in local_assets.open_shell_files().items():
    path = site / name
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(data)
""", str(site)], cwd=source / "frontend", check=True, timeout=40)
    html = (site / "index.html").read_text(encoding="utf8").split("<body>")[0]
    policy = "default-src 'none'; script-src 'self'; style-src 'self' 'unsafe-inline'; img-src 'self' data:; font-src 'self'"
    html = html.replace("<head>", f'<head><meta http-equiv="Content-Security-Policy" content="{policy}">')
    (site / "index.html").write_text(html + '<body><div id="fixture"></div>'
        '<script type="module" src="./workbench_probe.mjs"></script></body></html>', encoding="utf8")
    shutil.copyfile(HERE / "workbench_probe.mjs", site / "workbench_probe.mjs")
    (site / "fixtures.mjs").write_text("export const receipts = " + json.dumps(fixtures()), encoding="utf8")


def fixtures():
    from frontend.tests._paths import ensure_test_paths
    from workbench.tests.test_integrity_coverage import audit
    ensure_test_paths()
    import local_lab_r16
    with tempfile.TemporaryDirectory() as directory:
        root = Path(directory)
        for name in ("结果", "结果 A.csv"):
            (root / name).write_text(name, encoding="utf8")
        items = local_lab_r16._r16_mentions(root, None, "", {"scope":"file", "query":"结果"})["items"]
        return {"items": sorted(items, key=lambda item: -len(item["path"])), "broken": audit("def broken(")}


def render(site, output, sizes=SIZES):
    output.mkdir(parents=True, exist_ok=True)
    with _InstallerTempDir() as directory:
        temp = Path(directory)
        exe = compile_probe(temp, "WorkbenchProbe")
        result = subprocess.run([exe, site.resolve(), output.resolve(), json.dumps(sizes)], cwd=temp,
                                capture_output=True, timeout=90, creationflags=subprocess.CREATE_NO_WINDOW)
        if result.returncode:
            raise AssertionError(result.stdout + result.stderr[-1200:])
        return [json.loads(row) for row in result.stdout.splitlines() if row.startswith(b"[")]


@unittest.skipUnless(os.name == "nt", "Native Windows WebView2")
class WorkbenchVisual(unittest.TestCase):
    def test_desktop_layout_references_draft_recovery_and_gate(self):
        with tempfile.TemporaryDirectory() as directory:
            site, output = Path(directory) / "site", Path(directory) / "screens"
            bundle(site)
            observed = render(site, output)
            self.assertEqual([tuple(row[:3]) for row in observed], SIZES)
            self.assertEqual(len({tuple(row[3:]) for row in observed}), 1)
            for width, height, scale in SIZES:
                with self.subTest(width=width, height=height, scale=scale):
                    png = (output / f"{width}.png").read_bytes()
                    self.assertEqual(png[:8], b"\x89PNG\r\n\x1a\n")
                    self.assertEqual(int.from_bytes(png[16:20], "big"), round(width * scale))
                    self.assertEqual(int.from_bytes(png[20:24], "big"), round(height * scale))
