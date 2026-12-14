"""Read-only transport admission, session framing and useful failures."""
from io import BytesIO
from pathlib import Path
from tempfile import TemporaryDirectory
import sys
from unittest import TestCase
from local_backend import Library
import local_mcp

class TransportTests(TestCase):
    def setUp(self):
        self.lib=Library(Path(self.enterContext(TemporaryDirectory())),[])
        self.p=self.lib.create("scope");self.key=self.p["id"]
    def register(self,name,cfg,key):
        return self.lib.put_connector(key,None,dict(name=name,config=cfg))
    def test_stdio_requires_matching_host_registration_before_launch(self):
        row=self.register("stats",dict(type="stdio",command=sys.executable,args=["-V"]),self.key)
        with self.assertRaisesRegex(ValueError,"主机.*登记"):
            self.lib.probe_connector(self.key,row["name"],row["version"])
    def test_only_trusted_commands_and_headers_can_use_host_access(self):
        for kind,extra in [("stdio",{}),("http",{"headers":{"Authorization":"Bearer ${SCIAUTO_MCP_SAMPLE}"}})]:
            cfg={"type":kind}|extra
            for trust in (None,lambda _:False):
                with self.assertRaisesRegex(ValueError,"主机"):local_mcp.approved(cfg,trust)
            local_mcp.approved(cfg,lambda c:c==cfg)
        local_mcp.approved({"type":"http"},None)

    def test_cleanup_error_keeps_verified_result(self):
        from unittest.mock import Mock,patch
        session=Mock();session.close.side_effect=ConnectionError()
        with patch.object(local_mcp,"transport",return_value=session):
            value=local_mcp.with_session(lambda:{"type":"http"},None,lambda s:{"rows":3})
        self.assertEqual(3,value["rows"]);self.assertIn("已收到服务结果",value["closeWarning"])

    def test_local_executable_checks_volume_before_file_access(self):
        from local_mcp_stdio import local_executable
        from unittest.mock import patch
        with patch.object(Path,"is_file",side_effect=AssertionError("unexpected file access")):
            self.assertFalse(local_executable(Path("//example.invalid/share/a.exe")))
            self.assertFalse(local_executable(Path("tool.exe")))

    def test_distinct_negotiation_and_unknown_result(self):
        from local_mcp_sse import Legacy
        import local_mcp_stream as wire
        from workbench.tool_events import UnconfirmedToolResult
        for scheme,path,cls in [("sse","sse",Legacy),("http","mcp",local_mcp.Session)]:
            s=local_mcp.transport(dict(type=scheme,url="http://127.0.0.1:1234/"+path),lambda:None)
            self.assertIsInstance(s,cls);s.close()
        def lost():raise EOFError()
        for method,error in [("initialize",wire.McpFailure),("tools/list",wire.McpFailure),("tools/call",UnconfirmedToolResult)]:
            with self.assertRaisesRegex(error,"断开"):wire.exchange_io(method,lost)
        with self.assertRaisesRegex(ValueError,"上限"):wire.response_message(BytesIO(b"x"*(wire.LIMIT+1)),1)

    def test_sse_endpoint_must_remain_on_registered_origin(self):
        from local_mcp_sse import endpoint_path
        url="http://127.0.0.1:27000/sse"
        self.assertEqual("/post?id=1",endpoint_path(url,"/post?id=1"))
        for target in ("http://127.0.0.1:27001/post","https://example.org/m","//elsewhere.test/m","/p#x"):
            with self.assertRaises(ValueError):endpoint_path(url,target)
    def test_lost_json_or_event_response_is_unknown_only_after_call(self):
        import local_mcp_stream as wire
        from workbench.tool_events import UnconfirmedToolResult
        from email.message import Message
        for raw,mime in [(b'{"res',"application/json"),(b': done\n\n',"text/event-stream")]:
            response=BytesIO(raw);response.headers=Message();response.headers["Content-Type"]=mime
            with self.assertRaisesRegex(UnconfirmedToolResult,"已发送"):
                wire.exchange_io("tools/call",lambda:local_mcp.envelope(response,2))
        denied={"jsonrpc":"2.0","id":2,"error":{"code":-32602}}
        with self.assertRaisesRegex(wire.McpFailure,"拒绝"):wire.exchange_io("tools/call",lambda:wire.reply(denied,2))

    def test_sse_response_stops_before_eof_and_skips_notifications(self):
        from local_mcp_stream import response_message
        data=b': comment\n\nevent: message\ndata: {"jsonrpc":"2.0","method":"notice"}\n\ndata: {"jsonrpc":"2.0","id":3,"result":{"tools":[]}}\n\nmore'
        stream=BytesIO(data)
        self.assertEqual({"tools":[]},response_message(stream,3))
        self.assertEqual(b"more",stream.read())
