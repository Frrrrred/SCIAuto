"""Offline public-source contracts for the tools actually dispatched to chat."""
import io
import json
import threading
import time
import unittest
from unittest.mock import Mock, patch
from urllib.error import HTTPError, URLError
from urllib.parse import urlsplit

from workbench import agent_tools as tools


ATOM = """<feed xmlns="http://www.w3.org/2005/Atom">
<totalResults>1</totalResults>
<entry><id>https://arxiv.org/abs/2301.12345</id><title>Signal</title></entry></feed>"""
SOURCES = ["Crossref", "OpenAlex", "EuropePMC", "arXiv"]
DOI = "10.1038/example"


def lookup(url, **kwargs):
    if "crossref" in url:
        return {"message": {"total-results": 1, "items": [{"title": ["Signal"], "DOI": DOI}]}}
    if "openalex" in url:
        return {"meta": {"count": 1}, "results": [{"display_name": "Signal 2", "doi": "https://doi.org/10.1000/two"}]}
    return {"hitCount": 0, "resultList": {"result": []}}


class NativeSearch(unittest.TestCase):
    def setUp(self):
        self.owner = threading.get_ident()
        self.ctx = tools.ToolContext(None, "chat", "job", guard=self.guard)

    def guard(self):
        self.assertEqual(threading.get_ident(), self.owner, "only the owner may consult the session DB")

    def search(self, read=lookup, atom=ATOM):
        with patch.object(tools, "_http_get_json", side_effect=read), patch.object(
            tools, "_http_get_text", return_value=atom
        ):
            return tools._tool_literature_search(self.ctx, {"query": "public science", "max_results": 1})

    def test_concurrent_fetches_keep_display_order_and_report_empty(self):
        sync = threading.Barrier(4, timeout=1.5)
        urls = []

        def read(url, **kwargs):
            urls.append(url)
            sync.wait()
            return ATOM if "arxiv" in url else lookup(url)

        with patch.object(tools, "_http_get_json", side_effect=read), patch.object(
            tools, "_http_get_text", side_effect=read
        ):
            result = tools._tool_literature_search(
                self.ctx, {"query": "public science E:\\private\\data.csv 91.6547%", "max_results": 1}
            )
        self.assertTrue(result["ok"], result)
        self.assertEqual(result["query"], "public science")
        self.assertTrue(result["privacyGeneralized"])
        self.assertEqual(len({urlsplit(url).hostname for url in urls}), 4)
        self.assertNotRegex(str(urls), r"private|6547")
        self.assertEqual(result["count"], 3)
        self.assertEqual([p["source"] for p in result["papers"]], ["Crossref", "OpenAlex", "arXiv"])
        self.assertEqual(result["papers"][1]["doi"], "10.1000/two")
        self.assertEqual(result["papers"][2]["arxivId"], "2301.12345")
        coverage = result["coverage"]
        self.assertEqual(coverage["status"], "complete")
        self.assertEqual([a["source"] for a in coverage["attempts"]], SOURCES)
        self.assertEqual([a["count"] for a in coverage["attempts"]], [1, 1, 0, 1])
        self.assertEqual(coverage["attempts"][2]["state"], "empty")
        self.assertTrue(all(a["elapsedMs"] >= 0 for a in coverage["attempts"]))
        self.assertEqual(result["warnings"], [])

    def test_rate_limit_and_timeout_are_distinct_no_leak_or_retry(self):
        self.enterContext(patch("workbench.mcp_providers.search_diagnostics._COOLDOWNS", {}))
        stream = io.BytesIO(b"private error page")
        calls = []

        def read(url, **kwargs):
            calls.append(url)
            if "crossref" in url:
                raise HTTPError(url, 429, "private text", {"Retry-After": "40"}, stream)
            if "openalex" in url:
                raise URLError(TimeoutError("private proxy"))
            raise HTTPError(url, 503, "private URL", {"Retry-After": "private"}, None)

        result = self.search(read)
        self.assertEqual(len(calls), 3)
        self.assertEqual(result["count"], 1)
        self.assertTrue(stream.closed)
        self.assertNotIn("private", json.dumps(result))
        self.assertEqual(result["coverage"]["status"], "partial")
        attempts = result["coverage"]["attempts"]
        self.assertEqual(attempts[0]["state"], "rate_limited")
        self.assertEqual(attempts[0]["httpStatus"], 429)
        self.assertEqual(attempts[0]["retryAfterSeconds"], 40)
        self.assertEqual(attempts[1]["state"], "timeout")
        self.assertEqual(attempts[2]["httpStatus"], 503)
        self.assertNotIn("retryAfterSeconds", attempts[2])
        self.assertEqual(len(result["warnings"]), 3)
        retry = self.search()
        self.assertEqual(retry["coverage"]["attempts"][0]["state"], "rate_limited")

    def test_html_and_error_envelopes_are_not_empty_successes(self):
        result = self.search(lambda *a, **k: {"error": "private response"}, "<html/>")
        self.assertFalse(result["ok"])
        self.assertEqual(result["coverage"]["status"], "failed")
        self.assertEqual(len(result["warnings"]), 4)
        self.assertNotIn("private response", str(result))

    def test_limited_result_window_never_claims_full_coverage(self):
        def read(url):
            payload = lookup(url)
            if "crossref" in url:
                payload["message"]["total-results"] = 100
            if "openalex" in url:
                del payload["meta"]
            return payload

        result = self.search(read, ATOM.replace(">1<", ">70<"))
        attempts = result["coverage"]["attempts"]
        self.assertEqual(result["coverage"]["status"], "partial")
        self.assertEqual([a["state"] for a in attempts], ["partial", "unknown", "empty", "partial"])
        self.assertEqual([a.get("reportedTotal") for a in attempts], [100, None, 0, 70])
        self.assertEqual(result["warnings"], [])
        self.assertEqual(result["count"], 3)

    def test_empty_public_result_is_not_a_transport_error(self):
        with patch.object(tools, "_http_get_json", side_effect=lookup):
            result = tools._tool_literature_search(self.ctx, {"query": "public", "sources": ["europepmc"]})
        self.assertTrue(result["ok"])
        self.assertEqual(result["coverage"]["status"], "complete")
        self.assertEqual(result["count"], 0)

    def test_no_outbound_on_cancel_or_private_input(self):
        with patch.object(tools, "_http_get_json") as get, patch.object(tools, "_search_arxiv") as arxiv:
            with self.assertRaises(ValueError):
                tools._tool_literature_search(self.ctx, {"query": "E:\\private\\data.csv"})
            self.ctx.guard = lambda: self.fail("cancelled")
            with self.assertRaisesRegex(AssertionError, "cancelled"):
                tools._tool_literature_search(self.ctx, {"query": "public science"})
            get.assert_not_called()
            arxiv.assert_not_called()

    def test_selected_sources_are_case_insensitive_deduplicated_and_scoped(self):
        with patch.object(tools, "_http_get_json", side_effect=lookup) as get, \
                patch.object(tools, "_http_get_text", return_value=ATOM) as arxiv:
            result = tools._tool_literature_search(
                self.ctx, {"query": "signal", "sources": ["ArXiv", "crossREF", "arxiv"], "max_results": 1}
            )
        self.assertEqual([r["source"] for r in result["papers"]], ["arXiv", "Crossref"])
        self.assertEqual(get.call_count, 1)
        self.assertIn("api.crossref.org", get.call_args.args[0])
        self.assertEqual(arxiv.call_count, 1)

    def test_invalid_source_list_never_sends_a_query_even_to_valid_subset(self):
        with patch.object(tools, "_http_get_json") as get, patch.object(tools, "_search_arxiv") as arxiv:
            for choices in (["crossref", "unknown"], "openalex", [], None, ["arxiv", None], [""], ["arxiv"] * 5):
                with self.subTest(choices=choices), self.assertRaises(ValueError):
                    tools._tool_literature_search(self.ctx, {"query": "signal", "sources": choices})
            get.assert_not_called()
            arxiv.assert_not_called()

    def test_suspected_credentials_do_not_leave_session(self):
        with patch.object(tools, "_http_get_json") as get, patch.object(tools, "_search_arxiv") as arxiv:
            with self.assertRaises(ValueError):
                tools._tool_literature_search(self.ctx, {"query": "public Authorization: Bearer example-token-000"})
            get.assert_not_called()
            arxiv.assert_not_called()

    def test_budget_does_not_wait_for_stalled_source(self):
        from workbench.tools_pkg import literature
        finish, stopped = threading.Event(), threading.Event()

        def stall(url, **kwargs):
            if "openalex" in url:
                finish.wait(3)
                stopped.set()
            return lookup(url)

        try:
            with patch.object(literature, "SEARCH_SECONDS", 0.3):
                start = time.monotonic()
                result = self.search(stall)
                self.assertLess(time.monotonic() - start, 2)
            self.assertEqual(result["coverage"]["attempts"][1]["state"], "timeout")
            self.assertEqual(result["count"], 2)
        finally:
            finish.set()
        self.assertTrue(stopped.wait(1))
        self.assertEqual(result["count"], 2)


