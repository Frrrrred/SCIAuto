from pathlib import Path
import os
import json
import hashlib
import tempfile
import unittest
from unittest.mock import patch

import legacy_assets
import local_assets
import local_panels
import renderer


class LocalBuildTests(unittest.TestCase):
    def test_template_manifest_rejects_corrupt_duplicate_and_out_of_scope_content(self):
        directory = Path(self.enterContext(tempfile.TemporaryDirectory()))
        assets = directory / "offline-media/image-templates"
        ui_dir = directory / "ui"
        assets.mkdir(parents=True)
        ui_dir.mkdir(parents=True)
        payload = b"local contents"
        (assets / "star.webp").write_bytes(payload)
        (assets / "star_bad.webp").write_bytes(payload)
        digest = hashlib.sha256(payload).hexdigest()
        fp_star = hashlib.sha256(("star\0" + digest).encode()).hexdigest()
        fp_bad_id = hashlib.sha256(("star_bad\0" + digest).encode()).hexdigest()
        with patch.object(local_panels, "UI", ui_dir):
            for rows in ([fp_star, fp_star], [fp_bad_id], ["invalid"]):
                (ui_dir / "thumbnail-checksums.json").write_text(json.dumps(rows), encoding="utf8")
                with self.subTest(rows=rows), self.assertRaises(ValueError):
                    local_panels.thumbnails(directory)

    def test_original_image_library_and_agent_navigation_are_served_locally(self):
        home = Path(os.environ.get("SCIAUTO_TEST_RENDERER", renderer.DEFAULT_HOME))
        if not (home / "module-index.json").is_file():
            self.skipTest("requires local renderer")
        files = local_assets.product_files(home)
        self.assertIn(b'ImageTemplateLibrary', files["assets/sciauto-images.js"])
        library = files["assets/sciauto-templates.js"]
        self.assertIn(b'astro-blackhole', library)
        self.assertIn(b'image-template-grid', library)
        self.assertNotIn(b'https://public.', library)
        originals = [data for name,data in files.items() if name.startswith("image-templates/")]
        self.assertEqual(16, len(originals))
        self.assertTrue(all(data.startswith(b"RIFF") and data[8:12] == b"WEBP" for data in originals))
        panel = files["assets/sciauto-agent.js"]
        for tab in (b'instructions', b'skills', b'subagents', b'mcp', b'servers'):
            self.assertIn(tab, panel)
        self.assertNotIn(b'useBilling', panel)

    def test_all_installed_research_examples_and_guide_dialogs_survive_the_product_build(self):
        home = Path(os.environ.get("SCIAUTO_TEST_RENDERER",renderer.DEFAULT_HOME))
        if not (home/"module-index.json").is_file():
            self.skipTest("requires local renderer")
        files = local_assets.product_files(home)
        presentation = files["assets/sciauto-presenters.js"]
        self.assertIn(b"function xy({ onUsePrompt:",presentation)
        self.assertIn(b"function ny({ open:",presentation)
        self.assertNotIn(b"PendingAction",presentation)
        for example in ("lit-review","clinical-trials","ml-pipeline","health-trends","paper-slides",
                        "interview-synthesis","oss-eval","quant-backtest","academic-site"):
            for index in (1,2):
                name = f"showcase/shots/{example}-{index}.webp"
                self.assertEqual((home/"src"/name).read_bytes(),files[name])

    def test_presenter_extraction_stops_at_the_following_declaration(self):
        self.assertEqual("const ui=1; ",legacy_assets.section("before const ui=1; after","const ui","after"))
        with self.assertRaises(ValueError):
            legacy_assets.section("different version","const ui","after")

    def test_module_closure_does_not_pull_unrelated_entry_points(self):
        graph={"assets/page":["./button"],"assets/button":["./page"],"assets/unused":[]}
        self.assertEqual({"assets/page","assets/button"},legacy_assets.dependencies(["assets/page"],graph))

    def test_cached_product_is_reused_and_verified(self):
        files = {"assets/js/entry.js":b"example","assets/js/page.js":b"example2"}
        with tempfile.TemporaryDirectory() as tmp, patch.object(local_assets,"product_files",return_value=files), \
                patch.dict(os.environ, SCIAUTO_UI_MODE="", SCIAUTO_DIST_DIR="", SCIAUTO_RENDERER_DIR="",
                           SCIAUTO_BUILD_CACHE=str(Path(tmp) / "cache")):
            home = Path(tmp) / "renderer"
            home.mkdir()
            (home / "module-index.json").write_text("{}", "utf-8")
            first=local_assets.build(home)
            self.assertEqual(first,local_assets.build(home))
            (first/"assets/js/entry.js").write_bytes(b"changed")
            with self.assertRaisesRegex(ValueError,"differs"):
                local_assets.build(home)

    def test_restored_product_contains_the_original_home_and_only_local_entry(self):
        home = Path(os.environ.get("SCIAUTO_TEST_RENDERER", renderer.DEFAULT_HOME))
        if not (home / "module-index.json").is_file():
            self.skipTest("Requires the restored local 1.1.5 renderer")
        files = local_assets.product_files(home)
        self.assertIn(b"<title>SCIAuto</title>", files["index.html"])
        self.assertEqual(1, files["index.html"].count(b"<title>"))
        self.assertIn(b"starter-card", files["assets/sciauto-presenters.js"])
        self.assertIn(b"SCIAuto Agent", files["assets/sciauto-presenters.js"])
        self.assertIn(b"sciauto_sidebar_open", files["assets/"+legacy_assets.SIDEBAR])
        self.assertRegex(files["assets/sciauto-app.js"], rb'defaultTheme:\s*"dark"')
        self.assertFalse(any(name in files for name in ("assets/index-DQmpoj2f.js","assets/api-D7kQW_Ut.js")))
        for name,data in files.items():
            if name.endswith((".js",".html",".css")):
                self.assertNotIn(b"clawsgo",data.lower(),name)
                self.assertNotIn(b"sciauto science",data.lower(),name)

    def test_font_path_is_scoped_to_the_stylesheet_asset_directory(self):
        self.assertEqual("assets/font.woff2",legacy_assets.font_path("/assets/font.woff2"))
        with self.assertRaises(ValueError):
            legacy_assets.font_path("/assets/../../private.woff2")

    def test_product_files_all_relative_esm_named_imports_resolve(self):
        import re

        home = Path(os.environ.get("SCIAUTO_TEST_RENDERER", renderer.DEFAULT_HOME))
        if not (home / "module-index.json").is_file():
            self.skipTest("Requires the restored local 1.1.5 renderer")

        for label, files in (("product_files", local_assets.product_files(home)), ("open_shell_files", local_assets.open_shell_files())):
            js_texts = {
                name: data.decode("utf-8")
                for name, data in files.items()
                if name.startswith("assets/") and name.endswith((".js", ".mjs"))
            }
            exports_cache: dict[str, set[str]] = {}

            def collect_exports(mod_name: str, trail: tuple[str, ...] = ()) -> set[str]:
                if mod_name in exports_cache:
                    return exports_cache[mod_name]
                if mod_name in trail or mod_name not in js_texts:
                    return set()
                src = js_texts[mod_name]
                names: set[str] = set()
                for m in re.finditer(r'\bexport\s+\*\s+from\s+["\']\./([^"\']+)["\']', src):
                    names |= collect_exports("assets/" + m.group(1), trail + (mod_name,))
                for m in re.finditer(r'\bexport\s+\*\s+as\s+([A-Za-z0-9_$]+)\s+from\s+["\']\./([^"\']+)["\']', src):
                    names.add(m.group(1))
                for m in re.finditer(r'\bexport\s*\{([^}]+)\}', src):
                    for part in m.group(1).split(","):
                        tok = part.strip()
                        if not tok:
                            continue
                        pieces = re.split(r"\s+as\s+", tok)
                        names.add(pieces[-1].strip())
                for m in re.finditer(r'\bexport\s+(?:async\s+)?(?:function|class)\s+([A-Za-z0-9_$]+)', src):
                    names.add(m.group(1))
                for m in re.finditer(r'\bexport\s+(?:const|let|var)\s+([^;]+)', src):
                    decl = m.group(1)
                    depth = 0
                    buf = []
                    for ch in decl + ",":
                        if ch in "([{":
                            depth += 1
                            buf.append(ch)
                        elif ch in ")]}":
                            depth = max(0, depth - 1)
                            buf.append(ch)
                        elif ch == "," and depth == 0:
                            lhs = "".join(buf).split("=", 1)[0].strip()
                            if re.fullmatch(r"[A-Za-z0-9_$]+", lhs):
                                names.add(lhs)
                            buf = []
                        else:
                            buf.append(ch)
                if re.search(r"\bexport\s+default\b", src):
                    names.add("default")
                exports_cache[mod_name] = names
                return names

            missing = []
            for mod_name, src in js_texts.items():
                for m in re.finditer(r'\bimport\s*\{([^}]+)\}\s*from\s*["\']\./([^"\']+)["\']', src):
                    target = "assets/" + m.group(2)
                    self.assertIn(target, js_texts, f"[{label}] {mod_name} imports missing file {target}")
                    avail = collect_exports(target)
                    for part in m.group(1).split(","):
                        tok = part.strip()
                        if not tok:
                            continue
                        imported_name = re.split(r"\s+as\s+", tok)[0].strip()
                        if imported_name not in avail:
                            missing.append(f"[{label}] {mod_name} imports {{{imported_name}}} from {target}, available={sorted(avail)[:12]}")
            self.assertEqual([], missing, "\n".join(missing[:20]))

            import subprocess
            with tempfile.TemporaryDirectory() as tmp_js:
                tmp_root = Path(tmp_js)
                (tmp_root / "package.json").write_text('{"type": "module"}', encoding="utf-8")
                for mod_name, src in js_texts.items():
                    out_f = tmp_root / mod_name
                    out_f.parent.mkdir(parents=True, exist_ok=True)
                    out_f.write_text(src, encoding="utf-8")
                syntax_probe = """
import fs from "node:fs";
import path from "node:path";
import { spawnSync } from "node:child_process";
const dir = path.join(process.argv[1], "assets");
const bad = [];
for (const name of fs.readdirSync(dir)) {
  if (!name.startsWith("sciauto-") || (!name.endsWith(".js") && !name.endsWith(".mjs"))) continue;
  const r = spawnSync(process.execPath, ["--check", path.join(dir, name)], { encoding: "utf8" });
  if (r.status !== 0) bad.push(`${name}: ${(r.stderr || r.stdout || "").trim()}`);
}
if (bad.length) {
  console.error(bad.join("\\n"));
  process.exit(1);
}
"""
                proc = subprocess.run(["node", "--input-type=module", "-e", syntax_probe, str(tmp_root)], capture_output=True, text=True, timeout=30)
                self.assertEqual(proc.returncode, 0, f"[{label}] JS syntax errors:\n{proc.stderr or proc.stdout}")
