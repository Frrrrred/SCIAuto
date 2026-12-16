"""Paired DSH tool paths tested with one synthetic, loopback-only instrument."""
from http.server import ThreadingHTTPServer
import os
from threading import Thread
from types import SimpleNamespace
import unittest
from unittest.mock import patch, Mock

from frontend.tests.test_official_tools_flow import Instrument
import local_mcp as mcp
import local_mcp_agent_bridge as bridge
from workbench import connector_privacy
from workbench.tool_events import UnconfirmedToolResult
from workbench.toolpack_router import ProjectConnector


NAME = "counter"
ARGS = {"values": [5, 7, 9]}
PLAIN = {"type": "http", "url": "http://127.0.0.1:13243/mcp"}
INVALID = {**PLAIN, "dshHost": {"name": NAME, "fingerprint": "1" * 64}}


class Registration(unittest.TestCase):
    def test_full_host_trust_is_mandatory_even_for_http(self):
        with self.assertRaises(ValueError):
            mcp.approved(INVALID, None)
        trust = Mock(return_value=False)
        with self.assertRaises(ValueError):
            mcp.approved(INVALID, trust)
        trust.assert_called_once_with(INVALID)
        mcp.approved(PLAIN, None)

    def test_runtime_configuration_cannot_bypass_project_approval(self):
        with self.assertRaises(PermissionError):
            bridge._open_mcp_session(INVALID, lambda: None)

    def test_only_paired_candidates_with_a_pinned_loopback_endpoint(self):
        from workbench.dsh_transport import supported, serve
        self.assertTrue(supported(PLAIN))
        self.assertTrue(supported({"type":"http", "url":"http://localhost:1/mcp"}))
        for bad in (None, [], {}, INVALID, {"type":"stdio","command":"sample-mcp"},
                    {**PLAIN, "headers":{}}, {**PLAIN, "type":"sse"},
                    *({**PLAIN, "url": u} for u in (
                        "http://localhost:0/mcp", "http://127.0.0.1:65536/mcp",
                        "http://localhost:13/mcp?a=b", "http://127.0.0.1:13/",
                        "http://localhost@elsewhere.invalid:13/mcp", "http://localhost/mcp"))):
            with self.subTest(config=bad), patch("workbench.mcp_http.Session") as transport:
                self.assertFalse(supported(bad))
                with self.assertRaises(ValueError):
                    serve(bad, "list")
                transport.assert_not_called()

    def test_host_omits_tools_restricted_to_the_app(self):
        from workbench.dsh_transport import serve
        row = {"name":"ui","inputSchema":{"type":"object"},"_meta":{"ui":{"visibility":["app"]}}}
        with patch("workbench.mcp_http.Session") as make_session:
            session=make_session.return_value
            def exchange(method,*args,**kw):
                if method=="initialize":
                    return dict(protocolVersion=mcp.VERSION,serverInfo={"name":NAME},capabilities={"tools":{}})
                if method=="tools/list":return {"tools":[row]}
                if method=="tools/call":self.fail("App-only tool reached the model")
            session.exchange.side_effect=exchange
            self.assertEqual(serve(PLAIN,"list")["tools"],[])
            with self.assertRaises(ValueError):
                serve(PLAIN,"call","ui",{})
            with self.assertRaises(ValueError):
                serve(PLAIN,"call","ui",["bad"])


