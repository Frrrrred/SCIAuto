"""Windows system SSH and single-use prompt integration without any remote hosts."""
from pathlib import Path
import os
import shutil
import subprocess
from tempfile import TemporaryDirectory
from unittest import TestCase, skipUnless
from unittest.mock import patch
from types import SimpleNamespace

import local_ssh_transport as transport
from local_subagents import InvalidProfile


@skipUnless(os.name == "nt", "Windows native SSH client")
class NativeSsh(TestCase):
    row = dict(hostName="fixture.invalid", user="scientist", port=2222)

    def setUp(self):
        self.root = Path(self.enterContext(TemporaryDirectory(prefix="askpass with spaces ")))
        self.system = Path(os.environ["SystemRoot"]) / "System32/OpenSSH/ssh.exe"
        self.secret = "fixture 密码✓"
        self.enterContext(patch.dict(os.environ, {"PATH": str(self.root), "SCIAUTO_WINDOWS_ASKPASS": ""}))

    def test_source_login_without_git_supplies_only_one_password_prompt(self):
        self.assertIsNone(shutil.which("git.exe"))
        argv, env = transport.arguments(self.row, self.secret)
        self.assertEqual(Path(argv[0]), self.system)
        self.assertIn("StrictHostKeyChecking=yes", argv)
        self.assertIn("PreferredAuthentications=password", argv)
        self.assertIn("NumberOfPasswordPrompts=1", argv)
        self.assertNotIn(self.secret, str(argv))
        self.assertNotIn(self.secret, str(env))
        self.assertEqual(env["SSH_ASKPASS_REQUIRE"], "force")
        self.assertTrue(Path(env["SSH_ASKPASS"]).is_file())
        helper = self.root / "native helper.exe"
        shutil.copyfile(env["SSH_ASKPASS"], helper)
        def prompt(text):
            return subprocess.run([helper, text], env=env, capture_output=True, timeout=8,
                                  creationflags=subprocess.CREATE_NO_WINDOW)
        for other in ("Are you sure you want to continue connecting?", "Enter passphrase for key:", ""):
            result=prompt(other)
            self.assertNotEqual(result.returncode, 0)
            self.assertEqual(result.stdout + result.stderr, b"")
        first=prompt("scientist@fixture.invalid's password: ")
        self.assertEqual(first.returncode, 0)
        self.assertEqual(first.stdout, self.secret.encode() + b"\n")
        self.assertEqual(first.stderr, b"")
        replay=prompt("Password:")
        self.assertNotEqual(replay.returncode, 0)
        self.assertEqual(replay.stdout + replay.stderr, b"")

    def test_bundled_helper_needs_no_build_tools(self):
        helper = self.root / "SCIAutoAskPass.exe"
        helper.touch()
        with patch.dict(os.environ, {"SCIAUTO_WINDOWS_ASKPASS": str(helper)}), \
                patch.object(subprocess, "run", side_effect=AssertionError("must not compile")):
            client, _, env = transport.client(self.secret)
            self.assertEqual(client, self.system)
            self.assertEqual(Path(env["SSH_ASKPASS"]), helper)
            helper.unlink()
            with self.assertRaisesRegex(InvalidProfile, "修复"):
                transport.client(self.secret)

    def test_key_login_never_starts_password_flow(self):
        with patch.dict(os.environ, {"SCIAUTO_WINDOWS_ASKPASS": str(self.root / "missing.exe")}):
            client, auth, extra = transport.client("")
            self.assertEqual(client, self.system)
            self.assertIn("BatchMode=yes",auth)
            self.assertFalse(extra)

    def test_missing_clients_explains_optional_windows_capability(self):
        with patch.dict(os.environ, {"SystemRoot": str(self.root)}):
            with self.assertRaisesRegex(InvalidProfile,"可选功能"):
                transport.arguments(self.row, self.secret)

    def test_existing_git_installation_remains_a_fallback_only(self):
        git = self.root / "Git/cmd/git.exe"
        ssh = self.root / "Git/usr/bin/ssh.exe"
        for file in (git, ssh):
            file.parent.mkdir(parents=True)
            file.touch()
        with patch.dict(os.environ, {"PATH": str(git.parent)}):
            self.assertEqual(transport.client("")[0], self.system)
            with patch.dict(os.environ, {"SystemRoot": str(self.root)}):
                client, _, env = transport.client(self.secret)
                self.assertEqual(client, ssh)
                self.assertEqual(Path(env["SSH_ASKPASS"]).name, "ssh-password.sh")

    def test_compiler_failure_reports_a_repair_instead_of_a_raw_os_error(self):
        with patch.object(transport.gui_askpass, "_source_build", None), \
                patch.object(subprocess, "run", side_effect=FileNotFoundError("missing compiler")), \
                self.assertRaisesRegex(InvalidProfile,"安装包"):
            transport.client(self.secret)

    def test_incomplete_source_does_not_return_a_nonexistent_askpass_program(self):
        # The process can start normally yet reject an incomplete source tree.
        with patch.object(transport.gui_askpass, "_source_build", None), \
                patch.object(transport.gui_askpass, "__file__", str(self.root / "gui_askpass.py")), \
                self.assertRaisesRegex(InvalidProfile,"安装包"):
            transport.client(self.secret)

    def test_other_platforms_keep_their_system_client_and_shell_helper(self):
        with patch.object(transport,"os",SimpleNamespace(name="posix", environ={})):
            with patch.object(shutil, "which", return_value=None), self.assertRaises(InvalidProfile):
                transport.client(self.secret)
            with patch.object(shutil, "which", return_value="marked-ssh"):
                client, _, env = transport.client(self.secret)
                self.assertEqual(client,Path("marked-ssh"))
                self.assertEqual(Path(env["SSH_ASKPASS"]).name, "ssh-password.sh")

    def test_arguments_validate_the_target_before_allocating_a_handoff(self):
        with patch.object(transport.gui_askpass,"once",side_effect=AssertionError("unexpected handoff")):
            with self.assertRaises(InvalidProfile):
                transport.arguments(self.row, "line\nbreak")
            with self.assertRaises(InvalidProfile):
                transport.arguments(dict(self.row,proxyJump="bad host"), self.secret)
            with patch.object(transport,"client",return_value=(self.root / "missing.exe", [], {})), \
                    self.assertRaises(InvalidProfile):
                transport.arguments(self.row, "")
            argv, _ = transport.arguments(dict(self.row,proxyJump="relay.example:22"), "")
            self.assertEqual(argv[argv.index("-J")+1],"relay.example:22")
