"""Stage 1 TDD suite: Single-Source Bilingual Release Catalog, 7-Section GitHub Release Renderer,
Controlled 14-File Distribution Whitelist Gate, and Zero-Telemetry `/local/release-info` RPC.
"""
from __future__ import annotations

import re
import tempfile
import tomllib
import unittest
from pathlib import Path

from release import report_privacy


REPO_ROOT = Path(__file__).resolve().parents[2]


class TestV14Stage1ReleaseCatalogAndWhitelist(unittest.TestCase):
    def test_windows_revision_keeps_binary_version_and_publishes_all_checked_assets(self):
        from workbench import release_catalog as catalog

        payload = catalog.build_release_center_payload()
        self.assertEqual(payload["productVersion"], "1.0.0")
        self.assertEqual(payload["releases"][0]["tag"], "v1.0.0-r20")
        self.assertEqual(catalog.get_release("v1.0.0-r20"), payload["releases"][0])
        former = catalog.get_release("v1.0.0-r19")
        self.assertEqual(former["date"], "2026-12-19")
        self.assertIn("依赖复现", former["zh"]["title"])
        self.assertIn("dependency reproduction", former["en"]["title"])
        self.assertEqual(catalog.get_release("v1.0.0-r13")["date"], "2026-12-17")
        self.assertEqual(sum(row["version"] == "1.0.0" for row in payload["releases"]), 1)
        self.assertNotIn("tag", catalog.get_release("0.9.5"))
        filenames = ["SCIAuto-1.0.0-windows-x64" + suffix for suffix in
                     (".exe", "-offline.exe", "-quick.zip", "-offline-quick.zip")] + ["SHA256SUMS"]
        assets = {name: {"bytes": 400, "sha256": "a" * 64} for name in filenames}
        notes = catalog.render_github_release_markdown(deliverables=assets)
        log = catalog.render_changelog_markdown()
        self.assertIn("2026-12-09", log)
        memory_url = "https://github.com/Frrrrred/SCIAuto/releases/tag/sciautomemory-v1.1.0-r1"
        current, history = log.split("## [v1.0.0-r9]", 1)
        self.assertEqual(current.count(memory_url), 1)
        self.assertNotIn(memory_url, history)
        self.assertNotIn("## [v1.0.0-r12]", log)
        newer = "v1.0.0-r20"
        for revision in (19, 13, *range(11, 3, -1)):
            older = f"v1.0.0-r{revision}"
            self.assertLess(log.index(f"## [{newer}]"), log.index(f"## [{older}]"))
            newer = older
            self.assertEqual(catalog.get_release(older)["tag"], older)
            for rendered in (log, catalog.render_github_release_markdown(older)):
                self.assertIn(f"https://github.com/Frrrrred/SCIAuto/tree/{older})", rendered)
                self.assertNotIn(f"/download/{older}/", rendered)
                self.assertNotIn(f"/releases/tag/{older})", rendered)
        self.assertIn("多渠道模型发现", catalog.get_release("v1.0.0-r5")["zh"]["title"])
        self.assertIn("直连配置", catalog.get_release("v1.0.0-r6")["zh"]["title"])
        self.assertEqual(payload["releases"][0]["date"], "2026-12-20")
        self.assertIn("回环", catalog.get_release("v1.0.0-r9")["zh"]["title"])
        self.assertIn("loopback", catalog.get_release("v1.0.0-r9")["en"]["title"])
        for lang, topic in (("zh", "实验"), ("en", "experiment")):
            self.assertIn("SCIAutoMemory", catalog.get_release("v1.0.0-r10")[lang]["title"])
            self.assertIn(topic, catalog.get_release("v1.0.0-r11")[lang]["title"].lower())
            self.assertIn("Codex", catalog.get_release("v1.0.0-r13")[lang]["title"])
            self.assertIn("v1.0.0-r20", payload["releases"][0][lang]["title"])
            self.assertIn("Docker", payload["releases"][0][lang]["title"])
        self.assertIn("聚合", catalog.get_release("v1.0.0-r8")["zh"]["title"])
        self.assertIn("实时对话", catalog.get_release("v1.0.0-r7")["zh"]["title"])
        self.assertIn("streaming chat", catalog.get_release("v1.0.0-r7")["en"]["title"])
        self.assertIn("从零构建", catalog.get_release("v1.0.0-r8")["zh"]["title"])
        self.assertIn("from scratch", catalog.get_release("v1.0.0-r8")["en"]["title"])
        for text in catalog.parse_bilingual_release_markdown(catalog.render_github_release_markdown("v1.0.0-r11")).values():
            for topic in ("desktop.env", "127.0.0.1", "Docker", "Python", "r10", "--download-memory",
                          "SCIAutoMemory", "sciautomemory-v1.1.0-r1", "Linux amd64", "Conda", "CUDA", "CSV", "TSV"):
                self.assertIn(topic, text)
        previous = catalog.render_github_release_markdown("v1.0.0-r13")
        for text in catalog.parse_bilingual_release_markdown(previous).values():
            for topic in ("desktop.env", "Docker", "Python", "r11", "sciautomemory-v1.1.0-r1", "Codex",
                          "ChatGPT Official", "Crossref", "arXiv", "MCP", "Wiby", "Wikipedia"):
                self.assertIn(topic, text)
            self.assertNotIn("/download/v1.0.0-r11/", text)
        for lang, text in catalog.parse_bilingual_release_markdown(notes).items():
            for topic in (("R19", "手动", "数据卷", "回退") if lang == "zh" else
                          ("R19", "manual", "volume", "roll back")):
                self.assertIn(topic, text)
            for topic in ("desktop.env", "Docker", "Python", "Codex", "sciautomemory-v1.1.0-r1",
                          "WebView2", "MSI", "ZIP", "ABI", "SCIAutoMemory"):
                self.assertIn(topic, text)
            for name in filenames:
                self.assertIn("a" * 64 + "  " + name, text)
                link = "https://github.com/Frrrrred/SCIAuto/releases/download/v1.0.0-r20/" + name
                self.assertIn(link, text)
                self.assertIn(link, log)

    def test_01_product_version_matches_pyproject_and_controlled_14_file_whitelist_blocks_source_leaks(self) -> None:
        from workbench import release_catalog

        pyproject = tomllib.loads((REPO_ROOT / "pyproject.toml").read_text("utf-8"))
        self.assertEqual(release_catalog.PRODUCT_VERSION, pyproject["project"]["version"])

        wl = release_catalog.CONTROLLED_DISTRIBUTION_WHITELIST
        self.assertEqual(len(wl), 14)
        expected_14 = {
            "LICENSE",
            "README.md",
            "README_EN.md",
            "CHANGELOG.md",
            "THIRD_PARTY_NOTICES.md",
            "THIRD_PARTY_SOURCES.json",
            "third_party/hacl/CPython-LICENSE",
            "docs/product/icon-128.png",
            "docs/product/architecture-dark.svg",
            "docs/product/architecture-light.svg",
            "docs/product/workbench-dark.png",
            "docs/product/workbench.png",
            "docs/product/ecosystem-and-review-dark.png",
            "docs/product/ecosystem-and-review-light.png",
        }
        self.assertEqual(set(wl), expected_14)

        # Exact 14 files pass validation
        release_catalog.validate_distribution_whitelist(sorted(expected_14))

        # Any business source code, secret file, or unlisted file MUST fail closed
        for forbidden in (
            [*expected_14, "workbench/provider_hub.py"],
            [*expected_14, "frontend/ui/app.in.js"],
            [*expected_14, "release/desktop/SCIAutoWindow.cs"],
            [*expected_14, ".env"],
            list(expected_14)[:-1],
        ):
            with self.assertRaises(ValueError):
                release_catalog.validate_distribution_whitelist(forbidden)

    def test_02_bilingual_release_catalog_entries_have_complete_four_competitor_synthesis_fields(self) -> None:
        from workbench import release_catalog

        releases = release_catalog.list_releases()
        self.assertGreaterEqual(len(releases), 3)
        latest = releases[0]
        self.assertEqual(latest["version"], release_catalog.PRODUCT_VERSION)

        for entry in releases:
            self.assertRegex(entry["version"], r"^\d+\.\d+\.\d+$")
            self.assertRegex(entry["date"], r"^\d{4}-\d{2}-\d{2}$")
            for lang in ("zh", "en"):
                loc = entry[lang]
                self.assertTrue(loc["title"])
                self.assertTrue(loc["tagline"])
                self.assertGreaterEqual(len(loc["highlights"]), 3)
                self.assertGreaterEqual(len(loc["breakthroughs"]), 2)
                for b in loc["breakthroughs"]:
                    self.assertTrue(b["title"] and b["pain"] and b["mechanism"] and b["result"])
                    self.assertTrue(b["route"] and b["routeLabel"])
                self.assertGreaterEqual(len(loc["benchmarks"]), 2)
                for row in loc["benchmarks"]:
                    self.assertTrue(row["scenario"] and row["before"] and row["after"] and row["change"])
                self.assertGreaterEqual(len(loc["securityAndDataSafety"]), 2)
                self.assertGreaterEqual(len(loc["limitations"]), 1)

        raw_dump = repr(releases).encode("utf-8")
        report_privacy.check_bytes(raw_dump)
        self.assertIsNone(re.search(rb"cc\s+switch", raw_dump, re.I))

    def test_03_seven_section_bilingual_github_release_renderer_and_parser_roundtrip(self) -> None:
        from workbench import release_catalog

        sample_deliverables = {
            "SCIAuto-1.0.0-windows-x64.exe": {"bytes": 2985008, "sha256": "8" * 64},
            "sciauto_1.0.0_amd64.deb": {"bytes": 2427764, "sha256": "e" * 64},
            "components.json": {"bytes": 2986, "sha256": "c" * 64},
            "THIRD_PARTY_SOURCES.json": {"bytes": 172627, "sha256": "6" * 64},
            "SHA256SUMS": {"bytes": 363, "sha256": "b" * 64},
        }
        md = release_catalog.render_github_release_markdown(
            "1.0.0",
            deliverables=sample_deliverables,
            application_commit="2c84924c15ceffdeab89ffb02b8931c275f59acb",
            distribution_commit="4223a7794861f69772ac1e8ee50c00e8fda8d65c",
        )
        self.assertIn("<!-- lang:zh -->", md)
        report_privacy.check_bytes(md.encode("utf-8"))
        self.assertIsNone(re.search(r"cc\s+switch", md, re.I))

        parsed = release_catalog.parse_bilingual_release_markdown(md)
        self.assertIn("SCIAuto v1.0.0", parsed["en"])
        self.assertIn("SCIAuto v1.0.0", parsed["zh"])
        # Primary GitHub Release view puts Chinese first and avoids duplicate giant `# H1` under GitHub Release title
        self.assertFalse(md.lstrip().startswith("# "), "Release body must not duplicate GitHub Release H1 title")
        self.assertLess(md.index("## 核心亮点"), md.index("## Highlights"))
        self.assertIn("<details>", md)
        self.assertIn("</details>", md)

        # Verify all 7 governance & verification sections exist in both English and Chinese halves
        for required_en in (
            "## Highlights",
            "## Key Capability Evolution",
            "## Measured Quality & Performance Baseline",
            "## Security, Data Protection & Provenance",
            "## Scope & Limitations",
            "## Download, Upgrade & SHA-256 Verification",
            "Get-FileHash",
            "sha256sum -c SHA256SUMS",
            "SCIAuto-1.0.0-windows-x64.exe",
            "8" * 64 + "  SCIAuto-1.0.0-windows-x64.exe",
        ):
            self.assertIn(required_en, parsed["en"])

        for required_zh in (
            "## 核心亮点",
            "## 关键能力演进",
            "## 质量、性能与体积实测基线",
            "## 安全加固、数据保护与溯源保证",
            "## 适用边界与已知限制",
            "## 下载安装、升级与 SHA-256 校验",
            "Get-FileHash",
            "sha256sum -c SHA256SUMS",
            "SCIAuto-1.0.0-windows-x64.exe",
            "8" * 64 + "  SCIAuto-1.0.0-windows-x64.exe",
        ):
            self.assertIn(required_zh, parsed["zh"])

    def test_05_markdown_renderers_escape_inline_html_tags_dollar_placeholders_and_avoid_wide_sha_table_crush(self) -> None:
        from workbench import release_catalog

        sample_deliverables = {
            "SCIAuto-1.0.0-windows-x64.exe": {"bytes": 3017776, "sha256": "a" * 64},
            "sciauto_1.0.0_amd64.deb": {"bytes": 2463156, "sha256": "b" * 64},
            "components.json": {"bytes": 2986, "sha256": "c" * 64},
            "THIRD_PARTY_SOURCES.json": {"bytes": 172627, "sha256": "d" * 64},
            "SHA256SUMS": {"bytes": 363, "sha256": "e" * 64},
        }
        rel_md = release_catalog.render_github_release_markdown(
            "1.0.0",
            deliverables=sample_deliverables,
            application_commit="f1b664b500c7c8b5c9cbae80b0a44507346d5823",
            distribution_commit="5eb864a1349a6edafeb85b635174cf57b3df048f",
        )
        chg_md = release_catalog.render_changelog_markdown()
        wn_zh = release_catalog.render_readme_whats_new_markdown(lang="zh")
        wn_en = release_catalog.render_readme_whats_new_markdown(lang="en")

        for doc_name, doc_text in (
            ("GitHub Release", rel_md),
            ("CHANGELOG.md", chg_md),
            ("README What's New zh", wn_zh),
            ("README What's New en", wn_en),
        ):
            # Strip fenced code blocks and inline backtick code spans before scanning for leaked raw HTML / MathJax
            without_fences = re.sub(r"```[\s\S]*?```", "", doc_text)
            without_code = re.sub(r"`[^`\n]+`", "", without_fences)
            self.assertIsNone(
                re.search(r"<(?:kbd|select|polygon|script|input)\b", without_code, re.I),
                f"{doc_name} leaked unescaped inline HTML tag outside backticks!",
            )
            self.assertNotIn("${", without_code, f"{doc_name} leaked unescaped ${{...}} placeholder outside backticks!")
            self.assertNotIn("\\cite{", without_code, f"{doc_name} leaked unescaped \\cite{{}} outside backticks!")

        # Ensure 64-char SHA-256 hashes never sit inside a Markdown table row `| ... |` where they crush column widths
        for line in rel_md.splitlines():
            if line.lstrip().startswith("|"):
                self.assertIsNone(
                    re.search(r"[0-9a-f]{64}", line),
                    f"64-char SHA-256 hash must not be placed inside a narrow Markdown table row: {line}",
                )

    def test_04_local_release_info_rpc_is_100_percent_offline_and_returns_runtime_integrity(self) -> None:
        import sys

        fe_dir = str(REPO_ROOT / "frontend")
        if fe_dir not in sys.path:
            sys.path.insert(0, fe_dir)
        import local_backend

        with tempfile.TemporaryDirectory() as td:
            lib = local_backend.Library(Path(td) / "projects", [])
            try:
                res_direct = lib.release_info_rpc(project="", op="snapshot", args={})
                self.assertTrue(res_direct["ok"])
                self.assertEqual(res_direct["productVersion"], "1.0.0")
                self.assertGreaterEqual(len(res_direct["releases"]), 3)
                self.assertIn("runtime", res_direct)
                self.assertTrue(res_direct["runtime"]["offlineZeroTelemetry"])
                self.assertTrue(res_direct["runtime"]["volumesProtected"])
                self.assertIn("powershellVerify", res_direct["verificationCommands"])
                self.assertIn("posixVerify", res_direct["verificationCommands"])
                self.assertIn("desktopSelfCheck", res_direct["verificationCommands"])

                # Also accessible via extension RPC normalizer / lab_resources fallback
                proj = lib.create("ReleaseCenterLab")
                res_ext = lib.lab_resources(proj["id"], "v14-release-info", {"op": "snapshot"})
                self.assertTrue(res_ext["ok"])
                self.assertEqual(res_ext["productVersion"], "1.0.0")
            finally:
                if hasattr(lib, "close"):
                    lib.close()


if __name__ == "__main__":
    unittest.main()