class PairedInstrument(unittest.TestCase):
    def setUp(self):
        from workbench import dsh_catalog, dsh_transport
        self.serve = dsh_transport.serve
        self.peer = self.enterContext(ThreadingHTTPServer(("127.0.0.1",0), Instrument))
        self.peer.methods, self.peer.calls = [], []
        Thread(target=self.peer.serve_forever, args=(.03,),daemon=True).start()
        self.addCleanup(self.peer.shutdown)
        self.plain = {"type":"http","url":f"http://127.0.0.1:{self.peer.server_port}/mcp"}
        self.pin = dsh_catalog.mcp_fingerprint(NAME, self.plain)
        self.config = {**self.plain, "dshHost":{"name":NAME,"fingerprint":self.pin}}
        self.enterContext(patch.dict(os.environ,SCIAUTO_HOST_PAIR="synthetic"))
        self.client = self.enterContext(patch("workbench.host_pair.HostPair"))
        self.remote = self.client.return_value.dsh_mcp
        self.remote.side_effect = self.dispatch

    def dispatch(self,name,pin,action,tool="",arguments=None):
        self.assertEqual((name,pin),(NAME,self.pin))
        return self.serve(self.plain,action,tool,arguments)

    def session(self,guard=lambda:None):
        return mcp.transport(self.config,guard)

    def test_directory_and_project_bound_tools_call_the_host_once(self):
        connector_privacy.checked_config(self.config)
        bound = ProjectConnector(NAME,lambda:self.config,"v1")
        rows = bridge.offered_mcp_schemas(bound)
        self.assertEqual([s["name"] for s in rows],["mcp__counter__sum"])
        self.assertEqual(self.peer.methods.count("tools/list"),1)
        self.assertFalse(self.peer.calls)
        result = bridge.execute_mcp_tool(SimpleNamespace(selected_mcp=bound),rows[0]["name"],ARGS)
        self.assertEqual((result["text"],result["generation"]),("instrument-sum=21","v1"))
        self.assertEqual([c.args[2] for c in self.remote.call_args_list],["list","list","call"])
        self.assertEqual(self.peer.calls,[{"name":"sum","arguments":ARGS}])
        self.assertEqual(self.peer.methods.count("tools/list"),3)

    def test_validate_binding_and_refresh_registration(self):
        import local_connectors
        row = {"name":NAME,"config":self.config}
        _, encoded = local_connectors.entry(row, False)
        self.assertEqual(local_connectors.decoded(encoded),self.config)
        with self.assertRaises(ValueError):
            local_connectors.entry({**row,"name":"alias"}, False)
        mismatch = local_connectors.public_row(dict(name="alias",version="v1",config=encoded))
        self.assertTrue(mismatch["migrationRequired"])
        for item in ({"name":"other","fingerprint":self.pin},{"name":"a/b","fingerprint":self.pin},
                     {"name":NAME,"fingerprint":"x"},
                     {**self.config["dshHost"], "extra":3},None,{}):
            with self.assertRaises(ValueError):
                connector_privacy.checked_config({**self.config,"dshHost":item})
        with self.assertRaises(ValueError):
            connector_privacy.checked_config({**self.config,"url":self.plain["url"].replace("127.0.0.1","localhost")})
        with self.assertRaises(PermissionError):
            bridge.offered_mcp_schemas(ProjectConnector("different",lambda:self.config,"v2"))
        self.client.assert_not_called()

    def test_no_local_fallback_and_no_retry_after_lost_response(self):
        with patch.dict(os.environ,SCIAUTO_HOST_PAIR=""), self.assertRaises((PermissionError,ValueError)):
            mcp.directory(self.session())
        self.assertFalse(self.peer.methods)
        def drop(*args,**kwargs):
            result=self.dispatch(*args,**kwargs)
            if args[2]=="call":
                raise TimeoutError("unpublished detail")
            return result
        self.remote.side_effect=drop
        with self.assertRaises(UnconfirmedToolResult) as cm:
            mcp.call_tool_session(self.session(),"sum",ARGS)
        self.assertNotIn("unpublished",str(cm.exception))
        self.assertEqual(len(self.peer.calls),1)

    def test_pair_denial_does_not_fall_back_or_retry(self):
        session=self.session()
        self.assertEqual(mcp.directory(session)["tools"],["sum"])
        self.remote.side_effect=PermissionError("revoked")
        with self.assertRaises(PermissionError):
            session.exchange("tools/call",{"name":"sum","arguments":ARGS})
        self.assertEqual(self.remote.call_count,2)
        self.assertFalse(self.peer.calls)

    def test_reject_malformed_and_mismatched_receipts(self):
        session=self.session()
        for method in ("notifications/initialized","tools/list","tools/call"):
            with self.assertRaises(ValueError):
                session.exchange(method)
        self.remote.side_effect=[{}, {"server":NAME,"toolSchemas":[{"name":"sum","inputSchema":{"type":"object"}}]},
                                 {"tool":"other","content":[{"type":"text","text":"wrong"}]}]
        with self.assertRaises(ValueError):
            mcp.directory(session)
        self.assertEqual(mcp.directory(session)["tools"],["sum"])
        with self.assertRaises(ValueError):
            session.exchange("other")
        with self.assertRaises(ValueError):
            session.exchange("tools/call",{"name":"other"})
        with self.assertRaises(UnconfirmedToolResult):
            session.exchange("tools/call",{"name":"sum","arguments":ARGS})
        self.assertEqual(self.remote.call_count,3)

    def test_revoke_and_no_tool_substitution(self):
        permit=True
        def guard():
            if not permit: raise PermissionError("expired")
        session=self.session(guard)
        self.assertEqual(mcp.directory(session)["tools"],["sum"])
        permit=False
        with self.assertRaises(PermissionError):
            session.exchange("tools/call",{"name":"sum","arguments":ARGS})
        with self.assertRaises(ValueError):
            self.serve(self.plain,"call","unknown",{})
        with self.assertRaises(ValueError):
            self.serve(self.plain,"tools/list")
        self.assertEqual(self.remote.call_count,1)
        self.assertFalse(self.peer.calls)
