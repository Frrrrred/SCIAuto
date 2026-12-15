"""Selected project attachments reach the official turn, never a guessed file or another model."""
import base64
import io
import json
import os
from pathlib import Path
import tempfile
from unittest import TestCase
from unittest.mock import Mock, patch
import zipfile

from local_backend import Library
from workbench.models import Catalogue, Endpoint, PublishedModel


PNG = "iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAQAAAC1HAwCAAAAC0lEQVR42mNk+A8AAQUBAScY42YAAAAASUVORK5CYII="
OFFICIAL = "ccs-via-official--gpt-demo"


def paper(text):
    from pypdf import PdfWriter
    from pypdf.generic import NameObject, DecodedStreamObject, DictionaryObject

    writer = PdfWriter()
    for number in range(4):
        page = writer.add_blank_page(width=220, height=200)
        if text:
            font = DictionaryObject({NameObject("/Type"): NameObject("/Font"),
                                    NameObject("/Subtype"): NameObject("/Type1"),
                                    NameObject("/BaseFont"): NameObject("/Helvetica")})
            page[NameObject("/Resources")] = DictionaryObject({
                NameObject("/Font"): DictionaryObject({NameObject("/F1"): font})})
            content = DecodedStreamObject()
            content.set_data(f"BT /F1 10 Tf 20 150 Td ({text}-{number + 1}) Tj ET".encode())
            page[NameObject("/Contents")] = content
    out = io.BytesIO()
    writer.write(out)
    return out.getvalue()


def word(content):
    out = io.BytesIO()
    with zipfile.ZipFile(out, "w") as archive:
        archive.writestr("word/document.xml",
                         '<w:document xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main">'
                         f"<w:body><w:p><w:r><w:t>{content}</w:t></w:r></w:p></w:body></w:document>")
    return out.getvalue()


