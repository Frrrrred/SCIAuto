"""Agent packaging must agree with the isolated document driver."""
import base64
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from workbench import agent_tools, container_rpc, manuscript_driver, research_engine


class ManuscriptPackageTests(unittest.TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(TemporaryDirectory())).resolve()
        self.output = Path(self.enterContext(TemporaryDirectory())).resolve()
        self.ctx = agent_tools.ToolContext(self.root, "chat", "test")
        (self.root / "main.tex").write_text(r"\documentclass{paper}\usepackage{layout}", encoding="utf-8")

    def test_roundtrip_preserves_styles_class_bibliography_and_figures(self):
        text = {"paper.cls": r"\LoadClass{article}", "layout.sty": r"\ProvidesPackage{layout}% 图注",
                "journal.bst": "ENTRY {title} {} {}", "refs.bib": "@book{a,title={Test}}"}
        assets = {"plot.eps": b"%!PS\n%%EOF", "plot.png": b"\x89PNG\x00\xff"}
        for name, content in text.items():
            (self.root / name).write_text(content, encoding="utf-8-sig")
        for name, content in assets.items():
            (self.root / name).write_bytes(content)
        (self.root / "main.pdf").write_bytes(b"previous build")
        with patch.object(container_rpc, "can_use_project_sandbox", return_value=False), \
                patch.object(research_engine, "run", return_value={"ok": False, "error": "no compiler"}) as run:
            result = agent_tools._tool_compile_manuscript(self.ctx, {"kind": "tex"})
        self.assertFalse(result["ok"])
        self.assertIsNone(result["pdfPath"])
        self.assertEqual((self.root / "main.pdf").read_bytes(), b"previous build")
        method, args = run.call_args.args
        self.assertEqual(method, "compile")
        with patch.object(manuscript_driver, "WORK", self.output):
            _, names = manuscript_driver.write_manuscript(args)
        self.assertEqual(names, {"main.tex", *text, *assets})
        for name, content in text.items():
            self.assertEqual((self.output / name).read_text("utf8"), content)
        for name, content in assets.items():
            self.assertEqual((self.output / name).read_bytes(), content)

    def test_more_than_32_attachments_and_large_figure(self):
        for n in range(34):
            (self.root / f"part{n}.tex").write_text("part")
        (self.root / "figure.pdf").write_bytes(b"x" * ((4 << 20) + 1))
        package = agent_tools._collect_manuscript_package(self.root, "main.tex")
        self.assertEqual(len(package["files"]), 35)
        self.assertIn("figure.pdf", package["files"])

    def test_no_raw_data_or_link_aliases(self):
        (self.root / "raw").mkdir()
        raw = self.root / "raw" / "private.csv"
        raw.write_text("synthetic")
        (self.root / "alias.csv").hardlink_to(raw)
        (self.root / "raw" / "hidden.csv").write_text("private")
        (self.root / "ok.bib").write_text("public")
        package = agent_tools._collect_manuscript_package(self.root, "main.tex")
        self.assertEqual(package["files"], {"ok.bib": "public"})

    def test_invalid_text_is_reported_outside_the_compiler(self):
        (self.root / "layout.sty").write_bytes(b"\xff")
        with patch.object(container_rpc, "can_use_project_sandbox", return_value=False), \
                patch.object(research_engine, "run", return_value={"ok": False, "error": "missing style"}) as run:
            result = agent_tools._tool_compile_manuscript(self.ctx, {"kind": "tex"})
        self.assertNotIn("layout.sty", run.call_args.args[1]["package"]["files"])
        self.assertIn("layout.sty", str(result["packageWarnings"]))
        self.assertIn("UTF-8", str(result["packageWarnings"]))

    def test_file_limit_is_reported(self):
        for n in range(65):
            (self.root / f"part{n}.tex").write_text("part")
        package = agent_tools._collect_manuscript_package(self.root, "main.tex")
        self.assertEqual(len(package["files"]), 64)
        self.assertIn("64", str(package["warnings"]))

    def test_unconfirmed_sandbox_result_cannot_start_a_second_compile(self):
        with patch.object(container_rpc, "can_use_project_sandbox", return_value=True), \
                patch.object(container_rpc, "try_project_sandbox_exec", return_value={"ok": False, "effectUnknown": True}), \
                patch.object(research_engine, "run", return_value={"ok": False}) as fallback:
            result = agent_tools._tool_compile_manuscript(self.ctx, {"kind": "tex"})
        fallback.assert_not_called()
        self.assertFalse(result["ok"])
        self.assertEqual(result["effectState"], "effect_unknown")
        self.assertIsNone(result["pdfPath"])

    def test_invalid_pdf_never_replaces_previous_result(self):
        old = self.root / "main.pdf"
        for encoded in ("", "###", "eA==", "JVBERi0="):
            with self.subTest(encoded=encoded), \
                    patch.object(container_rpc, "can_use_project_sandbox", return_value=True), \
                    patch.object(container_rpc, "try_project_sandbox_exec", return_value={"ok": True, "pdfBase64": encoded}):
                old.write_bytes(b"previous")
                result = agent_tools._tool_compile_manuscript(self.ctx, {"kind": "tex"})
                self.assertFalse(result["ok"])
                self.assertFalse(self.ctx.manuscripts[-1]["result"]["ok"])
                self.assertIsNone(result["pdfPath"])
                self.assertIn("PDF", str(result["error"]))
                self.assertEqual(old.read_bytes(), b"previous")

    def test_sandbox_success_does_not_scan_fallback_files(self):
        pdf = b"%PDF-1.5\n%%EOF\n"
        with patch.object(agent_tools, "_collect_manuscript_package") as collect, \
                patch.object(container_rpc, "can_use_project_sandbox", return_value=True), \
                patch.object(container_rpc, "try_project_sandbox_exec", return_value={"ok": True, "pdfBase64": base64.b64encode(pdf).decode("ascii")}):
            result = agent_tools._tool_compile_manuscript(self.ctx, {"kind": "tex"})
        self.assertEqual((self.root / result["pdfPath"]).read_bytes(), pdf)
        collect.assert_not_called()
