"""Byte-level contracts for the desktop UTF-8 text editor."""
from codecs import BOM_UTF8
import tracemalloc
import unittest

from workbench import file_diff as diff


class EditorEncoding(unittest.TestCase):
    def test_uniform_uses_memory_proportional_to_bytes_even_for_many_short_lines(self):
        # A 256 KiB column with one character per row must not allocate Python
        # objects for all rows during a single-cell edit.
        original = b"0\n" * (128 * 1024)
        draft = "1" + original[1:].decode()
        tracing = tracemalloc.is_tracing()
        if not tracing:
            tracemalloc.start()
        try:
            before = tracemalloc.get_traced_memory()[0]
            result = diff.encoded_large(original,draft)
            peak = tracemalloc.get_traced_memory()[1]
        finally:
            if not tracing:
                tracemalloc.stop()
        self.assertEqual(result, draft.encode())
        if not tracing:
            self.assertLess(peak-before, 12*len(original))

    def test_byte_conventions_and_terminal_newline(self):
        for bom in (b"", BOM_UTF8):
            for style in ("\n","\r","\r\n"):
                old = bom + ("a" + style + "b").encode()
                for text in ("", "a", "a\r\nb", "α\rb\n","\r\n\n中\r", "a\n\n", "\ufeffx"):
                    with self.subTest(bom=bom, style=style, text=text):
                        expected = text.replace("\r\n","\n").replace("\r","\n").replace("\n",style)
                        self.assertEqual(diff.encoded_large(old, text), bom + expected.encode())
            self.assertEqual(diff.encoded(bom, "one\rtwo"), bom + b"one\ntwo")

    def test_mixed_endings_match_rows_and_preserve_unchanged_content(self):
        old = BOM_UTF8 + b"a\r\nb\nc\rd\r\n"
        self.assertEqual(diff.encoded(old,"a\nb\nc\nd\n"), old)
        self.assertEqual(diff.encoded(old,"a\nB\nc\nd\n"), BOM_UTF8 + b"a\r\nB\nc\rd\r\n")
        self.assertEqual(diff.encoded(old,"a\nc\nd\n"), BOM_UTF8 + b"a\r\nc\rd\r\n")

        # CRLF plus a lone CR must not be mistaken for a uniform Windows file.
        self.assertEqual(diff.encoded(b"a\r\nb\rc", "a\nb\nC"), b"a\r\nb\rC")
        self.assertEqual(diff.encoded(b"a\r\nb\nc", "a\nb\nC"), b"a\r\nb\nC")

    def test_size_applies_to_final_bytes_including_bom_and_multibyte_text(self):
        old = BOM_UTF8 + b"a\r\n"
        for text in ["a\n", "中","b\n"]:
            self.assertEqual(len(diff.encoded(old,text,max_bytes=6)),6)
            with self.assertRaises(diff.TextSizeLimit):
                diff.encoded(old,text,max_bytes=5)
        with self.assertRaises(UnicodeDecodeError):
            diff.encoded(b"\xff", "valid")
        for text in [None, False, "bad\0value"]:
            with self.assertRaises(ValueError):
                diff.encoded(b"", text)
