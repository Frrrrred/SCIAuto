"""Small fixtures exercise resource bounds at their public entry points."""
import io
from pathlib import Path
import socketserver
import tempfile
import unittest
from unittest.mock import Mock, patch
from zipfile import ZipFile

from workbench import agent_tools, host_pair, models


class LocalLimits(unittest.TestCase):
    def test_gateway_and_pair_share_prethread_slots(self):
        from sciauto.http_admission import SlotLimited
        for cls in (models._ThreadingTCPServer,host_pair._PairServer):
            self.assertTrue(issubclass(cls,SlotLimited))
            with cls(("127.0.0.1",0),socketserver.BaseRequestHandler) as srv:
                srv._client_capability = None
                for _ in range(srv.max_handlers):
                    self.assertTrue(srv.slots.acquire(False))
                sock = Mock()
                with patch.object(socketserver.ThreadingMixIn,"process_request") as dispatch:
                    srv.process_request(sock,("127.0.0.1",1))
                    dispatch.assert_not_called()
                    sock.close.assert_called_once()
                    srv.slots.release()
                    dispatch.side_effect = RuntimeError("fixture")
                    with self.assertRaises(RuntimeError):
                        srv.process_request(Mock(),("127.0.0.1",1))
                    self.assertTrue(srv.slots.acquire(False))

    def test_tls_deadline_armed_before_handshake(self):
        with host_pair._PairServer(("127.0.0.1",0),socketserver.BaseRequestHandler) as srv:
            srv.context = Mock()
            from unittest.mock import MagicMock
            tls = MagicMock()
            srv.context.wrap_socket.return_value = tls
            tls.__enter__.return_value = tls
            tls.do_handshake.side_effect = TimeoutError
            sock = Mock()
            srv.finish_request(sock,("127.0.0.1",1))
            srv.context.wrap_socket.assert_called_once_with(sock,server_side=True,do_handshake_on_connect=False)
            tls.settimeout.assert_called_once()
            tls.do_handshake.assert_called_once()
            tls.__exit__.assert_called_once()

    def test_office_rejects_before_allocating_members(self):
        import local_home, local_office
        with tempfile.TemporaryDirectory() as tmp:
            f = Path(tmp)/"book.xlsx"
            with ZipFile(f,"w") as z:
                z.writestr("[Content_Types].xml","")
                z.writestr("xl/worksheets/sheet1.xml","")
            from workbench.archive_budget import ArchiveBudget
            def small(**kw):return ArchiveBudget(**(kw|{"members":1}))
            with patch("workbench.archive_budget.ArchiveBudget",side_effect=small),patch("zipfile.ZipFile",side_effect=AssertionError("allocated")):
                with self.assertRaises(local_office.PreviewError):
                    local_office.check_package(f)
                self.assertIn("超限",local_home._extract_docx_or_xlsx_preview(f.read_bytes(),"excel"))

    def test_workbook_global_limits_and_duplicate_targets(self):
        from workbench import ooxml_parts,science_precision
        def workbook(second):
            buff = io.BytesIO()
            with ZipFile(buff,"w") as z:
                z.writestr("xl/workbook.xml",'<book xmlns:r="urn:id"><sheet name="one" r:id="r1"/><sheet name="two" r:id="r2"/></book>')
                z.writestr("xl/_rels/workbook.xml.rels",'<r><rel Id="r1" Target="worksheets/a.xml"/><rel Id="r2" Target="worksheets/'+second+'"/></r>')
                for name in ("a","b"):
                    z.writestr("xl/worksheets/"+name+".xml",'<sheet><c r="A1"><v>2</v></c></sheet>')
            return buff.getvalue()
        data = workbook("b.xml")
        self.assertEqual([s["name"] for s in science_precision.inspect_xlsx_bytes(data)["sheets"]],["one","two"])
        with self.assertRaisesRegex(ValueError,"重复"):
            science_precision.inspect_xlsx_bytes(workbook("a.xml"))
        for attr in ("MAX_CELLS","MAX_SHEETS","MAX_NODES","MAX_OUTPUT_CHARS"):
            with self.subTest(attr=attr),patch.object(ooxml_parts,attr,1),self.assertRaises(ValueError):
                science_precision.inspect_xlsx_bytes(data)

    def test_attachment_summary_precedes_write_transaction(self):
        import base64,sqlite3,local_home
        from local_backend import Library
        from contextlib import closing
        with tempfile.TemporaryDirectory() as t:
            lib = Library(Path(t),[])
            key = lib.create("summary")["id"]
            with lib.selected(key) as (project,lease,_):
                original = local_home._summarize_staged
                def observe(*args):
                    with closing(sqlite3.connect(project.db,timeout=0)) as competing:
                        competing.execute("BEGIN IMMEDIATE")
                        competing.rollback()
                    return original(*args)
                with patch.object(local_home,"_summarize_staged",side_effect=observe):
                    item = local_home.stage_file(project,lease,"notes.txt",base64.b64encode(b"data").decode())
                self.assertEqual((project.path/item["stagedPath"]).read_bytes(),b"data")

    def test_text_pages_and_partial_digest(self):
        raw = "首行\r\n\n末行".encode()
        reader = lambda data,args: agent_tools._read_member(io.BytesIO(data),len(data),Path("notes.txt"),"notes.txt",args)
        with patch.object(agent_tools,"MAX_READ_BYTES",1):
            result = reader(raw,{"start_line":2})
            self.assertEqual(result["totalLines"],3)
            self.assertEqual(result["content"],"2: \n3: 末行")
            import hashlib
            self.assertEqual(result["sourceSha256"],hashlib.sha256(raw).hexdigest())
            with patch("workbench.text_pages.SCAN_BYTES",64):
                page = reader(b"a"*256,{"start_line":1})
                self.assertTrue(page["truncated"])
                self.assertIsNone(page["sourceSha256"])
                self.assertIsNone(page["totalLines"])

    def test_cross_block_text_and_search_tail(self):
        import hashlib
        from workbench import text_pages
        raw = ("前"*45+"ß中拾尾"+"\r\n\n"+"末").encode("utf8")
        class Guarded(io.BytesIO):
            def read(self,size=-1):
                if size < 0 or size > 4096:
                    raise AssertionError("unbounded read")
                return super().read(size)
            def readline(self,*args):
                raise AssertionError("whole line read")
        with patch.object(text_pages,"BLOCK",7):
            result = text_pages.page(Guarded(raw),len(raw),"a.txt",{})
            self.assertEqual(result["sourceSha256"],hashlib.sha256(raw).hexdigest())
            self.assertEqual(result["totalLines"],3)
            self.assertIn("ß中拾尾\n2: \n3: 末",result["content"])
            h = text_pages.search(Guarded(raw),len(raw),"a.txt","SS中拾尾",3)
            self.assertEqual([v["line"] for v in h["hits"]],[1])
        big = b"a"*100000+b"tail"
        h = text_pages.search(io.BytesIO(big),len(big),"a.txt","tail",4)
        self.assertEqual(h["count"],1)
        self.assertLess(len(h["hits"][0]["snippet"]),260)
        out = text_pages.page(io.BytesIO(big),len(big),"a.txt",{})
        self.assertEqual(len(out["content"]),32000)
        self.assertTrue(out["truncated"])
