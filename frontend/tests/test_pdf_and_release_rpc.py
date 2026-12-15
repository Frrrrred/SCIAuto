"""The preview limit is not a page count. The RPC and the research tools share one manifest."""
import base64
from pathlib import Path
import subprocess
import sys
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from local_backend import Library
from rpc.evolution_rpc import _handle_release_gate, _handle_render_pdf_pages


class PdfAndReleaseRpcTests(unittest.TestCase):
    def test_duplicate_manifest_field_is_rejected_before_audit(self):
        lib = Library(Path(self.enterContext(TemporaryDirectory())), [])
        project = lib.create("Manifest")
        root = Path(project["workdir"])
        (root / "release.json").write_bytes(b'{"claimInventory":[],"claimInventory":[]}')
        with patch("workbench.release_gate.validate_manuscript_release_gate") as audit:
            with self.assertRaisesRegex(ValueError, "字段重复"):
                _handle_release_gate(lib, project["id"], {"manifestPath":"release.json"})
            audit.assert_not_called()

    def render(self, info):
        def command(argv, **kwargs):
            if argv[0] == "pdfinfo":
                if isinstance(info, Exception):
                    raise info
                return subprocess.CompletedProcess(argv, 0, stdout=info)
            self.assertEqual(argv[0], "pdftoppm")
            self.assertEqual(argv[argv.index("-l")+1], "2")
            for index in [1,2]:
                Path(f"{argv[-1]}-{index}.png").write_bytes(bytes([index]))
            return subprocess.CompletedProcess(argv, 0)

        with patch.dict(sys.modules, pypdfium2=None, pymupdf=None, fitz=None), patch("subprocess.run", command):
            result = _handle_render_pdf_pages(None, None, {
                "pdfBase64":base64.b64encode(b"%PDF-1.4").decode(), "maxPages":2})
        self.assertTrue(result["ok"])
        self.assertEqual([base64.b64decode(item) for item in result["pages"]], [b"\x01", b"\x02"])
        return result["pageCount"]

    def test_requested_page_range_reaches_the_last_page(self):
        def command(argv, **kwargs):
            if argv[0] == "pdfinfo":
                return subprocess.CompletedProcess(argv, 0, stdout=b"Pages: 23\n")
            self.assertEqual(argv[argv.index("-f")+1],"23")
            self.assertEqual(argv[argv.index("-l")+1],"23")
            Path(f"{argv[-1]}-23.png").write_bytes(b"last")
            return subprocess.CompletedProcess(argv,0)
        with patch.dict(sys.modules,pypdfium2=None,pymupdf=None,fitz=None), patch("subprocess.run",command):
            response = _handle_render_pdf_pages(None,None,dict(
                pdfBase64=base64.b64encode(b"%PDF-1.7").decode(),maxPages=1,firstPage=23))
        self.assertEqual(response["pageCount"],23)
        self.assertEqual(base64.b64decode(response["pages"][0]),b"last")

    def test_truncated_preview_keeps_actual_document_size(self):
        self.assertEqual(self.render(b"Title: example\nPages:       23\r\n"), 23)

    def test_missing_or_inconsistent_metadata_keeps_preview_without_a_total(self):
        for info in (FileNotFoundError(), subprocess.TimeoutExpired("pdfinfo", 5), b"Pages: 1\n",
                     b"Pages: 3\nPages: 9\n", b""):
            with self.subTest(info=info):
                self.assertIsNone(self.render(info))
