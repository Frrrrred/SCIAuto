"""Local synthetic inputs only. No real firewall, credentials or provider traffic."""
from contextlib import nullcontext
import json
from pathlib import Path
import socket
import sys
from tempfile import TemporaryDirectory
from unittest import TestCase, mock, skipUnless

from release.desktop import local_setup as setup
from workbench import host_pair, models, provider_hub


class BridgePort(TestCase):
    def setUp(self):
        root = TemporaryDirectory()
        self.addCleanup(root.cleanup)
        self.pair = Path(root.name) / "host-pair"
        self.file = self.pair.parent / "loopback-bridge.json"
        self.hint = {"program": r"D:\实验 环境\python.exe", "port": 40199,
                     "rule": "SCIAuto.Loopback.v1." + "a" * 64}
        self.enterContext(mock.patch.object(setup.sys, "platform", "win32"))
        self.enterContext(mock.patch.object(setup.sys, "executable", self.hint["program"]))

    def record(self, **changes):
        self.file.write_text(json.dumps(self.hint | changes, ensure_ascii=False), encoding="utf-8-sig")
        return setup._bridge_preferred_port(self.pair)

    def test_single_port_for_the_same_interpreter_only(self):
        self.assertEqual(setup._bridge_preferred_port(self.pair), 0)
        for port in (1024, 40199, 65535):
            self.assertEqual(self.record(port=port), port)
        for program in ("python.exe", r"D:\other\python.exe", None, 5):
            self.assertEqual(self.record(program=program), 0)
        for program in ("python.exe", r"D:\other\other.exe", r"\\unc\bin\python.exe"):
            with mock.patch.object(setup.sys, "executable", program):
                self.assertEqual(self.record(program=program), 0)
        self.assertEqual(self.record(), 40199)
        self.assertEqual(setup._bridge_preferred_port(self.pair.with_name("other")), 0)
        with mock.patch.object(setup.sys, "platform", "linux"):
            self.assertEqual(setup._bridge_preferred_port(self.pair), 0)

    def test_invalid_preferences_leave_original_bytes_untouched(self):
        for value in (-1, 0, 1023, 65536, "40199", True, None, 1234.5):
            self.assertEqual(self.record(port=value), 0)
        for value in (None, "x", "SCIAuto.Loopback.v1." + "A" * 64, self.hint["rule"] + "a"):
            self.assertEqual(self.record(rule=value), 0)
        self.assertEqual(self.record(extra=True), 0)
        for data in (b"{", b"[]", b"\xff", b"[", b"{}", b'{"port":4096,' + json.dumps(self.hint).encode()[1:],
                     b" " * 20000 + json.dumps(self.hint).encode()):
            self.file.write_bytes(data)
            self.assertEqual(setup._bridge_preferred_port(self.pair), 0)
            self.assertEqual(self.file.read_bytes(), data)
        self.record()
        with mock.patch.object(setup, "_local_entry", side_effect=ValueError("reparse")):
            self.assertEqual(setup._bridge_preferred_port(self.pair), 0)
        data = json.dumps(self.hint).encode()
        self.file.write_bytes(data.ljust(4096, b" "))
        self.assertEqual(setup._bridge_preferred_port(self.pair), self.hint["port"])
        self.file.write_bytes(data.ljust(4097, b" "))
        self.assertEqual(setup._bridge_preferred_port(self.pair), 0)

    def test_daemon_passes_preference_only_until_rollback(self):
        self.file.write_text(json.dumps(self.hint))
        with mock.patch.object(models, "ensure_agy_gateway"), mock.patch.object(provider_hub, "default_hub"), \
                mock.patch.object(host_pair, "managed_pair_server") as open_pair, mock.patch("threading.Thread"):
            for expected in (40199, 0):
                setup.run_host_pair_daemon_loop(self.pair)
                self.assertEqual(open_pair.call_args.kwargs.get("preferred_port", 0), expected)
                if expected:
                    self.file.unlink()


