"""Offline regression controls for the candidate's actual provider entry points."""
import json
from contextlib import nullcontext
from types import SimpleNamespace
from unittest import TestCase
from unittest.mock import Mock, patch

from sciauto.catalog import PublishedModel
from workbench import models
import local_images


class RouteAdmission(TestCase):
    def run_cc(self, items, proof=None):
        handler = object.__new__(models._GatewayHandler)
        endpoint = SimpleNamespace(image="test.exe", digest="0" * 64, port=0)
        owner = SimpleNamespace(port=0, check_listener=lambda: None)
        handler.server = SimpleNamespace(known_paid_ids=set(), cc_resolver=lambda: endpoint,
                                         route_authority=proof)
        handler._send_json = Mock()
        with patch.object(models, "WindowsManager", return_value=nullcontext(owner)), \
             patch.object(models, "fetch_catalog", return_value=items), \
             patch.object(models.socket, "create_connection", side_effect=OSError("offline sink")) as sink:
            handler._handle_messages(json.dumps({"model": "sample-model"}).encode())
        return handler._send_json.call_args.args[0], sink.call_count

    def test_unknown_cc_never_opens_transport(self):
        self.assertEqual(self.run_cc([]), (403, 0))

    def test_directory_label_does_not_attest_an_account(self):
        self.assertEqual(self.run_cc([PublishedModel("sample-model", "Local model")]), (403, 0))

    def test_proven_local_route_reaches_offline_recorder(self):
        row = PublishedModel("sample-model", "Local model")
        def confirm(endpoint, owner, item):
            return endpoint.port == 0 and owner.port == 0 and item == row
        self.assertEqual(self.run_cc([row], confirm), (503, 1))

    def test_model_label_deny_precedes_even_positive_route_authority(self):
        row = PublishedModel("sample-model", "A6API")
        self.assertEqual(self.run_cc([row], lambda *args: True), (403, 0))

    def test_saved_image_origin_requires_an_independent_binding(self):
        config = {"model": "sample", "base_url": "https://fixture.invalid", "api_key": "fixture"}
        with patch.object(local_images, "_custom_connection") as transport:
            with self.assertRaises(PermissionError):
                local_images._request_custom_provider(config, {"n": 1, "prompt": "fixture"}, Mock())
            transport.assert_not_called()

    def test_unverified_native_transport_refuses_before_socket_creation(self):
        from workbench import wire
        owner = SimpleNamespace(port=0, pid=0, check_listener=lambda: None)
        with patch.object(wire.socket, "create_connection") as transport:
            with self.assertRaises(PermissionError):
                wire.streaming(owner, {"model":"sample"}, PublishedModel("sample","sample"),
                               Mock(), Mock(), Mock(), Mock())
            transport.assert_not_called()

    def test_paid_official_image_without_fee_proof_refuses_before_connect(self):
        config = {"model":"gpt-image-2","base_url":"https://api.openai.com","api_key":"fixture"}
        with patch.object(local_images, "_custom_connection") as transport:
            with self.assertRaises(PermissionError):
                local_images._request_custom_provider(config, {"n":1,"prompt":"fixture"}, Mock())
            transport.assert_not_called()

    def test_unknown_paid_and_named_routes_use_canonical_sent_object(self):
        row = PublishedModel("sample-model", "Offline")
        endpoint = SimpleNamespace(image="test", digest="0"*64, port=0)
        owner = SimpleNamespace(port=0, check_listener=lambda:None, check_peer=lambda _:None)
        handler = object.__new__(models._GatewayHandler)
        handler.server = SimpleNamespace(known_paid_ids=set(),cc_resolver=lambda:endpoint,
                                        route_authority=lambda ep,proc,item:ep is endpoint and proc is owner and item==row)
        handler.request = Mock()
        upstream = Mock()
        upstream.getsockname.return_value = ("127.0.0.1",0)
        upstream.recv.return_value = b""
        with patch.object(models,"WindowsManager",return_value=nullcontext(owner)), \
             patch.object(models,"fetch_catalog",return_value=[row]), \
             patch.object(models.socket,"create_connection",return_value=nullcontext(upstream)), \
             patch.object(models.select,"select",return_value=([upstream],[],[])):
            handler._handle_messages(b'{"model":" sample-model ","messages":[]}')
        sent = upstream.sendall.call_args.args[0].split(b"\r\n\r\n",1)[1]
        self.assertEqual(json.loads(sent)["model"], row.id)
        self.assertEqual(upstream.sendall.call_count,1)

    def test_saved_image_with_host_bound_offline_proof_sends_once(self):
        from unittest.mock import MagicMock
        config={"model":"gpt-image-2","base_url":"https://api.openai.com","api_key":"fixture"}
        authority=lambda origin,model:(origin,model)==("https://api.openai.com","gpt-image-2")
        conn=MagicMock()
        conn.getresponse.return_value.status=200
        conn.getresponse.return_value.read.return_value=b"fixture"
        with patch.object(local_images,"_custom_connection",return_value=conn):
            reply=local_images._request_custom_provider(config,{"n":1,"prompt":"fixture"},lambda send:send(),authority=authority)
        self.assertEqual(reply,b"fixture")
        self.assertEqual(conn.request.call_count,1)

    def test_policy_withdrawal_and_distinct_block_counters(self):
        from workbench import telemetry, model_catalog
        telemetry.reset_all()
        self.addCleanup(telemetry.reset_all)
        row = PublishedModel("sample-model","standard")
        enabled = True
        def proof(endpoint,owner,item):
            return enabled and item == row
        self.assertEqual(self.run_cc([row], proof), (503,1))
        enabled = False
        self.assertEqual(self.run_cc([row],proof),(403,0))
        for label in ("A6.API","A-6_API"):
            self.assertTrue(model_catalog._is_paid_relay(row.id,label))
            self.assertEqual(self.run_cc([PublishedModel(row.id,label)],proof),(403,0))
        snap = telemetry.quota_ledger_snapshot()
        self.assertEqual((snap["a6apiBlockedCount"],snap["unverifiedBlockedCount"],snap["a6apiCount"]),(2,1,0))
        self.assertEqual(snap["dispatchAttempts"],{})

    def test_unregistered_endpoint_does_not_become_available_in_quota_rpc(self):
        from local_backend import Library
        lib = SimpleNamespace(endpoint=SimpleNamespace(port=0),manager=Mock())
        payload=Library._r12_quota_payload(lib)
        self.assertFalse(any(row["status"]=="admitted" for row in payload["catalog"]))
        self.assertIsNone(payload["balancedRecommendedModel"])
        lib.manager.catalogue.assert_not_called()

    def test_both_native_defaults_refuse_before_executors(self):
        runner=Mock()
        handler=object.__new__(models._GatewayHandler)
        handler.server=SimpleNamespace(native_authority=None,known_paid_ids=set(),agy_finder=lambda:"synthetic-agy",
            codex_finder=lambda:"synthetic-codex",agy_runner=runner,codex_runner=runner,cc_resolver=lambda:None)
        handler._send_json=Mock()
        handler._handle_models()
        self.assertEqual(handler._send_json.call_args.args[1]["data"],[])
        for model in ("agy-gemini--gemini-4-carbon-high","codex-oauth--gpt-6.1-sol"):
            handler._handle_messages(json.dumps({"model":model,"messages":[]}).encode())
            self.assertEqual(handler._send_json.call_args.args[0],403)
        runner.assert_not_called()

    def test_listing_and_last_send_recheck_the_same_discovery_record(self):
        from workbench import telemetry
        telemetry.reset_all()
        self.addCleanup(telemetry.reset_all)
        ep=SimpleNamespace(image="fixture",digest="0"*64,port=0)
        owner=SimpleNamespace(port=0,check_listener=lambda:None)
        clean=PublishedModel("paper-model","Local fixture")
        blocked=PublishedModel("listed-paid","A6.API")
        items=[clean,blocked]
        handler=object.__new__(models._GatewayHandler)
        handler.server=SimpleNamespace(agy_finder=lambda:None,codex_finder=lambda:None,cc_resolver=lambda:ep,
            route_authority=lambda endpoint,process,model:endpoint is ep and process is owner and model==clean)
        handler._send_json=Mock()
        with patch.object(models,"WindowsManager",return_value=nullcontext(owner)), \
             patch.object(models,"fetch_catalog",side_effect=lambda _:items), \
             patch.object(models.socket,"create_connection") as sink:
            handler._handle_models()
            result=handler._send_json.call_args.args[1]
            self.assertEqual([x["id"] for x in result["data"]],[clean.id])
            items.clear()
            for mid in (clean.id,blocked.id):
                handler._handle_messages(json.dumps({"model":mid}).encode())
                self.assertEqual(handler._send_json.call_args.args[0],403)
            sink.assert_not_called()
        snap=telemetry.quota_ledger_snapshot()
        self.assertEqual((snap["unverifiedBlockedCount"],snap["a6apiBlockedCount"],snap["a6apiCount"]),(1,1,0))

    def test_manager_and_subagent_refuse_a_missing_catalogue(self):
        from workbench.parallel_subagents import select_subagent_model
        import socket, sys
        with socket.socket() as reserved:
            reserved.bind(("127.0.0.1",0))
            endpoint=models.Endpoint(sys.executable,"0"*64,reserved.getsockname()[1])
        manager=models.Manager()
        with patch.object(manager,"connect") as connect:
            with self.assertRaises(models.ChoiceError):
                manager.catalogue(endpoint)
            connect.assert_not_called()
        with self.assertRaises(PermissionError):
            select_subagent_model("reviewer",parent_model_id="agy-gemini--gemini-4-carbon-high",catalogue=None)

    def test_r16_handoff_maintain_and_archive_clone_project_contract(self):
        import tempfile
        from pathlib import Path
        from local_backend import Library

        with tempfile.TemporaryDirectory() as tmp:
            lib = Library(Path(tmp) / "projects", [])
            src = lib.create("源课题")
            chat = lib.new_chat(src["id"])["id"]
            maint = lib.lab_resources(
                src["id"],
                "r16-handoff",
                {"action": "maintain", "chat": chat, "utilization": 0.85, "summary": "阶段性总结"},
            )
            self.assertIn("autoHandoffEnabled", maint)
            self.assertIsInstance(maint["autoHandoffEnabled"], bool)
            cloned = lib.lab_resources(
                src["id"],
                "r16-project-ops",
                {"action": "clone-project", "title": "源课题 (副本)"},
            )
            self.assertEqual(cloned["title"], "源课题 (副本)")
            self.assertNotEqual(cloned["id"], src["id"])
