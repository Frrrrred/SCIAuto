import json
from pathlib import Path
from unittest.mock import patch
from local_backend import Library
from sciauto.contracts import DomainError
from workbench.tests import test_cc_linked as fixture
import unittest


class DesktopGrant(unittest.TestCase):
    def setUp(self):
        self.env = fixture.LinkedAccounts()
        self.addCleanup(self.env.doCleanups)
        self.env.setUp()
        self.lib = Library(self.env.home / "projects", [], self.env.endpoint)
        self.project = self.lib.create("Synthetic")["id"]

    def action(self, op, **fields):
        return self.lib.model_providers_rpc(self.project,"cc_"+op,fields)

    def test_owner_can_call_the_same_route_the_picker_offers_and_revoke_it(self):
        options = self.action("list")["accounts"]
        row = next(r for r in options if r["name"]=="first")
        linked, = self.action("attach",ref=row["ref"],confirmed=True,models=["shared"])["linked"]
        model = "hub-"+linked["id"]+"--shared"
        with self.assertRaises(DomainError):
            self.action("trial",model=model)
        self.assertFalse(self.env.proxy.sent)
        result = self.action("trial",model=model,confirmed=True)
        self.assertTrue(result["ok"])
        self.assertNotIn("fixture-",json.dumps(result))
        self.assertEqual(len(self.env.proxy.sent),1)
        path, body, headers = self.env.proxy.sent[0]
        self.assertEqual((path,body["model"],headers["Authorization"]),("/v1/responses","shared","Bearer fixture-A"))
        self.assertNotIn(self.project,json.dumps(body))
        self.assertEqual(self.action("revoke",id=linked["id"])["linked"],[])
        with self.assertRaises(DomainError):
            self.action("trial",model=model,confirmed=True)
        self.assertEqual(len(self.env.proxy.sent),1)

    def test_paired_hosts_have_no_access_to_local_account_grants(self):
        with patch.object(self.lib,"_host_pair",object(),create=True):
            with self.assertRaises(DomainError) as caught:
                self.action("list")
        self.assertEqual(caught.exception.http_status,403)
