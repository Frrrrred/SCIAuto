"""Offline contracts for Apple Silicon distribution. No real identity is used."""
from base64 import b64encode
import hashlib
import json
import os
from pathlib import Path
import plistlib
import subprocess
import tempfile
import unittest
from unittest.mock import patch

from release.desktop import mac_signing as signing
from release.desktop import mac_builder


class MacSigning(unittest.TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory())).resolve()
        self.app = self.root / "Example.app"
        self.dmg = self.root / "Example.dmg"
        self.dmg.write_bytes(b"unstapled")
        self.keychain = self.root / "test keychain"
        self.keychain.touch()
        self.identity = "AB" * 20
        self.team = "F123456789"
        self.profile = "private-test-profile"
        self.credentials = dict(SCIAUTO_SIGNING_IDENTITY=self.identity, SCIAUTO_TEAM_ID=self.team,
                                SCIAUTO_NOTARY_PROFILE=self.profile, SCIAUTO_REQUIRE_NOTARIZATION="1",
                                SCIAUTO_NOTARY_KEYCHAIN=str(self.keychain))
        self.enterContext(patch.dict(os.environ, self.credentials, clear=True))
        self.commands = []
        self.entitlements = {}
        self.answer = dict(id="7a81a603-9387-4757-902c-4cbfa2db9520", status="Accepted")
        self.authority = "Developer ID Application: Example"
        self.fail = None
        self.enterContext(patch.object(signing.subprocess, "run", side_effect=self.run_apple_tool))

    def run_apple_tool(self, args, **kwargs):
        argv = list(map(str, args))
        self.commands.append(argv)
        self.assertTrue(kwargs["check"])
        self.assertTrue(kwargs["text"])
        capture = "find-identity" in argv or "submit" in argv
        self.assertEqual(kwargs["stdout"], subprocess.PIPE if capture else None)
        if "--verify" in argv:
            self.assertEqual("--deep" in argv, Path(argv[-1]).suffix == ".app")
        if self.fail in argv:
            raise subprocess.CalledProcessError(1, argv)
        if "--entitlements" in argv:
            path = Path(argv[argv.index("--entitlements") + 1])
            self.entitlements[Path(argv[-1])] = plistlib.loads(path.read_bytes())
        if "staple" in argv:
            self.dmg.write_bytes(b"stapled")
        stdout = ""
        if "find-identity" in argv:
            stdout = f'  1) {self.identity} "{self.authority} ({self.team})"\n'
        if "submit" in argv:
            stdout = json.dumps(self.answer)
        return subprocess.CompletedProcess(args, 0, stdout, "")

    def test_no_credential_preview_never_uses_apple_services(self):
        with patch.dict(os.environ, {}, clear=True):
            self.assertIsNone(signing.configuration())
            signing.sign_app(self.app, None)
            self.assertIsNone(signing.finish_image(self.dmg, self.app, None))
        self.assertTrue(any("--sign" in c and "-" in c for c in self.commands))
        self.assertFalse(any("--timestamp" in c or c[0] in {"spctl", "security", "xcrun"} for c in self.commands))

    def test_partial_configuration_cannot_fall_back_to_preview_or_auto_submit(self):
        for key in set(self.credentials) - {"SCIAUTO_NOTARY_KEYCHAIN"}:
            with self.subTest(key=key), patch.dict(os.environ, {key: ""}), self.assertRaises(ValueError):
                signing.configuration()
        for key, bad in (("SCIAUTO_SIGNING_IDENTITY", "-"), ("SCIAUTO_SIGNING_IDENTITY", "A" * 39),
                         ("SCIAUTO_TEAM_ID", "a" * 10), ("SCIAUTO_REQUIRE_NOTARIZATION", "yes"),
                         ("SCIAUTO_NOTARY_PROFILE", "--other"), ("SCIAUTO_NOTARY_KEYCHAIN", "relative")):
            with self.subTest(key=key), patch.dict(os.environ, {key: bad}), self.assertRaises(ValueError):
                signing.configuration()
        self.assertFalse(self.commands)

    def test_explicit_opt_in_and_missing_file_checks(self):
        with patch.dict(os.environ), self.assertRaises(ValueError):
            del os.environ["SCIAUTO_REQUIRE_NOTARIZATION"]
            signing.configuration()
        with patch.dict(os.environ, SCIAUTO_NOTARY_KEYCHAIN=str(self.root / "missing")), self.assertRaises(ValueError):
            signing.configuration()
        self.assertFalse(self.commands)
        with patch.dict(os.environ):
            del os.environ["SCIAUTO_NOTARY_KEYCHAIN"]
            self.assertEqual(signing.configuration().keychain_args(), [])

    def test_wrong_certificate_and_wrong_team_are_rejected_before_signing(self):
        self.authority = "Apple Development: Example"
        with self.assertRaises(ValueError):
            signing.configuration()
        self.authority = "Developer ID Application: Example"
        self.team = "Z123456789"
        with self.assertRaises(ValueError):
            signing.configuration()
        self.assertFalse(any("--sign" in c for c in self.commands))

    def test_only_the_interpreter_can_load_third_party_extensions(self):
        python = self.root / "python"
        interpreter = python / "bin/python3"
        files = [interpreter, python / "lib/helper.dylib", python / "lib/plugin.so", python / "bin/helper"]
        for path, magic in zip(files, ["cffaedfe", "feedfacf", "cafebabe", "cefaedfe"]):
            path.parent.mkdir(exist_ok=True, parents=True)
            path.write_bytes(bytes.fromhex(magic) + b"\0" * 20)
        (python / "lib/script.py").write_text("#!/usr/bin/python3")
        doc = python / "LICENSE"
        doc.touch()
        if os.name == "posix":
            (python / "bin/alias").symlink_to(interpreter)
            (python / "link").symlink_to(self.root)
        identity = signing.configuration()
        # macOS exposes both /var/folders and /private/var/folders for a staging directory.
        self.assertEqual(signing.sign_python(python / ".." / "python", identity), len(files))
        signing.sign_app(self.app, identity)
        signed = [c for c in self.commands if "--sign" in c]
        self.assertCountEqual([Path(c[-1]).resolve() for c in signed], [p.resolve() for p in [*files, self.app]])
        self.assertEqual([Path(c[-1]) for c in signed[-2:]], [interpreter, self.app])
        self.assertEqual(self.entitlements, {interpreter: {"com.apple.security.cs.disable-library-validation": True}})
        for c in signed:
            self.assertNotIn("--deep", c)
            self.assertIn(self.identity, c)
            self.assertIn("--timestamp", c)
            self.assertIn("runtime", c)
            self.assertIn(str(self.keychain), c)

    def test_missing_mach_o_entrypoint_cannot_be_submitted(self):
        with self.assertRaises(FileNotFoundError):
            signing.sign_python(self.root, signing.configuration())
        (self.root / "bin").mkdir()
        (self.root / "bin/python3").write_bytes(b"#!/bin/sh")
        with self.assertRaises(ValueError):
            signing.sign_python(self.root, signing.configuration())

    def test_acceptance_requires_signing_stapling_and_both_gatekeeper_checks(self):
        receipt = signing.finish_image(self.dmg, self.app, signing.configuration())
        self.assertEqual(receipt["id"], self.answer["id"])
        self.assertEqual(receipt["status"], "Accepted")
        for key in ("dmgGatekeeper", "appGatekeeper", "stapled"):
            self.assertTrue(receipt[key])
        self.assertEqual(receipt["sha256"], hashlib.sha256(b"stapled").hexdigest())
        self.assertNotIn(self.profile, json.dumps(receipt))
        submissions = [cmd for cmd in self.commands if "submit" in cmd]
        self.assertEqual(len(submissions), 1)
        for item in (str(self.dmg), "--wait", "--keychain-profile", self.profile, str(self.keychain)):
            self.assertIn(item, submissions[0])
        self.assertEqual([c[2] for c in self.commands if "stapler" in c], ["staple", "validate"])
        self.assertEqual({c[-1] for c in self.commands if c[0] == "spctl"}, {str(self.dmg), str(self.app)})
        signed, = [c for c in self.commands if "--sign" in c]
        self.assertIn("--timestamp", signed)
        self.assertNotIn("runtime", signed)

    def test_invalid_or_incomplete_notarization_never_staples(self):
        for result in ({"status": "Accepted"}, dict(self.answer, status="Invalid"),
                       dict(self.answer, status="In Progress"), dict(self.answer, id="bogus")):
            with self.subTest(answer=result), self.assertRaises(ValueError):
                self.answer = result
                signing.finish_image(self.dmg, self.app, signing.configuration())
        self.assertFalse(any("stapler" in c for c in self.commands))

    def test_signing_or_policy_failure_never_returns_a_receipt(self):
        for arg in ("--sign", "--verify", "submit", "staple", "validate", "open", "execute"):
            with self.subTest(arg=arg), self.assertRaises(subprocess.CalledProcessError):
                self.fail = arg
                signing.finish_image(self.dmg, self.app, signing.configuration())


