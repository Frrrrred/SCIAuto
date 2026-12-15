"""Session policy above the real project, retention and knowledge-card paths."""
from unittest import TestCase
from unittest.mock import patch

import local_hindsight as hs
from frontend.tests import test_hindsight as fixture
from sciauto.contracts import DomainError


class MentalModels(TestCase):
    def setUp(self):
        self.f = fixture.Hindsight()
        self.addCleanup(self.f.doCleanups)
        self.f.setUp()
        self.call = self.f.call
        self.bank = self.call("enable")["bank"]
        self.original = hs._exchange
        self.enterContext(patch.object(hs, "_exchange", self.exchange))
        self.model = None
        self.status = "pending"
        self.sent = []
        self.before = self.after = None

    def exchange(self, lib, session, op, bank, data, send_scope):
        if not op.startswith("mm_"):
            return self.original(lib, session, op, bank, data, send_scope)
        self.assertEqual(bank, self.bank)
        self.assertEqual(data["topic"], "methods")
        if op == "mm_get":
            return dict(model=self.model)
        if op == "mm_operation":
            return dict(status=self.status)
        if op == "mm_history":
            return dict(versions=[dict(content="earlier", updated="v1")], truncated=False)
        if self.before:
            self.before()
        for _ in range(2):  # local transport checks once for GET and again for POST
            with send_scope():
                pass
        self.sent.append(op)
        if self.after:
            self.after()
        return dict(operation=str(len(self.sent)))

    def ready(self, **overrides):
        self.status = "completed"
        self.model = dict(content="新证据", updated="v2", failed=None, stale=False,
                          results=[], unmatched=0, usage=None) | overrides

    def act(self, action="status", **args):
        return self.call("mm_"+action, topic="methods", **args)

    def preview(self, mode="auto", limit=2):
        return self.act("preview", mode=mode, limit=limit)["approval"]

    def start(self, mode="auto", limit=2):
        return self.act("confirm", approval=self.preview(mode, limit), confirmed=True)

    def test_no_default_writes_and_single_use_approval(self):
        self.assertNotIn("mental", self.f.retain())
        for limit in (True, 0, 4, -1, "2"):
            with self.assertRaises(DomainError):
                self.preview(limit=limit)
        with self.assertRaises(DomainError):
            self.call("mm_status", topic="custom")
        args = dict(approval=self.preview("create", 0), confirmed=True)
        with self.assertRaises(DomainError):
            self.call("mm_confirm", topic="overview", **args)
        with patch("time.monotonic", return_value=10**11):
            with self.assertRaises(DomainError):
                self.act("confirm", **args)
        self.assertEqual(self.sent, [])
        args = dict(approval=self.preview("create", 0), confirmed=True)
        self.assertEqual(self.act("confirm", **args)["status"], "pending")
        with self.assertRaises(DomainError):
            self.act("confirm", **args)
        self.assertEqual(self.sent, ["mm_create"])

    def test_creation_queued_updates_budget_and_read_only_observation(self):
        self.assertEqual(self.start()["remaining"], 1)
        self.assertTrue(self.f.retain()["mental"]["queued"])
        self.ready(stale=True)
        self.assertEqual(self.act()["status"], "completed")
        self.assertEqual(self.act("history")["versions"][0]["content"], "earlier")
        self.assertEqual(self.sent, ["mm_create"])
        self.assertEqual(self.act("tick")["remaining"], 0)
        self.assertNotIn("mental", self.f.retain())
        self.assertEqual(self.sent, ["mm_create", "mm_refresh"])

    def test_only_confirmed_changes_trigger_refresh_and_never_revive_after_stop(self):
        self.ready()
        self.assertEqual(self.start()["activeTopic"], "methods")
        with self.assertRaises(DomainError):
            self.call("retain", approval="no", confirmed=True)
        self.assertEqual(self.act("tick")["remaining"], 2)
        self.assertEqual(self.f.retain()["mental"]["remaining"], 1)
        self.f.retain()
        self.assertEqual(self.sent, ["mm_refresh"])
        self.assertIsNone(self.act("stop")["activeTopic"])
        self.f.retain()
        self.assertEqual(self.sent, ["mm_refresh"])

    def test_revoke_between_preflight_and_send(self):
        self.ready()
        self.start()
        self.before = lambda: self.act("stop")
        self.assertTrue(self.f.retain()["retained"])
        self.assertEqual(self.sent, [])
        self.assertIsNone(self.act()["activeTopic"])

    def test_known_preflight_rejection_does_not_leave_a_phantom_operation(self):
        self.ready(stale=True)
        def conflict():
            raise DomainError("mental_not_sent", "changed")
        self.after = conflict
        with self.assertRaises(DomainError):
            self.start()
        self.assertEqual(self.act()["status"], "ready")
        self.assertIsNone(self.act()["activeTopic"])

    def test_refresh_revokes_unadopted_preview(self):
        self.f.retain()
        self.ready(results=[self.f.item])
        review = self.act("review")
        self.start("refresh", 0)
        with self.assertRaises(DomainError):
            self.call("adopt", approval=review["approval"], confirmed=True, title="test",
                      body="test", filename=None, version=None)

    def test_manual_refresh_cannot_create_and_auto_stale_is_not_billed_twice(self):
        with self.assertRaises(DomainError):
            self.start("refresh", 0)
        self.ready(stale=True)
        self.start()
        self.assertEqual(self.act("tick")["remaining"], 1)
        self.assertEqual(self.sent, ["mm_refresh"])

    def test_ambiguous_write_stops_automatic_retries_without_losing_retention(self):
        self.ready()
        self.start()
        def lost():
            raise hs.transport.Upstream("lost")
        self.after = lost
        outcome = self.f.retain()
        self.assertTrue(outcome["retained"])
        self.assertEqual(outcome["mental"]["status"], "uncertain")
        self.assertIsNone(self.act()["activeTopic"])
        self.f.retain()
        self.assertEqual(self.sent, ["mm_refresh"])
        self.call("disable")
        self.call("enable")
        self.assertEqual(self.act()["status"], "uncertain")
        with self.assertRaises(DomainError):
            self.start()
        with self.assertRaises(DomainError):
            self.act("reconcile", confirmed=False)
        self.assertEqual(self.act("reconcile", confirmed=True)["status"], "ready")
        self.assertEqual(self.sent, ["mm_refresh"])

    def test_first_check_failure_cannot_grant_maintenance(self):
        with patch.object(hs, "_exchange", side_effect=hs.transport.Upstream("offline")):
            with self.assertRaises(DomainError):
                self.start()
        self.assertIsNone(self.act()["activeTopic"])
        self.f.retain()
        self.assertEqual(self.sent, [])

    def test_pending_work_survives_opt_out_without_reviving_grant(self):
        self.start()
        self.call("disable")
        self.call("enable")
        self.assertEqual(self.act()["status"], "pending")
        self.assertIsNone(self.act()["activeTopic"])
        with self.assertRaises(DomainError):
            self.start()
        self.assertEqual(self.sent, ["mm_create"])

    def test_unknown_evidence_is_never_adoptable_and_stale_is_blocked(self):
        self.ready()
        self.assertFalse(self.act("review")["canAdopt"])
        self.f.retain()
        self.ready(results=[self.f.item])
        review = self.act("review")
        self.assertTrue(review["canAdopt"])
        self.assertNotIn("results", self.act()["model"])
        self.ready(results=[dict(self.f.item, metadata={})])
        self.assertFalse(self.act("review")["canAdopt"])
        self.ready(stale=True)
        with self.assertRaises(DomainError):
            self.act("review")

    def test_expiry_session_and_operation_failure(self):
        approval = self.preview()
        with patch("time.monotonic", return_value=10**11):
            with self.assertRaises(DomainError):
                self.act("confirm", approval=approval, confirmed=True)
        self.start()
        self.status = "failed"
        self.assertEqual(self.act()["remaining"], 0)
        self.call("disable")
        self.call("enable")
        self.assertIsNone(self.act()["activeTopic"])
        self.assertEqual(self.sent, ["mm_create"])
