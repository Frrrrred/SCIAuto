"""Exercise pairing with no OpenSSL executable, without a backend or user configuration."""
from hashlib import sha256
from pathlib import Path
import ssl
import subprocess
import sys
from tempfile import TemporaryDirectory
from time import time
from unittest import TestCase, skipUnless
from unittest.mock import patch

from workbench import host_pair


def handshake(server, client, name):
    """Run a real, verified TLS exchange entirely in memory."""
    request, response = ssl.MemoryBIO(), ssl.MemoryBIO()
    peer = server.context.wrap_bio(request, response, server_side=True)
    caller = client.ctx.wrap_bio(response, request, server_hostname=name)
    for _ in range(12):
        for channel in (caller, peer):
            try:
                channel.do_handshake()
            except ssl.SSLWantReadError:
                pass
        if caller.version() and peer.version():
            return caller
    raise AssertionError("TLS handshake did not finish")


@skipUnless(sys.platform == "win32", "Windows system certificate provider")
class WindowsHostCertificate(TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(TemporaryDirectory(prefix="合成配对 ' ")))
        self.folder = self.root / "mount"
        self.enterContext(patch.object(host_pair, "_locate_openssl", return_value=None))

    def verify(self, server, client, days):
        self.assertEqual({p.name for p in self.folder.iterdir()}, {"pair.json", "host.pem"})
        for name in ("host.docker.internal", "localhost", "127.0.0.1"):
            caller = handshake(server, client, name)
            self.assertIn(caller.version(), ("TLSv1.2", "TLSv1.3"))
            self.assertEqual(sha256(caller.getpeercert(binary_form=True)).hexdigest(), client.pin)
            self.assertAlmostEqual(ssl.cert_time_to_seconds(caller.getpeercert()["notAfter"]),
                                   time() + days * 86400, delta=120)
        with self.assertRaises(ssl.SSLCertVerificationError):
            handshake(server, client, "unrelated.invalid")

    def test_managed_first_run_and_rotation_keep_pin_and_hostname_checks(self):
        server = self.enterContext(host_pair.managed_pair_server(None, self.folder))
        client = host_pair.HostPair(self.folder)
        self.verify(server, client, host_pair.CERT_VALIDITY_DAYS)
        original_pin = client.pin
        result = host_pair.rotate_pair_certificate(server, self.folder, days=3)
        self.assertNotEqual(result["sha256"], original_pin)
        with self.assertRaises(ssl.SSLCertVerificationError):
            handshake(server, client, host_pair.HOST)
        client._reload_if_changed()
        self.assertEqual(client.pin, result["sha256"])
        self.verify(server, client, 3)

    def test_restricted_pairing_uses_only_ephemeral_key_material(self):
        with patch.object(host_pair.subprocess, "run", wraps=subprocess.run) as launch:
            server = self.enterContext(host_pair.paired_server(None, self.folder, ["fixture"]))
        self.assertEqual(launch.call_count, 1)
        args, kwargs = launch.call_args
        self.assertTrue(Path(args[0][0]).is_absolute())
        self.assertIn("-NoProfile", args[0])
        self.assertNotIn("-ExecutionPolicy", args[0])
        self.assertTrue(kwargs["check"])
        self.assertNotIn("PATH", kwargs["env"])
        self.assertEqual(kwargs["stdout"], subprocess.DEVNULL)
        self.assertEqual(kwargs["stderr"], subprocess.DEVNULL)
        self.assertFalse(Path(kwargs["cwd"]).exists())
        client = host_pair.HostPair(self.folder)
        self.assertEqual(client.allowed, {"fixture"})
        self.verify(server, client, 1)

    def test_missing_or_truncated_system_path_never_uses_path_lookup(self):
        import ctypes

        with patch.object(ctypes.windll.kernel32, "GetSystemDirectoryW") as lookup, \
                patch.object(host_pair.subprocess, "run") as launch:
            for length in (0, 32768):
                lookup.return_value = length
                with self.assertRaisesRegex(OSError, "Windows"):
                    host_pair._windows_certificate(self.root, 1)
            launch.assert_not_called()

    def test_blocked_provider_preserves_previous_pair_and_fails_closed(self):
        server = self.enterContext(host_pair.managed_pair_server(None, self.folder))
        original = host_pair.HostPair(self.folder)
        with patch.object(host_pair.subprocess, "run", side_effect=subprocess.CalledProcessError(1, "blocked")):
            with self.assertRaisesRegex(OSError, "Windows"):
                host_pair.rotate_pair_certificate(server, self.folder)
        self.assertEqual(original.pin, host_pair.HostPair(self.folder).pin)
        self.verify(server, original, host_pair.CERT_VALIDITY_DAYS)


class MissingCertificateProvider(TestCase):
    def test_other_platforms_still_require_openssl(self):
        with TemporaryDirectory() as tmp, patch.object(host_pair.sys, "platform", "linux"), \
                patch.object(host_pair, "_locate_openssl", return_value=None), \
                patch.object(host_pair.subprocess, "run") as command:
            with self.assertRaisesRegex(FileNotFoundError, "OpenSSL"):
                with host_pair.managed_pair_server(None, Path(tmp) / "mount"):
                    self.fail("Unexpected successful pairing")
            command.assert_not_called()
