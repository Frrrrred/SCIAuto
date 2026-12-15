"""Older desktop clients cannot restore the retired CC Switch account bridge."""
import sqlite3
import unittest
from unittest.mock import patch
from local_backend import Library
from sciauto.contracts import DomainError
from workbench.tests import test_cc_linked as fixture


class DesktopAggregation(unittest.TestCase):
    def setUp(self):
        self.env = fixture.AggregateOnly()
        self.addCleanup(self.env.doCleanups)
        self.env.setUp()
        self.lib = Library(self.env.home / "projects", [], self.env.endpoint)
        self.project = self.lib.create("Synthetic")["id"]

    def test_retired_account_rpcs_have_no_access_to_the_database_or_network(self):
        for op in ("cc_list","cc_attach","cc_trial","cc_revoke"):
            with self.subTest(op=op), patch("sqlite3.connect", wraps=sqlite3.connect) as connect:
                with self.assertRaises(DomainError) as caught:
                    self.lib.model_providers_rpc(self.project, op, {"confirmed": True})
                self.assertEqual(caught.exception.code, "unsupported_op")
                self.assertFalse(any("cc-switch.db" in str(call) for call in connect.call_args_list))
        self.assertFalse(self.env.proxy.reads or self.env.proxy.sent)

    def test_desktop_status_only_returns_the_aggregate_catalogue(self):
        state = self.lib.model_providers_rpc(self.project, "status_live", {})["gateway"]
        self.assertEqual(state["localProxyModelCount"], 2)
        self.assertNotIn("manualModels", state)
        self.assertNotIn("suggestedModels", state)
        self.assertFalse(self.env.proxy.sent)

    def test_only_managing_pair_can_save_or_list_host_harness(self):
        from unittest.mock import Mock
        from workbench.tests.test_dsh_channel import FORM
        pair = self.lib._host_pair = Mock(allowed=frozenset({"*"}))
        record = {"protocol":"deepseek_harness", "id":"scidsh-"+"a"*32, "models":FORM["models"]}
        pair.host_providers_status.return_value = {
            "ccSwitch":{"models":[]}, "customProviders":[record, {"id":"other", "protocol":"ollama"}]}
        status = self.lib.model_providers_rpc(self.project, "status")
        self.assertIn(record, status["customProviders"])
        self.assertNotIn("other", [p["id"] for p in status["customProviders"]])
        for op in ("probe", "save", "toggle", "delete"):
            payload = FORM if op in ("probe", "save") else {"id":record["id"]}
            self.lib.model_providers_rpc(self.project, op, payload)
            pair.host_providers_action.assert_called_with("dsh_"+op,payload)
        pair.allowed = frozenset({"ccs-via-official--demo"})
        with self.assertRaisesRegex(DomainError,"不允许"):
            self.lib.model_providers_rpc(self.project, "save", FORM)
        self.assertEqual(pair.host_providers_action.call_count,4)
