"""Incremental Official dispatch with a synthetic Codex protocol and no user profile."""
from contextlib import contextmanager
from copy import deepcopy
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
from unittest import TestCase
from unittest.mock import patch
import time
import os

from workbench import cc_official as api, provider_hub
from workbench.tests.test_official_context import Fixture, MODEL, VIEW, COMMAND, AUTH
from workbench.tests import test_cc_official as gateway

SCOPE="a"*64
ID="ccs-via-official--"+MODEL
Q="Calibration protocol "+("10 samples, 3 readings. "*50)+" Use units mV."


def msg(role, text):
    return dict(role=role,content=text)


class FakeClient(Fixture):
    def __init__(self, log):
        super().__init__(dict(VIEW))
        self.log=log
        self.awaiting_tool=False
        self.events=[]
        self.closed=False

    def call(self, method, params, deadline):
        if self.closed:
            raise OSError("closed")
        self.log.append((method,params))
        if method=="getAuthStatus":
            return {"authMethod":"chatgpt"}
        if method=="modelProvider/list":
            return {"defaultProviderId":"openai","data":[{"id":"openai","baseUrl":"http://127.0.0.1:3000/v1"}]}
        if method=="turn/start":
            for event,fields in self.events:
                yield_frame=dict(method=event,params=dict(threadId="temporary",turnId="turn",**fields))
                self.frames.append(yield_frame)
        return super().call(method,params,deadline)

    def notification(self, deadline):
        return self.frames.pop(0)


END=("turn/completed",dict(turn=dict(id="turn",status="completed")))
FINAL=("item/completed",dict(item=dict(type="agentMessage",phase="final_answer",id="ans",text="G17")))
COMMENT=("item/completed",dict(item=dict(type="agentMessage",phase="commentary",id="note",text="working")))


class SessionIsolation(TestCase):
    def test_offline_gateway_reuses_one_ephemeral_subprocess_across_requests(self):
        from workbench import models, request_scope, wire
        from workbench.project import Project
        from sciauto.messages import Round
        fixture=gateway.Official()
        self.addCleanup(fixture.doCleanups)
        fixture.setUp()
        model,=fixture.choices()
        self.enterContext(patch.object(api,"_session_stamp",return_value="fixture"))
        project=Project.create(self.root/"Demo")
        self.addCleanup(project.close)
        lease=project.enter()
        seen=[]
        framed=wire.framed
        def observe(*args,**kw):
            for part in framed(*args,**kw):
                seen.append(part)
                yield part
        self.enterContext(patch.object(wire,"framed",observe))
        hist=[]
        for i,text in enumerate((Q,"What are the units?")):
            hist.append(msg("user",text))
            with request_scope.scope(project,lease,"chat",str(i)*32,model,official_mode="quick",official_prompt=text):
                with models.Manager().connect(fixture.endpoint) as owner:
                    body=models.message_body(model,hist)
                    why,blocks=wire.streaming(owner,body,model,lambda write:write(),Round(),lambda *_:None,lambda:None)
                    self.assertEqual(why,"end_turn")
                    hist.append(msg("assistant",blocks))
        self.assertIn(b"sciautoContinuation",b"".join(seen))
        log=fixture.calls()
        self.assertEqual(sum(r["method"]=="thread/start" for r in log),1)
        self.assertEqual([r["params"]["input"][0]["text"] for r in log if r["method"]=="turn/start"],
                         [Q,"What are the units?"])

    def setUp(self):
        self.root=Path(self.enterContext(TemporaryDirectory()))
        self.auth=self.root/"auth.json"
        self.auth.write_text("synthetic")
        self.cmd=self.root/"test.exe"
        self.cmd.write_bytes(b"demo")
        self.conn=SimpleNamespace(binding="local",stack_revision="one")
        self.enterContext(patch.object(api,"_codex_home",return_value=self.root))
        self.enterContext(patch.object(api,"runtime",return_value=([str(self.cmd)],{},AUTH)))
        self.enterContext(patch.dict(os.environ,SCIAUTO_OFFICIAL_CONTEXT="auto",SCIAUTO_OFFICIAL_CONTINUATION="1"))

    def stamp(self):
        return api._session_stamp(self.conn)

    def test_identity_changes_without_opening_login_or_global_rules(self):
        with patch.object(Path,"open",side_effect=AssertionError("metadata only")):
            old=self.stamp()
            self.assertTrue(old)
            self.assertEqual(old,self.stamp())
        for path in (self.auth,self.root/"AGENTS.md",self.root/"AGENTS.override.md",self.cmd):
            path.write_text("synthetic replacement")
            new=self.stamp()
            self.assertNotEqual(old,new)
            self.assertNotIn("synthetic",str(new))
            old=new
        self.conn.stack_revision="two"
        self.assertNotEqual(old,self.stamp())
        self.auth.rename(self.root/"retired")
        self.assertIsNone(self.stamp())

    def test_disabled_or_standard_never_checks_identity(self):
        for changes in (dict(SCIAUTO_OFFICIAL_CONTEXT="standard"),dict(SCIAUTO_OFFICIAL_CONTINUATION="0")):
            with patch.dict(os.environ,changes),patch.object(Path,"stat",side_effect=AssertionError):
                self.assertIsNone(self.stamp())