class OfficialAttachments(TestCase):
    def setUp(self):
        root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.enterContext(patch.dict(os.environ, SCIAUTO_BLIND_VAULT_DIR=str(root / "vault")))
        self.lib = Library(root/"library", [], Endpoint(str(root/"test.exe"),"a"*64,15721))
        self.pid = self.lib.create("Synthetic paper")["id"]
        self.lib.manager = Mock()
        self.enterContext(patch.object(self.lib.manager, "connect"))
        self.enterContext(patch("workbench.jobs.process_key",return_value=(42,3)))
        self.model = PublishedModel(OFFICIAL,"Official")
        self.other = PublishedModel("fixture","Another")
        catalogue = Catalogue(self.lib.endpoint, (42,3), (self.model,self.other))
        self.lib.manager.catalogue.return_value = catalogue
        self.enterContext(patch("workbench.wire.published",return_value=catalogue.items))
        self.answer = self.enterContext(patch("workbench.wire.streaming",return_value=(
            "end_turn",[{"type":"text","text":"complete"}])))

    def stage(self, name, data):
        return self.lib.stage_attachment(self.pid,name,base64.b64encode(data).decode())["attachment"]

    def home(self, files, model=OFFICIAL):
        return self.lib.start_home_turn(
            self.pid,self.lib.draft_models()["version"],model,"a"*32,"inspect",None,files,
            {"mode":"research","effort":"default"})

    def blocks(self):
        content = self.answer.call_args.args[1]["messages"][-1]["content"]
        self.assertIsInstance(content,list)
        return content

    def test_home_receives_pixels_and_late_paper_pages_without_new_storage(self):
        files = [self.stage("sample.png",base64.b64decode(PNG)),self.stage("paper.pdf",paper("sample"))]
        result = self.home(files)
        self.assertEqual(result["status"],"done")
        blocks = self.blocks()
        image, = [block["source"] for block in blocks if block["type"]=="image"]
        self.assertEqual(image,{"type":"base64","media_type":"image/png","data":PNG})
        text = " ".join(block["text"] for block in blocks if block["type"]=="text")
        self.assertIn("sample-4",text)
        self.assertIn("第 4 页",text)
        self.assertIn(files[1]["sha256"],text)
        chat = json.dumps(self.lib.conversation(self.pid,result["id"]),ensure_ascii=False)
        self.assertNotIn(PNG,chat)
        self.assertNotIn("sample-4",chat)

    def test_subsequent_turn_receives_docx_beyond_preview(self):
        chat = self.lib.new_chat(self.pid)["id"]
        ver = self.lib.models(self.pid,chat)["version"]
        self.lib.choose(self.pid,chat,ver,OFFICIAL)
        options = {"mode":"solo","effort":"default"}
        self.lib.set_options(self.pid,chat,ver,OFFICIAL,options)
        item = self.stage("draft.docx",word("x "*1400+"END_OF_DOCX"))
        self.assertNotIn("END_OF_DOCX",item["text"])
        result = self.lib.send_turn(self.pid,chat,ver,OFFICIAL,"b"*32,"review",options,[item])
        self.assertEqual(result["status"],"done")
        self.assertIn("END_OF_DOCX",str(self.blocks()))

    def test_no_extra_bytes_for_nonofficial(self):
        item = self.stage("sample.png",base64.b64decode(PNG))
        self.assertEqual(self.home([item],"fixture")["status"],"done")
        self.assertNotIn(PNG,str(self.answer.call_args))

    def test_no_implicit_reads_or_invalid_paper_reaching_model(self):
        item = self.stage("scan.pdf",paper(""))
        with self.assertRaisesRegex(ValueError,"OCR|扫描"):
            self.home([item])
        self.answer.assert_not_called()
        with self.assertRaises(ValueError):
            self.home([self.stage("fake.png",b"not an image")])
        self.answer.assert_not_called()

    def test_mutation_refused_before_request(self):
        item = self.stage("sample.png",base64.b64decode(PNG))
        with self.lib.selected(self.pid) as (project,_,_):
            (project.path/item["stagedPath"]).write_bytes(b"changed")
        with self.assertRaises(PermissionError):
            self.home([item])
        self.answer.assert_not_called()

    def test_paper_truncation_at_multibyte_boundary_is_explicit(self):
        item = self.stage("lab.tex",("论文"*18).encode())
        with patch("local_official_inputs.MAX_CHARS",4):
            self.assertEqual(self.home([item])["status"], "done")
        excerpt = self.blocks()[-1]["text"]
        self.assertIn("正文已截断",excerpt)
        self.assertTrue(excerpt.endswith("论文论文"))

    def test_turn_image_budget_and_blind_lock_fail_before_dispatch(self):
        first = self.stage("first.png",base64.b64decode(PNG))
        second = self.stage("second.png",base64.b64decode(PNG))
        with patch("workbench.official_inputs.MAX_TOTAL",100), self.assertRaisesRegex(ValueError,"合计"):
            self.home([first,second])
        with patch("workbench.hooks._list_blind_locks_readonly",return_value=[first["stagedPath"]]):
            with self.assertRaisesRegex(PermissionError,"盲法"):
                self.home([first])
        self.answer.assert_not_called()

    def test_exact_image_size_and_turn_limit_are_inclusive(self):
        raw = base64.b64decode(PNG)
        first = self.stage("first.png",raw)
        with patch("workbench.official_inputs.MAX_IMAGE",len(raw)-1), self.assertRaisesRegex(ValueError,"单张"):
            self.home([first])
        self.answer.assert_not_called()
        with patch("workbench.official_inputs.MAX_IMAGE",len(raw)), patch("workbench.official_inputs.MAX_TOTAL",len(raw)):
            self.assertEqual(self.home([first])["status"],"done")
        self.assertEqual(self.blocks()[-1]["source"]["data"],PNG)

    def test_official_inputs_reach_tool_continuation_and_are_not_in_history(self):
        from workbench.official_inputs import turn_input

        item = self.stage("sample.png",base64.b64decode(PNG))
        blocks = [{"type":"tool_use","id":"t1","name":"sciauto_read_attachment","input":{"attachment":"notes.txt"}}]
        self.answer.side_effect = [("tool_use",blocks), ("end_turn",[{"type":"text","text":"complete"}])]
        with patch("workbench.turn_permission.wait"):
            result = self.home([item,{"name":"notes.txt","text":"sample notes"}])
        self.assertEqual(result["status"], "done")
        self.assertEqual(self.answer.call_count,2)
        for call in self.answer.call_args_list:
            text,image = turn_input(call.args[1])
            self.assertEqual(image,{"type":"image","url":"data:image/png;base64,"+PNG})
            self.assertNotIn(PNG,text["text"])
        self.assertNotIn(PNG,str(self.lib.conversation(self.pid,result["id"])))

    def test_solo_synthesis_reuses_the_approved_image_once_on_the_original_connection(self):
        from workbench.official_inputs import turn_input
        item=self.stage("solo.png",base64.b64decode(PNG))
        call={"type":"tool_use","id":"s1","name":"sciauto_project_info","input":{}}
        self.answer.side_effect=[("tool_use",[call]),("end_turn",[{"type":"text","text":"complete"}])]
        with patch("workbench.turn_permission.once",return_value="allowed"):
            result=self.lib.start_home_turn(self.pid,self.lib.draft_models()["version"],OFFICIAL,
                "b"*32,"inspect",None,[item],{"mode":"solo","effort":"default"})
        self.assertEqual(result["status"],"done")
        first,second=self.answer.call_args_list
        self.assertIs(first.args[0],second.args[0])
        self.assertEqual(first.args[1]["messages"],second.args[1]["messages"][:-2])
        _,image=turn_input(second.args[1])
        self.assertEqual(image,{"type":"image","url":"data:image/png;base64,"+PNG})
        record=self.lib.conversation(self.pid,result["id"])
        self.assertEqual(record["messages"][-1]["content"],"complete")
        self.assertNotIn(PNG,str(record))
