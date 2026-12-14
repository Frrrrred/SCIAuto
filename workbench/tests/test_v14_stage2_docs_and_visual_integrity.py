"""Stage 2 TDD suite: Bilingual Flagship Product Release Pages (`README.md` + `README_EN.md`),
Structured `CHANGELOG.md`, Dual-Theme Panoramic Architecture SVGs, `<picture>` Asset Pairing,
and link, privacy, and optional integration checks.
"""
from __future__ import annotations

import re
import unittest
import xml.etree.ElementTree as ET
from pathlib import Path

from release import report_privacy
from workbench import release_catalog


REPO_ROOT = Path(__file__).resolve().parents[2]


def _extract_relative_file_refs(md_text: str) -> list[str]:
    refs: list[str] = []
    # Markdown links and images: [label](target) / ![alt](target)
    for m in re.finditer(r"!?\[[^\]]*\]\(([^)]+)\)", md_text):
        target = m.group(1).strip().strip("<>").split("#", 1)[0].split("?", 1)[0].strip()
        if target and not target.startswith(("http://", "https://", "mailto:")):
            refs.append(target)
    # HTML <img src="..."> and <source srcset="...">
    for m in re.finditer(r"""\b(?:src|srcset)=["']([^"']+)["']""", md_text):
        target = m.group(1).strip().split()[0].split("#", 1)[0].split("?", 1)[0].strip()
        if target and not target.startswith(("http://", "https://", "data:")):
            refs.append(target)
    return refs


