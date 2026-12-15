"""Only synthetic identities, proxy endpoints, models and Codex turns."""
from contextlib import closing
import json
import os
import sqlite3
import sys
from unittest.mock import patch

from workbench import cc_routes, cc_switch_client as cc
from workbench.tests.test_cc_published_channels import AggregationFixture


class Official(AggregationFixture):
    def setUp(self):
        super().setUp()
        self.apps = {"codex":{"mode":"proxy", "proxy_route":"primary",
                              "stack":{"enabled":True, "members":[]}}}
        self.save()
        self.proxy.catalogues["codex"] = {"models":[]}
        with closing(sqlite3.connect(self.home/"cc-switch.db")) as db, db:
            db.execute("CREATE TABLE providers (id,app_type,category)")
            db.execute("INSERT INTO providers VALUES ('primary','codex','official')")
        self.conn = cc.resolve_cc_switch_connection(cc_home=self.home)
        self.url = self.conn.base_url+"/v1"
        self.log = self.home/"rpc.log"
        self.client = self.home/"client.py"
        self.client.write_text(FAKE, encoding="utf8")
        self.environ = dict(os.environ, LOG=str(self.log), URL=self.url)
        self.launch = self.enterContext(patch("workbench.cc_official.runtime", side_effect=self.runtime))

    def runtime(self, conn):
        return [sys.executable,"-I","-B",str(self.client)],self.environ.copy(),None

    def calls(self):
        return [json.loads(line) for line in self.log.read_text(encoding="utf8").splitlines()]

    def test_default_without_members_streams_through_gateway(self):
        state = self.hub.gateway_status()
        self.assertEqual(state["localProxyStatus"], "ready")
        self.assertEqual(state["localProxyChannels"][0]["official"], {"status":"ready","count":1})
        self.assertNotIn("fake-secret",str(state))
        model, = self.choices()
        self.assertEqual(model.id, "ccs-via-official--gpt-demo")
        self.assertIn("ChatGPT Official",model.display_name)
        from sciauto import messages
        from workbench import models,wire
        chunks = []
        receipt = messages.Round()
        with models.Manager().connect(self.endpoint) as owner:
            reason,_ = wire.streaming(owner,models.message_body(model,[{"role":"user","content":"hello"}]),
                model,lambda w:w(),receipt,lambda i,t:chunks.append(t),lambda:None,usage={})
        self.assertEqual((reason,chunks),("end_turn",["suc","cess"]))
        self.assertEqual(receipt.usage, dict(input_tokens=31, output_tokens=8, cache_read_input_tokens=17, estimated=False))
        calls = self.calls()
        self.assertFalse(self.proxy.sent)
        self.assertFalse(any(c["params"].get("includeToken") for c in calls))
        thread, = [c["params"] for c in calls if c["method"]=="thread/start"]
        self.assertEqual(thread["environments"],[])
        self.assertTrue(thread["ephemeral"])
        self.assertFalse(thread["allowProviderModelFallback"])
        turn, = [c["params"] for c in calls if c["method"]=="turn/start"]
        self.assertEqual(turn["input"][0]["text"],"hello")
        self.assertNotIn("max_output_tokens", turn)

    def test_wrong_route_and_no_login_do_not_admit_cache(self):
        for mode,status in (("wrong","route_mismatch"),("logout","login_required"),("empty","no_models")):
            with self.subTest(mode=mode):
                self.environ["MODE"] = mode
                state = self.hub.gateway_status()
                self.assertEqual(state["localProxyChannels"][0]["official"]["status"],status)
                self.assertEqual(state["localProxyModels"],[])
        self.assertNotIn("turn/start",str(self.calls()))

    def test_dual_directory_separates_stack_and_default(self):
        self.proxy.catalogues["codex"] = {"models":[{"slug":"ccs-tenant/lab"}, {"slug":"gpt-demo"}]}
        self.assertEqual({m.id for m in self.choices()},
            {"ccs-via-official--gpt-demo","ccs-via-responses--ccs-tenant/lab"})
        self.send(next(m for m in self.choices() if "ccs-tenant" in m.id))
        self.assertEqual(self.proxy.sent[0][1]["model"],"ccs-tenant/lab")

    def test_no_start_outside_aggregate_or_after_provider_change(self):
        self.apps["codex"]["mode"]="direct"
        self.save()
        self.assertFalse(self.choices())
        self.apps["codex"].update(mode="proxy",proxy_route="other")
        self.save()
        self.assertFalse(self.choices())
        self.launch.assert_not_called()

    def test_changed_route_cannot_run_even_after_selection(self):
        route, = cc_routes.discover(self.conn).routes.values()
        self.environ["MODE"] = "wrong"
        from workbench import cc_official
        with self.assertRaises(ValueError):
            cc_official.stream(route,{"messages":[{"role":"user","content":"x"}]},None,lambda:False)
        self.assertNotIn("turn/start",str(self.calls()))

    def test_only_codex_home_instructions_and_read_only_thread_allowed(self):
        from workbench import cc_official as official
        with patch.dict(os.environ,CODEX_HOME=str(self.home)):
            status = {"thread":{"ephemeral":True},"approvalPolicy":"never",
                      "sandbox":{"type":"readOnly"},"instructionSources":[str(self.home/"AGENTS.md")]}
            self.assertTrue(official.isolated(status))
            self.assertFalse(official.isolated(dict(status, instructionSources=[str(self.home/"project"/"AGENTS.md")])))
            self.assertFalse(official.isolated(dict(status, sandbox={"type":"dangerFullAccess"})))
            self.assertFalse(official.isolated(dict(status, thread={"ephemeral":False})))

    def run_stream(self, mode):
        from workbench import cc_official, provider_hub
        route, = cc_routes.discover(self.conn).routes.values()
        self.environ["MODE"] = mode
        chunks = []
        reply = provider_hub._ModelReply(route.row["id"], chunks.append)
        cc_official.stream(route,{"messages":[{"role":"user","content":"x"}]},reply,lambda:False)
        frames = [json.loads(c.split(b"data: ")[1]) for c in chunks if b"content_block_delta" in c]
        return "".join(frame["delta"]["text"] for frame in frames)

    def test_early_delta_and_completed_tail_across_items(self):
        self.assertEqual(self.run_stream("early"), "working\n\nsuccess")

    def test_delayed_output_keeps_paired_stream_alive_without_polluting_answer(self):
        from workbench import cc_official, provider_hub
        route, = cc_routes.discover(self.conn).routes.values()
        self.environ["MODE"] = "early"
        chunks = []
        reply = provider_hub._ModelReply(route.row["id"], chunks.append)
        with patch.object(cc_official, "_PING_SECONDS", 0, create=True):
            cc_official.stream(route, {"messages":[{"role":"user","content":"x"}], "sciautoFinalOnly":True}, reply, lambda:False)
        self.assertTrue(any(c.startswith(b"event: ping\r\n") for c in chunks))
        self.assertIn(b"success", b"".join(chunks))
        self.assertNotIn(b"working", b"".join(chunks))

    def test_never_commit_commentary_or_rerouted_reply(self):
        for mode in ("commentary","rerouted","approval"):
            with self.subTest(mode=mode), self.assertRaises(ValueError):
                self.run_stream(mode)

    def test_reject_provider_override_and_foreign_model_catalog(self):
        from workbench import cc_official as official
        with patch.dict(os.environ,OPENAI_BASE_URL=""):
            for change in ({"profile":"other"}, {"openai_base_url":"https://example.invalid/v1"},
                           {"model_providers":{"openai":{"model_catalog_url":"https://example.invalid"}}}):
                with self.subTest(change=change), self.assertRaises(ValueError):
                    official._check_provider({"openai_base_url":self.url,**change}, self.conn)
            official._check_provider({"openai_base_url":self.url}, self.conn)

    def test_text_history_retained_and_attachments_never_silently_removed(self):
        from workbench.official_inputs import turn_input
        history = [{"role":"user","content":"first"},{"role":"assistant","content":"answer"},
                   {"role":"user","content":[{"type":"text","text":"second"}]}]
        text = turn_input({"messages":history})[0]["text"]
        self.assertLess(text.index("first"),text.index("answer"))
        self.assertLess(text.index("answer"),text.index("second"))
        history[-1]["content"].append({"type":"image","source":{}})
        with self.assertRaises(ValueError):
            turn_input({"messages":history})