class BridgeRecord(TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(TemporaryDirectory())).resolve()
        self.pair = self.root / "host-pair"
        self.pair.mkdir()
        (self.pair / "host.pem").touch()
        self.pid_file = self.root / "host-pair-daemon.json"
        self.record = dict(pid=456, started="128991", wheelSHA256="synthetic", pairDir=str(self.pair))
        self.enterContext(mock.patch.object(setup.sys, "platform", "win32"))
        self.enterContext(mock.patch.object(setup, "_host_pair_runtime", return_value=(self.root, "synthetic")))
        self.instance = self.enterContext(mock.patch.object(setup, "_process_instance", side_effect=lambda pid: nullcontext("128991")))
        self.probe = self.enterContext(mock.patch.object(setup, "_is_port_reachable", return_value=True))
        self.spawn = self.enterContext(mock.patch.object(setup.subprocess, "Popen"))
        self.enterContext(mock.patch.object(setup, "stop_host_pair_daemon"))

    def ready(self):
        (self.pair / "pair.json").write_text(json.dumps(dict(port=33455, token="private", expires=4102444800)))

    def test_new_ready_process_publishes_only_the_verified_port(self):
        self.spawn.return_value.pid = 456
        self.spawn.return_value.poll.side_effect = self.ready
        self.assertEqual(setup.ensure_host_pair_daemon(state_dir=self.root), self.pair)
        self.assertEqual(json.loads(self.pid_file.read_bytes()), self.record | {"port": 33455})
        self.probe.assert_called_once_with(33455)

    def test_live_upgrade_is_atomic_and_idempotent(self):
        self.ready()
        original = self.record | {"extra": "keep"}
        self.pid_file.write_text(json.dumps(original))
        with mock.patch.object(setup, "_replace_content", wraps=setup._replace_content) as replace:
            for _ in range(2):
                self.assertEqual(setup.ensure_host_pair_daemon(state_dir=self.root), self.pair)
                self.assertEqual(json.loads(self.pid_file.read_bytes()), original | {"port": 33455})
            replace.assert_called_once()
        self.spawn.assert_not_called()

    def test_replacement_during_probe_is_not_overwritten(self):
        self.ready()
        self.pid_file.write_text(json.dumps(self.record))
        newer = self.record | {"pid": 910}
        def changed(port):
            self.pid_file.write_text(json.dumps(newer))
            return True
        self.probe.side_effect = changed
        self.assertEqual(setup.ensure_host_pair_daemon(state_dir=self.root), self.pair)
        self.assertEqual(json.loads(self.pid_file.read_bytes()), newer)
        self.spawn.assert_not_called()

    def test_port_metadata_failure_cannot_restart_running_bridge(self):
        self.ready()
        self.pid_file.write_text(json.dumps(self.record))
        with mock.patch.object(setup, "_replace_content", side_effect=PermissionError) as replace:
            self.assertEqual(setup.ensure_host_pair_daemon(state_dir=self.root), self.pair)
            replace.assert_called_once()
        self.assertEqual(json.loads(self.pid_file.read_bytes()), self.record)
        self.spawn.assert_not_called()

    def test_no_downgrade_for_wrong_process_invalid_grant_or_other_platform(self):
        original = json.dumps(self.record | {"port": 11233}).encode()
        self.pid_file.write_bytes(original)
        expected = json.loads(original)
        for value in (False, -1, 0, 65536, "33455", None, 33455.0):
            setup._publish_bridge_port(self.pid_file, expected, value)
            self.assertEqual(self.pid_file.read_bytes(), original)
        with mock.patch.object(setup.sys, "platform", "darwin"):
            setup._publish_bridge_port(self.pid_file, expected, 33455)
        self.instance.side_effect = lambda pid: nullcontext("changed")
        setup._publish_bridge_port(self.pid_file, expected, 33455)
        self.assertEqual(self.pid_file.read_bytes(), original)

    def test_unreachable_grant_does_not_publish_a_port(self):
        self.ready()
        self.pid_file.write_text(json.dumps(self.record))
        self.probe.return_value = False
        with mock.patch.object(setup, "_pair_python", return_value=None):
            self.assertIsNone(setup.ensure_host_pair_daemon(state_dir=self.root))
        self.assertEqual(json.loads(self.pid_file.read_bytes()), self.record)


