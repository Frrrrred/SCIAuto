"""Offline SSH setup through the same authenticated desktop routes used by the host card."""
import hashlib
import os
from pathlib import Path
import subprocess
from tempfile import TemporaryDirectory
from unittest import TestCase, skipUnless
from unittest.mock import patch
from zipfile import ZipFile

from local_backend import Library
from local_desktop_api import bind_desktop_routes
from local_subagents import InvalidProfile
import local_ssh_transport as transport
from release.desktop import windows_package


FILES = {"ssh.exe", "ssh-keyscan.exe", "libcrypto.dll", "LICENSE.txt", "NOTICE.txt"}


class Bundle(TestCase):
    def test_pinned_client_bundle_is_rechecked_before_reuse(self):
        from frontend import windows_ssh_client as client
        folder = Path(self.enterContext(TemporaryDirectory()))
        output = folder / "build"
        output.mkdir()
        bundle = folder / client.BUNDLE
        with ZipFile(bundle, "w") as archive:
            for name in FILES:
                archive.writestr(name, name)
        with self.assertRaisesRegex(ValueError, "SHA256"):
            windows_package.openssh_payload(bundle, output)
        pinned = hashlib.sha256(bundle.read_bytes()).hexdigest()
        expected = {n: hashlib.sha256(n.encode()).hexdigest() for n in FILES}
        with patch.object(windows_package, "CLIENT_BUNDLE_SHA256", pinned, create=True):
            with self.assertRaisesRegex(ValueError, "SHA256"):
                windows_package.openssh_payload(bundle, output)
            with patch.object(client, "HASHES", expected):
                [payload] = windows_package.openssh_payload(bundle, output)
                self.assertEqual(payload.read_bytes(), bundle.read_bytes())
                with ZipFile(bundle, "a") as archive:
                    archive.writestr("sshd.exe", b"unexpected")
                with self.assertRaisesRegex(ValueError, "SHA256"):
                    windows_package.openssh_payload(bundle, output)

    def test_non_windows_host_inventory_does_not_advertise_offline_windows_setup(self):
        from frontend import windows_ssh_client as client
        with patch.object(client, "os") as platform:
            platform.name = "posix"
            self.assertEqual(client.inventory(), {})

    def test_client_only_and_verified_upstream(self):
        folder = Path(self.enterContext(TemporaryDirectory()))
        source = folder / "OpenSSH-Win64.zip"
        with ZipFile(source, "w") as archive:
            for name in FILES | {"sshd.exe", "install-sshd.ps1"}:
                archive.writestr("OpenSSH-Win64/" + name, name)
        with self.assertRaisesRegex(ValueError, "SHA256"):
            windows_package.openssh_payload(source, folder)
        self.assertEqual(windows_package.openssh_payload(None, folder), [])
        from frontend import windows_ssh_client as client
        with patch.object(client, "SOURCE_HASH", hashlib.sha256(source.read_bytes()).hexdigest()), \
                patch.object(client, "HASHES", {n: hashlib.sha256(n.encode()).hexdigest() for n in FILES}):
            [payload] = windows_package.openssh_payload(source, folder)
        with ZipFile(payload) as slim:
            self.assertEqual(set(slim.namelist()), FILES)
            self.assertEqual(slim.read("LICENSE.txt"), b"LICENSE.txt")


