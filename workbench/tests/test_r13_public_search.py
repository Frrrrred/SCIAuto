"""R13 public web tools through the same browser pack used by live turns."""
import json
import socket
import ssl
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch
from urllib.error import HTTPError, URLError
from urllib.parse import parse_qs, urlsplit

from workbench import agent_tools, cluster_and_browser_tools as browser


SEARCH = "sciauto_web_search"
READ = "sciauto_browser_research"
URL = "https://example.org/article"


class PublicSearchTests(unittest.TestCase):
    def setUp(self):
        root = TemporaryDirectory()
        self.addCleanup(root.cleanup)
        self.ctx = agent_tools.ToolContext(Path(root.name), "chat", "job")
        fetch = patch.object(agent_tools, "_http_get_text")
        self.fetch = fetch.start()
        self.addCleanup(fetch.stop)
        cooldowns = patch("workbench.mcp_providers.search_diagnostics._COOLDOWNS", {})
        self.cooldowns = cooldowns.start()
        self.addCleanup(cooldowns.stop)

    def call(self, **options):
        return browser.HANDLERS[SEARCH](self.ctx, {"query": "machine learning", **options})

    def read(self, url=URL):
        return browser.HANDLERS[READ](self.ctx, {"url": url})

    def test_registered_search_filters_untrusted_results_and_does_not_follow(self):
        self.assertIn(SEARCH, [s["name"] for s in browser.SCHEMAS])
        urls = ["javascript:alert(0)", "https://example.org@127.0.0.1", "https://127.0.0.1/",
                "http://a.internal/", "https://user:pwd@site.org/", "https://a.org/?access_token=bad",
                URL, URL + "#dup", "https://other.org/", "https://third.org/"]
        self.fetch.return_value = json.dumps([{"Title": "An &amp; <b>article</b>", "URL": link,
                                               "Snippet": "text <script>bad</script>"} for link in urls])
        result = json.loads(agent_tools.execute_tool(self.ctx, SEARCH, {"query": "model", "max_results": 2}))
        self.assertTrue(result["ok"], result)
        self.assertFalse(result["needsHumanTakeover"])
        self.assertEqual(result["source"], "wiby")
        self.assertEqual(result["sourceUrl"], "https://wiby.me/")
        self.assertEqual(result["scope"], "independent_static_sites")
        self.assertEqual(result["count"], 2)
        self.assertTrue(result["untrusted"])
        self.assertEqual([row["url"] for row in result["items"]], [URL, "https://other.org/"])
        self.assertEqual(result["items"][0]["title"], "An & article")
        self.assertEqual(result["items"][0]["snippet"], "text")
        self.fetch.assert_called_once()

    def test_search_sends_only_public_terms(self):
        self.fetch.return_value = "[]"
        private = self.ctx.project_path.name
        result = self.call(query=f"paper {private} 11.333 0123456789abcdef example")
        self.assertTrue(result["privacyGeneralized"])
        self.assertNotIn(private, str(result))
        dest = urlsplit(self.fetch.call_args.args[0])
        self.assertEqual(dest.netloc, "wiby.org")
        self.assertEqual(parse_qs(dest.query), {"q": ["paper example"]})
        self.assertEqual(result["status"], "empty")
        self.assertEqual(result["count"], 0)

    def test_invalid_inputs_rejected_offline(self):
        for q in (" ", "x"*301, "11.3333", r"test C:\private folder\name", "test /tmp/hidden",
                  "secret@example.org", "study token=xxx", "test Bearer xyz", "test sk-123456789ab",
                  "search https://example.org/?q=test", "test\nuser data", "test " + r"\\share\thing",
                  "Authorization: Basic YWY6YQ==", "paper github_pat_123456789123", "ssh private_key=abc"):
            with self.subTest(query=q), self.assertRaises(ValueError):
                self.call(query=q)
        with self.assertRaises(ValueError):
            self.call(provider="other")
        self.fetch.assert_not_called()

    def test_explicit_wikipedia_is_not_a_general_web_result(self):
        self.fetch.return_value = json.dumps({"query":{"search":[{"title":"机器 学习","snippet":"<b>词</b>"}]}})
        result = self.call(query="机器学习", provider="wikipedia")
        self.assertEqual(urlsplit(self.fetch.call_args.args[0]).netloc, "zh.wikipedia.org")
        self.assertEqual(result["source"], "wikipedia")
        self.assertEqual(result["scope"], "encyclopedia")
        self.assertEqual(result["items"][0]["url"],
                         "https://zh.wikipedia.org/wiki/%E6%9C%BA%E5%99%A8_%E5%AD%A6%E4%B9%A0")
        self.assertEqual(result["items"][0]["snippet"], "词")
        self.fetch.assert_called_once()

    def test_http_and_response_failures_distinguished_from_empty(self):
        for exc, status in [(HTTPError(URL, 429, "private", {}, None), "rate_limited"),
                            (HTTPError(URL, 503, "private", {}, None), "unavailable"),
                            (URLError(TimeoutError("private")), "timeout"),
                            (PermissionError("private"), "blocked")]:
            self.fetch.side_effect = exc
            self.cooldowns.clear()
            with self.subTest(status=status):
                result = self.call()
                self.assertFalse(result["ok"])
                self.assertEqual(result["count"], 0)
                self.assertEqual(result["status"], status)
                self.assertNotIn("private", str(result))
        self.fetch.side_effect = None
        for data in ("<html>provider error</html>", "{}", "[{}]", '{"error":"not available"}',
                     json.dumps([{"URL":URL,"Title":None},{"URL":URL,"Title":" "}])):
            self.fetch.return_value = data
            result = self.call()
            self.assertEqual(result["status"], "invalid_response")
            self.assertFalse(result["ok"])

    def test_no_retry_during_rate_limit(self):
        self.fetch.side_effect = HTTPError(URL, 429, "", {"Retry-After": "30"}, None)
        self.assertEqual(self.call()["retryAfterSeconds"], 30)
        self.assertEqual(self.call()["status"], "rate_limited")
        self.fetch.assert_called_once()

    def test_connection_diagnostics_keep_internal_addresses_private(self):
        failure = URLError("sensitive")
        failure.__cause__ = socket.gaierror()
        for error, status in ((failure, "dns_error"), (URLError(ssl.SSLError("sensitive")), "tls_error"),
                              (ConnectionResetError("sensitive"), "network_error")):
            self.fetch.side_effect = error
            result = self.read()
            self.assertEqual(result["status"], status)
            self.assertNotIn("sensitive", str(result))
        self.fetch.side_effect = PermissionError("sensitive")
        self.assertIn("公网", self.read()["error"])

    def test_challenge_and_login_stop_without_retry(self):
        for html in ("<div class='cf-turnstile'></div>", "<title>Sign In</title>",
                     "<title>Just a moment</title>" + " "*5000 + "cloudflare"):
            self.fetch.return_value = html
            for invoke in (self.call, self.read):
                self.fetch.reset_mock()
                result = invoke()
                self.assertFalse(result["ok"])
                self.assertTrue(result["needsHumanTakeover"])
                self.assertNotIn("excerpt", result)
                self.fetch.assert_called_once()

    def test_no_shell_or_private_page_appears_as_a_successful_read(self):
        for data in ("<title>App</title><script>load()</script>", "<body></body>", "%PDF-1.7\n...",
                     "<body>Loading…<script>go()</script></body>"):
            self.fetch.return_value = data
            self.assertFalse(self.read()["ok"])
        self.fetch.return_value = "<title>Paper</title><svg><text>bad</text></svg><p>A &amp; B</p>"
        read = self.read()
        self.assertEqual((read["title"],read["excerpt"]), ("Paper", "A & B"))
        self.assertTrue(read["untrusted"])
        self.fetch.side_effect = HTTPError(URL, 403, "sensitive", {}, None)
        result = self.read()
        self.assertEqual(result["status"], "access_denied")
        self.assertTrue(result["needsHumanTakeover"])
        self.assertNotIn("sensitive", str(result))

    def test_read_url_and_plan_boundaries(self):
        for url in ("http://127.0.0.1/", "http://224.0.0.1/", "https://example.org:8443/", "https://user:pwd@example.org/",
                    "https://example.org/?token=abc", "http://server.local", "https://example.org/?x=token%253Dabc",
                    "https://example.org/?auth=", "https://example.org/ghp_" + "a"*30):
            with self.subTest(url=url), self.assertRaises(PermissionError):
                self.read(url)
        self.ctx.plan_mode = True
        self.assertFalse(json.loads(agent_tools.execute_tool(self.ctx, SEARCH, {"query":"x"}))["ok"])
        self.fetch.assert_not_called()
