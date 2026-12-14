"""Regression tests for packaging and contract coverage of the SCIAuto theme stylesheet."""

import os
from pathlib import Path
import unittest

import local_assets
import renderer

THEME_ASSET_KEY = "assets/sciauto-theme.css"
THEME_SOURCE_RELPATH = Path("ui/sciauto-theme.css")
THEME_LINK_TAG = '<link rel="stylesheet" href="/assets/sciauto-theme.css">'
PRECEDING_STYLE_HREFS = (
    "/assets/sciauto-hosts.css",
    "/assets/xtermTheme-BrP-ENHg.css",
)
REQUIRED_THEME_CONTRACTS = (
    ":root",
    ".dark",
    "--sciauto-",
    "scrollbar-width: thin",
    ".monaco-editor",
    ".xterm",
    "[data-vector-canvas]",
    'nav[aria-label="打开的会话"]',
    "dialog",
    "::backdrop",
    "button.bg-primary",
    'aside[aria-label="工程概览"]',
    "form.bg-chat-input",
    'section[aria-label="工具授权"]',
    'aside[aria-label="Git 版本控制"]',
    "section:not([class]):not([aria-label])",
    "span.size-9",
    "inline-flex",
    ":focus-visible",
    "prefers-reduced-motion: reduce",
    "forced-colors: active",
)


class ThemeAssetsTests(unittest.TestCase):
    """Verify theme asset bundling, stylesheet ordering, and C1-C9 CSS contracts."""

    @classmethod
    def setUpClass(cls):
        renderer_root = Path(os.environ.get("SCIAUTO_TEST_RENDERER", renderer.DEFAULT_HOME))
        if not (renderer_root / "module-index.json").is_file():
            raise unittest.SkipTest("local renderer unavailable")
        cls.bundle = local_assets.product_files(renderer_root)

    def test_theme_stylesheet_is_packaged_and_linked_last_in_head(self):
        bundle = self.bundle
        self.assertIn(THEME_ASSET_KEY, set(bundle))

        packaged_css = bundle[THEME_ASSET_KEY]
        self.assertGreater(len(packaged_css), 0)
        expected_css = (local_assets.HERE / THEME_SOURCE_RELPATH).read_bytes()
        self.assertEqual(packaged_css, expected_css)

        html = bundle["index.html"].decode("utf-8")
        self.assertEqual(html.count(THEME_LINK_TAG), 1)
        theme_index = html.index(THEME_LINK_TAG)
        for href in PRECEDING_STYLE_HREFS:
            self.assertGreater(theme_index, html.index(href))
        self.assertIn(f"{THEME_LINK_TAG}</head>", html)

    def test_theme_stylesheet_declares_dual_mode_tokens_guards_and_component_rules(self):
        bundle = self.bundle
        self.assertIn(THEME_ASSET_KEY, set(bundle))

        css = bundle[THEME_ASSET_KEY].decode("utf-8")
        self.assertNotIn("clawsgo", css.lower())
        for contract in REQUIRED_THEME_CONTRACTS:
            self.assertIn(contract, css)


if __name__ == "__main__":
    unittest.main()
