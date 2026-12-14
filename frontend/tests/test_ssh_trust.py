"""Only explicit confirmation of the registered endpoint may establish trust."""
import base64
import hashlib
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import patch

from local_backend import Library
import local_ssh
import local_ssh_transport as transport
from local_subagents import InvalidProfile
from workbench.project import Busy


RAW = b"\0\0\0\x0bssh-ed25519\0\0\0 " + bytes(range(32))
KEY = base64.b64encode(RAW).decode()
FP = "SHA256:" + base64.b64encode(hashlib.sha256(RAW).digest()).decode().rstrip("=")
UNKNOWN = b"No ED25519 host key is known for [node.invalid]:2222 and you have requested strict checking.\r\nHost key verification failed.\r\n"


class HostTrust(TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(TemporaryDirectory()))
        self.lib = Library(self.root, [])
        self.fields = dict(alias="lab", user="test", hostName="node.invalid", port=2222, note="")
        self.row = self.lib.put_ssh(None, self.fields)
        self.version = self.row["version"]

    def challenge(self):
        with patch.object(transport, "hostname", side_effect=transport.connection_error(UNKNOWN)), \
             patch("local_ssh_trust.read_public_key", return_value=("ssh-ed25519", KEY)):
            return self.lib.ssh_identity("lab", self.version, "transient")

    def selected(self, lib, row):
        with lib.profile_scope(None) as (project, lease), project.transaction() as db:
            project.authorize(db, lease, "manage")
            return local_ssh.selected(db, row["alias"], row["version"])

    def test_confirm_only_after_challenge_and_preserve_on_restart(self):
        with self.assertRaises(Busy):
            self.lib.ssh_confirm_host("lab", self.version, FP)
        result = self.challenge()
        self.assertEqual(result, dict(alias="lab",version=self.version,confirmation=dict(
            hostName="node.invalid", port=2222, algorithm="ssh-ed25519", fingerprint=FP)))
        self.assertEqual(self.row, self.selected(self.lib, self.row))
        with self.assertRaises(Busy):
            self.lib.ssh_confirm_host("lab", self.version, FP[:-2]+"aa")
        self.assertEqual(self.lib.ssh_confirm_host("lab", self.version, FP),
                         dict(alias="lab", version=self.version, fingerprint=FP))
        lib = Library(self.root, [])
        self.assertEqual(lib.ssh_hosts()["items"], [self.row])
        pinned = self.selected(lib, self.row)
        args, _ = transport.arguments(pinned, "")
        self.assertIn("StrictHostKeyChecking=yes", args)
        hosts = next(v.split("=", 1)[1].strip('"') for v in args if v.startswith("UserKnownHostsFile="))
        self.assertEqual(Path(hosts).read_text().strip(), f"[node.invalid]:2222 ssh-ed25519 {KEY}")
        with patch.object(transport, "hostname", side_effect=transport.connection_error(UNKNOWN)), \
             patch("local_ssh_trust.read_public_key") as scan, self.assertRaises(InvalidProfile):
            lib.ssh_identity("lab", self.version)
        scan.assert_not_called()
        extra = lib.put_ssh(None, self.fields | {"alias":"backup"})
        different = lib.put_ssh(None, self.fields | {"port":22,"alias":"other"})
        self.assertEqual(self.selected(lib, different), different)
        lib.drop_ssh("lab", self.version)
        self.assertNotEqual(self.selected(lib, extra), extra)
        lib.drop_ssh("backup", extra["version"])
        new = lib.put_ssh(None, self.fields)
        self.assertEqual(self.selected(lib, new), new)

    def test_expired_or_edited_host_cannot_be_confirmed(self):
        with patch("local_ssh_trust.monotonic", return_value=0):
            self.challenge()
        with patch("local_ssh_trust.monotonic", return_value=301), self.assertRaises(Busy):
            self.lib.ssh_confirm_host("lab", self.version, FP)
        self.challenge()
        self.lib.put_ssh(self.version, self.fields | {"hostName":"different.invalid"})
        with self.assertRaises(Busy):
            self.lib.ssh_confirm_host("lab", self.version, FP)

    def test_changed_revoked_or_generic_errors_never_offer_trust(self):
        for error in [b"REMOTE HOST IDENTIFICATION HAS CHANGED!", b"Host key verification failed.",
                      b"REVOKED HOST KEY DETECTED!\n"+UNKNOWN, b"Permission denied"]:
            with self.subTest(error=error), patch.object(transport,"hostname",side_effect=transport.connection_error(error)), \
                 patch("local_ssh_trust.read_public_key") as scan, self.assertRaises(InvalidProfile):
                self.lib.ssh_identity("lab", self.version)
            scan.assert_not_called()

    def test_key_reader_accepts_only_the_requested_host_and_key_type(self):
        from local_ssh_trust import parse_key
        line = f"[node.invalid]:2222 ssh-ed25519 {KEY}"
        self.assertEqual(parse_key("# greeting\n"+line, self.row, "ed25519"), ("ssh-ed25519", KEY))
        for invalid in ["",line+"\n"+line,line.replace("node.invalid","other.invalid"),
                        line.replace("2222","22"),line.replace("ssh-ed25519","ssh-rsa"),
                        line.replace(KEY,"AAAA"),line+" unexpected"]:
            with self.subTest(invalid=invalid), self.assertRaises(InvalidProfile):
                parse_key(invalid, self.row, "ed25519")