FAKE = r'''
import json,sys,os
mode=os.environ.get("MODE","")
def emit(**obj):
    print(json.dumps(obj),flush=True)
for line in sys.stdin:
    obj=json.loads(line)
    if "id" not in obj:continue
    with open(os.environ["LOG"],"a",encoding="utf8") as f:f.write(line)
    m=obj["method"]
    payload={}
    if m=="getAuthStatus":payload={"authMethod":"apiKey" if mode=="logout" else "chatgpt"}
    if m=="modelProvider/list":
        payload={"defaultProviderId":"openai","data":[{"id":"openai","baseUrl":"https://example.invalid" if mode=="wrong" else os.environ["URL"]}]}
    if m=="model/list":
        data=[{"model":"gpt-demo","displayName":"Demo","hidden":False,"description":"fake-secret"},
              {"model":"hidden","hidden":True},{"model":"ccs-tenant/lab","hidden":False}]
        payload={"data":[] if mode=="empty" else data,"nextCursor":None}
    if m=="thread/start":payload={"thread":{"id":"T","ephemeral":True},"model":"gpt-demo","modelProvider":"openai",
        "approvalPolicy":"never","sandbox":{"type":"readOnly"},"instructionSources":[]}
    if m=="turn/start":payload={"turn":{"id":"V"}}
    if m=="turn/start" and mode=="early":
        emit(method="item/agentMessage/delta",params={"threadId":"T","turnId":"V","itemId":"J","delta":"work"})
    emit(id=obj["id"],result=payload)
    if m=="turn/start":
        if mode=="approval":emit(method="item/commandExecution/requestApproval",id=339,params={})
        if mode=="rerouted":emit(method="model/rerouted",params={})
        if mode in ("early","commentary"):
            emit(method="item/completed",params={"threadId":"T","turnId":"V","item":{
                "type":"agentMessage","id":"J","phase":"commentary","text":"working"}})
        if mode=="commentary":
            emit(method="turn/completed",params={"threadId":"T","turn":{"id":"V","status":"completed"}})
            continue
        for s in ["suc","cess"]:
            emit(method="item/agentMessage/delta",params={"threadId":"T","turnId":"V","itemId":"K","delta":s})
        emit(method="thread/tokenUsage/updated", params={"threadId":"T","turnId":"V",
             "tokenUsage":{"last":{"inputTokens":31,"outputTokens":8,"cachedInputTokens":17,"reasoningOutputTokens":6}}})
        if mode=="early":
            emit(method="item/completed",params={"threadId":"T","turnId":"V","item":{
                "type":"agentMessage","id":"K","phase":"final_answer","text":"success"}})
        emit(method="turn/completed",params={"threadId":"T","turn":{"id":"V","status":"completed"}})
'''
