import unittest
from contextlib import ExitStack
from threading import Event,Thread
from types import SimpleNamespace
from unittest.mock import patch
import local_mcp_agent_bridge as bridge


class CapabilityVersions(unittest.TestCase):
    def test_t23_complete_then_partial_then_empty(self):
        class Client:
            bad=False
            empty=False
            def exchange(self,method,params=None,**kwargs):
                if method=="initialize" and getattr(self,"incomplete",False):return {}
                if method=="tools/list":
                    if getattr(self,"invalid_tool",False):return {"tools":[{"name":"onlyName"}]}
                    if self.empty:return {"tools":[]}
                    if self.bad:return {"tools":[],"nextCursor":"again"}
                    return {"tools":[{"name":"kept","inputSchema":{"type":"object"}}]}
                return {"capabilities":{"tools":{}}}
            def close(self):pass
        cfg={"type":"http","url":"https://fixture.invalid"}
        client=Client()
        name="p1catalog"
        bridge.register_runtime_connector(name,cfg)
        try:
            with patch.object(bridge,"_open_mcp_session",return_value=client):
                self.assertEqual(len(bridge.offered_mcp_schemas(name)),1)
                for field in ("incomplete","invalid_tool"):
                    setattr(client,field,True)
                    with self.assertRaises(ValueError):bridge.offered_mcp_schemas(name)
                    self.assertEqual(len(bridge.runtime_catalogue(name)["tools"]),1)
                    setattr(client,field,False)
                client.bad=True
                with self.assertRaises(ValueError):bridge.offered_mcp_schemas(name)
                snap=bridge.runtime_catalogue(name)
                self.assertEqual(snap["status"],"stale")
                self.assertEqual(snap["tools"][0]["name"],"mcp__p1catalog__kept")
                client.empty=True
                self.assertEqual(bridge.offered_mcp_schemas(name),[])
                self.assertEqual(bridge.runtime_catalogue(name)["status"],"complete")
        finally:bridge.unregister_runtime_connector(name)

    def test_t23_missing_capabilities_is_not_empty(self):
        import local_mcp
        class Session:
            def exchange(self,method,params=None,**kwargs):
                return {"protocolVersion":local_mcp.VERSION,"serverInfo":{"name":"fixture"}}
        with self.assertRaisesRegex(ValueError,"capabilities"):local_mcp.directory(Session())

    def test_t24_inflight_replacement_and_failed_cleanup(self):
        name="p1generation"
        entered,finish=Event(),Event()
        class Session:
            def __init__(self,cfg,guard):self.name=cfg["version"];self._pooled=True;self.guard=guard
            def exchange(self,method,params=None,**kw):
                if method=="tools/list":return {"tools":[{"name":"read","inputSchema":{"type":"object"}}]}
                if method=="tools/call":
                    if self.name=="old":
                        entered.set()
                        if not finish.wait(8):raise RuntimeError("timed out")
                    self.guard()
                    return {"content":[{"type":"text","text":self.name}]}
                return {"capabilities":{"tools":{}}}
            def close(self):
                if self.name=="old":
                    self.name="closed"
                    raise RuntimeError("close failed")
        cfg=lambda v:dict(name=name,type="http",version=v)
        call=lambda:bridge.execute_mcp_tool(SimpleNamespace(guard=lambda:None),f"mcp__{name}__read",{})
        old=bridge.register_runtime_connector(name,cfg("old"))
        out=[]
        with patch.object(bridge,"_open_mcp_session",side_effect=lambda config,guard,**kw:Session(config,guard)):
            t=Thread(target=lambda:out.append(call()))
            t.start()
            try:
                self.assertTrue(entered.wait(8))
                bridge.unregister_runtime_connector(name)
                new=bridge.register_runtime_connector(name,cfg("new"))
                self.assertNotEqual(new,old)
                self.assertEqual(call()["generation"],new)
            finally:finish.set();t.join(10)
        self.assertEqual(out[0]["generation"],old)
        self.assertEqual(bridge.runtime_catalogue(name,old)["lifecycle"],"close_failed")
        bridge.unregister_runtime_connector(name,generation=old)
        self.assertEqual(bridge.runtime_catalogue(name,old)["lifecycle"],"released")
        bridge.unregister_runtime_connector(name)
