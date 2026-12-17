"""Offline search contracts. No account, user project or live HTTP required."""
import io
import json
import socket
import ssl
import unittest
from unittest.mock import Mock, patch
from urllib.error import HTTPError, URLError
from urllib.parse import unquote_plus

from workbench import research_mcp_server as server
from workbench.mcp_providers import schemas_and_sources as schemas


def search(fetcher, **params):
    args = {"query": "optics", "bypass_cache": True, **params}
    return server.dispatch_research_mcp_tool("paper_search", args, fetch_fn=fetcher)


def response(raw, status=200):
    stream = io.BytesIO(raw)
    stream.status = status
    stream.headers = {}
    return stream


class SourceDiagnostics(unittest.TestCase):
    def test_rate_limit_does_not_hide_other_records_or_echo_error_message(self):
        def mixed(url):
            if "semanticscholar" in url:
                raise HTTPError(url, 429, "confidential-response", {"Retry-After": "18"}, None)
            return {"results": [{"title": "Optics"}], "meta": {"count": 1}}

        result = search(mixed, sources=["semantic_scholar", "openalex"])
        self.assertTrue(result["ok"])
        self.assertEqual(result["coverage"]["status"], "partial")
        self.assertEqual(result["count"], 1)
        first, second = result["coverage"]["attempts"]
        self.assertEqual(first["errorCode"], "rate_limited")
        self.assertEqual((first["httpStatus"], first["retryAfterSeconds"], first["retryAfter"]), (429, 18, "18"))
        self.assertEqual(second["state"], "complete")
        self.assertNotIn("confidential-response", json.dumps(result))

    def test_failed_provider_does_not_echo_urls_or_transport_secrets(self):
        secret = "https://localhost.invalid/?token=SECRET_VALUE"
        for exc, code in ((URLError(socket.gaierror(secret)), "dns_error"),
                          (URLError(ssl.SSLError(secret)), "tls_error"),
                          (TimeoutError(secret), "timeout"), (URLError(secret), "network_error"),
                          (HTTPError(secret, 503, secret, {"Retry-After": secret}, None), "http_error"),
                          (HTTPError(secret, 403, secret, {}, None), "access_gate"),
                          (KeyError(secret), "malformed_response"), (AssertionError(secret), "provider_error")):
            with self.subTest(code=code):
                result = search(Mock(side_effect=exc), sources=["openalex"])
                attempt, = result["coverage"]["attempts"]
                self.assertEqual(attempt["errorCode"], code)
                self.assertIsNone(attempt["retryAfterSeconds"])
                self.assertNotIn("SECRET_VALUE", json.dumps(result))
                self.assertFalse(result["ok"])

    def test_challenge_and_invalid_data_are_not_empty_successes(self):
        for payload, status, code in ((b"<!DOCTYPE html><script>anubis</script>", 202, "access_gate"),
                                      (b"<html>Sign in</html>", 200, "access_gate"),
                                      (b"<html>not a collection</html>", 200, "malformed_response"),
                                      (b"{invalid", 200, "malformed_response")):
            with self.subTest(status=status, payload=payload):
                reader = Mock()
                reader.open.return_value = response(payload, status)
                with patch.object(schemas, "build_opener", return_value=reader):
                    result = search(None, sources=["dblp"])
                self.assertFalse(result["ok"])
                attempt, = result["coverage"]["attempts"]
                self.assertEqual((attempt["errorCode"], attempt["httpStatus"]), (code, status))
                self.assertEqual(reader.open.call_count, 1)
                self.assertTrue(reader.open.return_value.closed)

    def test_server_retry_after_blocks_matching_service_without_sleep(self):
        from workbench.mcp_providers import search_diagnostics as d

        reader = Mock()
        reader.open.side_effect = [HTTPError("", 429, "busy", {"Retry-After": "10"}, None),
                                   response(b'{"message":{"items":[],"total-results":0}}'),
                                   response(b'{"results":[],"meta":{"count":0}}')]
        with patch.object(d, "_COOLDOWNS", {}), patch.object(d, "monotonic", return_value=11) as clock, \
             patch.object(schemas, "build_opener", return_value=reader):
            blocked = search(None, sources=["openalex"])
            self.assertEqual(blocked["coverage"]["attempts"][0]["retryAfterSeconds"], 10)
            clock.return_value = 14
            combined = search(None, sources=["base", "crossref"])
            backoff, unaffected = combined["coverage"]["attempts"]
            self.assertEqual((backoff["state"], backoff["retryAfterSeconds"]), ("failed", 7))
            self.assertTrue(backoff["skippedDuringBackoff"])
            self.assertEqual(backoff["requests"], [])
            self.assertIsNone(backoff["httpStatus"])
            self.assertEqual(unaffected["state"], "complete")
            self.assertEqual(reader.open.call_count, 2)
            clock.return_value = 22
            self.assertTrue(search(None, sources=["openalex"])["ok"])

    def test_default_outage_uses_named_fallback_only_when_sources_unspecified(self):
        def reply(url):
            if "crossref" in url:
                return {"message":{"items":[{"title":["Research"],"DOI":"10.1101/sample"}],"total-results":1}}
            raise TimeoutError()

        automatic = search(reply)
        self.assertEqual(automatic["count"], 1)
        self.assertEqual(automatic["coverage"]["status"], "partial")
        self.assertEqual(automatic["coverage"]["fallbackSources"], ["crossref"])
        self.assertEqual(automatic["items"][0]["source"], "crossref")
        explicit = search(reply, sources=list(server.DEFAULT_SEARCH_SOURCES))
        self.assertFalse(explicit["ok"])
        self.assertNotIn("crossref", explicit["sourcesQueried"])

    def test_valid_empty_source_does_not_expand_the_default_scope(self):
        def reply(url):
            if "openalex" in url:
                return {"meta":{"count":0},"results":[]}
            raise TimeoutError()
        result = search(reply)
        self.assertEqual(result["sourcesQueried"], list(server.DEFAULT_SEARCH_SOURCES))
        self.assertEqual(result["coverage"]["status"], "partial")
        self.assertEqual(result["coverage"]["fallbackSources"], [])

    def test_rate_limit_http_date_is_numeric_and_never_echoes_headers(self):
        from workbench.mcp_providers import search_diagnostics as d
        headers = {"Retry-After": "Thu, 01 Jan 1970 00:01:00 GMT"}
        with patch.object(d, "time", return_value=24):
            failure = d.source_error(HTTPError("", 503, "server data", headers, None))
        self.assertEqual(failure["retryAfterSeconds"], 36)
        self.assertNotIn("GMT", str(failure))

    def test_malformed_fetcher_cannot_trigger_a_duplicate_network_attempt(self):
        get = Mock(side_effect=TypeError("private transport error"))
        result = search(get, sources=["pubmed"])
        self.assertFalse(result["ok"])
        self.assertEqual(result["coverage"]["attempts"][0]["errorCode"], "malformed_response")
        self.assertEqual(get.call_count, 1)

    def test_private_terms_do_not_leave_on_request_receipt_or_cached_hit(self):
        safe = "microscopy"
        first = r"microscopy C:\data\private.zip 1234567890abcdef 99.631427 /private/notes \\private\files"
        get = Mock(return_value={"meta":{"count":0},"results":[]})
        result = search(get, sources=["openalex"], query=first)
        self.assertEqual(result["query"], safe)
        self.assertTrue(result["privacyGeneralized"])
        self.assertNotIn("private", json.dumps(result))
        self.assertEqual(get.call_count, 1)
        self.assertNotIn("private", unquote_plus(get.call_args[0][0]))
        cached = search(get, sources=["openalex"], query=safe, bypass_cache=False)
        self.assertTrue(cached["cached"])
        self.assertFalse(cached["privacyGeneralized"])

    def test_reject_private_only_queries_and_invalid_filters_before_network(self):
        get = Mock()
        for params in ({"query":r"C:\data\file.tsv"}, {"query":"C:/data/file.tsv"},
                       {"year":"2024-private"}, {"year":"2026-2020"}, {"query":"x"*301}):
            with self.subTest(params=params), self.assertRaises(ValueError):
                search(get, sources=["openalex"], **params)
        get.assert_not_called()

    def test_credentials_fail_before_transport_without_echo(self):
        get = Mock()
        for secret in ("token=PRIVATE_EXAMPLE", "Bearer sample-credential", "密码：秘密", "key=PRIVATE",
                       "api_key=PRIVATE", 'access_token: PRIVATE', '{"password":"PRIVATE"}',
                       "client_secret=PRIVATE", "https://u:PRIVATE@sample.invalid/search", "api_key%3DPRIVATE",
                       "Authorization: Basic aGk=", "sk-proj-12345678901234567890", "Cookie: id=PRIVATE"):
            with self.subTest(secret=secret):
                with self.assertRaises(ValueError) as err:
                    search(get, query="microscopy " + secret, sources=["openalex"])
                self.assertNotIn(secret, str(err.exception))
        get.assert_not_called()

    def test_public_topics_about_tokens_and_keys_are_not_unconditionally_blocked(self):
        get = Mock(return_value={"results":[]})
        term = "key discovery and token embeddings"
        result = search(get, sources=["openalex"], query=term)
        self.assertEqual(result["query"], term)
        get.assert_called_once()

    def test_public_url_rejects_tokens_without_modifying_identifiers(self):
        from workbench.mcp_providers.query_privacy import reject_credentials
        reject_credentials("https://doi.org/10.1234/optics.2024.312")
        for url in ("https://example.invalid/paper?access_token=private",
                    "https://example.invalid/?secret%253Dprivate",
                    "https://example.invalid/?auth=private",
                    "https://example.invalid/files?X-Amz-Signature=private"):
            with self.subTest(url=url), self.assertRaises(ValueError):
                reject_credentials(url)

    def test_shared_privacy_contract_handles_quoted_paths_and_local_names(self):
        from workbench.mcp_providers.query_privacy import public_query
        term = r'''ProjectX optics "C:\My papers\private.tex" '/tmp/lab notes/private' '''
        result = public_query(term, private_terms=("ProjectX",))
        self.assertTrue(result["redacted"])
        self.assertEqual(result["sanitizedQuery"], "optics")
        self.assertEqual(result["originalLength"], len(term.strip()))
        self.assertFalse(public_query("public optics")["redacted"])
        self.assertEqual(public_query("https://internal.invalid/private")["sanitizedQuery"], "")

    def test_source_names_cannot_smuggle_a_url_or_private_value_into_receipts(self):
        get = Mock()
        for names in (["openalex","https://secret.invalid/?token=private"], [], {"id":"example"}):
            with self.subTest(names=names), self.assertRaises(ValueError):
                search(get, sources=names)
        get.assert_not_called()

    def test_query_text_does_not_change_transport_format(self):
        reader = Mock()
        reader.open.return_value = response(b'{"results":[],"meta":{"count":0}}')
        with patch.object(schemas, "build_opener", return_value=reader):
            result = search(None, query="export.arxiv.org", sources=["openalex"])
        self.assertTrue(result["ok"])
        self.assertEqual(reader.open.call_args[0][0].get_header("Accept"), "application/json")

    def test_proxy_opt_in_and_provider_credential_isolation(self):
        get = Mock()
        get.open.side_effect = [response(b'{}'), response(b'{}')]
        with patch.object(schemas, "build_opener", return_value=get) as build, \
             patch.dict("os.environ", {"SCIAUTO_USE_SYSTEM_PROXY":"1","CORE_API_KEY":"fixture"}):
            schemas._default_fetch("https://api.core.ac.uk/v3/search/works")
            build.assert_called_once_with()
            with patch.dict("os.environ", {"SCIAUTO_USE_SYSTEM_PROXY":"0"}):
                schemas._default_fetch("https://api.openalex.org/works")
            self.assertEqual(build.call_args[0][0].proxies, {})
        first, second = [entry[0][0] for entry in get.open.call_args_list]
        self.assertEqual(first.get_header("Authorization"), "Bearer fixture")
        self.assertNotIn("Authorization", first.headers)
        self.assertIsNone(second.get_header("Authorization"))

    def test_valid_doi_and_arxiv_identifiers_remain_searchable(self):
        for term in ("10.1038/nature14539", "1706.03762"):
            get = Mock(return_value={"results":[]})
            result = search(get, sources=["openalex"], query=term)
            self.assertEqual(result["query"], term)
            self.assertIn(term, unquote_plus(get.call_args[0][0]))