class MacKeychain(unittest.TestCase):
    def setUp(self):
        root = Path(self.enterContext(tempfile.TemporaryDirectory())).resolve()
        self.output = root / "mac-build"
        (self.output / "prepared").mkdir(parents=True)
        self.team = "T123456789"
        self.settings = dict(GITHUB_ACTIONS="true", GITHUB_EVENT_NAME="workflow_dispatch",
                             GITHUB_REPOSITORY="Frrrrred/SCIAuto", GITHUB_REF="refs/heads/main",
                             RUNNER_OS="macOS", RUNNER_ARCH="ARM64", RUNNER_TEMP=str(root),
                             GITHUB_SHA="1" * 40, SCIAUTO_PREPARED_SHA256="a" * 64,
                             SCIAUTO_RUNNER="github-hosted", SCIAUTO_SIGNING_ENVIRONMENT="production",
                             APPLE_CERTIFICATE_PASSWORD="secret-password", APPLE_TEAM_ID=self.team,
                             APPLE_API_ISSUER_ID="8894F563-ABCB-4CD5-8100-81EC4A728A02",
                             APPLE_API_KEY_ID="P123456789", GITHUB_TOKEN="secret-github",
                             APPLE_API_KEY_P8_BASE64=b64encode(b"secret-p8").decode(),
                             APPLE_CERTIFICATE_P12_BASE64=b64encode(b"secret-p12").decode())
        self.enterContext(patch.dict(os.environ, self.settings, clear=True))
        self.enterContext(patch.object(signing.sys, "platform", "darwin"))
        self.commands = []
        self.failure = None
        self.enterContext(patch.object(signing.subprocess, "run", side_effect=self.run_mock))

    def run_mock(self, args, **kwargs):
        argv = [str(arg) for arg in args]
        self.commands.append(argv[:2])
        self.assertTrue(kwargs["check"])
        if argv[0] != signing.sys.executable:
            self.assertTrue(kwargs["capture_output"])
            self.assertTrue(kwargs["text"])
        env = kwargs["env"]
        self.assertFalse(any(key.startswith(("APPLE_", "GITHUB_")) for key in env))
        for key, val in self.settings.items():
            if key.startswith("APPLE_") and key != "APPLE_TEAM_ID":
                self.assertNotIn(val, env.values())
        if self.failure in argv:
            raise subprocess.CalledProcessError(1, argv, output="secret-password")
        if argv[0] == signing.sys.executable:
            self.assertEqual(argv[1], "-IBS")
            self.assertEqual(Path(argv[2]).name, "mac_builder.py")
            self.assertEqual(argv[4], "1" * 40)
            self.assertEqual(env["SCIAUTO_PREPARED_SHA256"], "a" * 64)
            self.commands[-1] = [argv[0], argv[-1]]
        if argv[-1] == "--package-only":
            self.assertEqual(env["SCIAUTO_SIGNING_IDENTITY"], "AB" * 20)
            self.assertEqual(env["SCIAUTO_REQUIRE_NOTARIZATION"], "1")
            self.assertFalse(list(self.output.parent.rglob("*.p8")))
            self.assertFalse(list(self.output.parent.rglob("*.p12")))
        listing = f'1) {"AB" * 20} "Developer ID Application: Test ({self.team})"'
        return subprocess.CompletedProcess(args, 0, listing, "")

    def test_wrong_context_or_missing_credentials_never_touches_keychain(self):
        for key in self.settings.keys() - {"GITHUB_TOKEN"}:
            with self.subTest(key=key), patch.dict(os.environ, {key: ""}), self.assertRaises(ValueError):
                signing.build_on_runner(self.output)
        with self.assertRaises(ValueError):
            signing.build_on_runner(self.output.parent / "other")
        self.assertFalse(self.commands)

    def test_only_keychain_references_reach_the_build_and_keychain_is_removed(self):
        signing.build_on_runner(self.output)
        self.assertEqual(self.commands[0], [signing.sys.executable, "--verify-only"])
        self.assertEqual(self.commands[1], ["security", "create-keychain"])
        self.assertEqual(self.commands[-2], [signing.sys.executable, "--package-only"])
        self.assertEqual(self.commands[-1], ["security", "delete-keychain"])
        self.assertEqual(list(self.output.parent.iterdir()), [self.output])

    def test_damaged_input_never_opens_a_keychain(self):
        self.failure = "--verify-only"
        with self.assertRaises(subprocess.CalledProcessError):
            signing.build_on_runner(self.output)
        self.assertEqual(len(self.commands), 1)
        self.assertFalse(any(cmd[0] == "security" for cmd in self.commands))

    def test_signing_refuses_existing_output_or_absent_payload(self):
        (self.output / "prepared").rmdir()
        with self.assertRaises(ValueError):
            signing.build_on_runner(self.output)
        (self.output / "prepared").mkdir()
        (self.output / "dist").mkdir()
        with self.assertRaises(ValueError):
            signing.build_on_runner(self.output)
        self.assertFalse(self.commands)

    def test_import_or_notary_configuration_failure_is_redacted_and_cleaned(self):
        for operation in ("import", "store-credentials"):
            with self.subTest(operation=operation), self.assertRaises(RuntimeError) as caught:
                self.failure = operation
                signing.build_on_runner(self.output)
            self.assertNotIn("secret", str(caught.exception))
            stage = "security import" if operation == "import" else "xcrun notarytool"
            self.assertIn(stage, str(caught.exception))
            self.assertEqual(self.commands[-1], ["security", "delete-keychain"])
            self.assertEqual(list(self.output.parent.iterdir()), [self.output])
        self.assertFalse(any(cmd[1] == "--package-only" for cmd in self.commands))

    def test_malformed_and_cancelled_builds_fail_closed(self):
        with patch.dict(os.environ, APPLE_API_KEY_P8_BASE64=self.settings["APPLE_API_KEY_P8_BASE64"] + "!"):
            with self.assertRaises(ValueError):
                signing.build_on_runner(self.output)
        self.assertNotIn(["security", "import"], self.commands)
        self.assertEqual(self.commands[-1], ["security", "delete-keychain"])
        with self.assertRaises(SystemExit) as cancelled:
            signing._stop(15, None)
        self.assertEqual(cancelled.exception.code, 143)


