"""Synthetic full host pair, project and local HTTP Hindsight fixture."""
from threading import Thread
from unittest import TestCase
from unittest.mock import patch

from sciauto.contracts import DomainError
from workbench import host_pair, provider_hub, memory_policy
from frontend.tests import test_hindsight as fixture
import local_hindsight as hs


class Paired(TestCase):
    def test_revoke_while_connecting_prevents_transmission(self):
        f = self.fx
        f.call("enable")
        connect = host_pair.HTTPSConnection.connect
        def revoke(conn):
            connect(conn)
            f.call("disable")
        with patch.object(host_pair.HTTPSConnection, "connect", revoke):
            with self.assertRaises(DomainError):
                f.retain()
        self.assertEqual([p for p, *_ in f.api.calls], ["/health/ready"])

    def test_paired_auto_uses_short_deadline(self):
        bank = self.fx.call("enable")["bank"]
        self.fx.retain()
        request = host_pair.HTTPSConnection.request
        observed = []
        def check(conn, *args, **kwargs):
            observed.append((conn.timeout, conn.sock.gettimeout()))
            return request(conn, *args, **kwargs)
        with patch.object(host_pair.HTTPSConnection, "request", check):
            self.pair.hindsight("auto", bank, {"query":"test"})
        self.assertTrue(observed and max(observed[0]) <= 4)

    def test_child_grant_is_scoped_ephemeral_and_cannot_be_reinstated(self):
        from workbench import jobs
        from types import SimpleNamespace
        f = self.fx
        f.call("enable")
        with f.lib.selected(f.key) as (project, lease, _):
            with project.transaction(write=True) as db:
                memory_policy.change(db, lease, "", None, 0, True)
                settings = memory_policy.change(db, lease, f.note["filename"], f.note["version"], 0, True)
            note = settings["notes"][f.note["filename"]]
            source = memory_policy.claim(f.note, note, settings["project"])
            def grant(**overrides):
                turn = {"options":{"mode":"research"}, "memorySources":[source], **overrides}
                return f.lib.agent_memory_grant(project, lease, turn)
            self.assertIsNone(grant())
            f.call("share_on")
            self.assertIsNone(grant(options={"mode":"solo"}))
            self.assertIsNone(grant(options={"mode":"research","planMode":True}))
            self.assertIsNone(grant(memorySources=[dict(source,mode="explicit")]))
            parent = SimpleNamespace(agent_memory=grant())
            body = {"messages":[{"role":"user","content":"请核查"}]}
            def dispatch(role):
                return jobs._with_agent_memory(parent,body,role)
            self.assertIs(dispatch("图例颜色"),body)
            self.assertIn(f.fields["body"],str(dispatch("稳健回归专家")))
            self.assertNotIn(f.fields["body"],str(body))
            f.lib.safe_mode = True
            self.assertFalse(parent.agent_memory.valid())
            self.assertIs(dispatch("稳健回归专家"),body)
            f.lib.safe_mode = False
            f.call("share_off")
            f.call("share_on")
            self.assertFalse(parent.agent_memory.valid())
            self.assertIs(dispatch("稳健回归专家"),body)
            parent.agent_memory = grant()
            with project.transaction(write=True) as db:
                memory_policy.change(db, lease, f.note["filename"], f.note["version"], 1, False)
            self.assertIs(dispatch("稳健回归专家"),body)
            self.assertEqual([p for p, *_ in f.api.calls],["/health/ready"])

    def setUp(self):
        f = self.fx = fixture.Hindsight()
        self.addCleanup(f.doCleanups)
        f.setUp()
        root = f.lib.root
        providers = provider_hub.ProviderHub(cc_home=root/"cc-off", credentials_dir=root/"synthetic")
        srv = self.enterContext(host_pair.managed_pair_server(None, root/"pair", provider_hub=providers))
        Thread(target=srv.serve_forever, args=(.02,), daemon=True).start()
        self.addCleanup(srv.shutdown)
        self.pair = f.lib._host_pair = host_pair.HostPair(root/"pair", host="127.0.0.1")

    def test_pair_projects_only_references_and_requires_management(self):
        f = self.fx
        first = f.call("enable")
        self.assertTrue(first["connected"])
        self.assertEqual(first["transport"],"host")
        self.assertFalse(first["autoRecall"] or first["shareWithAgents"])
        self.assertEqual(f.api.calls[0][0], "/health/ready")
        self.assertTrue(f.retain()["retained"])
        self.assertEqual(f.call("monitor")["stats"]["facts"], 7)
        raw = self.pair.hindsight("recall", first["bank"], {"query":"test"})
        self.assertNotIn("untrusted",str(raw))
        self.assertNotIn("synthetic-key",str(raw))
        self.assertEqual(len(f.call("recall", query="test")["hits"]),1)
        total = len(f.api.calls)
        for op,bank,data in [("reflect",first["bank"],{}),("recall","../other",{"query":"x"}),
                              ("retain",first["bank"],{"content":"missing metadata"}),
                              ("recall", first["bank"], {"query":"one","url":"http://other.invalid"})]:
            with self.assertRaises(DomainError):
                self.pair.hindsight(op,bank,data)
        self.pair.allowed = frozenset({"some-model"})
        with self.assertRaises(PermissionError):
            self.pair.hindsight("ready",first["bank"],{})
        self.assertEqual(total,len(f.api.calls))

    def test_failed_health_and_recovery(self):
        f=self.fx
        f.api.reply=lambda *_: (502,{"info":"sensitive message"})
        status=f.call("enable")
        self.assertTrue(status["enabled"])
        self.assertFalse(status["connected"])
        self.assertNotIn("sensitive",str(status))
        f.api.reply=f.reply
        self.assertTrue(f.call("monitor")["connected"])
        f.call("auto_on")
        f.call("share_on")
        f.call("disable")
        self.assertFalse(f.call("enable")["shareWithAgents"])

    def test_auto_requires_both_local_grants_and_discards_revoked_results(self):
        f=self.fx
        f.call("enable")
        f.retain()
        with f.lib.selected(f.key) as (proj,lease,_):
            def rank():
                return hs.auto_rank(f.lib,proj,lease,"选用什么方法")
            def change(filename,version):
                with proj.transaction(write=True) as db:
                    memory_policy.change(db,lease,filename,version,0,True)
            n=len(f.api.calls)
            self.assertFalse(rank())
            f.call("auto_on")
            self.assertFalse(rank())
            change("",None)
            self.assertFalse(rank())
            self.assertEqual(len(f.api.calls),n)
            change(f.note["filename"],f.note["version"])
            self.assertEqual(rank(),[(f.note["filename"],f.note["version"])])
            self.assertEqual(f.call("status")["lastRecall"],dict(status="ok",count=1))
            f.api.reply=lambda *_:(503,{})
            self.assertEqual(rank(),[])
            self.assertEqual(f.call("status")["lastRecall"]["status"],"fallback")
            def revoke(path, payload):
                f.call("auto_off")
                return f.reply(path,payload)
            f.api.reply=revoke
            self.assertEqual(rank(),[])
            self.assertFalse(f.call("status")["autoRecall"])