class TestV14Stage2DocsAndVisualIntegrity(unittest.TestCase):
    def test_01_all_repo_resident_whitelist_files_and_dual_theme_visual_assets_exist_and_pass_privacy(self) -> None:
        png_magic = b"\x89PNG\r\n\x1a\n"
        for rel in release_catalog.CONTROLLED_DISTRIBUTION_WHITELIST:
            if rel == "THIRD_PARTY_SOURCES.json":
                # Staged at release bundle assembly time
                continue
            path = REPO_ROOT / rel
            self.assertTrue(path.is_file(), f"Missing whitelisted release surface file: {rel}")
            raw = path.read_bytes()
            self.assertGreater(len(raw), 64, f"File unexpectedly tiny: {rel}")
            report_privacy.check_bytes(raw)
            if rel.endswith((".md", ".svg")):
                if rel not in ("README.md", "README_EN.md"):
                    self.assertIsNone(re.search(rb"cc\s*switch", raw, re.I), f"Third-party brand leak in {rel}")
                self.assertNotIn(b"Users\\Administrator", raw)
                self.assertNotIn(b"Users/Administrator", raw)
            if rel.endswith(".png"):
                self.assertTrue(raw.startswith(png_magic), f"Invalid PNG header in {rel}")
            if rel.endswith(".svg"):
                root = ET.fromstring(raw.decode("utf-8"))
                self.assertTrue(root.tag.endswith("svg"), f"Root tag is not <svg> in {rel}")
                # Must be 100% self-contained with zero external image/font imports
                svg_txt = raw.decode("utf-8")
                self.assertNotIn("@import", svg_txt)
                self.assertIsNone(re.search(r"<image\b[^>]*https?://", svg_txt, re.I))

    def test_02_bilingual_readmes_have_working_links_and_setup_guidance(self) -> None:
        readme_zh = (REPO_ROOT / "README.md").read_text("utf-8")
        readme_en = (REPO_ROOT / "README_EN.md").read_text("utf-8")

        # Bidirectional language switcher + CHANGELOG link
        self.assertIn("README_EN.md", readme_zh)
        self.assertIn("CHANGELOG.md", readme_zh)
        self.assertIn("README.md", readme_en)
        self.assertIn("CHANGELOG.md", readme_en)

        # Preserve historical README contract assertions
        self.assertIn("Vibe Research", readme_zh)
        self.assertIn("MIT", readme_zh)
        self.assertIn("docker compose", readme_zh.lower())

        # Must embed theme-adaptive <picture prefers-color-scheme> blocks for hero, architecture, and feature showcase
        for label, doc in (("README.md", readme_zh), ("README_EN.md", readme_en)):
            self.assertGreaterEqual(doc.count("<picture>"), 3, f"{label} should have >=3 <picture> theme-adaptive visuals")
            self.assertIn("(prefers-color-scheme: dark)", doc)
            self.assertIn("docs/product/icon-128.png", doc)
            self.assertIn("docs/product/workbench-dark.png", doc)
            self.assertIn("docs/product/workbench.png", doc)
            self.assertIn("docs/product/architecture-dark.svg", doc)
            self.assertIn("docs/product/architecture-light.svg", doc)
            self.assertIn("docs/product/ecosystem-and-review-dark.png", doc)
            self.assertIn("docs/product/ecosystem-and-review-light.png", doc)
            self.assertGreaterEqual(doc.count("<details"), 3, f"{label} should use collapsible <details> install/FAQ accordions")
            self.assertIn(f"v{release_catalog.PRODUCT_VERSION}", doc)

            # Every relative file link MUST exist AND belong to CONTROLLED_DISTRIBUTION_WHITELIST (0 dead links on GitHub!)
            refs = _extract_relative_file_refs(doc)
            self.assertGreaterEqual(len(refs), 8)
            for ref in refs:
                norm = ref.replace("\\", "/").lstrip("./")
                self.assertIn(
                    norm,
                    release_catalog.CONTROLLED_DISTRIBUTION_WHITELIST,
                    f"{label} links to non-whitelisted path '{norm}' which would 404 on the private distribution repo!",
                )
                self.assertTrue((REPO_ROOT / norm).is_file(), f"Broken relative link '{norm}' in {label}")

        # Keep onboarding and real release targets stable across wording changes.
        version = release_catalog.PRODUCT_VERSION
        base = f"https://github.com/Frrrrred/SCIAuto/releases/download/v{version}/"
        for doc in (readme_zh, readme_en):
            for asset in (f"SCIAuto-{version}-windows-x64-offline.exe",
                          f"SCIAuto-{version}-windows-x64.exe",
                          f"SCIAuto-{version}-windows-x64-offline-quick.zip",
                          f"sciauto_{version}_amd64.deb", "SHA256SUMS"):
                self.assertIn(base + asset, doc)
            for topic in ("CC Switch", "Docker Desktop", "WSL 2", "Python 3.11"):
                self.assertIn(topic, doc)
            guide = "docs/program-checkpoints.md"
            self.assertIn(f"](https://github.com/Frrrrred/SCIAuto/blob/v{version}/{guide})", doc)
            self.assertTrue((REPO_ROOT / guide).is_file())
        self.assertIn("一键配置", readme_zh)
        self.assertIn("安装 Docker Desktop", readme_zh)
        self.assertIn("does not install CC Switch", readme_en)

    def test_03_changelog_md_tracks_all_release_catalog_versions_with_governance_sections(self) -> None:
        changelog = (REPO_ROOT / "CHANGELOG.md").read_text("utf-8")
        self.assertEqual(
            changelog,
            release_catalog.render_changelog_markdown(),
            "CHANGELOG.md drifted from single-source release_catalog.render_changelog_markdown()!",
        )
        for entry in release_catalog.list_releases():
            self.assertIn(entry["version"], changelog)
            self.assertIn(entry["date"], changelog)

        for required in (
            "核心亮点",
            "关键能力演进",
            "实测基线",
            "安全加固、数据保护与溯源保证",
            "适用边界与已知限制",
        ):
            self.assertIn(required, changelog)

        for ref in _extract_relative_file_refs(changelog):
            norm = ref.replace("\\", "/").lstrip("./")
            self.assertIn(norm, release_catalog.CONTROLLED_DISTRIBUTION_WHITELIST)


if __name__ == "__main__":
    unittest.main()
