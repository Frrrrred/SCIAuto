"""Exercise PDF extraction, version scope, and aliasing through real staged receipts."""
from hashlib import sha256
from io import BytesIO
from unittest import TestCase
from unittest.mock import patch

import local_official_inputs as attachments
from frontend.tests import test_official_inputs as fixture


COMMON = "Methods: " + "Instrument calibration 1.25 mV; blank median 0.04 mV. "*25
LATE = "Appendix: three paired samples, specimen Q was excluded before fitting."


def manuscript(revision):
    from pypdf import PdfWriter
    from pypdf.generic import NameObject, DecodedStreamObject, DictionaryObject
    writer = PdfWriter()
    for text in (COMMON,revision,LATE):
        page=writer.add_blank_page(width=640,height=840)
        font=DictionaryObject({NameObject("/Type"):NameObject("/Font"),NameObject("/Subtype"):NameObject("/Type1"),
                               NameObject("/BaseFont"):NameObject("/Helvetica")})
        page[NameObject("/Resources")]=DictionaryObject({NameObject("/Font"):DictionaryObject({NameObject("/F1"):font})})
        content=DecodedStreamObject()
        lines=[text[i:i+78] for i in range(0,len(text),78)]
        content.set_data(("BT /F1 10 Tf 20 800 Td 14 TL "+" ".join("("+s+") Tj T*" for s in lines)+" ET").encode())
        page[NameObject("/Contents")]=content
    out=BytesIO()
    writer.write(out)
    return out.getvalue()


class ReusePapers(TestCase):
    def setUp(self):
        self.f=fixture.OfficialAttachments()
        self.addCleanup(self.f.doCleanups)
        self.f.setUp()

    def test_duplicate_attachments_keep_both_receipts_and_one_extraction(self):
        raw=manuscript("Version A. Effect 0.80.")
        items=[self.f.stage(name,raw) for name in ("source.pdf","copy.pdf")]
        with patch.object(attachments,"_pdf",wraps=attachments._pdf) as parse:
            self.assertEqual(self.f.home(items)["status"],"done")
        content="".join(b["text"] for b in self.f.blocks())
        self.assertEqual(content.count("Version A. Effect 0.80."),1)
        self.assertIn("source.pdf",content)
        self.assertIn("copy.pdf",content)
        self.assertGreaterEqual(content.count(sha256(raw).hexdigest()),2)
        self.assertEqual(parse.call_count,1)
        self.assertIn("同一",content)

    def test_shared_page_keeps_changed_data_and_page_coordinates(self):
        old=manuscript("Draft A. Delta +0.80.")
        new=manuscript("Revision B. Delta -0.08. NOT significant.")
        items=[self.f.stage("a.pdf",old),self.f.stage("b.pdf",new)]
        self.assertEqual(self.f.home(items)["status"],"done")
        content="".join(b["text"] for b in self.f.blocks())
        self.assertEqual(content.count("Methods:"),1)
        self.assertIn("Delta +0.80.",content)
        self.assertIn("Delta -0.08. NOT significant.",content)
        self.assertIn("第 3 页",content)
        self.assertIn(sha256(new).hexdigest(),content)
        self.assertIn(sha256(old).hexdigest(),content.split("【附件 b.pdf")[1])
        self.assertEqual(content.count(LATE),2)

    def test_identical_copy_still_requires_an_authorized_read(self):
        raw=manuscript("revision A")
        first=self.f.stage("original.pdf",raw)
        second=self.f.stage("other.pdf",raw)
        with self.f.lib.selected(self.f.pid) as (project,_,_):
            (project.path/second["stagedPath"]).write_bytes(b"new")
        with self.assertRaises(PermissionError):
            self.f.home([first,second])
        self.f.answer.assert_not_called()

    def test_never_reuse_a_page_that_was_only_partly_delivered(self):
        raw=manuscript("Version A")
        other=manuscript("Version B")
        with patch.object(attachments,"MAX_CHARS",620):
            self.f.home([self.f.stage("a.pdf",raw),self.f.stage("b.pdf",other)])
        content="".join(b["text"] for b in self.f.blocks())
        self.assertEqual(content.count("正文已截断"),2)
        self.assertEqual(content.count("Methods:"),2)
        self.assertNotIn(LATE,content)

    def test_alias_of_clipped_pdf_marks_both_excerpts_and_does_not_invent_tail(self):
        raw=manuscript("Not delivered.")
        with patch.object(attachments,"MAX_CHARS",620):
            self.f.home([self.f.stage("draft.pdf",raw),self.f.stage("copy.pdf",raw)])
        content="".join(b["text"] for b in self.f.blocks())
        self.assertEqual(content.count("正文已截断"),2)
        self.assertEqual(content.count("Methods:"),1)
        self.assertNotIn("Not delivered.",content)

    def test_real_pdf_file_tool_targets_last_page_or_rejects_out_of_range(self):
        from workbench.tools_pkg.workspace_fs import _read_pdf_file
        raw=manuscript("Revised delta -0.08")
        result=_read_pdf_file(raw,3)
        self.assertEqual((result["pages"],result["startPage"],result["endPage"]),(3,3,3))
        self.assertEqual(result["excerpts"][0]["text"].strip(),LATE)
        with self.assertRaises(ValueError):
            _read_pdf_file(raw,4)
