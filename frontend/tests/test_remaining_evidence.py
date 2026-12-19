"""Regression checks for the returned paper records, provider receipts and policy provenance."""
import pathlib as _sciauto_pathlib, sys as _sciauto_sys
_SCIAUTO_REPO_ROOT = _sciauto_pathlib.Path(__file__).resolve().parents[2]
if str(_SCIAUTO_REPO_ROOT) not in _sciauto_sys.path:
    _sciauto_sys.path.insert(0, str(_SCIAUTO_REPO_ROOT))
from frontend.tests._paths import FRONTEND_DIR as _FE_PATH, REPO_ROOT as _REPO_PATH  # noqa: E402
from pathlib import Path
from contextlib import closing
import json
import sqlite3
import tempfile
import unittest
from unittest.mock import patch
from uuid import uuid4

import local_bibliography as catalog
from local_backend import Library
from workbench import academic_deliverables as academic, agent_tools, harness_rules, models, telemetry


class RemainingIssues(unittest.TestCase):
    def setUp(self):
        self.folder = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.ctx = agent_tools.ToolContext(project_path=self.folder, chat_id="chat", job_id="r")

    def ingest(self, papers):
        return academic._tool_literature_ingest(self.ctx, {"papers": papers})

    def setup_db(self):
        db = self.folder / ".sciauto/project.sqlite3"
        db.parent.mkdir()
        with closing(sqlite3.connect(db)) as conn, conn:
            conn.execute("CREATE TABLE chats(id TEXT PRIMARY KEY)")
            conn.execute("INSERT INTO chats VALUES ('chat')")
        return db

    def test_agent_preserves_old_bibliography_and_distinguishes_same_title(self):
        db = self.setup_db()
        target = self.folder / "references.bib"
        old = b"% keep\r\n@article{old, title={Existing}, doi={10.1234/old}}\r\n"
        target.write_bytes(old)
        first = {"key":"a","title":"Identical titles","doi":"10.1234/a"}
        second = dict(first,key="b",doi="10.1234/b")
        self.assertEqual(self.ingest([first,second])["ingestedUnique"],2)
        new = target.read_bytes()
        self.assertTrue(new.startswith(old))
        self.ingest([first])
        self.assertEqual(target.read_bytes(),new)
        with closing(sqlite3.connect(db)) as conn, conn:
            self.assertEqual(conn.execute("SELECT COUNT(*) FROM research_metadata WHERE chat='chat'").fetchone()[0],2)
            self.assertEqual(conn.execute("SELECT COUNT(*) FROM sqlite_master WHERE name='research_pdfs'").fetchone()[0],0)

    def test_broken_database_does_not_report_success_or_change_bib(self):
        db = self.setup_db()
        db.write_bytes(b"unavailable synthetic database")
        target=self.folder/"references.bib"
        target.write_bytes(b"% original\r\n")
        with self.assertRaises(sqlite3.DatabaseError):
            self.ingest([{"title":"example","key":"a"}])
        self.assertEqual(target.read_bytes(),b"% original\r\n")

    def test_provider_failure_finishes_and_other_source_runs(self):
        lib=Library(self.folder,[])
        project=lib.create("catalogue")["id"]
        scope=(project,lib.new_chat(project)["id"])
        intent=str(uuid4())
        def lookup(url,service):
            if service=="Crossref": raise ValueError("resource exceeded local limit")
            return {"service":service,"url":url,"date":catalog.stamp(),"status":200},[]
        with patch.object(catalog,"lookup",side_effect=lookup) as fetch:
            result=lib.public_search(*scope,"Methods","Methods","all",intent)
            self.assertEqual(fetch.call_count,2)
            self.assertTrue(result["sources"][0]["error"])
            self.assertFalse(result["sources"][0].get("pending"))
            self.assertEqual(result["sources"][1]["status"],200)
            self.assertEqual(result,lib.public_search(*scope,"Methods","Methods","all",intent))
            self.assertEqual(fetch.call_count,2)

    def test_pool_preserves_partial_zero_and_balance_uses_bounds(self):
        telemetry.reset_all()
        self.addCleanup(telemetry.reset_all)
        telemetry.record_gateway_round(host="antigravity",model="claude-opus-5-5",output_tokens=0)
        telemetry.record_gateway_round(host="antigravity",model="gemini-4-high",input_tokens=120000,output_tokens=0)
        pools=telemetry.quota_ledger_snapshot()["pools"]
        self.assertEqual(pools["agy_claude"]["partialRounds"],1)
        self.assertEqual(pools["agy_claude"]["usedTokens"],0)
        self.assertIsNone(models._less_used_native_pool(pools))

    def test_h16_preserves_both_versioned_texts(self):
        row=next(r for r in harness_rules.RULES if r["id"]=="H16")
        self.assertIn("follow the same context route",row["historicalText"])
        self.assertIn("for session-only work",row["text"])
        self.assertEqual({r["id"] for r in harness_rules.RULES if r["text"]!=r["historicalText"]},
                         {"G24","H06","H16","H36","H37","E01","E03"})

    def test_cc_response_recorded_once_at_framed_end(self):
        import io
        from workbench import cc_usage
        telemetry.reset_all()
        self.addCleanup(telemetry.reset_all)
        body=json.dumps(dict(type="message",role="assistant",model="sample",content=[],
                             stop_reason="end_turn",usage={"output_tokens":0})).encode()
        header=b"HTTP/1.1 200 OK\r\nContent-Type: application/json\r\nContent-Length: "
        self.assertTrue(cc_usage.observe(io.BytesIO(header+str(len(body)).encode()+b"\r\n\r\n"+body),"sample"))
        frames=b"".join(models.build_agy_sse_frames("sample","ok",input_tokens=2,output_tokens=3))
        chunked=b"HTTP/1.1 200 OK\r\nContent-Type: text/event-stream\r\nTransfer-Encoding: chunked\r\n\r\n"
        raw=chunked+f"{len(frames):x}\r\n".encode()+frames+b"\r\n0\r\n\r\n"
        self.assertTrue(cc_usage.observe(io.BytesIO(raw),"sample"))
        with self.assertRaises(ValueError):
            cc_usage.observe(io.BytesIO(raw[:-4]),"sample")
        self.assertFalse(cc_usage.observe(io.BytesIO(b"HTTP/1.1 403 Denied\r\nContent-Length: 0\r\n\r\n"),"sample"))
        pool=telemetry.quota_ledger_snapshot()["pools"]["cc_switch"]
        self.assertEqual((pool["rounds"],pool["partialRounds"],pool["usedTokens"]),(2,1,5))

    def test_zotero_reports_missing_helper_and_failed_export(self):
        with patch.object(academic,"_locate_zotero_helper",return_value=None):
            status=academic._tool_zotero_sync(self.ctx,{"action":"status"})
            self.assertIsNone(status["port23119Open"])
            self.assertFalse(academic._tool_zotero_sync(self.ctx,{"action":"search","query":"unit"})["ok"])
        path=self.folder/"references.bib"
        path.write_bytes(b"% previous edition")
        from types import SimpleNamespace
        failure=SimpleNamespace(returncode=1,stdout="",stderr="fixture failed")
        with patch.object(academic,"_locate_zotero_helper",return_value=Path("helper.py")), patch.object(academic.subprocess,"run",return_value=failure):
            self.assertFalse(academic._tool_zotero_sync(self.ctx,{"action":"export-bibtex"})["ok"])
        self.assertEqual(path.read_bytes(),b"% previous edition")

    def test_metadata_retry_conflict_concurrency_and_rollback(self):
        from concurrent.futures import ThreadPoolExecutor
        db = self.setup_db()
        paper={"doi":"10.1234/a","key":"a","title":"Пример","year":2026,"abstract":"preserve"}
        self.ingest([paper])
        self.ingest([{"doi":paper["doi"],"title":paper["title"]}])
        target=self.folder/"references.bib"
        previous=target.read_bytes()
        with self.assertRaises(ValueError):
            self.ingest([dict(paper,year=2025)])
        with patch.object(agent_tools,"_record_file_change",side_effect=OSError("fixture storage")):
            with self.assertRaises(OSError):
                self.ingest([{"title":"Try later"}])
        self.assertEqual(target.read_bytes(),previous)
        with ThreadPoolExecutor(2) as executor:
            list(executor.map(lambda title:self.ingest([{"title":title}]),["Книга","Глава"]))
        with closing(sqlite3.connect(db)) as conn:
            rows=[json.loads(x[0]) for x in conn.execute("SELECT record FROM research_metadata")]
        self.assertEqual({row["title"] for row in rows},{"Пример","Книга","Глава"})
        self.assertEqual(next(r["abstract"] for r in rows if r["title"]=="Пример"),"preserve")
        self.assertEqual(len(academic._parse_bibtex_entries(target.read_text("utf8"))),3)

    def test_legacy_metadata_reopens_without_a_pdf(self):
        from workbench import literature_metadata
        import local_research
        db=sqlite3.connect(":memory:")
        self.addCleanup(db.close)
        db.row_factory=sqlite3.Row
        db.execute(literature_metadata.SCHEMA)
        for ddl in local_research.SCHEMA:
            db.execute(ddl)
        page="Paper\nAuthors: Example\nDOI: 10.1234/a\n\noriginal abstract"
        db.execute("INSERT INTO research_pdfs VALUES (?,?,?,?,?)",("hash",page.encode(),json.dumps([page]),"Paper","Example"))
        db.execute("INSERT INTO research_library VALUES ('chat','hash','literature/a.txt')")
        row=literature_metadata.records(db,"chat")[0]
        self.assertEqual((row["doi"],row["abstract"]),("10.1234/a","original abstract"))
        with self.assertRaises(KeyError):
            local_research.paper(db,"chat","hash")
        db.execute("INSERT INTO research_metadata VALUES (?,?,?)",("chat","doi:10.1234/a",json.dumps(row)))
        self.assertEqual(len(literature_metadata.records(db,"chat")),1)
        self.assertEqual(list(literature_metadata.records(db,"elsewhere")),[])

    def test_zotero_import_requires_ticket_and_helper_receipt(self):
        from types import SimpleNamespace
        args={"action":"import-bibtex","confirm_write":True}
        path=self.folder/"references.bib"
        path.write_text("@article{a,title={A}}","utf8")
        with patch.object(academic,"_locate_zotero_helper",return_value=Path("helper.py")), patch.object(academic.subprocess,"run") as run:
            with self.assertRaises(PermissionError):
                academic._tool_zotero_sync(self.ctx,args)
            run.assert_not_called()
            self.ctx._last_has_approved_ticket=True
            run.return_value=SimpleNamespace(returncode=0,stdout='{"status":201}')
            self.assertEqual(academic._tool_zotero_sync(self.ctx,args)["zotero"]["status"],201)
            self.assertEqual(run.call_args.args[0][-3:],["--file",str(path),"--yes"])
            run.return_value.stdout='{"status":502}'
            self.assertFalse(academic._tool_zotero_sync(self.ctx,args)["ok"])

    def test_admitted_cc_proxy_forwards_bytes_before_completion_on_keepalive(self):
        from concurrent.futures import ThreadPoolExecutor
        from contextlib import nullcontext
        import socket
        from types import SimpleNamespace
        from sciauto.catalog import PublishedModel
        telemetry.reset_all()
        self.addCleanup(telemetry.reset_all)
        sockets=[*socket.socketpair(),*socket.socketpair()]
        for sock in sockets:
            self.addCleanup(sock.close)
            sock.settimeout(5)
        client,server,up,provider=sockets
        handler=object.__new__(models._GatewayHandler)
        handler.request=server
        item=PublishedModel("sample","Sample")
        endpoint=SimpleNamespace(image="test",digest="0"*64,port=0)
        owner=SimpleNamespace(port=0,check_listener=lambda:None,check_peer=lambda port:None)
        handler.server=SimpleNamespace(cc_resolver=lambda:endpoint,route_authority=lambda ep,peer,row:row==item)
        body=b"".join(models.build_agy_sse_frames("sample","ok",input_tokens=2,output_tokens=3))
        head=b"HTTP/1.1 200 OK\r\nContent-Type: text/event-stream\r\nContent-Length: "+str(len(body)).encode()+b"\r\n\r\n"
        with patch.object(models,"WindowsManager",return_value=nullcontext(owner)),patch.object(models,"fetch_catalog",return_value=[item]),patch.object(models.socket,"create_connection",return_value=up),ThreadPoolExecutor(1) as pool:
            future=pool.submit(handler._proxy_cc_messages,b"{}",model_id="sample")
            try:
                self.assertIn(b"POST /v1/messages",provider.recv(4096))
                provider.sendall(head+body[:12])
                with client.makefile("rb") as incoming:
                    self.assertEqual(incoming.read(len(head)+12),head+body[:12])
                    self.assertEqual(telemetry.quota_ledger_snapshot()["pools"]["cc_switch"]["rounds"],0)
                    provider.sendall(body[12:])
                    self.assertEqual(incoming.read(len(body)-12),body[12:])
                    future.result(timeout=4)
            finally:
                provider.close()
                client.close()
        q=telemetry.quota_ledger_snapshot()
        self.assertEqual(q["a6apiCount"],0)
        self.assertEqual(q["dispatchAttempts"]["cc_switch"],1)
        self.assertEqual((q["pools"]["cc_switch"]["rounds"],q["pools"]["cc_switch"]["usedTokens"]),(1,5))

    def test_tray_state_after_child_exit(self):
        import sys
        from subprocess import Popen as RealPopen
        from local_system_tray import TrayController
        from local_tray_icon import WindowsIcon
        from unittest.mock import Mock, patch
        folder=_REPO_PATH/"release"
        def _spawn_tray(cmd, **kw):
            if (folder/"SCIAutoTray.exe").is_file():
                return RealPopen(cmd, **kw)
            script = "import sys; print(sys.argv[-1], flush=True)\nfor l in sys.stdin:\n s=l.strip()\n if s in ('on','off'): print(s, flush=True)\n"
            return RealPopen([sys.executable, "-c", script, str(cmd[-1])], **kw)
        with patch("local_tray_icon.Popen", side_effect=_spawn_tray):
            icon=WindowsIcon(folder,False,Mock())
            try:
                tray=TrayController(self.folder,icon,Mock(),Mock())
                self.assertEqual(tray.state(),{"available":True,"enabled":False})
            finally:
                icon.close()
        self.assertEqual(tray.state(),{"available":False,"enabled":False})
