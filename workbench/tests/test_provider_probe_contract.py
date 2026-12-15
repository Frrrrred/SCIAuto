"""Offline public contracts for provider discovery. No network or user credentials."""
import http.client
import io
import json
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import Mock, patch

from workbench import provider_hub as mod


BASE = "https://models.invalid"
KEY = "local-fixture"
OPENAI = "openai_compatible"
ANTHROPIC = "anthropic_compatible"


class Response(io.BytesIO):
    def __init__(self, data, status):
        super().__init__(data if isinstance(data, bytes) else json.dumps(data).encode())
        self.status = status


class ProviderDiscovery(TestCase):
    def setUp(self):
        root = Path(self.enterContext(TemporaryDirectory()))
        self.hub = mod.ProviderHub(credentials_dir=root, cc_home=root)
        self.open = self.enterContext(patch.object(mod, "_open_pinned_connection", side_effect=[]))
        self.connections = []
        self.enterContext(patch.object(mod.socket, "create_connection", side_effect=AssertionError("no network")))

    def reply(self, data, status=200):
        conn = Mock()
        conn.getresponse.return_value = Response(data, status)
        self.connections.append(conn)
        self.open.side_effect = list(self.connections)
        return conn

    def request(self, protocol=OPENAI, path="", **fields):
        return self.hub.probe_provider(dict({"protocol": protocol, "baseUrl": BASE + path, "apiKey": KEY}, **fields))

    def error(self, code, *args, **kwargs):
        with self.assertRaises(mod.DomainError) as caught:
            self.request(*args, **kwargs)
        self.assertEqual(caught.exception.code, code)
        self.assertNotIn(KEY, str(caught.exception))

    def test_adding_a_second_account_never_overwrites_or_borrows_from_the_first(self):
        fields = dict(name="Shared gateway", protocol="openai_responses", baseUrl=BASE, models="example")
        first = self.hub.save_provider(dict(fields,apiKey="fixture-first"))["provider"]
        with self.assertRaises(mod.DomainError) as caught:
            self.hub.save_provider(fields)
        self.assertEqual(caught.exception.code, "missing_api_key")
        second = self.hub.save_provider(dict(fields,apiKey="fixture-second"))["provider"]
        self.assertNotEqual(first["id"], second["id"])
        self.assertNotEqual(first["name"], second["name"])
        self.assertEqual([p["apiKey"] for p in self.hub._load_store()["providers"]], ["fixture-first","fixture-second"])
        self.hub.save_provider(dict(fields,id=first["id"],name="Renamed"))
        self.assertEqual(len(self.hub._load_store()["providers"]), 2)

    def test_responses_catalogue_falls_back_only_for_missing_listing(self):
        self.reply({}, 404)
        self.assertEqual(self.request("openai_responses", models="solo")["models"][0]["slug"], "solo")
        self.connections.clear()
        self.reply({}, 401)
        self.error("probe_failed", "openai_responses", models="solo")

    def test_explicit_exclusions_cannot_be_resurrected_by_adding_a_configured_id(self):
        for reason in ({"visibility":"hide"}, {"supported_in_api":False}, {"wire_api":"chat"}):
            with self.subTest(reason=reason):
                self.connections.clear()
                self.reply({"models":[{"slug":"hidden", **reason},{"slug":"visible"}]})
                self.error("model_excluded", "openai_responses", models="hidden")

    def sent(self, conn, path):
        call = conn.request.call_args
        self.assertEqual(call.args, ("GET", path))
        conn.close.assert_called_once_with()
        return call.kwargs["headers"]

    def test_openai_versioned_path_model_merge_and_filtering(self):
        conn = self.reply({"data": [None, {}, {"id": "bad id"}, {"id": "valid", "name": "A6API"},
                                    {"id": "m1"}, {"id": "m1", "display_name": "One", "context_length": 8192}]})
        result = self.request(" OPENAI_COMPATIBLE ", "/v2/", models="m1,m2,m2")
        self.assertEqual(result, dict(ok=True, protocol=OPENAI, baseUrl=BASE + "/v2", modelCount=2,
                                      models=[dict(slug="m1", label="One", contextWindow=8192),
                                              dict(slug="m2", label="m2")]))
        self.assertEqual(self.sent(conn, "/v2/models")["Authorization"], "Bearer " + KEY)

    def test_anthropic_alias_and_manual_only_when_listing_unsupported(self):
        conn = self.reply({"models": [{"id": "claude", "max_input_tokens": 4096}]})
        self.assertEqual(self.request(ANTHROPIC)["models"][0]["contextWindow"], 4096)
        headers = self.sent(conn, "/v1/models")
        self.assertEqual((headers["x-api-key"], headers["anthropic-version"]), (KEY, "2023-06-01"))
        for status in (404, 405):
            self.connections.clear()
            self.reply(b"no listing", status)
            self.assertEqual(self.request(ANTHROPIC, models="m")["modelCount"], 1)
        self.connections.clear()
        self.reply({}, 401)
        self.error("probe_failed", ANTHROPIC, models="m")

    def test_gemini_preserves_supported_models_and_skips_embeddings(self):
        conn = self.reply({"models": [{"name": "models/b", "supportedGenerationMethods": ["embedContent"]},
                                       {"name": "models/a", "displayName": "A", "inputTokenLimit": 12000,
                                        "supportedGenerationMethods": ["generateContent"]}]})
        self.assertEqual(self.request("gemini", "/v1beta")["models"],
                         [dict(slug="a", label="A", contextWindow=12000)])
        self.assertEqual(self.sent(conn, "/v1beta/models")["x-goog-api-key"], KEY)

    def test_ollama_prefers_tags_without_key_and_falls_back_to_compatible_listing(self):
        conn = self.reply({"models": [{"model": "mine:1", "details": {"parameter_size": "7B"}}]})
        self.assertEqual(self.request("ollama", "/v1", apiKey="")["models"], [dict(slug="mine:1", label="mine:1 (7B)")])
        self.assertNotIn("Authorization", self.sent(conn, "/api/tags"))
        self.connections.clear()
        self.reply({}, 404)
        fallback = self.reply({"data": [{"id": "test"}]})
        self.assertEqual(self.request("ollama")["models"], [dict(slug="test", label="test")])
        self.assertEqual(self.sent(fallback, "/v1/models")["Authorization"], "Bearer " + KEY)

    def test_invalid_requests_do_not_contact_provider(self):
        self.error("missing_api_key", apiKey="")
        self.error("invalid_protocol", "unknown")
        with self.assertRaises(mod.DomainError):
            self.hub.probe_provider(None)
        self.open.assert_not_called()

    def test_empty_models_and_unreachable_endpoint(self):
        self.reply({"data": []})
        self.error("empty_models")
        self.open.side_effect = OSError("unavailable")
        self.error("probe_unreachable")

    def test_malformed_success_must_not_certify_manual_catalogue(self):
        for body in (b"<html>", {}, {"data": 42}, {"data": {}}, {"data": "x"}, {"error": "invalid"}):
            with self.subTest(body=body):
                self.connections.clear()
                self.reply(body)
                self.error("probe_failed", models="fallback")

    def test_manual_model_does_not_conceal_an_entirely_invalid_listing(self):
        for rows in ([None, {}], [{"id": 0}], [{"id": "not a model id"}]):
            with self.subTest(rows=rows):
                self.connections.clear()
                self.reply({"data": rows})
                self.error("probe_failed", models="manual")
        self.connections.clear()
        self.reply({"models": [{"name": "models/embed", "supportedGenerationMethods": ["embedContent"]}]})
        self.assertEqual(self.request("gemini", models="manual")["models"], [dict(slug="manual", label="manual")])

    def test_malformed_row_metadata_cannot_crash_probe_or_create_false_capacity(self):
        self.reply({"data": [{"id": "small", "context_window": True}, {"id": 123}]})
        self.assertEqual(self.request()["models"], [dict(slug="small", label="small")])
        self.connections.clear()
        self.reply({"models": [{"name": "local", "details": "unknown"}]})
        self.assertEqual(self.request("ollama")["models"], [dict(slug="local", label="local")])

    def test_response_is_closed_and_size_bounded(self):
        for body, status, code in ((b"redirect", 302, "ssrf_redirect_blocked"),
                                   (b'{"data":[]}' + b" " * (2 * 1024 * 1024), 200, "probe_failed")):
            with self.subTest(status=status):
                self.connections.clear()
                conn = self.reply(body, status)
                self.error(code, models="m")
                self.assertTrue(conn.getresponse.return_value.closed)
                conn.close.assert_called_once_with()

    def test_bad_transport_is_structured_without_echoing_sensitive_details(self):
        for failure in (http.client.BadStatusLine(KEY), OSError(KEY)):
            with self.subTest(failure=type(failure)):
                self.connections.clear()
                conn = self.reply({})
                conn.getresponse.side_effect = failure
                self.error("probe_unreachable")
                conn.close.assert_called_once_with()

    def test_key_reuse_requires_the_same_endpoint_for_probe_and_save(self):
        saved = {"providers": [{"id": "test", "apiKey": KEY, "protocol": OPENAI, "baseUrl": BASE}]}
        with patch.object(self.hub, "_load_store", return_value=saved):
            conn = self.reply({"data": [{"id": "m"}]})
            self.request(id="test", apiKey="")
            self.assertEqual(self.sent(conn, "/v1/models")["Authorization"], "Bearer " + KEY)
            self.connections.clear()
            other = self.reply({"data": [{"id": "m"}]})
            self.error("missing_api_key", baseUrl="https://other.invalid", id="test", apiKey="")
            with self.assertRaises(mod.DomainError) as caught:
                self.hub.save_provider(dict(protocol=OPENAI, baseUrl="https://other.invalid", id="test", models="m"))
            self.assertEqual(caught.exception.code, "missing_api_key")
            other.request.assert_not_called()

    def test_invalid_key_format_is_rejected_before_request(self):
        self.error("invalid_api_key", apiKey="bad key")
        self.open.assert_not_called()

    def test_ollama_error_payload_cannot_mask_unavailable_fallback(self):
        self.reply({"models": [], "error": "unavailable"})
        self.reply({}, 503)
        self.error("probe_failed", "ollama", models="m")

    def test_compatible_api_accepts_data_entries_and_preserves_explicit_window(self):
        self.reply({"data": [{"id": "a", "context_window": 4096, "max_input_tokens": 12000}]})
        self.assertEqual(self.request(ANTHROPIC, "/v1")["models"], [dict(slug="a", label="a", contextWindow=4096)])
        self.connections.clear()
        self.reply({"models": [{"name": "models/g"}]})
        self.assertEqual(self.request("gemini")["models"], [dict(slug="g", label="g")])

    def test_changing_protocol_or_subpath_requires_explicit_key(self):
        saved = {"providers": [{"id": "test", "apiKey": KEY, "protocol": OPENAI, "baseUrl": BASE}]}
        with patch.object(self.hub, "_load_store", return_value=saved):
            self.error("missing_api_key", ANTHROPIC, id="test", apiKey="")
            self.error("missing_api_key", path="/other", id="test", apiKey="")
            self.error("missing_api_key", id="unknown", apiKey="")
            self.open.assert_not_called()
            self.reply({"data": []})
            result = self.request(path="/other", id="test", apiKey="new-value", models="x")
            self.assertEqual(result["models"], [dict(slug="x", label="x")])


class ProviderTransport(TestCase):
    def test_unfinished_tls_setup_releases_socket(self):
        raw = Mock()
        with patch.object(mod.socket, "create_connection", return_value=raw), \
                patch.object(mod.ssl, "create_default_context", side_effect=OSError("TLS setup error")):
            with self.assertRaises(OSError):
                mod._open_pinned_connection("https", "127.0.0.1", 443, allow_private=True, timeout=1)
            raw.close.assert_called_once_with()
