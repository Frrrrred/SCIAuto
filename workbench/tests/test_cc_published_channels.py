"""Exercise CC Switch discovery and execution across app protocols on a single local port."""
from contextlib import closing
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
import os
from pathlib import Path
import sqlite3
import tempfile
import time
from threading import Thread
import unittest
from unittest.mock import patch

from sciauto import messages, route_policy
from sciauto.contracts import DomainError
from workbench import models, wire
from workbench.provider_hub import ProviderHub


class LocalSwitch(BaseHTTPRequestHandler):
    def log_message(self, *_):
        pass

    def reply(self, data, status=200, media="application/json"):
        content = data if isinstance(data, bytes) else json.dumps(data).encode()
        self.send_response(status)
        self.send_header("Content-Type", media)
        self.send_header("Content-Length", str(len(content)))
        self.end_headers()
        self.wfile.write(content)

    def do_GET(self):
        app = "claude" if self.headers.get("anthropic-version") else "codex"
        if self.path.startswith("/claude-desktop/"):
            app = "claude-desktop"
        elif self.path.startswith("/gemini/"):
            app = "gemini"
        elif self.path.startswith("/agy/"):
            app = "agy"
        self.server.reads.append((app, self.path, self.headers))
        if app == "agy" and self.path.startswith("/agy/v1/"):
            return self.reply(self.server.catalogues.get("agy-chat", {"data":[]}))
        if app in getattr(self.server, "no_listing", ()):
            return self.reply({}, 404)
        if app in self.server.offline:
            self.reply({"error": "private-auth-value"}, 401)
        else:
            self.reply(self.server.catalogues[app])

    def do_POST(self):
        data = json.loads(self.rfile.read(int(self.headers["content-length"])))
        self.server.sent.append((self.path, data, self.headers))
        if getattr(self.server,"reject",False):
            return self.reply({"error":"private-auth-value"}, 429)
        if self.path in ("/v1/responses", "/grokbuild/v1/responses"):
            doc = {"status": "completed", "model": data["model"], "output": [
                {"type":"message", "content":[{"type":"output_text","text":"success"}]}]}
            self.reply(doc)
        elif self.path in ("/v1/chat/completions", "/agy/v1/chat/completions"):
            self.reply({"model": getattr(self.server, "returned", data["model"]),
                        "choices": [{"message":{"content":"success"}, "finish_reason":"stop"}]})
        elif self.path.startswith(("/gemini/", "/agy/")):
            self.reply({"candidates":[{"content":{"parts":[{"text":"success"}]},"finishReason":"STOP"}]})
        else:
            events = [
                ("message_start", dict(message={"model":data["model"],"role":"assistant","content":[],"id":"msg_456"})),
                ("content_block_start",dict(index=0,content_block={"type":"text","text":""})),
                ("content_block_delta",dict(index=0,delta={"type":"text_delta","text":"success"})),
                ("content_block_stop",dict(index=0)),
                ("message_delta",dict(delta={"stop_reason":"end_turn"})),
                ("message_stop",{}),
            ]
            raw = "".join(f"event: {k}\ndata: {json.dumps(dict(type=k, **v))}\n\n" for k,v in events)
            self.reply(raw.encode(), media="text/event-stream")


class ManualValidation(unittest.TestCase):
    def test_boundaries_and_invalid_protocols(self):
        from workbench.cc_profiles import manual_entries
        def item(name):
            return {"profile":"claude","id":name,"protocol":"messages"}
        batch = [item(str(n)) for n in range(63)] + [item("m"*384)]
        self.assertEqual(manual_entries(batch), batch)
        for bad in ("", "m"*385, None, "bad id", "two\nlines", "hub-direct--q", "ccs-via-chat--q"):
            with self.subTest(bad=bad), self.assertRaises(DomainError):
                manual_entries([item(bad)])
        for bad in (None, [None], batch+[item("extra")], [item("dupe")]*2,
                    [dict(item("lab"), protocol="chat")],[dict(item("lab"), profile=[])],
                    [dict(item("bad/path"), profile="gemini", protocol="gemini")]):
            with self.assertRaises(DomainError):
                manual_entries(bad)
        with self.assertRaises(DomainError):
            manual_entries([item("lab-secret")],"secret")
        hidden = "ccs-claude-a6api--private"
        with patch.object(route_policy, "_ADMITTED_CCSWITCH_MODELS", {hidden}), self.assertRaises(DomainError):
            manual_entries([item(hidden)])

    def test_genai_canonical_ids_are_stable_after_save(self):
        from workbench.cc_profiles import manual_entries
        raw = [{"profile":"agy","id":"try@effort-high","protocol":"gemini"}]
        saved = manual_entries(raw)
        self.assertEqual(saved[0]["id"],"models/try@effort-high")
        self.assertEqual(manual_entries(saved),saved)
        with self.assertRaises(DomainError):
            manual_entries([dict(raw[0],id="a"*384)])


