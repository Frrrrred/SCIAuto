"""Boundaries visible to callers of sciauto_read_file, using synthetic data only."""
from hashlib import sha256
from io import BytesIO
from pathlib import Path
import sys
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, patch

from workbench import agent_tools as tools


def read(data, name="paper.pdf", **args):
    return tools._read_member(BytesIO(data), len(data), Path(name), name, args)


class PdfReadBounds(unittest.TestCase):
    raw = b"%PDF-synthetic"

    def setUp(self):
        self.engine = self.enterContext(patch.object(tools.research_engine, "run"))
        self.enterContext(patch.dict(sys.modules, {"pypdf": None, "PyPDF2": None}))

    def reader(self, *texts):
        pages = [SimpleNamespace(extract_text=Mock(return_value=text)) for text in texts]
        sys.modules["pypdf"] = SimpleNamespace(PdfReader=lambda _: SimpleNamespace(pages=pages))
        return pages

    def test_explicit_page_never_silently_substitutes_a_preview(self):
        pages = self.reader("one", "two")
        for page in (0, -1, 3, True, False, 1.0, "1"):
            with self.subTest(page=page), self.assertRaisesRegex(ValueError, "页码"):
                read(self.raw, page=page)
        self.engine.assert_not_called()
        for item in pages:
            item.extract_text.assert_not_called()

    def test_last_page_and_exact_character_limit(self):
        pages = self.reader("unrequested", "文" * 2500)
        reply = read(self.raw, page=2)
        self.assertEqual(reply["sourceSha256"], sha256(self.raw).hexdigest())
        self.assertEqual((reply["kind"], reply["pages"]), ("pdf", 2))
        self.assertEqual((reply["startPage"], reply["endPage"]), (2, 2))
        self.assertFalse(reply["contentTruncated"])
        self.assertEqual(len(reply["excerpts"]), 1)
        item = reply["excerpts"][0]
        self.assertEqual((item["page"], item["text"]), (2, "文" * 2500))
        self.assertFalse(item["truncated"])
        pages[0].extract_text.assert_not_called()

    def test_preview_distinguishes_omitted_pages_clipped_text_and_blank_pages(self):
        pages = self.reader("x" * 2500 + "z", None, "3", "4", "5", "6", "7")
        reply = read(self.raw)
        self.assertEqual((reply["pages"], reply["startPage"], reply["endPage"]), (7, 1, 6))
        self.assertTrue(reply["truncated"])
        self.assertTrue(reply["contentTruncated"])
        first, blank, *_ = reply["excerpts"]
        self.assertEqual((first["totalChars"], first["text"]), (2501, "x" * 2500))
        self.assertTrue(first["truncated"])
        self.assertFalse(blank["textAvailable"])
        self.assertEqual(blank["text"], "")
        pages[-1].extract_text.assert_not_called()

    def test_fallback_cannot_substitute_other_pages(self):
        self.engine.return_value = {"title": "Example", "pages": ["one", "two"]}
        with self.assertRaisesRegex(ValueError, "页码"):
            read(self.raw, page=3)
        reply = read(self.raw, page=1)
        self.assertEqual((reply["title"], reply["startPage"], reply["endPage"]), ("Example", 1, 1))
        self.assertEqual(reply["excerpts"][0]["text"], "one")

    def test_failed_parser_cannot_claim_a_successful_read(self):
        self.engine.side_effect = ValueError("unreadable")
        reply = read(self.raw, page=1)
        self.assertFalse(reply["ok"])
        self.assertFalse(reply["dataUsable"])
        self.assertNotIn("excerpts", reply)

    def test_cover_page_limit_is_separate_from_per_page_clipping(self):
        self.engine.return_value = {"pages": ["text"] * 7}
        reply = read(self.raw)
        self.assertTrue(reply["truncated"])
        self.assertFalse(reply["contentTruncated"])
        self.assertEqual(len(reply["excerpts"]), 6)

    def test_only_visible_text_is_evidence(self):
        self.reader(" " * 2500 + "hidden")
        reply = read(self.raw)
        self.assertTrue(reply["truncated"])
        self.assertFalse(reply["excerpts"][0]["textAvailable"])

    def test_single_page_without_clipping_is_complete(self):
        self.reader("plain text")
        reply = read(self.raw, page=1)
        self.assertFalse(reply["truncated"])
        self.assertTrue(reply["excerpts"][0]["textAvailable"])

    def test_malformed_fallback_does_not_invent_pages(self):
        for pages in ([], "bad"):
            with self.subTest(pages=pages):
                self.engine.return_value = {"pages": pages}
                self.assertFalse(read(self.raw)["ok"])


class TextReadBounds(unittest.TestCase):
    def test_requested_section_cannot_fall_back_to_another_line(self):
        for args in (dict(start_line=0), dict(start_line=3), dict(start_line=2, end_line=1),
                     dict(end_line=0), dict(start_line=True), dict(end_line=1.5)):
            with self.subTest(args=args), self.assertRaisesRegex(ValueError, "行"):
                read(b"one\ntwo", "paper.tex", **args)
        reply = read(b"one\ntwo", "paper.tex", start_line=2, end_line=200)
        self.assertEqual((reply["startLine"], reply["endLine"]), (2, 2))
        self.assertEqual(reply["content"], "2: two")
        self.assertFalse(reply["contentTruncated"])

    def test_clipped_section_reports_last_visible_line_even_at_a_label_boundary(self):
        for length in (15993, 15994, 15997, 16001):
            with self.subTest(length=length):
                reply = read(b"a" * length + b"\nsecond\nthird", "paper.typ")
                self.assertEqual(reply["totalLines"], 3)
                self.assertEqual(reply["endLine"], 1)
                self.assertEqual(reply["content"], ("1: " + "a" * length)[:16000])
                self.assertTrue(reply["contentTruncated"])

    def test_exact_display_limit_does_not_hide_an_available_line(self):
        reply = read(b"a" * 15992 + b"\nz", "paper.md")
        self.assertEqual(reply["endLine"], 2)
        self.assertTrue(reply["content"].endswith("\n2: z"))
        self.assertFalse(reply["contentTruncated"])

    def test_one_line_is_a_valid_section(self):
        reply = read(b"first\nsecond", "paper.tex", start_line=2, end_line=2)
        self.assertEqual(reply["content"], "2: second")
        self.assertFalse(reply["contentTruncated"])

    def test_default_line_limit_is_reported_even_when_display_budget_remains(self):
        reply = read(b"x\n" * 201, "paper.md")
        self.assertEqual((reply["endLine"], reply["totalLines"]), (200, 201))
        self.assertTrue(reply["truncated"])
        self.assertFalse(reply["contentTruncated"])

    def test_empty_text_returns_no_invented_line(self):
        reply = read(b"", "paper.tex")
        self.assertEqual(reply["endLine"], 0)
        self.assertEqual(reply["content"], "")
        self.assertFalse(reply["truncated"])


if __name__ == "__main__":
    unittest.main()