class DoiRead(unittest.TestCase):
    def setUp(self):
        self.ctx = tools.ToolContext(None, "chat", "job")

    def read(self, epmc, doi=DOI):
        oa = dict(doi="https://doi.org/" + doi, display_name="Synthetic",
                  abstract_inverted_index={"Evidence": [1], "Public": [0]})
        with patch.object(tools, "_http_get_json", side_effect=[epmc, oa]) as fetch:
            result = tools._tool_literature_read(self.ctx, {"identifier": DOI})
        self.assertIn("api.openalex.org/works/https://doi.org/" + DOI, fetch.call_args.args[0])
        return result

    def test_europepmc_transport_or_protocol_failure_falls_back(self):
        for first in (HTTPError("private", 503, "private", {}, None), TimeoutError("private"), {"error": "private"}):
            with self.subTest(first=type(first).__name__):
                result = self.read(first)
                self.assertTrue(result["ok"])
                self.assertEqual(result["excerpts"], ["Public Evidence"])
                self.assertEqual(result["source"], "OpenAlex")
                self.assertIn("EuropePMC", str(result["warnings"]))
                self.assertNotIn("private", str(result))

    def test_mismatched_identifier_is_not_evidence(self):
        with self.assertRaises(ValueError):
            self.read({"resultList": {"result": []}}, "10.1000/other")

    def test_access_denied_does_not_trigger_automatic_fallback(self):
        with patch.object(tools, "_http_get_json", side_effect=PermissionError) as fetch:
            with self.assertRaises(PermissionError):
                tools._tool_literature_read(self.ctx, {"identifier": DOI})
            self.assertEqual(fetch.call_count, 1)

    def test_doi_url_keeps_abstract_when_full_text_unavailable(self):
        paper = {"doi": DOI, "pmcid": "PMC123", "abstractText": "Summary"}
        with patch.object(tools, "_http_get_json", return_value={"resultList": {"result": [paper]}}) as fetch, \
                patch.object(tools, "_http_get_text", side_effect=TimeoutError) as read:
            self.ctx.guard = Mock()
            result = tools._tool_literature_read(self.ctx, {"identifier": "https://doi.org/" + DOI})
        self.assertEqual(result["source"], "EuropePMC-Abstract")
        self.assertEqual(result["excerpts"], ["Summary"])
        self.assertEqual(fetch.call_count, 1)
        read.assert_called_once_with("https://www.ebi.ac.uk/europepmc/webservices/rest/PMC123/fullTextXML")
        self.assertEqual(self.ctx.guard.call_count, 2)

    def test_guard_failure_before_full_text_cannot_be_swallowed(self):
        paper = {"doi": DOI, "pmcid": "PMC123", "abstractText": "Summary"}
        self.ctx.guard = Mock(side_effect=[None, OSError("lost lease")])
        with patch.object(tools, "_http_get_json", return_value={"resultList": {"result": [paper]}}), \
                patch.object(tools, "_http_get_text") as read:
            with self.assertRaisesRegex(OSError, "lost lease"):
                tools._tool_literature_read(self.ctx, {"identifier": DOI})
        read.assert_not_called()

    def test_private_filename_never_treated_as_a_doi(self):
        with patch.object(tools, "_http_get_json") as fetch:
            with self.assertRaises(ValueError):
                tools._tool_literature_read(self.ctx, {"identifier": "E:\\private\\data.csv"})
        fetch.assert_not_called()

    def test_full_text_with_confirmed_identifier_takes_precedence(self):
        record = {"doi": DOI, "pmcid": "PMC333", "abstractText": "Summary"}
        text = "Synthetic evidence sentence used for the full text contract."
        with patch.object(tools, "_http_get_json", return_value={"resultList": {"result": [record]}}), \
                patch.object(tools, "_http_get_text", return_value="<article><p>" + text + "</p></article>"):
            result = tools._tool_literature_read(self.ctx, {"identifier": DOI})
        self.assertEqual(result["excerpts"], [text])
        self.assertEqual(result["source"], "EuropePMC-XML")
        self.assertEqual(result["pmcid"], "PMC333")