class PublishedChannels(unittest.TestCase):
    def setUp(self):
        root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.home = root / "profiles"
        self.home.mkdir()
        self.enterContext(patch.dict(os.environ, SCIAUTO_CC_SWITCH_HOME=str(self.home),
            SCIAUTO_CC_SWITCH_URL="", SCIAUTO_CC_SWITCH_KEY="", SCIAUTO_CONTAINER_MODE="0"))
        self.enterContext(patch.object(route_policy, "_ADMITTED_CCSWITCH_MODELS", set()))
        self.hub = ProviderHub(cc_home=self.home, credentials_dir=root/"creds")
        srv = self.proxy = ThreadingHTTPServer(("127.0.0.1",0),LocalSwitch)
        self.addCleanup(srv.server_close)
        self.addCleanup(srv.shutdown)
        Thread(target=srv.serve_forever,args=(0.03,),daemon=True).start()
        srv.reads, srv.sent, srv.offline = [], [], set()
        srv.catalogues = {
            "claude": {"data":[{"type":"model","id":"Lab-A/next:free","display_name":"Orbit"}]},
            "claude-desktop": {"data":[{"type":"model","id":"Lab-A/next:free","display_name":"Orbit"}]},
            "codex": {"models":[{"slug":"ccs-orbit/Lab-B/next:free","display_name":"Orbit","context_window":65536}]},
            "gemini": {"models":[{"name":"models/custom-lab","displayName":"Custom",
                        "supportedGenerationMethods":["generateContent"]},
                       {"name":"models/embedding","supportedGenerationMethods":["embedContent"]}]},
        }
        self.apps = {app:{"mode":"proxy","contract":{"key":"local-auth-"+app}} for app in srv.catalogues}
        self.save()
        with closing(sqlite3.connect(self.home/"cc-switch.db")) as db, db:
            db.execute("CREATE TABLE proxy_config(app_type,enabled,listen_address,listen_port)")
            db.executemany("INSERT INTO proxy_config VALUES (?,1,'127.0.0.1',?)",
                           [(app,srv.server_port) for app in self.apps])
        gateway, self.endpoint = models.start_gateway(provider_hub=self.hub)
        self.endpoint_server = gateway
        self.addCleanup(gateway.server_close)
        self.addCleanup(gateway.shutdown)

    def save(self):
        (self.home/"live-state.json").write_text(json.dumps({"apps":self.apps}),encoding="utf8")

    def choices(self):
        return models.Manager().catalogue(self.endpoint).items

    def send(self, model):
        chunks = []
        with models.Manager().connect(self.endpoint) as owner:
            reason, _ = wire.streaming(owner, models.message_body(model,[{"role":"user","content":"local demo"}]),
                model, lambda w:w(), messages.Round(), lambda i,t:chunks.append(t), lambda:None, usage={})
        self.assertEqual((reason, "".join(chunks)), ("end_turn","success"))
        return self.proxy.sent[-1]

    def test_independent_responses_provider_with_all_apps_direct_reaches_only_selected_account(self):
        for cfg in self.apps.values():
            cfg["mode"] = "direct"
        self.save()
        live = (self.home / "live-state.json").read_bytes()
        self.assertEqual(self.hub.gateway_status()["localProxyStatus"], "direct")
        self.assertEqual(self.proxy.reads, [])
        self.proxy.catalogues["codex"] = {"models":[
            {"slug":"solo", "wire_api":"responses"},
            {"slug":"private", "visibility":"hide"},
            {"slug":"chat-only", "wire_api":"chat"},
        ]}
        base = f"http://127.0.0.1:{self.proxy.server_port}/v1"
        for account in ("first","second"):
            fields = dict(protocol="openai_responses", id=account, name=account,
                          baseUrl=base, apiKey="fixture-"+account, inFailoverQueue=False)
            found = self.hub.probe_provider(fields)
            self.assertEqual([m["slug"] for m in found["models"]], ["solo"])
            self.hub.save_provider(dict(fields, models=found["models"]))
        view = self.hub.gateway_status()
        self.assertEqual((view["localProxyStatus"],view["mode"]), ("direct","standalone"))
        self.assertEqual((view["modelCount"], view["localProxyModelCount"]), (2,0))
        self.assertNotIn("fixture-second", json.dumps(view))
        chosen = {m.id:m for m in self.choices()}
        self.assertEqual(set(chosen), {"hub-first--solo","hub-second--solo"})
        path, body, headers = self.send(chosen["hub-second--solo"])
        self.assertEqual((path,body["model"],body["stream"],body["store"]), ("/v1/responses","solo",True,False))
        self.assertEqual(body["max_output_tokens"], 8192)
        self.assertEqual(headers.get("Authorization"), "Bearer fixture-second")
        self.assertEqual([h.get("Authorization") for _,_,h in self.proxy.reads], ["Bearer fixture-first","Bearer fixture-second"])
        self.assertEqual(len(self.proxy.sent), 1)
        self.assertEqual((self.home / "live-state.json").read_bytes(), live)

    def test_both_pickers_and_real_gateway_agree_and_dispatch_exact_model(self):
        state = self.hub.gateway_status(live_probe=True)
        items = self.choices()
        self.assertEqual(len(items), 4)
        self.assertEqual([r["id"] for r in state["localProxyModels"]], [m.id for m in items])
        self.assertEqual(len({m.id for m in items}),4)
        self.assertEqual(len({m.display_name for m in items}),4)
        self.assertNotIn("local-auth",json.dumps(state))
        paths = {}
        for m in items:
            path, body, hdr = self.send(m)
            paths[path] = body.get("model")
            if path == "/v1/responses":
                self.assertEqual(hdr["Authorization"],"Bearer local-auth-codex")
                self.assertNotIn("x-api-key",hdr)
            elif path.startswith("/gemini/"):
                self.assertEqual(hdr["x-goog-api-key"],"local-auth-gemini")
            else:
                key = "local-auth-claude-desktop" if path.startswith("/claude-desktop") else "local-auth-claude"
                self.assertEqual(hdr["x-api-key"],key)
        self.assertEqual(paths, {"/v1/messages":"Lab-A/next:free", "/claude-desktop/v1/messages":"Lab-A/next:free",
            "/v1/responses":"ccs-orbit/Lab-B/next:free","/gemini/v1beta/models/custom-lab:streamGenerateContent?alt=sse":None})

    def test_partial_outage_does_not_reassign_removed_model(self):
        selected = next(m for m in self.choices() if "Lab-B/" in m.id)
        self.proxy.offline.add("codex")
        state = self.hub.gateway_status()
        self.assertEqual(state["localProxyModelCount"],3)
        self.assertTrue(state["localProxyIssues"])
        self.assertNotIn("private-auth-value",json.dumps(state))
        with self.assertRaises((ValueError,PermissionError)):
            self.send(selected)
        self.assertFalse(self.proxy.sent)
        self.proxy.offline.clear()
        self.assertIn(selected, self.choices())

    def test_wrong_model_or_quota_error_never_replays_on_another_profile(self):
        self.proxy.catalogues["codex"] = {"data":[{"object":"model","id":"team/orbit-v4"}]}
        selected = next(m for m in self.choices() if "orbit-v4" in m.id)
        self.proxy.returned = "other-vendor/not-the-chosen-model"
        for rejected in (False, True):
            self.proxy.reject = rejected
            self.proxy.sent.clear()
            with self.assertRaises((ValueError,PermissionError)) as issue:
                self.send(selected)
            self.assertNotIn("private-auth-value",str(issue.exception))
            self.assertEqual(len(self.proxy.sent),1)

    def test_preflight_uses_only_the_chosen_app_and_rechecks_removal(self):
        selected = next(m for m in self.choices() if "Lab-B/" in m.id)
        self.proxy.reads.clear()
        self.send(selected)
        self.assertEqual([app for app,_,_ in self.proxy.reads],["codex"])
        self.proxy.catalogues["codex"] = {"models":[]}
        with self.assertRaises((ValueError,PermissionError)):
            self.send(selected)
        self.assertEqual(len(self.proxy.sent),1)

    def test_preflight_distinguishes_authorization_from_removal(self):
        from unittest.mock import Mock
        handler = object.__new__(models._GatewayHandler)
        handler.server = self.endpoint_server
        handler._send_json = Mock()
        selected = next(m for m in self.choices() if "Lab-B/" in m.id)
        self.proxy.offline.add("codex")
        handler._handle_messages(json.dumps({"model":selected.id}).encode())
        code, error = handler._send_json.call_args.args
        self.assertEqual(code,401)
        self.assertIn("授权",error["error"]["message"])
        self.assertNotIn("private-auth-value",str(error))
        self.assertFalse(self.proxy.sent)

    def test_active_desktop_without_separate_db_row_uses_shared_port(self):
        with closing(sqlite3.connect(self.home/"cc-switch.db")) as db, db:
            db.execute("DELETE FROM proxy_config WHERE app_type='claude-desktop'")
        self.assertEqual(len(self.choices()),4)
        self.assertTrue(any(path == "/claude-desktop/v1/models" for _, path, _ in self.proxy.reads))

    def test_same_port_keeps_all_active_apps_but_isolates_the_manual_key(self):
        for app in ("gemini","claude-desktop"):
            self.apps[app]["mode"]="direct"
        self.save()
        self.proxy.catalogues["codex"]={"data":[{"object":"model","id":"team/model:trial"}]}
        items=self.choices()
        self.assertEqual(len(items),2)
        self.assertEqual({r[0] for r in self.proxy.reads},{"claude","codex"})
        path, body, _ = self.send(next(m for m in items if "team/" in m.id))
        self.assertEqual((path,body["model"]),("/v1/chat/completions","team/model:trial"))
        self.proxy.reads.clear()
        self.hub.configure_ccswitch({"baseUrl":str(self.proxy.server_port),"apiKey":"manual-auth-key"})
        self.assertEqual(len(self.choices()),2)
        self.assertEqual({(app,h["x-api-key"]) for app,_,h in self.proxy.reads},
                         {("claude","manual-auth-key"),("codex","local-auth-codex")})

    def test_empty_claude_does_not_mask_codex_for_address_key_or_environment(self):
        self.proxy.catalogues["claude"] = {"data": [], "has_more": False}
        port = str(self.proxy.server_port)
        for fields in [{"baseUrl":port}, {"baseUrl":"", "apiKey":"one-profile"},
                       {"baseUrl":port, "apiKey":"desktop-secret", "apiKeyProfile":"claude-desktop"}]:
            with self.subTest(fields=list(fields)):
                state = self.hub.configure_ccswitch(fields)["gateway"]
                self.assertEqual(state["localProxyModelCount"],3)
                self.assertEqual({row["profile"]:row["count"] for row in state["localProxyChannels"]},
                                 {"claude":0,"codex":1,"gemini":1,"claude-desktop":1})
                self.assertNotIn(fields.get("apiKey","unpublished-key"),json.dumps(state))
                selected = next(m for m in self.choices() if "Lab-B/" in m.id)
                path, _, hdr = self.send(selected)
                self.assertEqual((path,hdr["Authorization"]),("/v1/responses","Bearer local-auth-codex"))
        self.assertEqual(self.send(next(m for m in self.choices() if "desktop" in m.id))[2]["x-api-key"],
                         "desktop-secret")
        self.hub.configure_ccswitch({"reset":True})
        with patch.dict(os.environ,SCIAUTO_CC_SWITCH_URL="localhost:"+port):
            self.assertEqual(len(self.choices()),3)

    def test_current_cc_metadata_is_not_a_credential_and_desktop_can_be_the_only_proxy(self):
        for cfg in self.apps.values():
            cfg.update(contract={"version":1,"key":"summary-digest","exclusive":{}},
                       stack={"enabled":True,"keys":{"short":"private-provider-id"}})
        self.save()
        self.assertEqual(len(self.choices()),4)
        for _,_,h in self.proxy.reads:
            self.assertFalse({"x-api-key","x-goog-api-key","authorization"} & {k.lower() for k in h})
        with closing(sqlite3.connect(self.home/"cc-switch.db")) as db, db:
            db.execute("DELETE FROM proxy_config WHERE app_type='claude-desktop'")
            db.execute("UPDATE proxy_config SET enabled=0")
        self.apps = {"claude-desktop": self.apps["claude-desktop"]}
        self.save()
        view = self.hub.configure_ccswitch({"apiKey":"desktop-only","apiKeyProfile":"claude-desktop"})["gateway"]
        self.assertEqual(view["localProxyModelCount"],1)
        self.assertEqual(self.send(self.choices()[0])[2]["x-api-key"],"desktop-only")

    def test_manual_routes_require_explicit_ids_and_are_revoked_on_removal(self):
        self.proxy.catalogues["codex"] = {"models":[]}
        manual = [{"profile":"codex","protocol":"responses","id":"team/custom-v1"}]
        view = self.hub.configure_ccswitch({"manualModels":manual})["gateway"]
        self.assertEqual(view["manualModels"],manual)
        self.assertFalse(self.proxy.sent)
        selected = next(m for m in self.choices() if "team/custom-v1" in m.id)
        self.assertIn("手动",selected.display_name)
        path, body, hdr = self.send(selected)
        self.assertEqual((path,body["model"],hdr["Authorization"]),
                         ("/v1/responses","team/custom-v1","Bearer local-auth-codex"))
        self.proxy.offline.add("codex")
        self.assertFalse(any("team/custom-v1" in m.id for m in self.choices()))
        self.proxy.offline.clear()
        self.hub.configure_ccswitch({"manualModels":[]})
        with self.assertRaises((ValueError,PermissionError)):
            self.send(selected)
        self.assertEqual(len(self.proxy.sent),1)

    def test_antigravity_and_grok_stay_on_their_own_paths(self):
        for app in ("agy","grokbuild"):
            self.apps[app] = {"mode":"proxy"}
            with closing(sqlite3.connect(self.home/"cc-switch.db")) as db, db:
                db.execute("INSERT INTO proxy_config VALUES (?,1,'127.0.0.1',?)",(app,self.proxy.server_port))
        self.save()
        self.proxy.catalogues["agy"] = {"models":[{"name":"models/lab@effort-high"}]}
        entries = [{"profile":"grokbuild","protocol":"responses","id":"lab-grok"},
                   {"profile":"agy","protocol":"chat","id":"lab-chat"}]
        view = self.hub.configure_ccswitch({"manualModels":entries})["gateway"]
        self.assertEqual(view["localProxyModelCount"],7)
        expected = {"lab@effort-high":"/agy/v1beta/models/lab@effort-high:streamGenerateContent?alt=sse",
                    "lab-grok":"/grokbuild/v1/responses","lab-chat":"/agy/v1/chat/completions"}
        for text,path in expected.items():
            selected = next(m for m in self.choices() if text in m.id)
            self.assertEqual(self.send(selected)[0],path)
        self.assertEqual(len(self.proxy.sent),3)

    def test_bad_row_does_not_erase_other_valid_models_or_make_hidden_ones_selectable(self):
        self.proxy.catalogues["codex"] = {"models":[None,{},{"slug":"hidden","visibility":"hide"},{"slug":"usable"}]}
        self.hub.configure_ccswitch({"manualModels":[{"profile":"codex","protocol":"responses","id":"hidden"}]})
        items = self.choices()
        self.assertTrue(any("usable" in m.id for m in items))
        self.assertFalse(any("hidden" in m.id for m in items))
        self.assertTrue(self.hub.gateway_status()["localProxyIssues"])

    def test_custom_port_without_metadata_can_discover_codex_after_empty_claude(self):
        self.proxy.catalogues["claude"] = {"data":[],"has_more":False}
        self.hub._cc_home = self.home/"missing"
        view = self.hub.configure_ccswitch({"baseUrl":str(self.proxy.server_port)})["gateway"]
        self.assertIn("codex",[c["profile"] for c in view["localProxyChannels"]])
        selected = next(m for m in self.choices() if "Lab-B/" in m.id)
        self.assertEqual(self.send(selected)[0],"/v1/responses")
        self.assertTrue(all("x-api-key" not in headers for _,_,headers in self.proxy.reads))

    def test_minimal_rows_and_same_label_critical_stage_use_exact_route(self):
        from workbench import model_catalog
        self.proxy.catalogues["claude"] = {"data": [{"id": "custom-group/v2:pro", "name": "Research"}]}
        self.proxy.catalogues["codex"] = {"models": [{"slug": "custom-group/v2:pro", "display_name": "Research"}]}
        ids = [item.id for item in self.choices()]
        self.assertIn("custom-group/v2:pro", ids)
        choice = next(i for i in ids if i.startswith("ccs-via-responses--"))
        base = self.home / ".sciauto"
        base.mkdir()
        (base / "routing.json").write_text(json.dumps({"phases":{"final_review":{"prefer":[choice]}}}))
        decision = model_catalog.route_model_for_stage(stage="final_review", available_ids=ids, workspace_path=self.home)
        self.assertEqual(decision["selectedModel"], choice)
        with self.assertRaises(model_catalog.DowngradeForbiddenError):
            model_catalog.route_model_for_stage(stage="final_review", available_ids=[ids[0]], workspace_path=self.home)

    def test_disabled_ports_never_receive_a_different_apps_requests(self):
        with closing(sqlite3.connect(self.home/"cc-switch.db")) as db, db:
            db.execute("UPDATE proxy_config SET enabled=0 WHERE app_type IN ('claude','gemini')")
        self.assertEqual(len(self.choices()), 2)
        self.assertEqual({app for app, _, _ in self.proxy.reads}, {"codex","claude-desktop"})
        for app, _, headers in self.proxy.reads:
            self.assertEqual(headers.get("x-api-key"), "local-auth-"+app)

    def test_ordinary_routing_suggests_successful_request_ids_without_auto_admission(self):
        self.apps = {"claude":{"mode":"proxy","proxy_route":"current","stack":{"enabled":False}}}
        self.save()
        self.proxy.catalogues["claude"] = {"data":[],"has_more":False}
        with closing(sqlite3.connect(self.home/"cc-switch.db")) as db, db:
            db.execute("CREATE TABLE proxy_request_logs(app_type,provider_id,model,request_model,status_code,created_at)")
            db.executemany("INSERT INTO proxy_request_logs VALUES(?,?,'mapped',?,?,?)",[
                ("claude","current","lab/orbit",200,int(time.time())),
                ("claude","current","lab/orbit",200,int(time.time())),
                ("claude","current","failed",500,int(time.time())),
                ("claude","current","old",200,1),
                ("claude","previous","wrong-provider",200,int(time.time())),
                ("codex","current","wrong-app",200,int(time.time()))])
        view = self.hub.gateway_status()
        self.assertEqual(view["localProxyStatus"], "empty")
        suggestion, = view["suggestedModels"]
        self.assertEqual(suggestion["id"], "lab/orbit")
        self.assertEqual(self.choices(), ())
        view = self.hub.configure_ccswitch({"manualModels":[suggestion]})["gateway"]
        self.assertEqual(view["localProxyStatus"],"manual")
        self.assertFalse(view["localProxyRunning"])
        self.assertFalse(self.proxy.sent)
        picked, = self.choices()
        self.assertEqual(self.send(picked)[1]["model"],"lab/orbit")
        self.apps["claude"]["proxy_route"] = "other"
        self.save()
        self.assertFalse(self.choices())
        retained = dict(view["manualModels"][0],binding=view["manualBindings"]["claude"])
        with self.assertRaises(DomainError):
            self.hub.configure_ccswitch({"apiKey":"different-key","manualModels":[retained]})
        with self.assertRaises(DomainError):
            self.hub.configure_ccswitch({"manualModels":[suggestion]})
        with self.assertRaises((ValueError, PermissionError)):
            self.send(picked)
        self.assertEqual(len(self.proxy.sent),1)

    def test_unsupported_listing_allows_explicit_model_but_not_bad_auth(self):
        self.apps = {"codex":{"mode":"proxy"}}
        self.save()
        self.proxy.no_listing = {"codex"}
        manual = [{"profile":"codex","protocol":"chat","id":"nonlisted"}]
        view = self.hub.configure_ccswitch({"manualModels":manual})["gateway"]
        self.assertEqual(view["localProxyStatus"],"manual")
        self.assertFalse(self.proxy.sent)
        self.assertEqual(self.send(self.choices()[0])[0], "/v1/chat/completions")
        self.proxy.no_listing.clear()
        self.proxy.offline.add("codex")
        self.assertFalse(self.choices())

    def test_legacy_manual_secret_does_not_migrate_to_another_app(self):
        self.apps = {"codex":{"mode":"proxy"}}
        self.save()
        self.hub._save_store([], {"baseUrl":str(self.proxy.server_port),"apiKey":"old-manual-key"})
        self.hub.configure_ccswitch({"enabled":True})
        self.assertTrue(self.proxy.reads)
        for _, _, headers in self.proxy.reads:
            self.assertNotIn("old-manual-key",str(headers))

    def test_legacy_key_without_app_binding_never_moves_between_auto_profiles(self):
        self.hub._save_store([], {"apiKeyBaseUrl":"http://127.0.0.1:"+str(self.proxy.server_port),
                                  "apiKey":"previous-auto-key"})
        self.hub.configure_ccswitch({"enabled":True})
        self.assertTrue(self.proxy.reads)
        self.assertFalse(any("previous-auto-key" in str(h) for _,_,h in self.proxy.reads))

    def test_legacy_db_without_live_file_uses_each_known_app_and_port(self):
        home = self.home/"legacy"
        home.mkdir()
        self.hub._cc_home = home
        with closing(sqlite3.connect(home/"cc-switch.db")) as db, db:
            db.execute("CREATE TABLE proxy_config(app_type,enabled,listen_address,listen_port)")
            db.executemany("INSERT INTO proxy_config VALUES (?,1,'127.0.0.1',?)",
                           [(app,self.proxy.server_port) for app in ("codex","gemini")])
        state = self.hub.gateway_status()
        self.assertEqual({c["profile"] for c in state["localProxyChannels"]},{"codex","gemini"})
        self.assertEqual(self.send(next(m for m in self.choices() if "Lab-B" in m.id))[0],"/v1/responses")

    def test_openai_antigravity_does_not_fall_back_to_codex(self):
        self.apps = {"agy":{"mode":"proxy"}}
        with closing(sqlite3.connect(self.home/"cc-switch.db")) as db, db:
            db.execute("INSERT INTO proxy_config VALUES ('agy',1,'127.0.0.1',?)",(self.proxy.server_port,))
        self.save()
        self.proxy.catalogues["agy"] = {"models":[]}
        self.proxy.catalogues["agy-chat"] = {"models":[{"slug":"fresh"}]}
        self.hub.configure_ccswitch({"manualModels":[{"profile":"agy","id":"extra","protocol":"chat"}]})
        selected = next(m for m in self.choices() if "fresh" in m.id)
        self.assertEqual(self.send(selected)[0],"/agy/v1/chat/completions")

    def test_no_metadata_reads_both_official_list_shapes_without_blending_keys(self):
        self.proxy.catalogues["claude"]["has_more"] = False
        self.hub._cc_home = self.home/"missing"
        view = self.hub.configure_ccswitch({"baseUrl":str(self.proxy.server_port), "apiKey":"manual-demo"})["gateway"]
        self.assertEqual(view["localProxyModelCount"],2)
        self.assertEqual({a for a,_,_ in self.proxy.reads},{"claude","codex"})
        self.assertTrue(all("manual-demo" not in str(h) for a,_,h in self.proxy.reads if a=="codex"))
        self.proxy.catalogues["claude"] = {"data":[]}
        view = self.hub.configure_ccswitch({"manualModels":[{"profile":"claude","protocol":"messages","id":"manual-id"}]})["gateway"]
        self.assertEqual(view["localProxyModelCount"],2)

    def test_mismatched_catalogue_never_changes_the_key_protocol(self):
        self.apps = {"claude":{"mode":"proxy"}}
        self.save()
        self.proxy.catalogues["claude"] = {"models":[{"slug":"not-an-anthropic-entry"}]}
        view = self.hub.configure_ccswitch({"apiKey":"specific-secret"})["gateway"]
        self.assertEqual(view["localProxyStatus"],"invalid_catalog")
        self.assertFalse(self.choices())
        self.assertFalse(self.proxy.sent)

    def test_manual_id_validation_and_provider_only_permissions(self):
        from workbench.host_pair import paired_catalogue_view
        entry = {"profile":"gemini","protocol":"gemini","id":"models/custom"}
        for bad in ([dict(entry,id="../x")], [dict(entry,protocol="chat")],
                    [entry,dict(entry,id="custom")], [dict(entry,id="k"*390)], ["wrong"]):
            with self.assertRaises(DomainError):
                self.hub.configure_ccswitch({"manualModels":bad})
        self.assertFalse(self.hub.providers_file.exists())
        self.assertFalse(self.proxy.reads)
        view = self.hub.configure_ccswitch({"manualModels":[entry]})["gateway"]
        visible = paired_catalogue_view(view, {"no-grant"})
        for k in ("manualModels","suggestedModels","apiKeyProfile","localProxyChannels"):
            self.assertNotIn(k,visible)

    def test_no_enabled_listener_does_not_try_a_default_port_with_stale_credentials(self):
        from workbench import cc_switch_client as cc
        with closing(sqlite3.connect(self.home/"cc-switch.db")) as db, db:
            db.execute("UPDATE proxy_config SET enabled=0")
        with patch.object(cc, "_http_get_models_page", return_value=b'{"data":[]}') as request:
            self.assertEqual(self.hub.gateway_status()["localProxyModelCount"], 0)
            request.assert_not_called()
            self.hub.configure_ccswitch({"baseUrl":"18888"})
            self.assertEqual([c.args[0].profile for c in request.call_args_list], ["claude","codex"])
            self.assertTrue(all(c.args[0].port == 18888 and not c.args[0].api_key for c in request.call_args_list))

    def test_codex_visibility_and_context_are_respected_with_multiple_providers(self):
        self.proxy.catalogues["codex"]["models"].extend([
            {"slug":"retired","visibility":"hide"},
            {"slug":"internal-only","supported_in_api":False},
            {"slug":"lab2/proto:1","display_name":"Prototype"},
        ])
        selected = self.choices()
        self.assertEqual(len(selected),5)
        self.assertEqual(next(m for m in selected if "Lab-B/" in m.id).window_label, "65536")
        self.assertEqual(self.send(next(m for m in selected if "proto:1" in m.id))[1]["model"],"lab2/proto:1")

    def test_pagination_keeps_generation_models_after_embeddings_only_page(self):
        from workbench import cc_routes, cc_switch_client as cc
        conn = cc.CCSwitchConnection("127.0.0.1", 12345, app_type="gemini")
        pages = [
            {"models":[{"name":"models/emb","supportedGenerationMethods":["embedContent"]}],"nextPageToken":"a+b/2"},
            {"models":[{"name":"models/vector-pro","supportedGenerationMethods":["generateContent"]}]},
        ]
        with patch.object(cc, "_http_get_models_page", side_effect=[json.dumps(p).encode() for p in pages]) as request:
            cat=cc_routes.discover(conn)
        self.assertEqual([r.upstream for r in cat.routes.values()],["models/vector-pro"])
        self.assertEqual(request.call_args.args[1],"/gemini/v1beta/models?pageToken=a%2Bb%2F2")
