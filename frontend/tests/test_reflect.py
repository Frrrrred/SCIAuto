"""Synthetic Reflect over the paired HTTPS bridge. Never reach an external service."""
import time
from unittest import TestCase
from unittest.mock import patch

from sciauto.contracts import DomainError
from workbench.project import Busy
from frontend.tests import test_hindsight_bridge as bridges
import local_hindsight as hs


class Reflection(TestCase):
    def setUp(self):
        bridge = bridges.Paired()
        self.addCleanup(bridge.doCleanups)
        bridge.setUp()
        self.f = bridge.fx
        self.call = self.f.call
        self.bank = self.call("enable")["bank"]
        self.f.retain()
        self.f.api.reply = self.reply
        self.fact = dict(self.f.item, text="private raw fact")
        self.response = dict(text="建议核查稳健性。", based_on={"memories":[self.fact,self.fact]},
                             usage={"total_tokens":23,"private":"secret"}, trace={"hidden":"internal"})
        self.params = dict(filename=None,version=None,title="回归分析",body="结论待验证。",confirmed=True)

    def reply(self, path, payload):
        if path.endswith("/reflect"):
            return 200,self.response
        return self.f.reply(path,payload)

    def preview(self):
        return self.call("reflect_preview",query="是否有冲突？")

    def reflect(self):
        return self.call("reflect",approval=self.preview()["approval"],confirmed=True)

    def adopt(self, **kw):
        return self.call("adopt",approval=self.reflect()["approval"],**(self.params|kw))["card"]

    def test_one_time_review_and_bounded_evidence_projection(self):
        n=len(self.f.api.calls)
        prepared=self.preview()
        self.assertEqual(prepared["bank"],self.bank)
        self.assertEqual(n,len(self.f.api.calls))
        self.assertIn("是否有冲突？",prepared["content"])
        res=self.call("reflect",confirmed=True,approval=prepared["approval"])
        path,body,_ = self.f.api.calls[-1]
        self.assertEqual(path,"/v1/default/banks/"+self.bank+"/reflect")
        self.assertEqual(body["query"],prepared["content"])
        self.assertEqual(body["include"],{"facts":{}})
        self.assertEqual(body["fact_types"],["world","experience"])
        self.assertTrue(body["exclude_mental_models"])
        self.assertNotIn(self.f.fields["body"],str(body))
        self.assertEqual(res["text"],self.response["text"])
        self.assertEqual(res["usage"],{"total_tokens":23})
        self.assertEqual(res["sources"],[{k:self.f.note[k] for k in ("filename","title","version")}])
        self.assertTrue(res["canAdopt"])
        self.assertEqual(res["unmatched"],0)
        for sensitive in ("internal","private","secret","raw fact","document_id"):
            self.assertNotIn(sensitive,str(res))
        with self.assertRaises(DomainError):
            self.call("reflect",confirmed=True,approval=prepared["approval"])
        self.assertEqual(n+1,len(self.f.api.calls))
        self.assertFalse(self.call("knowledge")["cards"])

    def test_wrong_bank_expiry_and_secret_input_fail_before_transmission(self):
        for text in ("", "y"*513, "api_key = synthetic", "Authorization: Bearer synthetic", "password=12345"):
            with self.assertRaises(ValueError):
                self.call("reflect_preview",query=text)
        token=self.preview()["approval"]
        other=self.f.lib.create("Other synthetic")["id"]
        self.call("enable",key=other)
        with self.assertRaises(DomainError):
            self.call("reflect",key=other,confirmed=True,approval=token)
        with patch.object(hs.time,"monotonic",return_value=time.monotonic()+180):
            with self.assertRaises(DomainError):
                self.call("reflect",approval=token,confirmed=True)
        self.assertFalse(any(p.endswith("/reflect") for p,*_ in self.f.api.calls))

    def test_unverified_unusable_or_external_evidence_cannot_be_adopted(self):
        for base in ({}, {"memories":[]}, {"memories":[dict(self.fact,metadata={})]},
                     {"memories":[self.fact,dict(self.fact,metadata={})]},
                     {"memories":[self.fact,dict(self.fact,document_id="sci-"+"a"*64)]},
                     {"memories":[self.fact],"mental_models":[{}]},
                     {"memories":[self.fact],"directives":[{}]}):
            self.response["based_on"]=base
            data=self.reflect()
            self.assertFalse(data["canAdopt"])
            self.assertIsNone(data["approval"])
            with self.assertRaises(ValueError):
                self.call("adopt",approval=None,**self.params)

    def test_no_replay_while_waiting_for_service(self):
        prepared = self.preview()
        attempt = dict(approval=prepared["approval"], confirmed=True)
        original = self.reply
        def concurrent(path, data):
            self.f.api.reply = original
            try:
                self.call("reflect", **attempt)
            except DomainError:
                pass
            return original(path, data)
        self.f.api.reply = concurrent
        self.assertTrue(self.call("reflect", **attempt)["canAdopt"])
        self.assertEqual(sum(p.endswith("/reflect") for p,*_ in self.f.api.calls),1)

    def test_write_requires_new_confirmation_and_current_sources(self):
        t=self.reflect()["approval"]
        with self.assertRaises(ValueError):
            self.call("adopt",approval=t,**(self.params|dict(confirmed=False)))
        t=self.reflect()["approval"]
        self.f.lib.save_memory(self.f.key,self.f.note["filename"],self.f.note["version"],
                               self.f.fields|{"body":"已修订"})
        with self.assertRaises(Busy):
            self.call("adopt",approval=t,**self.params)
        self.assertFalse(self.reflect()["canAdopt"])
        self.assertEqual(self.call("knowledge")["cards"],[])

    def test_revision_archive_and_restore_offline_without_reindex(self):
        card=self.adopt()
        self.assertEqual(card["query"],"是否有冲突？")
        self.assertEqual(card["body"],self.params["body"])
        self.assertEqual(card["status"],"current")
        name=card["filename"]
        with self.assertRaises(ValueError):
            self.call("preview",filename=name,version=card["version"])
        revised=self.adopt(filename=name,version=card["version"],body="新分析")
        self.call("disable")
        n=len(self.f.api.calls)
        archived=self.call("archive",filename=name,version=revised["version"],confirmed=True)["card"]
        self.assertEqual(archived["status"],"archived")
        restored=self.call("restore",filename=name,version=archived["version"],
                           target=card["version"],confirmed=True)["card"]
        self.assertEqual(restored["body"],card["body"])
        self.assertNotEqual(restored["version"],card["version"])
        self.assertEqual([r["revision"] for r in self.call("history",filename=name)["cards"]],[4,3,2,1])
        self.assertEqual(self.call("knowledge")["cards"],[restored])
        self.assertEqual(n,len(self.f.api.calls))
        self.assertEqual(sum(p.endswith("/memories") for p,*_ in self.f.api.calls),1)

    def test_revoked_in_flight_is_discarded_and_preview_does_not_reactivate(self):
        original=self.reply
        def shutdown(path,data):
            if path.endswith("/reflect"):
                self.call("disable")
            return original(path,data)
        self.f.api.reply=shutdown
        with self.assertRaises(DomainError):
            self.reflect()
        self.assertFalse(self.call("status")["enabled"])
        self.f.api.reply=original
        self.call("enable")
        token=self.reflect()["approval"]
        self.call("disable")
        self.call("enable")
        with self.assertRaises(DomainError):
            self.call("adopt",approval=token,**self.params)

    def test_confirmed_knowledge_changes_refresh_the_rail_once(self):
        with patch.object(self.f.lib,"_publish_event") as events:
            card=self.adopt()
            self.call("knowledge")
            self.call("history",filename=card["filename"])
            self.assertEqual([c.args[0] for c in events.call_args_list],["rail"])
            self.assertEqual(events.call_args.kwargs["project"],self.f.key)

    def test_safe_mode_and_approval_replay(self):
        token=self.reflect()["approval"]
        self.f.lib.safe_mode=True
        with self.assertRaises(DomainError):
            self.call("adopt",approval=token,**self.params)
        self.f.lib.safe_mode=False
        card=self.call("adopt",approval=token,**self.params)["card"]
        with self.assertRaises(DomainError):
            self.call("adopt",approval=token,**self.params)
        with self.assertRaises(DomainError):
            self.call("archive",filename=card["filename"],version=card["version"],confirmed=1)
        self.assertEqual(len(self.call("knowledge")["cards"]),1)

    def test_completion_after_confirmation_window_does_not_spend_again(self):
        clock = time.monotonic()
        original = self.reply
        def slow(path, body):
            if path.endswith("/reflect"):
                timer.return_value = clock + 150
            return original(path, body)
        self.f.api.reply = slow
        with patch("local_reflection.time") as timer_module:
            timer = timer_module.monotonic
            timer.return_value = clock
            prepared = self.preview()
            timer.return_value = clock + 110
            answer = self.call("reflect",approval=prepared["approval"],confirmed=True)
        self.assertTrue(answer["canAdopt"])
        self.assertEqual(sum(p.endswith("/reflect") for p,*_ in self.f.api.calls),1)
