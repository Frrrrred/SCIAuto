"""Offline checks of the renamed local memory service and its legacy protocol."""
from contextlib import contextmanager, nullcontext
from types import SimpleNamespace
from unittest import TestCase
from unittest.mock import MagicMock, patch

from sciauto.contracts import DomainError
from workbench import hindsight_graph as graph, hindsight_transport as wire, memory_policy

BANK = "sciauto-" + "c" * 32


class MemoryService(TestCase):
    def setUp(self):
        self.env = {}
        self.enterContext(patch.object(wire, "os", SimpleNamespace(environ=self.env)))
        self.http = self.enterContext(patch.object(wire, "HTTPConnection"))
        self.conn = self.http.return_value
        self.page = MagicMock(status=200)
        self.page.read.return_value = b'{"status":"healthy"}'
        self.conn.getresponse.return_value = nullcontext(self.page)

    def ready(self, expected_port, expected_auth):
        view = wire.request("ready", BANK, {})
        self.assertEqual(view, {"ready": True, "port": expected_port})
        self.assertEqual(self.http.call_args.args, ("127.0.0.1", expected_port))
        self.assertEqual(self.conn.request.call_args.args[3].get("Authorization"), expected_auth)

    def test_default_and_legacy_settings(self):
        self.ready(8888, None)
        self.env.update(SCIAUTO_HINDSIGHT_PORT="18888", SCIAUTO_HINDSIGHT_API_KEY="legacy-test")
        self.ready(18888, "Bearer legacy-test")

    def test_new_port_never_inherits_a_key_from_another_endpoint(self):
        self.env.update(SCIAUTO_HINDSIGHT_API_KEY="legacy-test", SCIAUTO_MEMORY_PORT="28888")
        self.ready(28888, None)
        self.env["SCIAUTO_HINDSIGHT_PORT"] = "18888"
        self.ready(28888, None)
        self.env["SCIAUTO_MEMORY_API_KEY"] = "new-test"
        self.ready(28888, "Bearer new-test")

    def test_migration_on_same_endpoint_respects_explicit_empty_key(self):
        self.env.update(SCIAUTO_HINDSIGHT_PORT="18888", SCIAUTO_HINDSIGHT_API_KEY="legacy-test",
                        SCIAUTO_MEMORY_PORT="18888")
        self.ready(18888, "Bearer legacy-test")
        self.env["SCIAUTO_MEMORY_API_KEY"] = ""
        self.ready(18888, None)

    def test_new_key_requires_explicit_port_if_the_legacy_endpoint_is_nondefault(self):
        self.env.update(SCIAUTO_HINDSIGHT_PORT="18888", SCIAUTO_MEMORY_API_KEY="new-test")
        with self.assertRaisesRegex(DomainError, "SCIAUTO_MEMORY_PORT"):
            wire.request("ready", BANK, {})
        self.conn.request.assert_not_called()

    def test_bad_primary_port_fails_before_connect_without_fallback(self):
        self.env.update(SCIAUTO_HINDSIGHT_PORT="8888")
        for invalid in ("", "1", "65536", "example.com", "１２００"):
            self.env["SCIAUTO_MEMORY_PORT"] = invalid
            with self.subTest(invalid=invalid), self.assertRaisesRegex(DomainError, "SCIAUTO_MEMORY_PORT"):
                wire.request("ready", BANK, {})
        self.http.assert_not_called()

    def test_port_limits_and_invalid_keys(self):
        for port in (1024, 65535):
            self.env["SCIAUTO_MEMORY_PORT"] = str(port)
            self.ready(port, None)
        self.conn.request.reset_mock()
        for key in ("sample\r\nheader", "测试"):
            self.env["SCIAUTO_MEMORY_API_KEY"] = key
            with self.subTest(key=key), self.assertRaisesRegex(DomainError, "SCIAutoMemory"):
                wire.request("ready", BANK, {})
        self.conn.request.assert_not_called()

    def test_ready_reports_only_the_port_that_replied(self):
        def read(limit):
            self.env["SCIAUTO_MEMORY_PORT"] = "28888"
            return b'{"status":"healthy"}'
        self.page.read.side_effect = read
        self.ready(8888, None)

    def test_change_after_connect_cannot_forward_a_new_key_to_the_old_connection(self):
        @contextmanager
        def scope():
            self.env.update(SCIAUTO_MEMORY_PORT="18888", SCIAUTO_MEMORY_API_KEY="new-test")
            yield
        with self.assertRaisesRegex(DomainError, "SCIAutoMemory"):
            wire.request("ready", BANK, {}, send_scope=scope)
        self.conn.request.assert_not_called()

    def test_control_plane_requires_an_exact_title_without_api_authorization(self):
        self.env["SCIAUTO_MEMORY_API_KEY"] = "new-test"
        self.page.getheader.return_value = "text/html; charset=utf-8"
        for title, allowed in (("SCIAutoMemory", True), ("SCIAutoMemory Control Plane", True),
                               ("Hindsight Control Plane", True), ("Hindsight", False),
                               ("Test SCIAutoMemory", False), ("SCIAutoMemory v1", False)):
            self.page.read.return_value = f"<html><head><title>{title}</title></head></html>".encode()
            with self.subTest(title=title):
                self.assertIs(graph._console(nullcontext), allowed)
        self.assertEqual(self.http.call_args.args, ("127.0.0.1", 9999))
        self.assertNotIn("Authorization", str(self.conn.request.call_args_list))

    def test_old_source_code_keeps_identity_with_new_label(self):
        row = {"filename": "sample", "version": 2, "ranking": "hindsight"}
        result = memory_policy._source_status(row, 2, None)
        self.assertEqual(result["selection"], "hindsight")
        self.assertEqual(result["label"], "SCIAutoMemory 排序")

    def test_errors_keep_protocol_code_without_disclosing_credentials(self):
        self.env["SCIAUTO_MEMORY_API_KEY"] = "test-only"
        self.page.status = 401
        with self.assertRaisesRegex(DomainError, "SCIAutoMemory") as failure:
            wire.request("ready", BANK, {})
        self.assertEqual(failure.exception.code, "hindsight_upstream")
        self.assertNotIn("test-only", str(failure.exception))
