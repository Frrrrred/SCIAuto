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

            # The source repository includes guides outside the standalone distribution.
            guides = {"docs/program-checkpoints.md", "docs/docker-reproduction.md", "docs/hindsight-local.md",
                      "docs/portable-desktop.md", "release/desktop/MACOS.md"}
            refs = _extract_relative_file_refs(doc)
            self.assertGreaterEqual(len(refs), 8)
            self.assertTrue(guides.issubset(refs), f"Missing setup or checkpoint guide in {label}")
            for ref in refs:
                norm = ref.replace("\\", "/").removeprefix("./")
                self.assertIn(norm, set(release_catalog.CONTROLLED_DISTRIBUTION_WHITELIST) | guides)
                self.assertTrue((REPO_ROOT / norm).is_file(), f"Broken relative link '{norm}' in {label}")

        self.assertIn("一键配置", readme_zh)
        self.assertIn("安装 Docker Desktop", readme_zh)
        self.assertIn("does not install CC Switch", readme_en)

    def test_windows_and_linux_downloads_track_their_own_revisions(self) -> None:
        version = release_catalog.PRODUCT_VERSION
        releases = "https://github.com/Frrrrred/SCIAuto/releases"
        windows = f"v{version}-r20"
        self.assertEqual(release_catalog.WINDOWS_TAG, windows)
        for path in ("README.md","README_EN.md","CHANGELOG.md","docs/portable-desktop.md","docs/docker-reproduction.md"):
            body = (REPO_ROOT / path).read_text("utf-8")
            self.assertNotRegex(body, r"/releases/(?:download|tag)/v1\.0\.0-r(?:[3-9]|1[0-3])\b", path)
            self.assertIn(windows, body)
        prefix = f"{windows}/SCIAuto-{version}-windows-x64"
        downloads = {
            prefix + "-offline.exe", prefix + ".exe", prefix + "-offline-quick.zip", prefix + "-quick.zip",
            f"{windows}/SHA256SUMS", f"v{version}-r2/sciauto_{version}_amd64.deb",
        }
        for label in ("README.md", "README_EN.md"):
            with self.subTest(label=label):
                doc = (REPO_ROOT / label).read_text("utf-8")
                targets = re.findall(r"\]\(" + re.escape(releases) + r"/download/([^)]+)\)", doc)
                self.assertEqual(set(targets), downloads)
                self.assertIn(f'{releases}/tag/{windows}"', doc)
                self.assertIn(f"](https://github.com/Frrrrred/SCIAuto/tree/v{version}-r13)", doc)
                self.assertIn("Windows r20 · 2026-12-20", doc)
                self.assertIn(f"badge/Windows-v{version}--r20-", doc)
                self.assertIn("正常退出" if label == "README.md" else "exit normally", doc)
                for item in ("Conda", "CUDA", "Linux amd64", "CSV", "TSV", "SCIAUTO_CODEX_EXE",
                             "Crossref", "arXiv", "Wiby", "SCIAUTO_USE_SYSTEM_PROXY"):
                    self.assertIn(item, doc)
                self.assertIn("Responses", doc)
                self.assertNotRegex(doc, r"本地预览|本地开发版|(?i:local preview|local development build)")
                self.assertIn("不含 Docker 镜像" if label == "README.md" else "does not include Docker images", doc)
                self.assertIn(f"]({releases}/tag/sciautomemory-v1.1.0-r1)", doc)
                for token in ("SCIAutoMemory", "SCIAUTO_MEMORY_PORT", "SCIAUTO_MEMORY_API_KEY", "--download-memory"):
                    self.assertIn(token, doc)
                for topic in ("CC Switch", "Docker Desktop", "WSL 2", "Python 3.11", "desktop.env", "WebView2"):
                    self.assertIn(topic, doc)

    def test_docker_upgrade_requires_manual_first_step_and_compatible_images(self) -> None:
        for path in ("README.md", "README_EN.md", "docs/portable-desktop.md", "docs/docker-reproduction.md"):
            with self.subTest(path=path):
                body = (REPO_ROOT / path).read_text("utf-8")
                self.assertNotRegex(body, r"/releases/(?:download|tag)/v1\.0\.0-r19\b")
                self.assertNotRegex(body, r"r18 (?:开发版|development build)|Docker 模式可以检查版本，升级仍需手动")
                if path == "README_EN.md":
                    self.assertRegex(body, r"R19.{0,60}Docker.{0,60}install R20 manually")
                    self.assertIn("compatible workbench image", body)
                    self.assertIn("Update", body)
                else:
                    self.assertRegex(body, r"R19.{0,24}Docker.{0,24}手动安装 R20")
                    self.assertIn("工作台镜像", body)
                    self.assertIn("「更新」", body)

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
