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
