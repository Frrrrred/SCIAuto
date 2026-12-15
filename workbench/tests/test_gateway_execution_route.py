"""In-memory gateway dispatch with a real desktop project and synthetic providers."""
from concurrent.futures import ThreadPoolExecutor
from contextlib import ExitStack, nullcontext
from dataclasses import replace
from io import BytesIO
import json
import sys
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
from unittest import TestCase
from unittest.mock import Mock, patch

from sciauto.catalog import parse_catalog
from workbench import cc_routes, cc_switch_client, models, provider_hub, request_scope, telemetry, wire
from workbench.services import context_slots


class DesktopDispatch(TestCase):
    def setUp(self):
        frontend = Path(__file__).resolve().parents[2]/"frontend"
        self.enterContext(patch.object(sys,"path",[str(frontend),*sys.path]))
        from local_backend import Library
        root = Path(self.enterContext(TemporaryDirectory())).resolve()
        self.hub = provider_hub.ProviderHub(credentials_dir=root/"direct")
        self.providers = [dict(protocol="openai_compatible", id=name, name=name, priority=index,
                               baseUrl=f"http://127.0.0.1:{port}", inFailoverQueue=True,
                               models=[{"slug":"experiment","label":"Experiment"}])
                          for index, (name, port) in enumerate((("primary",18251),("backup",18252)), 1)]
        self.enterContext(patch.object(self.hub, "_load_store", return_value={"providers":self.providers}))
        self.enterContext(patch.object(self.hub, "_query_native_rollups", return_value={"byProvider":{}}))
        self.enterContext(patch.object(self.hub, "record_provider_usage"))
        self.enterContext(patch.object(telemetry,"record_dispatch"))
        self.enterContext(patch.object(telemetry,"record_gateway_round"))
        self.enterContext(patch.object(telemetry,"record_model_reply"))
        self.enterContext(patch.object(context_slots,"build_stable_system_prefix",return_value="Test"))
        self.endpoint = models.Endpoint(str(root/"demo.exe"),"f"*64,18082)
        self.lib = Library(root/"projects",[],self.endpoint)
        self.lib.manager = Mock()
        self.lib.manager.connect.side_effect = lambda endpoint: nullcontext(SimpleNamespace(port=endpoint.port))
        self.lib.manager.catalogue.side_effect = self.catalogue
        self.pid = self.lib.create("Offline route")["id"]
        self.chat = self.lib.new_chat(self.pid)["id"]
        self.model = "hub-primary--experiment"
        self.enterContext(patch("workbench.jobs.process_key", return_value=(10,20)))
        self.enterContext(patch.object(wire,"published",side_effect=lambda *_: self.catalogue(self.endpoint).items))
        self.enterContext(patch.object(wire,"answer",side_effect=self.relay))
        self.enterContext(patch.object(models._GatewayHandler,"_socket_closed",return_value=False))
        self.post = self.enterContext(patch.object(provider_hub,"_open_streaming_post",side_effect=self.response))
        self.urls = []
        self.fail_first = False
        self.proxy = None

    def catalogue(self, endpoint):
        rows = cc_routes.discover(self.proxy).rows if self.proxy else self.hub.catalog_rows()
        packet = json.dumps({"data":rows}).encode()
        return models.Catalogue(endpoint,(10,20),parse_catalog(packet))

    def response(self, url, *args, **kwargs):
        self.urls.append(url)
        if self.fail_first and len(self.urls)==1:
            raise provider_hub._UpstreamBudgetOrStatusError(429,"capacity")
        doc = {"model":"experiment","choices":[{"message":{"content":"synthetic"},"finish_reason":"stop"}]}
        resp = BytesIO(json.dumps(doc).encode())
        resp.status = 200
        resp.getheader = lambda _: "application/json"
        return Mock(), resp

    def relay(self, owner, body, model, *args, **kwargs):
        packet, _ = wire.packet_for(owner.port, body, model=model)
        stream = BytesIO(packet)
        sock = Mock(recv_into=stream.readinto)
        server = SimpleNamespace(server_address=("127.0.0.1",owner.port), provider_hub=self.hub,
                                 admits_client=lambda _:True, _use_cc_switch_client=True)
        models._GatewayHandler(sock,None,server)
        return b"".join(call.args[0] for call in sock.sendall.call_args_list)

    def choose(self, stage):
        listing = self.lib.models(self.pid,self.chat)
        self.assertEqual(listing["items"][0]["id"],self.model)
        return self.lib.choose_stage(self.pid,self.chat,listing["version"],self.model,stage,
                                     {"model":None,"stage":"balanced"})

    def dispatch(self, before_start=None, *, turn=None):
        with self.lib.selected(self.pid) as (_,lease,jobs), ExitStack() as stack:
            jobs.read_layers = lambda: {"host":""}
            task = jobs.enqueue(lease,self.chat,self.catalogue(self.endpoint),"Synthetic research task",turn=turn)
            try:
                if before_start:
                    before_start()
                return jobs._request(task,stack)
            finally:
                jobs.abandon_unstarted(task)

    def test_locked_queued_turn_rejects_same_model_at_a_different_endpoint(self):
        self.choose("locked")
        with self.assertRaises(models.RoutingChanged) as failure:
            self.dispatch(lambda: self.providers[0].update(baseUrl="http://127.0.0.1:18253"))
        self.assertNotIn("18253", str(failure.exception))
        self.assertEqual(self.urls,[])

    def test_queued_legacy_host_does_not_switch_to_identical_local_fallback(self):
        self.choose("locked")
        legacy = dict(self.hub.catalog_rows()[0])
        legacy.pop("sciautoRouteSha256")
        pair = Mock()
        pair.catalog.side_effect = [[legacy], OSError("host unavailable")]
        gateway = object.__new__(models._GatewayHandler)
        gateway.server = SimpleNamespace(provider_hub=self.hub,host_pair=pair)
        gateway._send_json = Mock()

        def published(endpoint):
            gateway._handle_models()
            rows = gateway._send_json.call_args.args[1]["data"]
            return models.Catalogue(endpoint,(10,20),parse_catalog(json.dumps({"data":rows}).encode()))

        with patch.object(self, "catalogue", side_effect=published):
            with self.assertRaises(models.RoutingChanged):
                self.dispatch()
        self.assertEqual(pair.catalog.call_count, 2)
        self.post.assert_not_called()

    def test_explicit_reviewer_changed_before_start_stops_the_queued_request(self):
        self.choose("locked")
        policy = {"mode":"model", "model":"hub-backup--experiment"}
        turn = {"draft":"Synthetic research task", "files":[], "reviewerPolicy":policy}
        self.assertIn(b"synthetic", self.dispatch(turn=turn))
        self.assertEqual(self.urls, ["http://127.0.0.1:18251/v1/chat/completions"])
        self.urls.clear()
        with self.assertRaises(models.RoutingChanged):
            self.dispatch(lambda: self.providers[1].update(baseUrl="http://127.0.0.1:18253"), turn=turn)
        self.assertEqual(self.urls, [])

    def test_explicit_reviewer_changed_during_work_never_receives_the_draft(self):
        from workbench import parallel_subagents
        self.choose("locked")
        policy = {"mode":"model", "model":"hub-backup--experiment"}
        with self.lib.selected(self.pid) as (_,lease,jobs):
            task = jobs.enqueue(lease,self.chat,self.catalogue(self.endpoint),"Synthetic research task",
                                turn={"draft":"Synthetic research task", "files":[], "reviewerPolicy":policy})
            token = parallel_subagents.current_lane.set(("review", "child"))
            try:
                with patch.object(wire, "streaming", return_value=("", [])) as send:
                    jobs._stream(task, Mock(), {"model":policy["model"]})
                    self.assertEqual(send.call_args.args[2], task.catalogue.items[1])
                    send.reset_mock()
                    self.providers[1].update(baseUrl="http://127.0.0.1:18253")
                    with self.assertRaises(models.RoutingChanged):
                        jobs._stream(task, Mock(), {"model":policy["model"]})
                    send.assert_not_called()
            finally:
                parallel_subagents.current_lane.reset(token)
                jobs.abandon_unstarted(task)

    def test_locked_dispatch_checks_the_final_provider_snapshot_before_posting(self):
        self.choose("locked")
        def switch_after_packet(*args,**kwargs):
            self.providers[0]["baseUrl"]="http://127.0.0.1:18253"
            return self.relay(*args,**kwargs)
        with patch.object(wire,"answer",side_effect=switch_after_packet):
            response = self.dispatch()
        self.assertEqual(self.urls,[])
        self.assertIn(b"409",response)
        self.assertNotIn(b"18253",response)

    def test_picker_revision_expires_when_only_provider_protocol_changes(self):
        listing = self.lib.models(self.pid,self.chat)
        self.providers[0]["protocol"]="anthropic_compatible"
        with self.assertRaises(models.RoutingChanged):
            self.lib.choose(self.pid,self.chat,listing["version"],self.model)
        self.assertNotIn("18251",json.dumps(listing))
        self.post.assert_not_called()

    def test_legacy_chat_rebinds_to_a_fresh_catalogue_without_persisting_private_details(self):
        from local_models import version
        rows = self.hub.catalog_rows()
        for row in rows:
            row.pop("sciautoRouteSha256",None)
        old = models.Catalogue(self.endpoint,(10,20),parse_catalog(json.dumps({"data":rows}).encode()))
        with self.lib.selected(self.pid) as (_,lease,jobs):
            jobs.choose(lease,self.chat,old.items[0],old)
        fresh = self.lib.models(self.pid,self.chat)
        self.assertNotEqual(version(old),fresh["version"])
        self.assertNotIn("sciautoRouteSha256",json.dumps(fresh))
        self.assertIn(b"synthetic",self.dispatch())
        self.assertEqual(self.urls,["http://127.0.0.1:18251/v1/chat/completions"])
        self.assertNotIn("X-SCIAuto-Provider-Route",str(self.post.call_args))

    def test_route_identity_excludes_credentials_and_budgets(self):
        first = self.lib.models(self.pid,self.chat)
        self.providers[0].update(apiKey="synthetic-key",limitDailyUsd=1,baseUrl="http://127.0.0.1:18251/")
        fresh = self.lib.models(self.pid,self.chat)
        self.assertEqual(first["version"],fresh["version"])
        self.assertNotIn("synthetic-key",json.dumps(fresh))

    def test_locked_budget_never_sends_to_a_different_provider(self):
        self.choose("locked")
        self.providers[0]["limitDailyUsd"] = 1
        self.hub._query_native_rollups.return_value = {"byProvider":{"primary":{"todayCostUsd":1}}}
        reply = self.dispatch()
        self.assertEqual(self.urls,[])
        self.assertIn(b"429 Too Many Requests", reply)

    def test_locked_capacity_error_does_not_leak_a_prompt_to_the_backup(self):
        self.choose("locked")
        self.fail_first = True
        reply = self.dispatch()
        self.assertEqual(self.urls,["http://127.0.0.1:18251/v1/chat/completions"])
        self.assertIn(b"capacity",reply)

    def test_balanced_respects_explicit_same_model_provider_queue(self):
        self.choose("balanced")
        self.fail_first = True
        reply = self.dispatch()
        self.assertEqual(self.urls,[f"http://127.0.0.1:{port}/v1/chat/completions" for port in (18251,18252)])
        self.assertIn(b"synthetic",reply)
        for attempt in self.post.call_args_list:
            self.assertNotIn("X-SCIAuto-Provider-Failover",str(attempt))
        self.assertFalse(request_scope.provider_failover_allowed())

    def test_stale_catalogue_cannot_rebind_to_an_identical_slug(self):
        original = self.lib.models(self.pid,self.chat)
        self.providers[0]["enabled"] = False
        with self.assertRaises(models.RoutingChanged):
            self.lib.choose(self.pid,self.chat,original["version"],self.model)
        self.post.assert_not_called()

    def codex_channel(self):
        self.model = "ccs-via-chat--experiment"
        self.proxy = cc_switch_client.CCSwitchConnection("127.0.0.1",18701,stack_enabled=True,app_type="codex")
        page = json.dumps({"models":[{"id":"experiment","wire_api":"chat"}]}).encode()
        catalogue = self.enterContext(patch.object(cc_switch_client,"_http_get_models_page",return_value=page))
        self.enterContext(patch.object(models._GatewayHandler,"_resolve_cc_switch_conn",side_effect=lambda:self.proxy))
        client = self.enterContext(patch("http.client.HTTPConnection"))
        client.return_value.getresponse.return_value = self.response("synthetic")[1]
        self.choose("locked")
        return catalogue, client

    def switch_port(self):
        self.proxy = replace(self.proxy, port=18702)

    def test_identical_cc_catalogue_at_new_port_expires_picker_and_queued_turn(self):
        _, client = self.codex_channel()
        listing = self.lib.models(self.pid,self.chat)
        with self.assertRaises(models.RoutingChanged):
            self.dispatch(self.switch_port)
        with self.assertRaises(models.RoutingChanged):
            self.lib.choose(self.pid,self.chat,listing["version"],self.model)
        client.assert_not_called()
        self.post.assert_not_called()
        self.assertIn(b"synthetic",self.dispatch())
        client.assert_called_once_with("127.0.0.1",18702,timeout=10)

    def test_stale_first_choice_cannot_be_saved_or_reserved_for_an_empty_chat(self):
        _, client = self.codex_channel()
        old, = self.catalogue(self.endpoint).items
        self.switch_port()
        fresh = self.catalogue(self.endpoint)
        chat = self.lib.new_chat(self.pid)["id"]
        with self.lib.selected(self.pid) as (project,lease,jobs):
            with self.assertRaises(models.RoutingChanged):
                jobs.choose(lease,chat,old,fresh)
            with self.assertRaises(models.RoutingChanged):
                jobs.enqueue(lease,chat,fresh,"synthetic",expected=old)
            with project.transaction() as db:
                self.assertIsNone(db.execute("SELECT model FROM chats WHERE id=?",(chat,)).fetchone()[0])
                self.assertEqual(db.execute("SELECT COUNT(*) FROM jobs WHERE chat=?",(chat,)).fetchone()[0],0)
        client.assert_not_called()

    def test_cc_switch_rechecks_the_actual_connection_after_the_final_queue_check(self):
        _, client = self.codex_channel()
        def switch_after_packet(*args,**kwargs):
            self.switch_port()
            return self.relay(*args,**kwargs)
        with patch.object(wire,"answer",side_effect=switch_after_packet):
            response = self.dispatch()
        client.assert_not_called()
        self.post.assert_not_called()
        self.assertIn(b"409",response)
        self.assertNotIn(b"18702",response)

    def test_empty_or_duplicate_route_header_cannot_downgrade_a_bound_request(self):
        _, client = self.codex_channel()
        model, = self.catalogue(self.endpoint).items
        packet, media = wire.packet_for(18082,{"model":self.model,"messages":[]},model=model)
        marker = b"X-SCIAuto-Provider-Route: " + model.route_sha256.encode()
        self.assertIn(marker,packet)
        for value in (b"X-SCIAuto-Provider-Route: ", marker+b"\r\n"+marker):
            with self.subTest(value=value[:24]), patch.object(wire,"packet_for",return_value=(packet.replace(marker,value),media)):
                reply = self.relay(SimpleNamespace(port=18082),{},model)
                client.assert_not_called()
                self.assertIn(b"409",reply)

    def test_native_messages_rejects_new_cc_host_even_when_upstream_spoofs_old_digest(self):
        self.model = "experiment"
        self.proxy = cc_switch_client.CCSwitchConnection("127.0.0.1",18701,stack_enabled=True)
        page = {"data":[{"id":self.model, "type":"model"}]}
        get = self.enterContext(patch.object(cc_switch_client,"_http_get_models_page",return_value=json.dumps(page).encode()))
        self.enterContext(patch.object(models._GatewayHandler,"_resolve_cc_switch_conn",
                                      return_value=replace(self.proxy,host="localhost")))
        self.choose("locked")
        model, = self.catalogue(self.endpoint).items
        page["data"][0]["sciautoRouteSha256"] = model.route_sha256
        get.return_value = json.dumps(page).encode()
        with patch.object(cc_switch_client,"open_upstream_messages_socket",side_effect=OSError) as send:
            reply = self.dispatch()
        send.assert_not_called()
        self.assertIn(b"409",reply)
        self.assertNotIn(b"localhost",reply)
        self.post.assert_not_called()

    def test_reserved_upstream_name_stays_on_cc_and_transport_errors_are_private(self):
        name = self.model
        self.model = "ccs-via-claude--"+name
        self.proxy = cc_switch_client.CCSwitchConnection("127.0.0.1",18701,stack_enabled=True,api_key="synthetic-key")
        page = json.dumps({"data":[{"id":name,"type":"model"}]}).encode()
        self.enterContext(patch.object(cc_switch_client,"_http_get_models_page",return_value=page))
        self.enterContext(patch.object(models._GatewayHandler,"_resolve_cc_switch_conn",return_value=self.proxy))
        self.choose("locked")
        with patch.object(cc_switch_client,"open_upstream_messages_socket",
                          side_effect=OSError("synthetic-key 18701")) as send:
            reply = self.dispatch()
        self.assertEqual(send.call_args.args[0],self.proxy)
        self.assertEqual(json.loads(send.call_args.args[1])["model"],name)
        self.assertIn(b"503",reply)
        self.assertNotIn(b"synthetic-key",reply)
        self.assertNotIn(b"18701",reply)
        self.post.assert_not_called()

    def test_cc_endpoint_identity_is_private_and_independent_of_key_rotation(self):
        _, client = self.codex_channel()
        listing = self.lib.models(self.pid,self.chat)
        model, = self.catalogue(self.endpoint).items
        self.assertRegex(model.route_sha256,"^[0-9a-f]{64}$")
        self.proxy = replace(self.proxy,api_key="synthetic-key")
        self.assertEqual(listing,self.lib.models(self.pid,self.chat))
        for value in ("synthetic-key","18701",model.route_sha256):
            self.assertNotIn(value,json.dumps(listing))
        self.assertIn(b"synthetic",self.dispatch())
        outbound = client.return_value.request.call_args
        self.assertEqual(outbound.kwargs["headers"]["Authorization"],"Bearer synthetic-key")
        self.assertNotIn(model.route_sha256,str(outbound))
        self.assertNotIn("X-SCIAuto-Provider-Route",str(outbound))

    def test_queued_cc_switch_model_cannot_change_protocol_before_dispatch(self):
        catalogue, client = self.codex_channel()
        def change_protocol():
            catalogue.return_value = json.dumps({"models":[{"slug":"experiment","wire_api":"responses"}]}).encode()
        with self.assertRaises(models.ChoiceError):
            self.dispatch(change_protocol)
        client.assert_not_called()
        self.post.assert_not_called()

    def test_cc_switch_codex_same_named_model_keeps_the_app_and_protocol(self):
        _, client = self.codex_channel()
        self.assertIn(b"synthetic",self.dispatch())
        client.assert_called_once_with("127.0.0.1",18701,timeout=10)
        outbound = client.return_value.request.call_args
        self.assertEqual(outbound.args,("POST","/v1/chat/completions"))
        self.assertEqual(json.loads(outbound.kwargs["body"])["model"],"experiment")
        self.post.assert_not_called()

    def test_nested_and_concurrent_requests_do_not_inherit_balanced_failover(self):
        with self.lib.selected(self.pid) as (project,lease,_):
            def scope(stage,child=""):
                return request_scope.scope(project,lease,self.chat,"sample",None,child=child,routing_stage=stage)
            def allowed():
                packet,_ = wire.packet_for(18082,{"model":self.model})
                return b"X-SCIAuto-Provider-Failover: balanced" in packet
            with scope("balanced"):
                self.assertTrue(allowed())
                with scope("balanced","reviewer"):
                    self.assertFalse(allowed())
                with scope("final_review"):
                    self.assertFalse(allowed())
                with ThreadPoolExecutor(max_workers=1) as pool:
                    self.assertFalse(pool.submit(allowed).result(timeout=2))
                self.assertTrue(allowed())
            self.assertFalse(allowed())
