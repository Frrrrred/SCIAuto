"""Test the actual managed pairing round trip with only synthetic data."""
import json
import os
from pathlib import Path
import socket
import stat
import subprocess
import sys
import tempfile
import threading
import unittest
from unittest.mock import patch

from release.desktop import local_setup as setup
from workbench import host_pair


class ManagedTransport(unittest.TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory())).resolve()

    def test_loopback_health_is_authenticated_and_does_not_read_host_state(self):
        folder = self.root / "pair"
        with host_pair.managed_pair_server(None, folder) as server:
            worker = threading.Thread(target=server.serve_forever, daemon=True)
            worker.start()
            try:
                client = host_pair.HostPair(folder, host="127.0.0.1")
                self.assertIs(client.check_bridge(), True)
                client._token = "1" * 64
                with self.assertRaises(PermissionError):
                    client.check_bridge()
            finally:
                server.shutdown()
                worker.join(timeout=3)

    def test_revoked_or_malformed_files_invalidate_a_cached_grant(self):
        folder = self.root / "pair"
        with host_pair.managed_pair_server(None, folder):
            client = host_pair.HostPair(folder)
            config = folder / "pair.json"
            original = config.read_bytes()
            for invalid in ("[]", "{}", '{"port":"localhost"}'):
                config.write_text(invalid)
                with self.assertRaises(ValueError):
                    client._reload_if_changed()
            config.write_bytes(original)
            client._reload_if_changed()
            config.rename(folder / "removed")
            with self.assertRaises(FileNotFoundError):
                client._reload_if_changed()

    def test_linked_grant_rejected_without_reading_it(self):
        with tempfile.TemporaryDirectory(dir=self.root) as name:
            folder = Path(name)
            (folder / "host.pem").touch()
            (folder / "pair.json").touch()
            with patch.object(Path, "lstat", return_value=os.stat_result(
                    [stat.S_IFLNK] + [0] * 9)), self.assertRaises(ValueError):
                host_pair.HostPair(folder)
            with patch.object(Path, "lstat", side_effect=[folder.lstat(), os.stat_result(
                    [stat.S_IFLNK] + [0] * 9), (folder / "host.pem").lstat()]), self.assertRaises(ValueError):
                host_pair._pair_stamp(folder)

    def test_untrusted_transport_cannot_select_a_location(self):
        with host_pair.managed_pair_server(None, self.root / "pair"):
            config = self.root / "pair" / "pair.json"
            data = json.loads(config.read_bytes())
            config.write_text(json.dumps({**data, "transport": "unix:/tmp/other"}))
            with self.assertRaises(ValueError):
                host_pair.HostPair(config.parent)

    def test_mount_requires_real_in_range_port_and_integer_expiry(self):
        config = self.root / "pair.json"
        data = dict(sha256="0" * 64, token="1" * 64, expires=100, models=["test"], port=1)
        for update in (dict(port=False), dict(port=True), dict(port=0), dict(port=65536),
                       dict(expires=True), dict(expires=None), dict(token=0), dict(sha256=None)):
            with self.subTest(update=update):
                config.write_text(json.dumps({**data, **update}))
                with self.assertRaises(ValueError):
                    host_pair._grant_config(config)
        for port in (1, 65535):
            config.write_text(json.dumps({**data, "port": port}))
            self.assertEqual(host_pair._grant_config(config)["port"], port)

    @unittest.skipUnless(sys.platform == "linux", "Linux native Docker")
    def test_private_linux_mount_tls_lease_rotation_and_catalogue(self):
        # The launcher may have a long state path. sockaddr_un is limited to 107 bytes.
        state = self.root / ("s" * 108)
        state.mkdir(mode=0o755)
        folder = setup._pair_mount_path(state)
        old_mask = os.umask(0o077)
        try:
            with host_pair.managed_pair_server(None, folder, native_linux=True) as server:
                self.assertEqual(stat.S_IMODE(folder.parent.stat().st_mode), 0o700)
                self.assertEqual({p.name for p in folder.iterdir()}, {"pair.sock", "pair.json", "host.pem"})
                self.assertTrue((folder / "pair.sock").is_socket())
                compose = setup.generate_local_compose(["workbench"], version="1.0.0", host_pair_dir=folder)
                self.assertIn(f"{folder}:/run/sciauto-host-pair:ro", compose["services"]["sciauto-web"]["volumes"])
                client = host_pair.HostPair(folder)
                with patch.object(socket, "create_connection", side_effect=AssertionError("unexpected TCP")):
                    self.assertIs(client.check_bridge(), True)
                    with patch.object(host_pair._PairHandler, "_catalog", return_value=[]):
                        self.assertEqual(client.catalog(), [])
                    old_pin = client.pin
                    setup.renew_host_pair_lease_and_cert(server, folder)
                    self.assertTrue(client.check_bridge())
                    host_pair.rotate_pair_certificate(server, folder)
                    self.assertTrue(client.check_bridge())
                    self.assertNotEqual(client.pin, old_pin)
                    self.check_access(folder)
                    (folder / "pair.sock").rename(folder / "revoked")
                    with self.assertRaises(FileNotFoundError):
                        client.check_bridge()
        finally:
            os.umask(old_mask)

    def check_access(self, folder):
        for entry in (folder, *folder.iterdir()):
            self.assertFalse(entry.stat().st_mode & 0o007)
        if os.getuid() != 0:
            return
        # cwd substitutes for a bind mount, bypassing only the private host parent.
        child = ("import socket; open('pair.json','rb').close(); open('host.pem','rb').close(); "
                 "s=socket.socket(socket.AF_UNIX); s.connect('pair.sock'); s.close()")
        result = subprocess.run([sys.executable, "-IB", "-c", child], cwd=folder, user=1000,
                                group=1000, extra_groups=(), timeout=10, capture_output=True)
        self.assertEqual(result.returncode, 0, result.stderr)
        denied = subprocess.run([sys.executable, "-IB", "-c", "open('pair.json','rb')"], cwd=folder,
                                user=1001, group=1001, extra_groups=(), timeout=10, capture_output=True)
        self.assertNotEqual(denied.returncode, 0)

    @unittest.skipUnless(sys.platform == "linux", "Linux native Docker")
    def test_symlinked_or_exposed_private_parent_is_rejected(self):
        state = self.root / "state"
        state.mkdir()
        folder = setup._pair_mount_path(state)
        other = self.root / "unrelated"
        other.mkdir(mode=0o700)
        folder.parent.symlink_to(other, target_is_directory=True)
        with self.assertRaises(PermissionError), host_pair.managed_pair_server(None, folder, native_linux=True):
            self.fail("redirected pair mount accepted")
        self.assertFalse(list(other.iterdir()))
        folder.parent.unlink()
        folder.parent.mkdir()
        folder.parent.chmod(0o755)
        with self.assertRaises(PermissionError), host_pair.managed_pair_server(None, folder, native_linux=True):
            self.fail("unprotected pair mount accepted")
