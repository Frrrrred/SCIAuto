"""Trial distribution trust boundary and temporary user-profile tests."""
import hashlib
import json
import os
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch
from zipfile import ZipFile


class TrialPackage(unittest.TestCase):
    def setUp(self):
        from release.desktop import trial_server
        self.trial = trial_server
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory())).resolve()
        self.dest = self.root / "app"
        self.wheel = self.root / "sciauto-1-py3-none-any.whl"

    def build(self, *names, **overrides):
        with ZipFile(self.wheel, "w") as bundle:
            for member in names:
                bundle.writestr(member, b"test")
        digest = hashlib.sha256(self.wheel.read_bytes()).hexdigest()
        meta = dict(wheel=self.wheel.name, wheelSHA256=digest, applicationCommit="a"*40)
        (self.root/"components.json").write_text(json.dumps(meta | overrides))
        return digest

    def test_verified_package_does_not_update_a_shared_environment(self):
        digest = self.build("frontend/local_server.py")
        identity = self.trial.unpack(self.root, self.dest)
        self.assertEqual(identity, {"applicationCommit":"a"*40, "wheelSHA256":digest})
        self.assertEqual((self.dest/"frontend/local_server.py").read_bytes(), b"test")
        with self.assertRaises(FileExistsError):
            self.trial.unpack(self.root, self.dest)

    def test_bad_identity_or_member_is_rejected_before_extraction(self):
        for meta in (dict(applicationCommit="latest"), dict(applicationCommit="0"*40),
                     dict(wheel="../test.whl"), dict(wheelSHA256="0"*64)):
            self.build("frontend/module.py", **meta)
            with self.subTest(meta=meta), self.assertRaises(ValueError):
                self.trial.unpack(self.root, self.dest)
            self.assertFalse(self.dest.exists())
        # Windows normalizes backslashes in ZipFile.writestr, so test that input directly.
        with self.assertRaises(ValueError):
            self.trial._member("dir\\file")
        for name in ("../test", "C:/tmp/item", "aux.txt", "a./b", "a:b", "file", "File. "):
            self.build("File", name)
            with self.subTest(member=name), self.assertRaises(ValueError):
                self.trial.unpack(self.root, self.dest)
            self.assertFalse(self.dest.exists())

    def test_no_redirected_session_or_package_path(self):
        self.assertEqual(self.trial.local_path(self.root), self.root)
        with self.assertRaises(ValueError):
            self.trial.local_path(self.root/".."/self.root.name)
        with self.assertRaises(ValueError):
            self.trial.local_path(Path("local"))
        if os.name == "nt":
            with self.assertRaises(ValueError):
                self.trial.local_path(Path(r"\\server\share\invalid"))
        with patch.object(Path, "is_symlink", return_value=True), self.assertRaises(ValueError):
            self.trial.local_path(self.root)
        self.build("frontend/module.py")
        os.link(self.wheel, self.root/"alias.whl")
        with self.assertRaises(ValueError):
            self.trial.unpack(self.root, self.dest)
        self.assertFalse(self.dest.exists())

    def test_profile_has_no_parent_overrides_or_actor_secrets(self):
        source = {"SCIAUTO_HOME":"outer","SCIAUTO_CREDENTIALS_DIR":"old","SCIAUTO_SAFE_MODE":"1",
                  "HTTPS_PROXY":"external","GITHUB_TOKEN":"redacted", "SystemRoot":"C:/Windows"}
        with patch.dict("os.environ",source,clear=True):
            self.trial.profile(self.root)
            self.assertEqual(os.environ["SCIAUTO_BIND_HOST"],"127.0.0.1")
            self.assertEqual(os.environ["SCIAUTO_PYTHON"],sys.executable)
            for name in ("GITHUB_TOKEN","HTTPS_PROXY","SCIAUTO_SAFE_MODE"):
                self.assertNotIn(name,os.environ)
            for name in ("SCIAUTO_HOME","SCIAUTO_CREDENTIALS_DIR","SCIAUTO_BLIND_VAULT_DIR","TEMP","USERPROFILE"):
                self.assertTrue(Path(os.environ[name]).is_relative_to(self.root))
            with self.assertRaises(FileExistsError):
                self.trial.profile(self.root)

    def test_no_process_spawn_or_network_clients(self):
        for event in ("socket.connect", "socket.getaddrinfo", "subprocess.Popen", "os.system","os.startfile"):
            with self.subTest(event=event), self.assertRaises(PermissionError):
                self.trial.restrict(event, ())
        with self.assertRaises(PermissionError):
            self.trial.restrict("socket.bind", (None, ("0.0.0.0",0)))
        self.trial.restrict("socket.bind", (None, ("127.0.0.1",0)))

    def test_server_is_closed_on_eof_and_broken_startup_pipe(self):
        from io import StringIO
        from unittest.mock import MagicMock
        for broken in (False, True):
            server = MagicMock()
            with patch("sys.stdin") as source, patch("sys.stdout",new_callable=StringIO) as output:
                source.buffer.read.return_value = b""
                if broken:
                    output.close()
                    with self.assertRaises(ValueError):
                        self.trial.serve(server, "private URL")
                else:
                    self.trial.serve(server, "private URL")
                    self.assertEqual(output.getvalue(), "private URL\n")
                    source.buffer.read.assert_called_once_with(1)
            server.serve_forever.assert_called_once()
            server.shutdown.assert_called_once()
            server.library.wait_for_exit.assert_called_once()

    def test_normal_interpreter_cannot_be_used_as_a_preview(self):
        from types import SimpleNamespace
        required = dict(isolated=1, dont_write_bytecode=1, no_site=1)
        for key in required:
            flags = SimpleNamespace(**(required | {key: 0}))
            with self.subTest(missing=key), patch.object(sys, "flags", flags), self.assertRaises(RuntimeError):
                self.trial.main(str(self.root))
        self.assertFalse(any(self.root.iterdir()))
