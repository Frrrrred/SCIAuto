from email.message import Message
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from io import BytesIO
import json
from pathlib import Path
from tempfile import TemporaryDirectory
from threading import Thread
from unittest import TestCase
from local_backend import Library
import local_mcp
from workbench.project import Busy


class ConnectorDiscovery(TestCase):
    def test_connector_rejects_wrong_sum_malformed_payload_and_boolean_rows(self):
        expected={"rows":1,"sum":"5","mean":"5","min":"5","max":"5"}
        def packet(value):
            return {"content":[{"type":"text","text":json.dumps(value)}]}
        for payload in ({"isError":True}, {"content":[]}, {"content":[{"type":"image"}]},
                        packet(expected|{"rows":True}),packet(expected|{"sum":"6"})):
            with self.subTest(payload=payload),self.assertRaises(ValueError):
                local_mcp.checked_statistics(payload,expected)
    def test_science_grant_is_scoped_to_one_project_registration_and_turn(self):
        from unittest.mock import Mock,patch
        import local_turns
        from workbench import research_turn
        from types import SimpleNamespace
        lib=Library(Path(self.enterContext(TemporaryDirectory())),[])
        key=lib.create("公开数据")["id"]
        row=lib.put_connector(key,None,{"name":"local","config":{"type":"http","url":"http://127.0.0.1:3055/mcp"}})
        pick={"name":"local","version":row["version"]}
        file={"name":"a.csv","text":"x\n1\n5"}
        ref={"researchConnector":pick}
        with lib.selected(key) as (project,lease,jobs):
            with self.assertRaises(ValueError):local_turns.research_selection(project,lease,{"mode":"solo"},[file,ref])
            with self.assertRaises(ValueError):local_turns.research_selection(project,lease,{"mode":"research"},[ref,ref])
            refs,chosen=local_turns.research_selection(project,lease,{"mode":"research"},[file,ref])
            task=SimpleNamespace(turn={"files":refs,"researchConnector":chosen})
            args={"name":research_turn.MCP["name"],"input":{"attachment":"a.csv","column":"x"}}
            expected={"rows":2,"mean":"3","sum":"6","min":"1","max":"5"}
            guard=Mock()
            with patch.object(local_mcp,"scientific_summary",return_value=expected) as invoke:
                result=research_turn.connector_result(task,args,guard,jobs.science_connector)
                self.assertEqual(expected,json.loads(result))
                self.assertEqual((["1","5"],expected),invoke.call_args.args[1:])
                lib.drop_connector(key,row["version"],"local")
                with self.assertRaises(Busy):research_turn.connector_result(task,args,guard,jobs.science_connector)
                self.assertEqual(1,invoke.call_count)
            with self.assertRaises(ValueError):local_mcp.selected_config(project,lease,{"name":1,"version":[]})
    def test_only_expected_scientific_schema_may_receive_numeric_column(self):
        from unittest.mock import Mock
        schema={"type":"object","properties":{"values":{"type":"array","items":{"type":"string"}}},
                "required":["values"],"additionalProperties":False}
        result={"rows":2,"sum":"6","mean":"3","min":"1","max":"5"}
        info={"protocolVersion":local_mcp.VERSION,"serverInfo":{"name":"fixture"},"capabilities":{"tools":{}}}
        for declared in (schema,{"type":"object"}):
            with self.subTest(declared=declared):
                session=Mock()
                session.exchange.side_effect=[info,None,{"tools":[{"name":"sciauto_column_summary","inputSchema":declared}]},
                    {"content":[{"type":"text","text":json.dumps(result)}]}]
                if declared==schema:
                    self.assertEqual(result,local_mcp.scientific_summary(session,["1","5"],result))
                    session.exchange.assert_called_with("tools/call",{"name":"sciauto_column_summary","arguments":{"values":["1","5"]}})
                else:
                    with self.assertRaises(ValueError):local_mcp.scientific_summary(session,["1","5"],result)
                    self.assertEqual(3,session.exchange.call_count)

    def test_stream_reply_selects_request_and_rejects_incomplete_stream(self):
        def packet(value):
            return "data: "+json.dumps(value)+"\r\n\r\n"
        expected={"tools":[{"name":"sum"}]}
        matching={"jsonrpc":"2.0","id":4,"result":expected}
        other=matching | {"id":1}
        data=(": keep-alive\r\n\r\n"+packet(["notice"])+packet(other)+packet(matching)).encode()
        def response(raw,content_type):
            stream=BytesIO(raw)
            stream.headers=Message()
            stream.headers["Content-Type"]=content_type
            return stream
        self.assertEqual(local_mcp.envelope(response(data,"text/event-stream"),4),expected)
        for raw,kind in ((packet(other).encode(),"text/event-stream"),(b"{}","text/plain"),
                         (b" "*(local_mcp.LIMIT+1),"application/json")):
            with self.subTest(kind=kind),self.assertRaises(ValueError):
                local_mcp.envelope(response(raw,kind),4)

    def test_discovery_validates_local_address_and_pagination(self):
        self.assertEqual(local_mcp.address({"type":"http","url":"http://localhost:3211/mcp"}),("127.0.0.1",3211,"/mcp"))
        with self.assertRaises(ValueError):
            local_mcp.address({"type":"http","url":"http://localhost:3211/elsewhere"})
        for page in ({"tools":None},{"tools":[{"name":"x"}]*2},{"tools":[{}]}):
            with self.subTest(page=page),self.assertRaises(ValueError):
                local_mcp.page_names(page,1)
        session=local_mcp.Session({"type":"http","url":"http://localhost/mcp"},lambda:None)
        with self.assertRaises(ValueError):
            session.set_session_id("a b")
        self.assertIsNone(session.sid)

    def test_local_registered_protocol_pages_and_session_close(self):
        observed=[]
        class MCP(BaseHTTPRequestHandler):
            def do_POST(self):
                req=json.loads(self.rfile.read(int(self.headers["Content-Length"])))
                method=req["method"]
                observed.append((method,self.headers.get("Mcp-Session-Id")))
                if method=="notifications/initialized":
                    self.send_response(202);self.end_headers();return
                if method=="initialize":
                    result={"protocolVersion":"2025-06-18","serverInfo":{"name":"test-mcp","version":"1"},"capabilities":{"tools":{}}}
                else:
                    last=req.get("params",{}).get("cursor")=="page-two"
                    result={"tools":[{"name":"sum" if last else "count","inputSchema":{"type":"object"}}]}
                    if not last:result["nextCursor"]="page-two"
                self.send_response(200);self.send_header("Content-Type","application/json")
                if method=="initialize":self.send_header("Mcp-Session-Id","synthetic-session")
                self.end_headers();self.wfile.write(json.dumps({"jsonrpc":"2.0","id":req["id"],"result":result}).encode())
            def do_DELETE(self):
                observed.append(("close",self.headers.get("Mcp-Session-Id")))
                self.send_response(200);self.end_headers()
            def log_message(self,*args):pass
        server=self.enterContext(ThreadingHTTPServer(("127.0.0.1",0),MCP))
        thread=Thread(target=server.serve_forever);thread.start()
        self.addCleanup(thread.join);self.addCleanup(server.shutdown)
        lib=Library(Path(self.enterContext(TemporaryDirectory())),[])
        key=lib.create("测量")["id"]
        row=lib.put_connector(key,None,{"name":"scope","config":{"type":"http","url":f"http://127.0.0.1:{server.server_port}/mcp"}})
        found=lib.probe_connector(key,"scope",row["version"])
        self.assertEqual(["count","sum"],found["tools"])
        self.assertEqual(["initialize","notifications/initialized","tools/list","tools/list","close"],[v[0] for v in observed])
        self.assertTrue(all(v[1]=="synthetic-session" for v in observed[1:]))
        with self.assertRaises(Busy):lib.probe_connector(key,"scope","0"*32)
        self.assertEqual(len(observed),5)
