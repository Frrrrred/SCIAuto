import json
from datetime import datetime, timezone, timedelta
from email.utils import format_datetime
from unittest import TestCase
from unittest.mock import patch
from uuid import uuid4

import local_bibliography as catalog
from local_backend import Library
from pathlib import Path
from tempfile import TemporaryDirectory


class InputFault(TestCase):
    def test_daily_budget_without_header_waits_until_next_utc_midnight(self):
        payload=b'{"reason":"daily_budget"}'
        received="2026-11-23T12:00:00+00:00"
        with patch.object(catalog,"fetch",return_value=({"status":429,"date":received,"retryAfter":None},payload)):
            receipt,rows=catalog.lookup("https://api.openalex.org/works?search=sky","OpenAlex")
        self.assertEqual([],rows)
        self.assertEqual("2026-11-24T00:00:00+00:00",catalog.retry_deadline(receipt).isoformat())
        self.assertEqual("daily_budget",receipt["reason"])

    def test_malformed_http_success_is_retained_and_peer_can_finish(self):
        with patch.object(catalog,"fetch",side_effect=[({"status":200},b'not-json'),({"status":200},b'{"results":[]}')]):
            receipts,rows=catalog.search("sky","all")
        self.assertEqual([],rows)
        self.assertEqual(("not-json",200,"invalid-catalogue-response"),(receipts[0]["raw"],receipts[0]["status"],receipts[0]["error"]))
        self.assertNotIn("error",receipts[1])

class TopicRecovery(TestCase):
    def setUp(self):
        self.lib = Library(Path(self.enterContext(TemporaryDirectory())), [])
        project = self.lib.create("合成主题检索")["id"]
        self.scope = (project, self.lib.new_chat(project)["id"])
        self.now = datetime.now(timezone.utc).replace(microsecond=0)
        self.when = self.enterContext(patch.object(catalog, "utcnow", return_value=self.now, create=True))
        self.calls = []
        self.limited = "Crossref"
        self.transport = self.enterContext(patch.object(catalog, "lookup", side_effect=self.answer))

    def answer(self, url, service):
        self.calls.append(service)
        receipt = dict(service=service, date=self.when.return_value.isoformat(), url=url, raw="wire", status=200)
        if service == self.limited and self.calls.count(service) == 1:
            return receipt | dict(status=429, retryAfter=format_datetime(self.now + timedelta(seconds=3), usegmt=True)), []
        doi = "10.1234/sky"
        work = catalog.record(service, service+"-id", doi, "Night sky", [], 2020, "")
        return receipt, [work]

    def query(self, topic="sky brightness"):
        return self.lib.public_search(*self.scope, "Night sky", topic, "all", str(uuid4()))

    def retry(self, key, service, attempt):
        return self.lib.public_retry(*self.scope, key, service, attempt)

    def test_same_query_retries_only_limited_source_after_deadline(self):
        first = self.query()
        key = first["id"]
        self.assertEqual(["Crossref", "OpenAlex"], self.calls)
        self.assertEqual(["OpenAlex"], [o["source"] for o in first["works"][0]["origins"]])
        self.retry(key, "Crossref", 1)
        self.assertEqual(2, len(self.calls))
        second = self.query("artificial lighting")
        self.assertTrue(second["sources"][0]["deferred"])
        self.assertNotIn("raw", second["sources"][0])
        self.assertEqual(["Crossref","OpenAlex","OpenAlex"], self.calls)
        self.when.return_value += timedelta(seconds=3)
        done = self.retry(key, "Crossref", 1)
        self.assertEqual(key, done["id"])
        self.assertEqual([429, 200, 200], [s["status"] for s in done["attempts"]])
        self.assertEqual({"Crossref", "OpenAlex"}, {o["source"] for o in done["works"][0]["origins"]})
        self.assertEqual(done,self.retry(key, "Crossref", 1))
        self.assertEqual(done,self.lib.public_results(*self.scope,key)["current"])
        self.assertEqual(["Crossref","OpenAlex","OpenAlex","Crossref"], self.calls)
        with self.assertRaises(KeyError):
            self.lib.public_retry(self.scope[0],self.lib.new_chat(self.scope[0])["id"],key,"Crossref",1)

    def test_openalex_retry_and_deferred_query_use_their_own_terms(self):
        self.limited = "OpenAlex"
        self.query()
        later = self.query("satellite photometry")
        self.when.return_value += timedelta(seconds=4)
        self.retry(later["id"], "OpenAlex", 1)
        self.assertIn("satellite+photometry", self.transport.call_args.args[0])
        self.assertEqual(["Crossref","OpenAlex","Crossref","OpenAlex"],self.calls)

    def test_initial_duplicate_has_one_dispatch_and_survives_mid_search_reopen(self):
        from concurrent.futures import ThreadPoolExecutor
        from threading import Event
        intent=str(uuid4())
        started,release=Event(),Event()
        def gate(url,service):
            if service=="OpenAlex":
                started.set()
                if not release.wait(3):
                    raise TimeoutError("fixture timeout")
            return self.answer(url,service)
        self.transport.side_effect=gate
        def submit():return self.lib.public_search(*self.scope,"question","topic","all",intent)
        with ThreadPoolExecutor(max_workers=1) as pool:
            first=pool.submit(submit)
            try:
                self.assertTrue(started.wait(2))
                state=submit()
                self.assertEqual(429,state["sources"][0]["status"])
                self.assertTrue(state["sources"][1]["pending"])
                self.assertEqual(state,self.lib.public_results(*self.scope,state["id"])["current"])
            finally:
                release.set()
            self.assertEqual(200,first.result()["sources"][1]["status"])
        self.assertEqual(["Crossref","OpenAlex"],self.calls)

    def test_pending_replay_does_not_dispatch_again(self):
        from concurrent.futures import ThreadPoolExecutor
        from threading import Event
        key=self.query()["id"]
        started,release=Event(),Event()
        self.when.return_value+=timedelta(minutes=1)
        def gated(url,service):
            started.set()
            if not release.wait(10):
                raise TimeoutError("test barrier")
            return self.answer(url,service)
        self.transport.side_effect=gated
        with ThreadPoolExecutor(max_workers=1) as pool:
            future=pool.submit(self.retry,key,"Crossref",1)
            try:
                self.assertTrue(started.wait(5))
                pending=self.retry(key,"Crossref",1)
                self.assertTrue(pending["sources"][0]["pending"])
                self.assertEqual(pending,self.lib.public_results(*self.scope,key)["current"])
            finally:
                release.set()
            self.assertEqual(200,future.result()["sources"][0]["status"])
        self.assertEqual(["Crossref","OpenAlex","Crossref"],self.calls)

    def test_unsupported_source_and_invalid_attempt_never_make_requests(self):
        key=self.query()["id"]
        self.when.return_value+=timedelta(minutes=1)
        for service,attempt in [("Crossref",True),("Crossref",0),("OpenAlex",1),("Other",0)]:
            self.assertEqual(2,len(self.retry(key,service,attempt)["attempts"]))
        self.assertEqual(2,len(self.calls))

    def test_invalid_header_defaults_but_valid_date_and_seconds_are_honored(self):
        for header, seconds in [(None,60),("bad",60),("0",0),("49160",49160),(format_datetime(self.now+timedelta(seconds=7),usegmt=True),7)]:
            with self.subTest(header=header):
                receipt=dict(service="Crossref",status=429,date=self.now.isoformat(),retryAfter=header)
                self.assertEqual(self.now+timedelta(seconds=seconds),catalog.retry_deadline(receipt))