@skipUnless(sys.platform == "win32", "Windows socket sharing semantics")
class WindowsBinding(TestCase):
    def setUp(self):
        self.pair = Path(self.enterContext(TemporaryDirectory())) / "host-pair"
        self.pair.mkdir()
        self.enterContext(mock.patch.object(host_pair, "_locate_openssl"))
        self.enterContext(mock.patch.object(host_pair, "_server_identity", return_value=(None, b"synthetic", "test")))

    def test_restarts_on_same_port_and_rejects_competing_listener(self):
        with socket.socket() as probe:
            probe.bind(("127.0.0.1", 0))
            expected = probe.getsockname()[1]
        for _ in range(2):
            with host_pair.managed_pair_server(None, self.pair, preferred_port=expected) as server:
                self.assertEqual(server.server_address, ("127.0.0.1", expected))
                self.assertTrue(server.socket.getsockopt(socket.SOL_SOCKET, socket.SO_EXCLUSIVEADDRUSE))
                with socket.socket() as other:
                    other.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
                    with self.assertRaises(OSError):
                        other.bind(server.server_address)

    def test_busy_port_is_never_shared_and_grant_uses_actual_port(self):
        for exclusive in (0, 1):
            with socket.socket() as other:
                other.setsockopt(socket.SOL_SOCKET, socket.SO_EXCLUSIVEADDRUSE, exclusive)
                other.bind(("127.0.0.1", 0))
                other.listen()
                occupied = other.getsockname()[1]
                with host_pair.managed_pair_server(None, self.pair, preferred_port=occupied) as server:
                    self.assertNotEqual(server.server_port, occupied)
                    self.assertGreaterEqual(server.server_port, 1024)
                    actual = json.loads((self.pair / "pair.json").read_bytes())["port"]
                    self.assertEqual(actual, server.server_port)
                    self.assertEqual(other.getsockname(), ("127.0.0.1", occupied))

    def test_publication_failure_is_not_retried(self):
        with socket.socket() as probe:
            probe.bind(("127.0.0.1", 0))
            expected = probe.getsockname()[1]
        with mock.patch.object(host_pair, "publish_grant", side_effect=PermissionError(13, "denied", None, 10013)) as publish:
            with self.assertRaises(PermissionError), host_pair.managed_pair_server(None, self.pair, preferred_port=expected):
                self.fail("unreachable")
            publish.assert_called_once()

    def test_preference_never_overrides_explicit_port_or_other_platforms(self):
        with socket.socket() as first, socket.socket() as second:
            first.bind(("127.0.0.1", 0))
            second.bind(("127.0.0.1", 0))
            explicit, preferred = first.getsockname()[1], second.getsockname()[1]
        with host_pair.managed_pair_server(None, self.pair, port=explicit, preferred_port=preferred) as server:
            self.assertEqual(server.server_port, explicit)
        with mock.patch.object(setup.sys, "platform", "darwin"), \
                mock.patch.object(host_pair, "_WindowsBridgeServer", side_effect=AssertionError("Windows only")), \
                host_pair.managed_pair_server(None, self.pair, preferred_port=preferred) as server:
            self.assertGreater(server.server_port, 0)

    def test_unrelated_bind_error_is_not_retried(self):
        with mock.patch.object(host_pair._PairServer, "server_bind", side_effect=OSError(22, "invalid", None, 10022)) as bind:
            with self.assertRaises(OSError), host_pair.managed_pair_server(None, self.pair, preferred_port=40199):
                self.fail("unreachable")
            bind.assert_called_once()
