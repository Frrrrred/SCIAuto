"""Offline checks for SCIAutoMemory, with no on-disk Docker profile or account."""
from contextlib import redirect_stderr, redirect_stdout
import hashlib
import io
import json
from pathlib import Path
import subprocess
import tempfile
import unittest
from unittest.mock import patch
from urllib.request import Request

from release.desktop import local_setup as setup

HOST = "npipe:////./pipe/dockerDesktopLinuxEngine" if setup.os.name == "nt" else "unix:///var/run/docker.sock"
IMAGE = "local/sciautomemory:1.1.0-r1"
DIGEST = "sha256:" + "a" * 64
OTHER = "sha256:" + "b" * 64
DATA = b"synthetic offline release"


class MemoryDownload(unittest.TestCase):
    def setUp(self):
        self.runtime = Path(self.enterContext(tempfile.TemporaryDirectory()))
        bundle = Path(setup.__file__).with_name("environment_bundle.py")
        self.manifest = {"platform": "linux/amd64", "environmentBundleSHA256": setup.sha256_file(bundle)}
        self.write_manifest()
        self.enterContext(patch.multiple(setup, MEMORY_SIZE=len(DATA), MEMORY_SHA256=hashlib.sha256(DATA).hexdigest(),
                                        MEMORY_IMAGE_ID=DIGEST, MEMORY_ALTERNATE_IDS=(OTHER,)))
        self.stub = self.enterContext(patch.object(setup, "build_opener")).return_value
        self.stub.open.return_value = io.BytesIO(DATA)
        self.runner = self.enterContext(patch.object(subprocess, "run", side_effect=self.respond))
        self.load = self.enterContext(patch.object(subprocess, "Popen"))
        self.child = self.load.return_value.__enter__.return_value
        self.child.wait.return_value = 0
        self.loaded = io.BytesIO()
        self.child.stdin.__enter__.return_value = self.loaded
        self.child.stdin.write.side_effect = self.loaded.write
        self.images = {}
        self.operations = []
        self.info = b"linux/x86_64"
        self.post_id = DIGEST

    def write_manifest(self):
        (self.runtime / "components.json").write_text(json.dumps(self.manifest), encoding="utf-8")

    def respond(self, cmd, **kwargs):
        self.assertEqual(cmd[:3], ["docker-test", "--host", HOST])
        self.assertNotIn("DOCKER_CONTEXT", kwargs["env"])
        action = cmd[3:5]
        name = cmd[-1]
        self.operations.append(tuple(action))
        if action[0] == "info":
            out = self.info
        elif action == ["image", "inspect"]:
            if self.loaded.getvalue() and name == self.post_id:
                self.images[name] = name
            if name not in self.images:
                return subprocess.CompletedProcess(cmd, 1, b"", b"no such image")
            out = (self.images[name]+"|linux/amd64|").encode()
        elif action == ["image", "tag"]:
            self.assertNotIn(name, self.images)
            self.assertEqual(name, IMAGE)
            self.images[name] = self.images[cmd[-2]]
            out = b""
        else:
            self.fail("unexpected docker operation")
        return subprocess.CompletedProcess(cmd, 0, out, b"")

    def run_cli(self, host=HOST, *, fails=False):
        argv = ["local_setup.py", "fetch-memory", "--runtime", str(self.runtime),
                "--docker-bin", "docker-test", "--docker-host", host]
        with patch.object(setup.sys, "argv", argv), redirect_stdout(io.StringIO()) as output, redirect_stderr(io.StringIO()) as err:
            self.assertEqual(setup._cli(), int(fails), err.getvalue())
        if fails:
            self.assertTrue(err.getvalue())
            self.assertEqual(output.getvalue(), "")
            return
        self.assertEqual(json.loads(output.getvalue()), {"ok": True, "image": IMAGE})

    def test_verified_import_and_repeat(self):
        self.run_cli()
        self.assertEqual(self.loaded.getvalue(), DATA)
        self.assertEqual(self.images[IMAGE], DIGEST)
        self.run_cli()
        self.stub.open.assert_called_once()
        self.assertEqual(self.stub.open.call_args.args[0], setup.MEMORY_URL)
        self.load.assert_called_once()
        self.assertEqual(self.load.call_args.args[0],
                         ["docker-test", "--host", HOST, "image", "load", "--quiet"])
        self.assertEqual(self.operations.count(("image", "tag")), 1)

    def test_alternate_engine_image_id(self):
        self.post_id = OTHER
        self.run_cli()
        self.assertEqual(self.images[IMAGE], OTHER)

    def test_rejects_untrusted_redirects(self):
        handler = setup._ReleaseRedirect()
        req = Request(setup.MEMORY_URL)
        for url in ("http://github.com/test", "https://github.com.fake.test/test",
                    "https://user@github.com/path", "https://github.com:8443/a", "file:///bad"):
            with self.subTest(url=url), self.assertRaises(ValueError):
                handler.redirect_request(req, None, 302, "", {}, url)
        allowed = "https://release-assets.githubusercontent.com/download?sig=synthetic"
        self.assertEqual(handler.redirect_request(req, None, 302, "", {}, allowed).full_url, allowed)

    def test_platform_and_endpoint_before_download(self):
        self.run_cli("tcp://machine.invalid:2375", fails=True)
        self.run_cli("", fails=True)
        self.runner.assert_not_called()
        self.info = b"linux/aarch64"
        self.run_cli(fails=True)
        self.stub.open.assert_not_called()
        self.load.assert_not_called()

    def test_unverified_helper_module(self):
        self.manifest["environmentBundleSHA256"] = "0" * 64
        self.write_manifest()
        self.run_cli(fails=True)
        self.runner.assert_not_called()

    def test_incompatible_installer_rejected_without_docker(self):
        self.manifest["platform"] = "linux/arm64"
        self.write_manifest()
        self.run_cli(fails=True)
        self.runner.assert_not_called()
        self.stub.open.assert_not_called()

    def test_failed_load_not_promoted(self):
        self.child.wait.return_value = 1
        self.run_cli(fails=True)
        self.assertNotIn(("image", "tag"), self.operations)

    def test_io_error_does_not_show_redirect_details(self):
        self.stub.open.side_effect = TimeoutError("private redirect")
        with self.assertRaisesRegex(ValueError, "GitHub") as ctx:
            setup._memory_download(io.BytesIO())
        self.assertNotIn("private redirect", str(ctx.exception))
        self.load.assert_not_called()

    def test_missing_release_pins_prevent_any_action(self):
        with patch.object(setup, "MEMORY_SHA256", ""):
            self.run_cli(fails=True)
        self.runner.assert_not_called()
        self.stub.open.assert_not_called()

    def test_corrupt_or_short_or_oversize_does_not_reach_docker_load(self):
        for payload in (DATA[:-1], DATA+b"!", b"?"*len(DATA)):
            self.stub.open.return_value = io.BytesIO(payload)
            with self.subTest(payload=payload):
                self.run_cli(fails=True)
        self.load.assert_not_called()
        self.assertNotIn(("image", "tag"), self.operations)

    def test_wrong_loaded_id_never_tagged(self):
        self.post_id = "sha256:" + "9" * 64
        self.run_cli(fails=True)
        self.assertNotIn(("image", "tag"), self.operations)

    def test_refuse_existing_conflicting_tag(self):
        self.images[IMAGE] = "sha256:" + "c" * 64
        self.run_cli(fails=True)
        self.stub.open.assert_not_called()
        self.load.assert_not_called()

    def test_refuse_tag_created_during_download(self):
        def replace(*args, **kw):
            self.images[IMAGE] = "sha256:" + "d" * 64
            return io.BytesIO(DATA)
        self.stub.open.side_effect = replace
        self.run_cli(fails=True)
        self.assertNotIn(("image", "tag"), self.operations)
