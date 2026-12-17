"""Official diagnostics must be actionable without forwarding credentials or raw errors."""
from contextlib import contextmanager
from io import BytesIO
import json
import time
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, patch

from workbench import cc_official as official, cc_routes, codex_stdio

CONN = SimpleNamespace(base_url="http://127.0.0.1:15721")
SECRET = "not-for-the-client"


class ProbeTests(unittest.TestCase):
    def setUp(self):
        self.enterContext(patch.object(official, "_CACHE", {}))
        self.enterContext(patch.object(official, "runtime", return_value=(("offline",), {}, None)))

    def snapshot(self, *, status="empty", refresh=True):
        channel = {}
        cc_routes._with_official(CONN, status, [], channel, refresh)
        self.assertNotIn(SECRET, json.dumps(channel))
        return channel["official"]

    def test_proxy_failure_does_not_claim_cli_failed(self):
        with patch.object(official, "discover") as start:
            snap = self.snapshot(status="auth_required")
        start.assert_not_called()
        self.assertEqual((snap["status"], snap["stage"]), ("proxy_unavailable", "proxy"))

    def test_elapsed_time_includes_proxy_read(self):
        conn = SimpleNamespace(profile="codex", official_home=True, stack_enabled=True,
                               explicit_key=False, unknown_profiles=False)
        result = cc_routes.Catalogue()
        with patch.object(cc_routes, "_channel", return_value=("unreachable", [])), \
             patch.object(cc_routes, "time", SimpleNamespace(monotonic=Mock(side_effect=[1, 1.5]))):
            cc_routes._collect(result, conn, 3, True, None)
        self.assertEqual(result.channels[0]["official"]["elapsedMs"], 500)

    def test_spawn_failure_is_not_login_or_configuration_failure(self):
        for error, status in ((PermissionError(SECRET), "cli_denied"), (OSError(SECRET), "launch_failed")):
            with self.subTest(status=status), patch.object(codex_stdio.subprocess, "Popen", side_effect=error):
                snap = self.snapshot()
                self.assertEqual((snap["status"], snap["stage"]), (status, "launch"))
                self.assertGreaterEqual(snap["elapsedMs"], 0)

    def test_cold_discovery_budget_and_catalogue_timeout(self):
        @contextmanager
        def timeout(command, env, url, deadline):
            self.assertGreater(deadline - official.time.monotonic(), 12)
            yield SimpleNamespace(call=Mock(side_effect=TimeoutError(SECRET)))

        with patch.object(codex_stdio, "session", timeout):
            snap = self.snapshot()
        self.assertEqual((snap["status"], snap["stage"]), ("catalog_timeout", "catalog"))
        self.assertEqual(snap["count"], 0)

    def test_live_probe_is_bounded_while_another_client_runs(self):
        lock = Mock()
        lock.acquire.return_value = False
        with patch.object(official, "_LOCK", lock), patch.object(codex_stdio, "session") as launch:
            snap = self.snapshot()
        self.assertEqual(snap["status"], "busy")
        self.assertLessEqual(lock.acquire.call_args.kwargs["timeout"], 9)
        launch.assert_not_called()

    def test_malformed_page_cannot_admit_partial_results(self):
        fake = Mock()
        fake.call.side_effect = [{"data":[{"model":"one"}], "nextCursor":"cursor"}, {"data":{}}]
        @contextmanager
        def malformed(*args):
            yield fake
        with patch.object(codex_stdio, "session", malformed):
            snap = self.snapshot()
        self.assertEqual(snap["status"], "protocol_error")
        self.assertEqual(snap["count"], 0)

    def test_rpc_failure_and_deadline_distinct_from_logout(self):
        for failure, expected in ((TimeoutError(SECRET), "startup_timeout"),
                                  (codex_stdio.Unavailable("cli_exited"), "cli_exited")):
            with self.subTest(expected=expected), patch.object(codex_stdio, "session", side_effect=failure):
                self.assertEqual(self.snapshot()["status"], expected)

    def test_expired_configuration_is_not_lock_contention(self):
        clock = Mock(side_effect=[100, 110])
        with patch.object(official, "time", SimpleNamespace(monotonic=clock)):
            self.assertEqual(self.snapshot()["status"], "startup_timeout")

    def test_bad_frames_are_not_eof(self):
        for packet, code in [(b"", "cli_exited"), (b"[]\n", "protocol_error"),
                             (b"truncated", "protocol_error"), (b"{not-for-the-client}\n", "protocol_error")]:
            with self.subTest(packet=packet):
                client = codex_stdio.Client(SimpleNamespace(stdout=BytesIO(packet)), ".", lambda:False)
                client.reader.join(2)
                with self.assertRaises(codex_stdio.Unavailable) as error:
                    client.next_message(time.monotonic()+1)
                self.assertEqual(error.exception.status, code)
                self.assertNotIn(SECRET, str(error.exception))

    def test_no_retry_or_opaque_error_after_model_selection(self):
        handler = Mock()
        route = cc_routes.Route(CONN, "official", "example", {"id":"example"})
        with patch.object(official, "stream", side_effect=codex_stdio.Unavailable("cli_missing")) as stream:
            cc_routes.stream_compatible(route, {}, handler)
        stream.assert_called_once()
        code, data = handler._send_json.call_args.args
        self.assertEqual(code, 502)
        self.assertIn("检测并同步", data["error"]["message"])
