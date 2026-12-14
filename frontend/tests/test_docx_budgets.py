"""Small offline Word fixtures exercise the real attachment and tool entry points."""
import base64
import io
import os
import struct
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch
import zipfile

from local_backend import Library
from workbench import agent_tools, docx_preview as word


def document(text):
    return ('<w:document xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main">'
            '<w:body><w:p><w:r><w:t>' + text + '</w:t></w:r></w:p></w:body></w:document>').encode()


def archive(xml, *, extra=None, method=zipfile.ZIP_DEFLATED):
    target = io.BytesIO()
    with zipfile.ZipFile(target, "w", compression=method) as out:
        out.writestr(word.MAIN, xml)
        if extra:
            out.writestr(extra, b"metadata")
    return target.getvalue()


class PreviewBudgets(unittest.TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.enterContext(patch.dict(os.environ, {"SCIAUTO_BLIND_VAULT_DIR": str(self.root / "vault")}))
        self.lib = Library(self.root / "personal", [])
        self.key = self.lib.create("Word")["id"]

    def both(self, raw):
        staged = self.lib.stage_attachment(self.key, "word.docx", base64.b64encode(raw).decode())["attachment"]
        path = self.root / "word.docx"
        path.write_bytes(raw)
        ctx = SimpleNamespace(project_path=self.root, _dag_read_locks=[])
        tool = agent_tools._tool_read_file(ctx, {"path":"word.docx"})
        with self.lib.selected(self.key) as (project, lease, _):
            self.assertEqual((project.path / staged["stagedPath"]).read_bytes(), raw)
        return staged, tool

    def test_boundaries_and_streaming_through_both_entries(self):
        xml = document("中文 research 结果")
        raw = archive(xml)
        for maximum, state in ((len(xml)-1, "refused"), (len(xml), "complete"), (len(xml)+1, "complete")):
            with patch.object(word, "MAX_XML", maximum), patch.object(word, "BLOCK", 7):
                staged, tool = self.both(raw)
                self.assertEqual((staged["previewStatus"], tool["previewStatus"]), (state, state))
                self.assertEqual(tool["ok"], state == "complete")
                if tool["ok"]:
                    self.assertEqual(tool["text"], "中文 research 结果")
                    self.assertIn(tool["text"], staged["text"])
        staged, tool = self.both(archive(document("文"*2500)))
        self.assertEqual((staged["previewStatus"], tool["previewStatus"]), ("truncated", "complete"))
        staged, tool = self.both(archive(document("文"*6100)))
        self.assertEqual((staged["text"].count("文"*2000), len(tool["text"]), tool["truncated"]), (1, 6000, True))
        self.assertEqual(tool["previewStatus"], "truncated")

    def test_invalid_input_and_empty_content(self):
        for raw in (b"fixture", b"prefix" + archive(document("fixture")), archive(b"<w:"), archive(document("word"),extra="WORD/document.xml"),
                    archive(document("word"),extra="word/./document.xml")):
            staged, tool = self.both(raw)
            self.assertEqual((tool["previewStatus"], tool["ok"], tool["text"]), ("refused",False,""))
        tool = self.both(archive(document("")))[1]
        self.assertEqual((tool["previewStatus"], tool["ok"], tool["text"]), ("empty", True, ""))

    def test_directory_and_declared_amount(self):
        xml = document("Word")
        raw = archive(xml,extra="meta.xml")
        for key, val in (("MAX_DIRECTORY",32), ("MAX_ENTRIES",1), ("MAX_DECLARED",len(xml))):
            with patch.object(word, key, val):
                self.assertEqual(self.both(raw)[1]["previewStatus"], "refused")

    def test_actual_length_crc_and_tail_after_display_limit(self):
        xml = document("fixture")
        raw = bytearray(archive(xml))
        record = raw.index(zipfile.stringCentralDir)
        struct.pack_into("<I",raw,record+24,len(xml)-1)
        decoder_factory = word.zlib.decompressobj
        totals = []
        class Measured:
            def __init__(self, *args):
                self.decoder = decoder_factory(*args)
                totals.append(0)
            def decompress(self, data, limit):
                piece = self.decoder.decompress(data, limit)
                totals[-1] += len(piece)
                return piece
            def __getattr__(self, key):
                return getattr(self.decoder, key)
        with patch.object(word, "MAX_XML", len(xml)-1), patch.object(word, "BLOCK", 7), patch.object(word.zlib, "decompressobj", Measured):
            staged, tool = self.both(bytes(raw))
            self.assertEqual((staged["previewStatus"], tool["ok"]), ("refused", False))
            self.assertEqual([n for n in totals if n], [len(xml), len(xml)])
        raw = bytearray(archive(xml,method=zipfile.ZIP_STORED))
        raw[raw.index(b"fixture")] = ord("F")
        self.assertFalse(self.both(bytes(raw))[1]["ok"])
        raw = archive(document("文"*6100)[:-1])
        self.assertFalse(self.both(raw)[1]["ok"])