@skipUnless(os.name == "nt", "Windows-only local deployment")
class OfflineClient(TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(TemporaryDirectory(prefix="work bench ")))
        self.lib = Library(self.root / "projects", [])
        self.helper = self.root / "SCIAutoAskPass.exe"
        self.helper.touch()
        self.env = {"SystemRoot": str(self.root), "PATH": str(self.root), "LOCALAPPDATA": str(self.root),
                    "SCIAUTO_WINDOWS_ASKPASS": str(self.helper)}
        self.enterContext(patch.dict(os.environ, self.env))
        self.archive = self.root / "SCIAutoOpenSSH.zip"
        self.bundle()
        self.routes = {}
        bind_desktop_routes(self.routes, self.lib)

    def bundle(self, bad=None):
        with ZipFile(self.archive, "w") as archive:
            for name in FILES:
                archive.writestr(name, "corrupt" if bad == name else name)

    def enable_fixture(self):
        from frontend import windows_ssh_client as client
        self.enterContext(patch.object(client, "HASHES", {n: hashlib.sha256(n.encode()).hexdigest() for n in FILES}))
        def probe(argv, **kwargs):
            if tuple(argv[1:]) == ("-V",):
                return subprocess.CompletedProcess(argv, 0, b"", b"OpenSSH_10.4p1 for Windows")
            self.assertEqual(Path(argv[0]).name, "ssh-keyscan.exe")
            return subprocess.CompletedProcess(argv, 1, b"", b"usage: ssh-keyscan [options]")
        return self.enterContext(patch.object(subprocess, "run", side_effect=probe))

    def install(self):
        fn, args = self.routes["/local/ssh-install-client"]
        self.assertFalse(args)
        return fn()

    def test_explicit_rechecked_private_install_preserves_profile_and_system_priority(self):
        row = self.lib.put_ssh(None, dict(alias="lab",hostName="test.invalid",port=22,user="lab",note=""))
        before = self.lib.ssh_hosts()
        self.assertEqual(before["client"], dict(ready=False, offline=True))
        with self.assertRaises(InvalidProfile):
            transport.client("")
        probe = self.enable_fixture()
        self.assertTrue(self.install()["ready"])
        self.assertEqual(probe.call_count, 2)
        ssh, _, env = transport.client("fixture")
        self.assertTrue(ssh.is_relative_to(self.root / "SCIAuto"))
        self.assertEqual({p.name for p in ssh.parent.iterdir()}, FILES)
        self.assertEqual(env["SSH_ASKPASS"], str(self.helper))
        self.assertEqual(self.lib.ssh_hosts(), dict(items=[row], client=dict(ready=True, source="managed")))
        stamp = ssh.stat().st_mtime_ns
        self.assertTrue(self.install()["ready"])
        self.assertEqual(ssh.stat().st_mtime_ns, stamp)
        ssh.write_bytes(b"changed")
        self.assertFalse(self.lib.ssh_hosts()["client"]["ready"])
        self.assertTrue(self.install()["ready"])
        self.assertEqual(ssh.read_bytes(), b"ssh.exe")
        native = self.root / "System32/OpenSSH/ssh.exe"
        native.parent.mkdir(parents=True)
        native.touch()
        native.with_name("ssh-keyscan.exe").touch()
        self.assertEqual(transport.client("")[0], native)
        self.assertEqual(self.install(), dict(ready=True, source="system"))

    def test_duplicate_command_on_path_and_incomplete_windows_client_are_not_used(self):
        probe = self.enable_fixture()
        (self.root / "ssh.exe").touch()
        (self.root / "ssh-keyscan.exe").touch()
        native = self.root / "System32/OpenSSH/ssh.exe"
        native.parent.mkdir(parents=True)
        native.touch()
        self.assertEqual(self.lib.ssh_hosts()["client"], dict(ready=False, offline=True))
        self.assertTrue(self.install()["ready"])
        for call in probe.call_args_list:
            self.assertTrue(Path(call.args[0][0]).is_relative_to(self.root / "SCIAuto"))
        self.assertTrue(transport.client("")[0].is_relative_to(self.root / "SCIAuto"))

    def test_incomplete_damaged_and_repointed_client_files_do_not_pass_recheck(self):
        self.enable_fixture()
        self.install()
        exe = transport.client("")[0]
        with patch("workbench.identity.is_reparse_or_link", side_effect=lambda p:p==exe):
            self.assertFalse(self.lib.ssh_hosts()["client"]["ready"])
        exe.unlink()
        self.assertFalse(self.lib.ssh_hosts()["client"]["ready"])
        self.assertTrue(self.install()["ready"])
        self.assertTrue(exe.is_file())

    def test_nonabsolute_install_paths_or_oversized_bundles_never_run_tools(self):
        probe = self.enable_fixture()
        for setting in ("SCIAUTO_WINDOWS_ASKPASS","LOCALAPPDATA"):
            with patch.dict(os.environ,{setting:"relative"}):
                self.assertFalse(self.lib.ssh_hosts()["client"]["offline"])
        with self.archive.open("ab") as archive:
            archive.truncate((6 << 20) + 1)
        with self.assertRaisesRegex(InvalidProfile,"校验"):
            self.install()
        probe.assert_not_called()

    def test_available_git_fallback_does_not_force_an_install(self):
        git = self.root / "Git/cmd/git.exe"
        ssh = self.root / "Git/usr/bin/ssh.exe"
        for path in (git, ssh):
            path.parent.mkdir(parents=True)
            path.touch()
        with patch.dict(os.environ,{"PATH": str(git.parent)}):
            self.assertEqual(self.install(), dict(ready=True, source="git"))
            self.assertFalse((self.root / "SCIAuto").exists())

    def test_unexpected_payload_probe_or_modified_directory_cannot_hide_a_bad_install(self):
        from frontend import windows_ssh_client as client
        probe = self.enable_fixture()
        with ZipFile(self.archive, "a") as archive:
            archive.writestr("sshd.exe", b"bad")
        with self.assertRaisesRegex(InvalidProfile, "校验"):
            self.install()
        probe.assert_not_called()
        self.bundle()
        with patch("workbench.identity.is_reparse_or_link", return_value=True):
            self.assertFalse(self.lib.ssh_hosts()["client"]["offline"])
            with self.assertRaises(InvalidProfile):
                self.install()
        probe.side_effect = [subprocess.CompletedProcess([], 0, b"", b"wrong version"),
                             subprocess.CompletedProcess([], 1, b"", b"usage: ssh-keyscan")]
        with self.assertRaisesRegex(InvalidProfile, "复检"):
            self.install()
        self.assertFalse(client.inventory()["client"]["ready"])
        with patch.object(client, "_deploy"):
            with self.assertRaisesRegex(InvalidProfile, "复检"):
                self.install()

    def test_broken_archive_or_probe_never_activates_client(self):
        probe = self.enable_fixture()
        self.bundle("libcrypto.dll")
        with self.assertRaisesRegex(InvalidProfile, "校验"):
            self.install()
        probe.assert_not_called()
        self.bundle()
        probe.side_effect = subprocess.TimeoutExpired("ssh", 5)
        with self.assertRaisesRegex(InvalidProfile, "复检"):
            self.install()
        self.assertFalse(self.lib.ssh_hosts()["client"]["ready"])
        self.archive.unlink()
        self.assertEqual(self.lib.ssh_hosts()["client"], dict(ready=False, offline=False))
        with self.assertRaisesRegex(InvalidProfile, "可选功能"):
            self.install()
