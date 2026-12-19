"""Exercise the shipping UI without the checkout or the legacy renderer."""
import csv
from pathlib import Path
import subprocess
import sys
from tempfile import TemporaryDirectory
import tomllib
import unittest
from zipfile import ZipFile, ZipInfo

from frontend.workbench_ui import WORKBENCH_UI_FILES
from release.desktop import build_slim_runtime as slim


class SlimWorkbenchAssets(unittest.TestCase):
    def test_science_tool_is_shipped_without_shipping_build_drivers(self):
        manifest = tomllib.loads((slim.ROOT / "pyproject.toml").read_text("utf8"))
        self.assertIn("desktop/science_bundle.py", manifest["tool"]["setuptools"]["package-data"]["release"])
        self.assertFalse(slim._should_strip_wheel_member("release/desktop/science_bundle.py"))
        self.assertTrue(slim._should_strip_wheel_member("release/desktop/build_windows_release.py"))

    def test_renderer_adapter_names_only_apply_to_top_level_frontend_files(self):
        self.assertTrue(slim._should_strip_wheel_member("frontend/local_panels.py"))
        self.assertFalse(slim._should_strip_wheel_member("frontend/plugins/local_panels.py"))
        self.assertFalse(slim._should_strip_wheel_member("workbench/local_panels.py"))

    def test_packaged_workbench_builds_without_legacy_inputs(self):
        root = slim.ROOT
        frontend = root / "frontend"
        config = tomllib.loads((root / "pyproject.toml").read_text("utf-8"))
        patterns = config["tool"]["setuptools"]["package-data"]["frontend"]
        sources = {p for pattern in ("*.py", *patterns) for p in frontend.glob(pattern)}
        sources.add(root / "release/SCIAutoTray.ico")
        record = f"sciauto-{config['project']['version']}.dist-info/RECORD"
        with TemporaryDirectory() as tmp:
            work = Path(tmp)
            raw, wheel = work / "raw.whl", work / "slim.whl"
            with ZipFile(raw, "w") as archive:
                for path in sorted(sources):
                    if path == frontend / "ssh-password.sh":
                        helper = ZipInfo("frontend/ssh-password.sh")
                        helper.create_system = 0
                        helper.external_attr = 0o644 << 16
                        archive.writestr(helper, path.read_text("utf-8").replace("\n", "\r\n").encode())
                    elif path.is_file():
                        archive.write(path, path.relative_to(root).as_posix())
                archive.writestr(record, b"")
            slim.sanitize_runtime_wheel(raw, wheel)
            with ZipFile(wheel) as archive:
                names = set(archive.namelist())
                ui = {n.removeprefix("frontend/ui/") for n in names if n.startswith("frontend/ui/")}
                self.assertEqual(ui, WORKBENCH_UI_FILES)
                rows = csv.reader(archive.read(record).decode().splitlines())
                self.assertEqual({row[0] for row in rows}, names)
                helper = archive.getinfo("frontend/ssh-password.sh")
                self.assertEqual(3, helper.create_system)
                self.assertEqual(0o755, (helper.external_attr >> 16) & 0o777)
                self.assertEqual(archive.read(helper), (frontend / "ssh-password.sh").read_text("utf-8").encode())
                for name in ("legacy_assets.py", "local_panels.py", "local_editor.py",
                             "modules.mjs", "readable.mjs"):
                    self.assertNotIn("frontend/" + name, names)
                for name in ("renderer.py", "local_editor_drafts.py", "local_laboratory.py",
                             "research-browser.mjs", "terminal-helper.cjs", "ssh-password.sh"):
                    self.assertIn("frontend/" + name, names)
                archive.extractall(work / "installed")
            # Neither an installed package nor the checkout can fill omissions.
            subprocess.run([sys.executable, "-I", "-B", "-S", "-c", """
import os, sys
from pathlib import Path
root = Path.cwd() / "installed"
sys.path[:0] = [str(root), str(root / "frontend")]
for key in ("SCIAUTO_DIST_DIR", "SCIAUTO_RENDERER_DIR", "SCIAUTO_UI_MODE", "CLAWSGO_ASAR"):
    os.environ.pop(key, None)
os.environ["SCIAUTO_BUILD_CACHE"] = str(Path.cwd() / "cache")
import local_assets
from local_laboratory import operate
assert callable(operate)
site = local_assets.build()
assert 'sciauto-open-app.js' in (site / 'index.html').read_text('utf-8')
scripts = {p.name:p for p in (site / 'assets').glob('*.js')}
pending = ['sciauto-open-app.js']
seen = set()
while pending:
    name = pending.pop()
    if name in seen:
        continue
    seen.add(name)
    source = scripts[name].read_text('utf8')
    for ref in local_assets._RELATIVE_JS.finditer(source):
        assert ref[3].startswith('./'), (name, ref[3])
        pending.append(ref[3][2:])
assert seen == set(scripts), set(scripts) - seen
assert {'sciauto-open-workspaces-research-results.js', 'sciauto-open-workspaces-research-revision.js',
        'sciauto-open-workspaces-research-pdf-compare.js', 'sciauto-workflow-versions.js'} <= seen
stale = Path.cwd() / "previous-renderer"
os.environ["SCIAUTO_RENDERER_DIR"] = str(stale)
assert local_assets.build() == site
stale.mkdir()
(stale / "module-index.json").write_text("{}", "utf-8")
assert local_assets.build() == site
assert not any(name.split(".")[-1] == "legacy_assets" for name in sys.modules)
for asset in ('sciauto-open-app.js', 'sciauto-open-shell.css', 'sciauto-model-picker.js',
              'sciauto-local-proxy.js', 'sciauto-chat-state.js', 'geist-latin.woff2'):
    assert (site / 'assets' / asset).stat().st_size > 0, asset
"""], cwd=work, check=True, timeout=30)