class PublicTransport(unittest.TestCase):
    def test_invalid_ids_and_credential_urls_blocked_before_fetch(self):
        ctx = tools.ToolContext(None, "chat", "job")
        for value in ("arxiv:NOT_AN_ID", "arxiv:../../secret", "arxiv:2301.12345?secret",
                      "10.1000/data?api_key=private", "https://example.org/report?token=private",
                      "https://doi.org/10.1000/public?key=private"):
            with self.subTest(value=value), patch.object(tools, "_http_get_json") as fetch, \
                    patch.object(tools, "_http_get_text") as read:
                with self.assertRaises((ValueError, PermissionError)):
                    tools._tool_literature_read(ctx, {"identifier": value})
                fetch.assert_not_called()
                read.assert_not_called()

    def test_non_evidence_pages_fail_closed(self):
        cases = ["<title>Log in</title>Institution", "<body>Verify you are human</body>",
                 "<title>Research</title><body><script>show()</script>Loading...</body>", "%PDF-binary"]
        for markup in cases:
            with self.subTest(markup=markup), patch.object(tools, "_http_get_text", return_value=markup):
                result = tools._tool_literature_read(tools.ToolContext(None, "chat", "job"),
                                                     {"identifier": "https://example.org/a"})
                self.assertFalse(result["ok"])
                self.assertEqual(result["excerpts"], [])
                if markup in cases[:2]:
                    self.assertTrue(result["needsHumanTakeover"])

    def test_read_static_web_and_valid_arxiv(self):
        ctx = tools.ToolContext(None, "chat", "job")
        markup = "<title>Site</title><article><p>Public &amp; open.</p><script>private</script></article>"
        with patch.object(tools, "_http_get_text", return_value=markup):
            result = tools._tool_literature_read(ctx, {"identifier": "https://example.org/a"})
            self.assertEqual(result["excerpts"], ["Public & open."])
        xml = ATOM.replace("</entry>", "<summary>public record</summary></entry>")
        with patch.object(tools, "_http_get_text", return_value=xml) as read:
            result = tools._tool_literature_read(ctx, {"identifier": "arXiv:2301.12345"})
            self.assertEqual(result["excerpts"], ["public record"])
            read.assert_called_once_with("https://export.arxiv.org/api/query?id_list=2301.12345")

    def test_all_dns_answers_must_pass_and_public_ip_beats_tun(self):
        answers = [(2, 1, 0, "", (ip, 443)) for ip in ("198.18.1.20", "8.8.8.8", "127.0.0.1")]
        with patch("socket.getaddrinfo", return_value=answers):
            with self.assertRaises(PermissionError):
                tools._assert_public_http_url("https://example.org")
        with patch("socket.getaddrinfo", return_value=answers[:2]):
            self.assertEqual(tools._assert_public_http_url("https://example.org")[1], "8.8.8.8")

    def test_public_web_urls_exclude_credentials_and_nonstandard_destinations(self):
        for url in ("https://user:secret@8.8.8.8/", "https://8.8.8.8:80/",
                    "https://8.8.8.8/bad\\path", "http://8.8.8.8:1234/path", "https://224.0.0.1/path"):
            with self.subTest(url=url), self.assertRaises(PermissionError):
                tools._assert_public_http_url(url)

    def test_redirect_rechecks_destination_before_next_request(self):
        with patch.object(tools, "_build_pinned_opener") as make:
            make.return_value.open.side_effect = HTTPError(
                "https://8.8.8.8", 302, "moved", {"Location": "https://8.8.8.8:5555/paper"}, None)
            with self.assertRaises(PermissionError):
                tools._http_get_text("https://8.8.8.8")
            self.assertEqual(make.call_count, 1)
