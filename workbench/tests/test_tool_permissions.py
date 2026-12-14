import sqlite3
import unittest
import json
from uuid import NAMESPACE_URL, uuid5
from workbench import tool_permissions as perms

class ToolPermission(unittest.TestCase):
    def setUp(self):
        self.db=sqlite3.connect(":memory:")
        self.addCleanup(self.db.close)
        self.db.row_factory=sqlite3.Row
        self.scope=("c","actor",7)
        self.tool="terminal"
        self.input={"argv":["sciauto-csv","fields"]}
    def policy(self,mode,rev):
        return perms.set_policy(self.db,self.scope,self.tool,mode,rev)
    def request(self):
        return perms.request(self.db,self.scope,"goal","step",self.tool,self.input,now=10)
    def test_allow_is_bound_to_one_request_and_revocation_is_final(self):
        self.policy("ask",0)
        ticket=self.request()
        self.assertEqual("pending",ticket["status"])
        with self.assertRaises(PermissionError):perms.start(self.db,self.scope,ticket["id"],now=11)
        perms.answer(self.db,self.scope,ticket["id"],"allow",0,now=11)
        active=perms.start(self.db,self.scope,ticket["id"],now=12)
        perms.check(self.db,self.scope,active)
        perms.answer(self.db,self.scope,ticket["id"],"revoke",1,now=12)
        self.policy("allow",1)
        with self.assertRaises(PermissionError):perms.check(self.db,self.scope,active)
        with self.assertRaises(PermissionError):perms.start(self.db,self.scope,ticket["id"],now=12)
    def test_defaults_idempotence_and_stale_decisions(self):
        p=perms.policy(self.db,self.scope,self.tool)
        self.assertEqual({"mode":"project","revision":0},p)
        self.policy("ask",0)
        with self.assertRaises(PermissionError):self.policy("allow",0)
        t=self.request()
        self.assertEqual(t,self.request())
        with self.assertRaises(PermissionError):
            perms.request(self.db,self.scope,"goal","step",self.tool,{"argv":["changed"]})
        allowed=perms.answer(self.db,self.scope,t["id"],"allow",0,now=12)
        self.assertEqual(allowed,perms.answer(self.db,self.scope,t["id"],"allow",0,now=13))
        active=perms.start(self.db,self.scope,t["id"],now=14)
        perms.complete(self.db,self.scope,active)
        with self.assertRaises(PermissionError):perms.start(self.db,self.scope,t["id"],now=15)
        self.assertEqual("done",perms.listing(self.db,self.scope)["calls"][0]["status"])
        self.assertFalse(perms.listing(self.db,("other","actor",7))["calls"])

    def test_denied_policy_and_wrong_actions_never_admit(self):
        self.policy("deny",0)
        t=self.request()
        self.assertEqual("denied",t["status"])
        with self.assertRaises(PermissionError):perms.start(self.db,self.scope,t["id"],now=12)
        with self.assertRaises(ValueError):perms.policy(self.db,self.scope,"unregistered")
        with self.assertRaises(ValueError):self.policy("unsafe",1)
        with self.assertRaises(ValueError):perms.answer(self.db,self.scope,t["id"],"wrong",0)

    def test_revocation_then_grant_cannot_publish_old_call(self):
        self.policy("allow",0)
        old=perms.start(self.db,self.scope,self.request()["id"],now=12)
        self.policy("deny",1);self.policy("allow",2)
        with self.assertRaises(PermissionError):perms.complete(self.db,self.scope,old)
        next_call=perms.request(self.db,self.scope,"goal","another",self.tool,self.input)
        self.assertNotEqual(next_call["id"],old["id"])
        self.assertEqual("allowed",next_call["status"])
        self.assertEqual("revoked",perms.get(self.db,self.scope,old["id"])["status"])

    def test_receipt_is_stable_for_reordered_unicode_input_and_has_valid_json(self):
        who=("会话","actor",7)
        args={"乙":3,"a":2}
        row=perms.request(self.db,who,"job","step","terminal",args,now=10)
        key=uuid5(NAMESPACE_URL,json.dumps([*who,"job","step"],ensure_ascii=False)).hex
        self.assertEqual(key,row["id"])
        self.assertEqual('{"a":2,"乙":3}',row["input"])
        self.assertEqual(row,perms.request(self.db,who,"job","step","terminal",{"a":2,"乙":3},now=10))
        with self.assertRaises(ValueError):
            perms.request(self.db,who,"job","bad","terminal",{"number":float("nan")},now=10)

    def test_idempotent_answer_requires_both_same_revision_and_same_decision(self):
        self.assertEqual({"mode":"ask","revision":1},self.policy("ask",0))
        self.assertEqual({"mode":"ask","revision":1},perms.policy(self.db,self.scope,self.tool))
        ticket=self.request()
        perms.answer(self.db,self.scope,ticket["id"],"allow",0,now=12)
        with self.assertRaises(PermissionError):perms.answer(self.db,self.scope,ticket["id"],"deny",0,now=13)
        with self.assertRaises(PermissionError):perms.answer(self.db,self.scope,ticket["id"],"allow",10,now=13)

    def test_denied_expired_and_other_scopes(self):
        self.policy("ask",0);t=self.request()["id"]
        with self.assertRaises(PermissionError):perms.answer(self.db,("other","actor",7),t,"allow",0,now=10)
        with self.assertRaises(PermissionError):perms.answer(self.db,("c","actor",8),t,"allow",0,now=10)
        self.assertEqual("expired",perms.get(self.db,self.scope,t,now=610)["status"])
        with self.assertRaises(PermissionError):perms.answer(self.db,self.scope,t,"allow",0,now=611)