class PreparedPayload(unittest.TestCase):
    def setUp(self):
        self.out = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.prepared = self.out / "prepared"
        self.prepared.mkdir()
        self.commit = "a" * 40
        self.enterContext(patch.dict(os.environ, {}, clear=True))
        self.version = "1.0.0"
        self.wheel = self.prepared / "sciauto-1.0.0-py3-none-any.whl"
        self.wheel.write_bytes(b"app")
        (self.prepared / "python.tar.gz").write_bytes(b"python")
        (self.prepared / "tool.whl").write_bytes(b"tool")
        self.enterContext(patch.object(mac_builder, "DESKTOP_TOOLS", {"tool.whl": hashlib.sha256(b"tool").hexdigest()}))
        self.enterContext(patch.object(mac_builder, "python_lock", return_value={
            "sha256": hashlib.sha256(b"python").hexdigest(), "bytes": 6}))
        self.manifest = self.prepared / "manifest.json"
        self.manifest.write_text(json.dumps(mac_builder.manifest(self.out, self.commit)))
        os.environ["SCIAUTO_PREPARED_SHA256"] = hashlib.sha256(self.manifest.read_bytes()).hexdigest()

    def test_swapped_commit_modified_files_or_rewritten_manifest_are_rejected(self):
        mac_builder.verify_prepared(self.out, self.commit)
        with self.assertRaises(ValueError):
            mac_builder.verify_prepared(self.out, "c" * 40)
        for path in self.prepared.iterdir():
            original = path.read_bytes()
            path.write_bytes(original + b" ")
            with self.subTest(path=path.name), self.assertRaises(ValueError):
                mac_builder.verify_prepared(self.out, self.commit)
            path.write_bytes(original)
        (self.prepared / "plugin.py").touch()
        with self.assertRaises(ValueError):
            mac_builder.verify_prepared(self.out, self.commit)

    def test_packaging_cannot_run_pip_or_the_unpacked_interpreter(self):
        def package(runtime, dist, sign, python_dir):
            (dist / "test.dmg").write_bytes(b"disk")

        with patch.object(mac_builder.subprocess, "run", side_effect=AssertionError("child process")), \
                patch.object(mac_builder, "urlopen", side_effect=AssertionError("unexpected download")), \
                patch.object(mac_builder, "unpack_python", return_value=self.out), \
                patch.object(mac_builder, "populate_slim_runtime_dir"), \
                patch.object(mac_builder, "mac", side_effect=package):
            mac_builder.package(self.out, self.commit)
        self.assertIn(hashlib.sha256(b"disk").hexdigest(), (self.out / "dist/SHA256SUMS").read_text())

    def test_preparation_refuses_apple_credentials_before_any_network_or_build(self):
        for name in ("APPLE_TEAM_ID", "SCIAUTO_REQUIRE_NOTARIZATION"):
            with patch.dict(os.environ, {name: "yes"}), self.assertRaises(ValueError):
                mac_builder.prepare(self.out, self.commit)
