"""Exercise CC Switch discovery and execution across app protocols on a single local port."""
from contextlib import closing
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
import os
from pathlib import Path
import sqlite3
import tempfile
from threading import Thread
import unittest
from unittest.mock import patch

from sciauto import messages, route_policy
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
        self.server.reads.append((app, self.path, self.headers))
        if app in self.server.offline:
            self.reply({"error": "private-auth-value"}, 401)
        else:
            self.reply(self.server.catalogues[app])

    def do_POST(self):
        data = json.loads(self.rfile.read(int(self.headers["content-length"])))
        self.server.sent.append((self.path, data, self.headers))
        if getattr(self.server,"reject",False):
            return self.reply({"error":"private-auth-value"}, 429)
        if self.path == "/v1/responses":
            doc = {"status": "completed", "model": data["model"], "output": [
                {"type":"message", "content":[{"type":"output_text","text":"success"}]}]}
            self.reply(doc)
        elif self.path == "/v1/chat/completions":
            self.reply({"model": getattr(self.server, "returned", data["model"]),
                        "choices": [{"message":{"content":"success"}, "finish_reason":"stop"}]})
        elif self.path.startswith("/gemini/"):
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

    def test_disabled_profiles_and_manual_endpoint_are_isolated(self):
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
        self.assertEqual(len(self.choices()),1)
        self.assertTrue(all(app=="claude" and h["x-api-key"]=="manual-auth-key" for app,_,h in self.proxy.reads))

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

    def test_no_enabled_listener_does_not_try_a_default_port_with_stale_credentials(self):
        from workbench import cc_switch_client as cc
        with closing(sqlite3.connect(self.home/"cc-switch.db")) as db, db:
            db.execute("UPDATE proxy_config SET enabled=0")
        with patch.object(cc, "_http_get_models_page", return_value=b'{"data":[]}') as request:
            self.assertEqual(self.hub.gateway_status()["localProxyModelCount"], 0)
            request.assert_not_called()
            self.hub.configure_ccswitch({"baseUrl":"18888"})
            self.assertEqual(request.call_count, 1)
            self.assertEqual(request.call_args.args[0].api_key, "")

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
