"""Pinned 1.1.0 API contracts, with no real service, keys, or network calls."""
from contextlib import contextmanager
import json
from unittest import TestCase
from unittest.mock import MagicMock, patch

from sciauto.contracts import DomainError
from workbench import hindsight_transport as transport, mental_transport as mental

BANK = "sciauto-" + "a" * 32
BASE = "/v1/default/banks/" + BANK
MODELS = BASE + "/mental-models"
MODEL = MODELS + "/sciauto-overview-v1"
OP = "69ca5cb0-ae63-49a6-ba01-a7d15aea48cf"
WHEN = "2026-12-15T05:50:32.024+00:00"


class MentalTransport(TestCase):
    def setUp(self):
        self.connection = self.enterContext(patch.object(transport, "HTTPConnection"))
        self.enterContext(patch.object(transport, "_headers", return_value={"Accept":"application/json"}))
        self.conn = self.connection.return_value
        self.responses = []
        self.conn.getresponse.side_effect = self.responses
        self.data = {"topic": "overview"}

    def reply(self, data, status=200):
        reply = MagicMock(status=status)
        reply.__enter__.return_value = reply
        reply.read.return_value = json.dumps(data).encode()
        self.responses.append(reply)

    def model(self, **changes):
        return dict(mental.template("overview"), bank_id=BANK, content="Summary", tags=[]) | changes

    def call(self, op, **data):
        return transport.request(op, BANK, self.data | data)

    def calls(self):
        return [(c.args[0], c.args[1], json.loads(c.args[2]) if c.args[2] else None)
                for c in self.conn.request.call_args_list]

    def test_only_fixed_topics_and_exact_fields_before_connection(self):
        for topic in ("overview", "methods", "evidence"):
            tpl = mental.template(topic)
            self.assertEqual(tpl["id"], "sciauto-" + topic + "-v1")
            self.assertEqual(tpl["max_tokens"], 1024)
            trigger = tpl["trigger"]
            self.assertIs(trigger["refresh_after_consolidation"], False)
            self.assertIs(trigger["keep_trace"], False)
            self.assertIs(trigger["exclude_mental_models"], True)
            self.assertEqual(trigger["fact_types"], ["world", "experience"])
            self.assertEqual((trigger["mode"], trigger["budget"]), ("delta", "low"))
            self.assertFalse(trigger.get("refresh_cron") or trigger.get("full_refresh_cron"))
        for op, data in [
            ("mm_get", dict(topic="../overview")), ("mm_get", {}), ("mm_get", dict(topic=["overview"])),
            ("mm_create", dict(self.data, trigger={})), ("mm_create", dict(self.data, source_query="query")),
            ("mm_refresh", dict(self.data, url="https://example.org")),
            ("mm_operation", dict(self.data, operation="../operations")), ("mm_operation", self.data),
            ("mm_history", dict(self.data, operation=OP)), ("mm_delete", self.data),
        ]:
            with self.subTest(op=op), self.assertRaises(DomainError):
                transport.request(op, BANK, data)
        self.connection.assert_not_called()

    def test_create_only_once_when_absent_and_refresh_has_no_full_override(self):
        self.reply({"detail": "missing"}, 404)
        self.reply(dict(mental_model_id="sciauto-overview-v1", operation_id=OP))
        self.assertEqual(self.call("mm_create"), {"operation": OP})
        self.reply(self.model(trigger=mental.template("overview")["trigger"] | {"refresh_cron": None}))
        self.reply(dict(operation_id=OP, status="queued"))
        self.assertEqual(self.call("mm_refresh"), {"operation": OP})
        self.assertEqual(self.calls(), [
            ("GET", MODEL, None), ("POST", MODELS, mental.template("overview")),
            ("GET", MODEL, None), ("POST", MODEL + "/refresh", {}),
        ])
        self.assertTrue(all(c.args[0] == "127.0.0.1" for c in self.connection.call_args_list))

    def test_same_id_does_not_permit_foreign_definition_or_automatic_refresh(self):
        trigger = mental.template("overview")["trigger"]
        for unsafe in ({"refresh_cron": "1 2 3 4 5"}, {"full_refresh_cron": "hourly"},
                       {"keep_trace": True}, {"refresh_after_consolidation": True},
                       {"exclude_mental_models": 1}, {"fact_types":["observation"]}, {"custom": "x"}):
            self.reply(self.model(trigger=trigger | unsafe))
            with self.assertRaisesRegex(DomainError, "触发器") as failure:
                self.call("mm_refresh")
            self.assertEqual(failure.exception.code, "mental_not_sent")
        for unsafe in (dict(bank_id="foreign"), dict(name="altered"), dict(id="other"),
                       dict(tags=["foreign"]), dict(max_tokens=1025), dict(source_query="other")):
            self.reply(self.model(**unsafe))
            with self.assertRaises(DomainError) as failure:
                self.call("mm_refresh")
            self.assertEqual(failure.exception.code, "mental_not_sent")
        self.reply(self.model())
        with self.assertRaises(DomainError) as failure:
            self.call("mm_create")
        self.assertEqual(failure.exception.code, "mental_not_sent")
        self.assertTrue(all(c[0] == "GET" for c in self.calls()))

    def test_project_only_safe_fields_and_count_ungrounded_facts(self):
        ref = {"document_id": "sci-" + "a"*64, "metadata":{"sciauto_revision":"b"*64}}
        # 1.1.0 stores grouped facts with only id/text/type/context, not document provenance.
        bare = dict(id="abc", text="PRIVATE", type="world", context="PRIVATE")
        attached = dict(ref, text="PRIVATE", trace=["PRIVATE"])
        rr = dict(based_on=dict(world=[bare, attached], experience=[bare], directives=[bare]),
                  trace="PRIVATE", usage=dict(total_tokens=14, raw="PRIVATE"))
        self.reply(self.model(is_stale=True, last_refreshed_at=WHEN, reflect_response=rr))
        model = self.call("mm_get")["model"]
        self.assertEqual(model, dict(content="Summary", stale=True, updated=WHEN, failed=None,
                                     results=[ref], unmatched=3, usage={"total_tokens":14}))
        self.reply(self.model(content="", reflect_response=None))
        self.assertEqual(self.call("mm_get")["model"]["content"], "")

    def test_history_only_real_bounded_versions(self):
        self.reply(self.model())
        one = dict(previous_content="First", changed_at=WHEN, previous_reflect_response={"trace": "PRIVATE"})
        self.reply([dict(kind="refresh_failed", error_message="PRIVATE"), dict(previous_content=""), one] +
                   [dict(one, previous_content=str(i)) for i in range(15)])
        result = self.call("mm_history")
        self.assertEqual(self.calls()[-1], ("GET", MODEL + "/history", None))
        self.assertTrue(result["truncated"])
        self.assertEqual(len(result["versions"]), 10)
        self.assertEqual(result["versions"][0], {"content":"First", "updated":WHEN})
        self.assertNotIn("PRIVATE", str(result))

    def test_mismatched_boundaries_and_partial_evidence_fail_closed(self):
        ref = {"document_id": "sci-" + "d"*64, "metadata":{"sciauto_revision":"e"*64}}
        response = {"based_on":{"memories":[dict(ref, type="observation"), ref]},
                    "mental_models":[{"content":"PRIVATE"}]}
        self.reply(self.model(reflect_response=response))
        model = self.call("mm_get")["model"]
        self.assertEqual(model["results"], [ref])
        self.assertEqual(model["unmatched"], 2)
        self.reply(self.model())
        self.reply([dict(bank_id="other", previous_content="PRIVATE", changed_at=WHEN)])
        with self.assertRaises(transport.Upstream):
            self.call("mm_history")
        self.reply(self.model())
        self.reply(dict(operation_id=OP, status="queued", mental_model_id="other"))
        with self.assertRaises(transport.Upstream):
            self.call("mm_refresh")

    def test_only_valid_bounded_payloads_and_no_error_echo(self):
        self.reply(self.model(content="测" * 8000, last_refresh_failed_at=WHEN))
        boundary = self.call("mm_get")["model"]
        self.assertEqual((len(boundary["content"]), boundary["failed"]), (8000, WHEN))
        for invalid in [dict(content="x" * 8001), dict(content="private\0value"),
                        dict(is_stale=1), dict(last_refresh_failed_at="PRIVATE"), dict(is_knowledge_page=True),
                        dict(reflect_response={"based_on":{"world": "PRIVATE"}}), dict(source_query=None)]:
            self.reply(self.model(**invalid))
            with self.assertRaises(transport.Upstream) as error:
                self.call("mm_get")
            self.assertNotIn("PRIVATE", str(error.exception))
        for code in [302, 403, 500]:
            self.reply({"error":"PRIVATE"}, code)
            with self.assertRaises(transport.Upstream) as error:
                self.call("mm_get")
            self.assertNotIn("PRIVATE", str(error.exception))
        self.reply(self.model())
        self.reply({"versions":[]})
        with self.assertRaises(transport.Upstream):
            self.call("mm_history")

    def test_operation_scope_and_normalization(self):
        op = dict(operation_id=OP, mental_model_id="sciauto-overview-v1", operation_type="refresh_mental_model",
                  task_payload={"private":"PRIVATE"}, error_message="PRIVATE")
        for status in ("pending", "processing", "completed", "failed", "cancelled"):
            self.reply(dict(op, status=status))
            self.assertEqual(self.call("mm_operation", operation=OP),
                             {"status": "running" if status == "processing" else status})
        self.assertEqual(self.calls()[-1], ("GET", BASE + "/operations/" + OP, None))
        for invalid in (dict(operation_id=OP.upper()), dict(mental_model_id="other"), dict(operation_type="retain"),
                        dict(status="fake"), dict(bank_id="foreign")):
            self.reply(dict(op, status="completed") | invalid)
            with self.assertRaises(transport.Upstream):
                self.call("mm_operation", operation=OP)

    def test_missing_model_and_operation_are_not_successful_mutations(self):
        self.reply({}, 404)
        self.assertEqual(self.call("mm_get"), {"model": None})
        self.reply({}, 404)
        with self.assertRaises(DomainError) as failure:
            self.call("mm_refresh")
        self.assertEqual(failure.exception.code, "mental_not_sent")
        self.reply(dict(operation_id=OP, status="not_found"))
        self.assertEqual(self.call("mm_operation", operation=OP), {"status":"not_found"})
        self.reply({}, 404)
        self.assertEqual(self.call("mm_operation", operation=OP), {"status":"not_found"})
        self.reply({}, 404)
        self.reply(dict(operation_id="injected", mental_model_id="sciauto-overview-v1"))
        with self.assertRaises(transport.Upstream):
            self.call("mm_create")

    def test_preflight_authorization_does_not_charge_or_misreport_lost_submissions(self):
        events = []
        @contextmanager
        def sending():
            events.append("charged")
            yield
        @contextmanager
        def check():
            events.append("checked")
            yield
        sending.preflight = check
        self.reply(self.model())
        with self.assertRaises(DomainError) as failure:
            transport.request("mm_create", BANK, self.data, send_scope=sending)
        self.assertEqual(failure.exception.code, "mental_not_sent")
        self.assertEqual(events, ["checked"])
        self.responses.append(TimeoutError())
        with self.assertRaises(DomainError) as failure:
            self.call("mm_refresh")
        self.assertEqual(failure.exception.to_payload()["code"], "mental_not_sent")
        self.reply(self.model())
        self.responses.append(TimeoutError())
        with self.assertRaises(DomainError) as failure:
            transport.request("mm_refresh", BANK, self.data, send_scope=sending)
        self.assertEqual(failure.exception.code, "hindsight_upstream")
        self.assertEqual(events, ["checked", "checked", "charged"])
        self.assertEqual([c[0] for c in self.calls()], ["GET", "GET", "GET", "POST"])

    def test_each_send_rechecks_the_grant_and_never_retries_a_lost_submission(self):
        self.reply(self.model())
        checked = []
        @contextmanager
        def scope():
            checked.append(True)
            if len(checked) == 2:
                raise PermissionError("revoked")
            yield
        with self.assertRaises(PermissionError):
            transport.request("mm_refresh", BANK, self.data, send_scope=scope)
        self.assertEqual(self.calls(), [("GET", MODEL, None)])
        self.reply(self.model())
        self.responses.append(TimeoutError())
        with self.assertRaises(transport.Upstream):
            self.call("mm_refresh")
        self.assertEqual([c[0] for c in self.calls()], ["GET", "GET", "POST"])
