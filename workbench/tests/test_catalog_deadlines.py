"""Offline coverage for nested Docker → host → CC Switch catalogue reads."""
from contextlib import nullcontext
from io import BytesIO
import sys
from types import SimpleNamespace
from unittest import TestCase
from unittest.mock import Mock, patch

from workbench import cc_official, cc_routes, cc_switch_client as cc, host_pair, models


class CatalogDeadlines(TestCase):
    def setUp(self):
        self.endpoint = models.Endpoint(sys.executable, "1" * 64, 30105)
        self.server = SimpleNamespace(socket=Mock(), _client_capability=b"test", host_pair_configured=False)
        self.server.socket.fileno.return_value = 1
        self.enterContext(patch.object(models, "os", SimpleNamespace(name="nt", getpid=lambda: 1)))
        self.enterContext(patch.object(models.route_policy, "registered_server", return_value=self.server))
        self.enterContext(patch.object(models.route_policy, "is_registered_endpoint", return_value=True))
        self.digest = self.enterContext(patch.object(models.route_policy, "verified_binary_sha256",
                                                     return_value=self.endpoint.digest))
        self.enterContext(patch.object(models, "process_key", return_value=(1, 1)))
        self.external = self.enterContext(patch.object(models, "WindowsManager"))
        self.fetch = self.enterContext(patch.object(models, "fetch_catalog", return_value=()))

    def test_windows_timeout_is_not_a_second_connection_attempt(self):
        self.fetch.side_effect = TimeoutError("catalogue")
        with self.assertRaises(models.ManagerIdentityError) as error:
            models.Manager().catalogue(self.endpoint)
        self.assertIs(error.exception.__cause__, self.fetch.side_effect)
        self.external.assert_not_called()

    def test_only_registered_gateways_get_nested_timeouts(self):
        manager = models.Manager()
        manager.catalogue(self.endpoint)
        self.assertEqual(self.fetch.call_args.kwargs["timeout"], 35)
        self.server.host_pair_configured = True
        manager.catalogue(self.endpoint)
        self.assertEqual(self.fetch.call_args.kwargs["timeout"], 45)
        self.digest.side_effect = OSError()
        manager.catalogue(self.endpoint)
        self.external.assert_called_once()
        self.assertEqual(self.fetch.call_args.kwargs, {})

    def test_paired_get_expires_between_host_and_container(self):
        pair = object.__new__(host_pair.HostPair)
        pair.allowed = {"*"}
        response = nullcontext(BytesIO(b'{"data":[]}'))
        with patch.object(pair, "_response", return_value=response) as request, \
             patch.object(host_pair.time, "monotonic", return_value=100), \
             patch.object(host_pair.route_policy, "register_ccswitch_models"):
            self.assertEqual(pair.catalog(), [])
        request.assert_called_once_with("/v1/models", deadline=140)

    def test_slow_pagination_drops_incomplete_directory_but_keeps_peer(self):
        peer = cc.CCSwitchConnection("127.0.0.1", 1, app_type="codex", stack_enabled=True)
        conn = cc.CCSwitchConnection("127.0.0.1", 1, peers=(peer,), stack_enabled=True)
        clock = Mock(return_value=100)

        def page(channel, path, timeout):
            if channel is peer:
                return b'{"models":[{"slug":"research"}]}'
            if "?" in path:
                clock.return_value += 1
                return b'{"data":[{"id":"two"}],"has_more":true}'
            clock.return_value += 2
            return b'{"data":[{"id":"one"}],"has_more":true}'

        with patch.object(cc_routes, "time", SimpleNamespace(monotonic=clock), create=True), \
             patch.object(cc, "_http_get_models_page", side_effect=page) as request:
            result = cc_routes.discover(conn, timeout=3)
        self.assertEqual([req.kwargs["timeout"] for req in request.call_args_list], [3, 1, 3])
        self.assertEqual([r.upstream for r in result.routes.values()], ["research"])
        self.assertEqual([c["status"] for c in result.channels], ["unreachable", "ready"])

    def test_busy_official_lookup_cannot_queue_unbounded_sessions(self):
        lock = Mock()
        lock.acquire.return_value = False
        with patch.object(cc_official, "_LOCK", lock), \
             patch.object(cc_official, "runtime", return_value=((), {}, "synthetic")), \
             patch.object(cc_official, "time", SimpleNamespace(monotonic=Mock(return_value=100))), \
             patch.object(cc_official.codex_stdio, "session") as session:
            self.assertEqual(cc_official.discover(None), ("unavailable", ()))
        lock.acquire.assert_called_once_with(timeout=9)
        lock.release.assert_not_called()
        session.assert_not_called()

    def test_expired_wait_releases_lock_without_launching_codex(self):
        clock = Mock(side_effect=[100, 101, 109])
        lock = Mock()
        with patch.object(cc_official, "_LOCK", lock), \
             patch.object(cc_official, "_CACHE", {}), \
             patch.object(cc_official, "runtime", return_value=((), {}, "synthetic")), \
             patch.object(cc_official, "time", SimpleNamespace(monotonic=clock)), \
             patch.object(cc_official.codex_stdio, "session", side_effect=TimeoutError()) as session:
            self.assertEqual(cc_official.discover(SimpleNamespace(base_url="mock")), ("unavailable", ()))
        lock.acquire.assert_called_once_with(timeout=8)
        lock.release.assert_called_once_with()
        session.assert_not_called()
