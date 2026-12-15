"""Opt in to an individual static API account. No local user profile is opened."""
import json
import os
import sqlite3
import tempfile
import unittest
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
from http.server import ThreadingHTTPServer
from pathlib import Path
from threading import Barrier, Event, Thread
from unittest.mock import patch

from sciauto import messages
from sciauto.contracts import DomainError
from workbench import models, wire
from workbench.provider_hub import ProviderHub
from workbench.tests.test_cc_published_channels import LocalSwitch


class DirectSwitch(LocalSwitch):
    def do_POST(self):
        if self.server.wait_for_both:
            self.server.wait_for_both.wait(5)
        if self.path=="/v1beta/openai/chat/completions":
            data=json.loads(self.rfile.read(int(self.headers["content-length"])))
            self.server.sent.append((self.path,data,self.headers))
            return self.reply({"model":data["model"],"choices":[{"message":{"content":"success"},"finish_reason":"stop"}]})
        super().do_POST()


class LinkedAccounts(unittest.TestCase):
    def setUp(self):
        self.home = Path(self.enterContext(tempfile.TemporaryDirectory())).resolve()
        self.enterContext(patch.dict(os.environ, SCIAUTO_CC_SWITCH_HOME=str(self.home),
            SCIAUTO_CC_SWITCH_URL="", SCIAUTO_CC_SWITCH_KEY="", SCIAUTO_CONTAINER_MODE="0"))
        self.hub = ProviderHub(cc_home=self.home, credentials_dir=self.home/"empty")
        self.proxy = self.enterContext(ThreadingHTTPServer(("127.0.0.1",0), DirectSwitch))
        self.proxy.wait_for_both = None
        self.proxy.reads, self.proxy.sent, self.proxy.offline = [], [], set()
        self.proxy.catalogues = {"codex":{"data":[{"id":"shared"}]}}
        Thread(target=self.proxy.serve_forever,args=(.02,),daemon=True).start()
        self.addCleanup(self.proxy.shutdown)
        self.url = f"http://127.0.0.1:{self.proxy.server_port}/v1"
        self.path = self.home/"cc-switch.db"
        with closing(sqlite3.connect(self.path)) as db, db:
            db.execute("CREATE TABLE providers(id, app_type, name, category, settings_config, meta)")
        (self.home/"live-state.json").write_text('{"apps":{"codex":{"mode":"direct"}}}')
        self.add("codex","first",self.codex())
        self.add("opencode","second",{"options":{"baseURL":self.url,"apiKey":"fixture-B"},"models":{"shared":{}}})
        self.add("codex","private",{"auth":{"tokens":{"access_token":"private-token"}},"config":'model="private"'},
                 category="official")
        srv, self.endpoint = models.start_gateway(provider_hub=self.hub)
        self.addCleanup(srv.server_close)
        self.addCleanup(srv.shutdown)

    def codex(self, key="fixture-A"):
        return {"auth":{"OPENAI_API_KEY":key},
                "config":f'model_provider="lab"\nmodel="shared"\n[model_providers.lab]\nbase_url="{self.url}"\nwire_api="responses"'}

    def add(self, app, name, config, meta=None, category="custom"):
        with closing(sqlite3.connect(self.path)) as db, db:
            db.execute("INSERT INTO providers VALUES (?,?,?,?,?,?)",
                       ("internal-"+name,app,name,category,json.dumps(config),json.dumps(meta or {})))

    def edit(self, name, config):
        with closing(sqlite3.connect(self.path)) as db, db:
            db.execute("UPDATE providers SET settings_config=? WHERE name=?",(json.dumps(config),name))

    def options(self):
        return {r["name"]:r for r in self.hub.cc_accounts("list",{})["accounts"]}

    def attach(self, row, **kwargs):
        return self.hub.cc_accounts("attach",dict(ref=row["ref"], confirmed=True, models=row["models"], **kwargs))["linked"]

    def invoke(self, model):
        with models.Manager().connect(self.endpoint) as owner:
            body = models.message_body(model,[{"role":"user","content":"synthetic"}])
            reason, blocks = wire.streaming(owner,body,model,lambda write:write(),messages.Round(),
                                             lambda *a:None,lambda:None,usage={})
            return reason, "".join(b.get("text","") for b in blocks)

    def test_direct_accounts_share_slug_but_send_concurrently_to_correct_protocol_and_key(self):
        before = self.path.read_bytes()
        options = self.options()
        self.assertEqual(set(options),{"first","second"})
        self.assertEqual([options[x]["models"] for x in ("first","second")],[["shared"],["shared"]])
        self.assertFalse(self.hub.catalog_rows())
        self.assertEqual(self.proxy.reads,[])
        with self.assertRaises(DomainError):
            self.hub.cc_accounts("attach",{"ref":options["first"]["ref"]})
        for row in options.values():
            self.attach(row)
        self.assertEqual(self.proxy.sent,[])
        items = models.Manager().catalogue(self.endpoint).items
        self.assertEqual(len({m.id for m in items}),2)
        self.proxy.wait_for_both = Barrier(2)
        with ThreadPoolExecutor(max_workers=2) as pool:
            self.assertEqual(list(pool.map(self.invoke,items)),[("end_turn","success")]*2)
        self.assertEqual({(path,body["model"],head.get("Authorization")) for path,body,head in self.proxy.sent},
                         {("/v1/responses","shared","Bearer fixture-A"),("/v1/chat/completions","shared","Bearer fixture-B")})
        self.assertEqual(self.path.read_bytes(),before)
        self.assertFalse(self.hub.providers_file.exists())
        self.assertEqual(ProviderHub(cc_home=self.home,credentials_dir=self.home/"empty").catalog_rows(),[])
        public=json.dumps([options,self.hub.cc_accounts("list",{}),self.hub.status(),self.hub.catalog_rows()])
        for token in ["fixture-","private-token","internal-","OPENAI_API_KEY"]:
            self.assertNotIn(token,public)

    def test_changed_account_rejected_and_revocation_reaches_real_gateway(self):
        item = self.options()["first"]
        linked, = self.attach(item)
        model, = models.Manager().catalogue(self.endpoint).items
        self.edit("first",self.codex("fixture-C"))
        with self.assertRaises((ValueError,RuntimeError,OSError,DomainError)):
            self.invoke(model)
        self.assertFalse(self.proxy.sent)
        self.hub.cc_accounts("revoke",{"id":linked["id"]})
        self.assertFalse(self.hub.catalog_rows())
        self.edit("first",self.codex())
        with self.assertRaises((ValueError,RuntimeError,OSError,DomainError)):
            self.invoke(model)
        self.assertFalse(self.proxy.sent)

    def test_manual_model_or_authorized_catalogue_only_and_no_arbitrary_endpoint(self):
        self.edit("second",{"options":{"baseURL":self.url,"apiKey":"fixture-B"}})
        row = self.options()["second"]
        self.assertEqual(row["models"],[])
        with self.assertRaises(DomainError):
            self.attach(row,baseUrl="https://untrusted.invalid")
        self.assertEqual(self.proxy.reads,[])
        self.attach(row)
        self.assertEqual(len(self.proxy.reads),1)
        self.assertEqual(self.proxy.reads[0][2]["Authorization"],"Bearer fixture-B")
        self.assertFalse(self.proxy.sent)
        self.assertEqual(self.invoke(models.Manager().catalogue(self.endpoint).items[0]),("end_turn","success"))
        changed=self.options()["first"]
        self.url += "/changed"
        self.edit("first",self.codex())
        with self.assertRaises(DomainError):
            self.attach(changed)

    def test_managed_and_unsafe_records_are_excluded_and_static_formats_are_matched(self):
        self.add("claude","native",{"env":{"ANTHROPIC_BASE_URL":self.url,"ANTHROPIC_API_KEY":"fixture-D","ANTHROPIC_MODEL":"haiku"}})
        self.add("gemini","google",{"env":{"GEMINI_MODEL":"gemini-test","GEMINI_API_KEY":"fixture-E"}})
        for i, url in enumerate(["http://host.invalid","https://example.com?secret=x","https://a:b@example.com"]):
            self.add("hermes",str(i),{"base_url":url,"api_key":"fixture-unsafe"})
        self.add("claude","login",{"env":{"ANTHROPIC_BASE_URL":self.url,"ANTHROPIC_API_KEY":"fixture-login"}},
                 {"authBinding":{"source":"managed_account"}})
        self.add("codex","managed",self.codex(),{"providerType":"github_copilot"})
        self.add("codex","login2",{"auth":{"OPENAI_API_KEY":"PROXY_MANAGED"},"config":self.codex()["config"]})
        options=self.options()
        self.assertEqual(set(options),{"first","second","native","google"})
        self.assertEqual(options["native"]["protocol"],"anthropic_compatible")
        self.assertEqual(options["google"]["protocol"],"gemini")
        self.assertEqual(self.proxy.reads,[])

    def test_provider_config_and_native_model_lists_reach_appropriate_wire(self):
        self.add("claude","Claude",{"env":{"ANTHROPIC_BASE_URL":self.url,"ANTHROPIC_AUTH_TOKEN":"fixture-claude"}},
                 {"authBinding":{"source":"provider_config"},"stackModels":[{"model":"sample"}]})
        self.add("gemini","Gemini",{"env":{"GOOGLE_GEMINI_BASE_URL":self.url[:-3]+"/gemini",
                 "GEMINI_MODEL":"sample","GEMINI_API_KEY":"fixture-gemini"}})
        self.add("claude","Mapped",{"env":{"ANTHROPIC_BASE_URL":self.url,"ANTHROPIC_API_KEY":"fixture-mapped",
                 "ANTHROPIC_MODEL":"sample"}},{"apiFormat":"openai_chat"})
        self.add("opencode","SDK",{"npm":"@ai-sdk/anthropic","options":{"baseURL":self.url,"apiKey":"fixture-sdk"},
                                  "models":{"sample":{}}})
        options = self.options()
        for name in ("Claude","Gemini","Mapped","SDK"):
            self.assertEqual(options[name]["models"],["sample"])
            self.attach(options[name])
        for m in models.Manager().catalogue(self.endpoint).items:
            self.assertEqual(self.invoke(m),("end_turn","success"))
        self.assertEqual(len(self.proxy.sent),4)
        self.assertEqual({(path,h.get("Authorization") or h.get("x-goog-api-key") or h.get("x-api-key"))
                          for path,_,h in self.proxy.sent},
            {("/v1/messages","Bearer fixture-claude"),("/gemini/v1beta/models/sample:streamGenerateContent?alt=sse","fixture-gemini"),
             ("/v1/chat/completions","Bearer fixture-mapped"),("/v1/messages","fixture-sdk")})

    def test_codex_config_keeps_endpoint_with_token_limits_and_skips_ambiguous_auth(self):
        account=self.codex()
        account["config"]='model_auto_compact_token_limit=45000\n'+account["config"]
        self.edit("first",account)
        self.assertEqual(self.options()["first"]["baseUrl"],self.url)
        self.add("codex","OAuth",dict(account,auth={"access_token":"fake","OPENAI_API_KEY":"fake"}))
        self.add("claude","oauth",{"env":{"ANTHROPIC_AUTH_TOKEN":"sk-ant-oat01-ignore"}})
        self.add("codex","wrong",dict(account,config='model_provider="missing"'))
        self.assertEqual(set(self.options()),{"first","second"})

    def test_grok_static_key_only_and_no_environment_resolution(self):
        toml='[models]\ndefault="lab"\n[model.lab]\nmodel="sample"\nbase_url="'+self.url+'"\n'
        self.add("grokbuild","Grok",dict(config=toml+'api_key="fixture-grok"'))
        self.add("grokbuild","env",dict(config=toml+'env_key="SOME_OTHER_SECRET"'))
        opts=self.options()
        self.assertNotIn("env",opts)
        self.assertEqual(opts["Grok"]["models"],["sample"])
        self.assertNotIn("fixture",str(opts))
        self.attach(opts["Grok"])
        self.assertEqual(self.invoke(models.Manager().catalogue(self.endpoint).items[0]),("end_turn","success"))
        self.assertEqual(self.proxy.sent[0][2]["Authorization"],"Bearer fixture-grok")
        self.assertEqual(self.proxy.sent[0][0],"/v1/responses")

    def test_codex_never_replaces_a_nonstandard_endpoint_with_a_default(self):
        self.edit("first",{"base_url":self.url,"auth":{"OPENAI_API_KEY":"fixture-A"}})
        self.assertEqual(self.options()["first"]["baseUrl"],self.url)
        self.edit("first",{"auth":{"OPENAI_API_KEY":"fixture-A","tokens":None},"base_url":self.url})
        self.assertEqual(self.options()["first"]["baseUrl"],self.url)
        self.edit("first",dict(self.codex(),config='model_providers={openai={base_url="https://custom.invalid"}}'))
        self.assertNotIn("first",self.options())
        self.edit("first",dict(self.codex(),config='model="test"'))
        self.assertNotIn("first",self.options())
        self.add("claude","oauth",{"env":{"ANTHROPIC_AUTH_TOKEN":"ya29.example"}})
        self.assertNotIn("oauth",self.options())

    def test_claude_bearer_uses_matching_headers_for_catalogue_and_call(self):
        self.add("claude","bearer",{"env":{"ANTHROPIC_AUTH_TOKEN":"fixture-bearer","ANTHROPIC_BASE_URL":self.url}})
        self.proxy.catalogues["claude"]={"data":[{"id":"demo"}]}
        self.attach(self.options()["bearer"])
        model, = models.Manager().catalogue(self.endpoint).items
        self.assertEqual(self.invoke(model),("end_turn","success"))
        for headers in [self.proxy.reads[0][2],self.proxy.sent[0][2]]:
            self.assertEqual(headers["Authorization"],"Bearer fixture-bearer")
            self.assertNotIn("x-api-key",headers)

    def test_revocation_during_discovery_and_before_dispatch_cannot_restore_authority(self):
        started, release = Event(), Event()
        def slow(*a,**kw):
            started.set()
            release.wait(4)
            return "openai_compatible",[{"id":"shared"}]
        item=self.options()["second"]
        active, = self.attach(item)
        record, = self.hub._linked.records()
        with ThreadPoolExecutor(max_workers=1) as pool, patch("workbench.provider_hub._probe_listing",side_effect=slow):
            pending=pool.submit(self.attach,dict(item,models=[]))
            self.assertTrue(started.wait(2))
            self.hub.cc_accounts("revoke",{"id":active["id"]})
            release.set()
            with self.assertRaises(DomainError):
                pending.result(timeout=3)
        self.assertEqual(self.hub.catalog_rows(),[])
        self.attach(item)
        with self.assertRaises(DomainError):
            self.hub._linked.key(record)
        self.url+="/other"
        self.edit("second",{"options":{"baseURL":self.url,"apiKey":"fixture-B"}})
        with self.assertRaises(DomainError):
            self.hub._linked.key(self.hub._linked.records()[0])
        self.assertFalse(self.proxy.sent)

    def test_versionless_custom_api_paths_are_respected_on_probe_and_dispatch(self):
        base=self.url[:-3]+"/v1beta/openai"
        self.add("codebuddy","custom",{"url":base+"/chat/completions","apiKey":"fixture-custom"})
        self.attach(self.options()["custom"])
        self.assertEqual(self.proxy.reads[-1][1],"/v1beta/openai/models")
        model, = models.Manager().catalogue(self.endpoint).items
        self.assertEqual(self.invoke(model),("end_turn","success"))
        self.assertEqual(self.proxy.sent[-1][0],"/v1beta/openai/chat/completions")