class Continuation(TestCase):
    def setUp(self):
        from workbench import official_session
        self.pool=official_session.Pool()
        self.addCleanup(self.pool.close)
        self.calls=[]
        self.clients=[]
        self.events=[FINAL,END]
        self.conn=SimpleNamespace(base_url="http://127.0.0.1:3000",binding="synthetic",stack_revision="a")
        self.route=SimpleNamespace(upstream=MODEL,connection=self.conn,row=dict(id=ID))
        self.marker=self.enterContext(patch.object(api,"_session_stamp",return_value=("unchanged",)))
        self.enterContext(patch.object(api,"runtime",return_value=(COMMAND,{},AUTH)))
        self.enterContext(patch.object(api,"_still_current",return_value=True))
        self.enterContext(patch.object(api.codex_stdio,"session",self.session))
        self.enterContext(patch("workbench.official_context.choose",side_effect=lambda stack,client,*a:client))
        self.enterContext(patch("workbench.telemetry.record_dispatch"))
        self.enterContext(patch.dict("os.environ",SCIAUTO_OFFICIAL_CONTEXT="auto"))

    @contextmanager
    def session(self,*args):
        client=FakeClient(self.calls)
        client.events=self.events
        client.frames=[]
        self.clients.append(client)
        try:
            yield client
        finally:
            client.closed=True

    def send(self,n=1,scope=SCOPE,*,messages=None,**kw):
        if messages is None:
            messages=[msg("user",Q)]
            for j in range(1,n):
                messages += [msg("assistant","G17"),msg("user",f"check {j}")]
        body=dict(model=ID,messages=messages,sciautoContinuation=dict(scope=scope,order=n))
        body.update(kw)
        raw=deepcopy(body)
        frames=[]
        api.stream(self.route,body,provider_hub._ModelReply(ID,frames.append),lambda:False,pool=self.pool)
        self.assertEqual(body,raw)
        self.assertNotIn(SCOPE,str(self.calls))
        self.assertIn(b"G17",b"".join(frames))
        return b"".join(frames)

    def texts(self):
        return [v["input"][0]["text"] for k,v in self.calls if k=="turn/start"]

    def test_exact_followup_only_sends_current_input_and_closes_on_shutdown(self):
        self.send()
        self.assertIn(b"sciautoContinuation",self.send(2))
        self.send(3)
        self.assertEqual(self.texts(),[Q,"check 1","check 2"])
        self.assertEqual(sum(k=="thread/start" for k,_ in self.calls),1)
        self.pool.close()
        self.assertTrue(all(c.closed for c in self.clients))

    def test_edits_replay_tool_menu_settings_and_identity_do_not_match(self):
        for i,kwargs in enumerate([
            {"messages":[msg("user",Q),msg("assistant","G18"),msg("user","check")]},
            {"messages":[msg("user",Q+"!"),msg("assistant","G17"),msg("user","check")]},
            {"system":"Different rules"}, {"sciautoFinalOnly":True},
            {"tools":[dict(name="test",description="probe",input_schema=dict(type="object"))]},
            {"sciautoContinuation":dict(scope="d"*64,order=2)},
            {"sciautoContinuation":dict(scope=SCOPE,order=1)},
            {"sciautoContinuation":dict(scope=SCOPE,order=3)},
        ]):
            with self.subTest(i=i):
                self.send()
                self.assertNotIn(b"sciautoContinuation",self.send(2,**kwargs))
                self.assertIn("Earlier messages",self.texts()[-1])

    def test_no_stale_or_changed_identity_or_disabled_session(self):
        self.send()
        self.marker.return_value=("new",)
        self.send(2)
        self.assertIn("Earlier messages",self.texts()[-1])
        self.assertTrue(self.clients[0].closed)
        self.marker.return_value=None
        self.send(3)
        self.assertIn("Earlier messages",self.texts()[-1])

    def test_expiry_and_stopped_client_prevent_delta(self):
        self.send()
        with patch("workbench.official_session.time.monotonic",return_value=time.monotonic()+1000):
            self.send(2)
        self.assertIn("Earlier messages",self.texts()[-1])
        for c in self.clients:c.closed=True
        self.send(3)
        self.assertIn("Earlier messages",self.texts()[-1])

    def test_commentary_compaction_or_tool_history_never_reused(self):
        for event in [COMMENT,("thread/compacted",{}),("item/completed",dict(item=dict(type="contextCompaction")))]:
            self.events=[event,FINAL,END]
            self.send(sciautoFinalOnly=True)
            self.assertNotIn(SCOPE,self.pool.idle)
            self.events=[FINAL,END]
            self.send(2,sciautoFinalOnly=True)
            self.assertIn("Earlier messages",self.texts()[-1])

    def test_failure_after_dispatch_does_not_trigger_replay(self):
        self.send()
        self.events[:]=[("turn/completed",dict(turn=dict(id="turn",status="failed")))]
        with self.assertRaises(ValueError):
            self.send(2)
        self.assertEqual(self.texts(),[Q,"check 1"])
        self.assertTrue(all(c.closed for c in self.clients))

    def test_unknown_metadata_missing_ticket_and_other_roles_never_reuse(self):
        for t in [None,{},dict(scope="path",order=1),dict(scope=SCOPE,order=True)]:
            self.send(sciautoContinuation=t)
            self.send(2)
            self.assertIn("Earlier messages",self.texts()[-1])

    def test_pair_domains_are_not_interchangeable(self):
        from workbench import host_pair
        from sciauto.catalog import PublishedModel
        model=PublishedModel(ID,"Official",route_sha256="8"*64)
        def scoped(grant):
            body={"model":ID,"sciautoContinuation":{"scope":SCOPE,"order":3}}
            host_pair._isolate_continuation(body,model,grant)
            return body["sciautoContinuation"]
        one=scoped(b"pair-one")
        self.assertNotEqual(one["scope"],SCOPE)
        self.assertNotEqual(one,scoped(b"pair-two"))
        self.assertEqual(one,scoped(b"pair-one"))
        self.assertEqual(one["order"],3)

    def test_busy_slot_cannot_be_claimed_and_idle_limit_closes_oldest(self):
        from workbench import official_session as sessions
        self.send()
        request=self.pool.idle[SCOPE].expected
        with self.pool.borrow(request) as (item,save):
            self.assertIsNotNone(item)
            with self.pool.borrow(request) as competing:
                self.assertEqual(competing,(None,None))
        self.assertTrue(self.clients[0].closed)
        for i in range(sessions.MAX_IDLE+1):
            self.send(scope=str(i)*64)
        self.assertEqual(len(self.pool.idle),sessions.MAX_IDLE)
        self.assertTrue(self.clients[1].closed)
