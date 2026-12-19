"""Contracts for the artifacts delivered to a fresh machine."""
import hashlib
import io
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch
from zipfile import ZipFile

from release.tests.clean import distribution


class PublishedPackages(unittest.TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.lines = []
        for name in distribution.FILES:
            data = name.encode("ascii")
            (self.root / name).write_bytes(data)
            self.lines.append(hashlib.sha256(data).hexdigest() + "  " + name)

    def verify(self, lines):
        (self.root / "SHA256SUMS").write_text("\n".join(lines)+"\n", encoding="ascii")
        return distribution.verify(self.root)

    def test_exact_four_even_with_crlf_and_reordered_lines(self):
        self.assertEqual(set(self.verify(self.lines[::-1])), set(distribution.FILES))

    def test_incomplete_duplicate_or_unknown_entries(self):
        for lines in [self.lines[:-1], self.lines + self.lines[:1], self.lines[1:]+self.lines[1:2],
                      [*self.lines[:-1], "0"*64+"  ../outside.exe"]]:
            with self.subTest(lines=lines), self.assertRaises(ValueError):
                self.verify(lines)

    def test_altered_contents_never_reach_installer(self):
        for name in distribution.FILES:
            with self.subTest(name=name):
                (self.root / name).write_bytes(b"other")
                with self.assertRaises(ValueError):
                    self.verify(self.lines)
                (self.root / name).write_bytes(name.encode("ascii"))

    def test_portables_bind_the_application_distribution_and_offline_python(self):
        revision = "a"*40
        for name in distribution.FILES:
            if not name.endswith(".zip"):
                continue
            wheel = "app.whl"
            digest = hashlib.sha256(b"app").hexdigest()
            manifest = dict(applicationCommit=revision, distributionCommit=revision,
                            wheel=wheel, wheelSHA256=digest)
            with ZipFile(self.root/name, "w") as archive:
                archive.writestr("SCIAuto/components.json", json.dumps(manifest))
                archive.writestr("SCIAuto/"+wheel, b"app")
                if "-offline" in name:
                    archive.writestr("SCIAuto/python-3.13.17-amd64.zip", b"runtime")
        self.assertEqual(distribution.verify_revision(self.root, revision), manifest)
        with self.assertRaises(ValueError):
            distribution.verify_revision(self.root, "b"*40)
        with ZipFile(self.root/(distribution.STEM+"-quick.zip"), "a") as archive:
            archive.writestr("SCIAuto/python-3.13.17-amd64.zip", b"runtime")
        with self.assertRaisesRegex(ValueError, "Python"):
            distribution.verify_revision(self.root, revision)

    def test_test_driver_never_bootstraps_private_runtime(self):
        source = (Path(__file__).parent/"clean/windows.ps1").read_text(encoding="utf8")
        self.assertNotIn("GetMethod('Prepare'", source)
        self.assertIn("@('--configure','--quiet','--mode=local-python')", source)
        self.assertIn("venvPython", source)
        self.assertIn("-Encoding UTF8", source)

    def test_runtime_seed_is_independent_of_upgrade_and_verified_before_unpack(self):
        bundle = self.root / "prior.zip"
        bundle.write_bytes(b"untrusted")
        with self.assertRaisesRegex(ValueError, "bootstrap"):
            with distribution.runtime_seed(bundle):
                self.fail("Unverified previous release opened")

    def test_build_only_takes_the_two_archives_from_verified_runtime_seed(self):
        bundle = self.root / "prior.zip"
        names = {"python-3.13.17-amd64.zip", "SCIAutoOpenSSH.zip"}
        with ZipFile(bundle, "w") as archive:
            for name in names | {"local_setup.py", "legacy.whl"}:
                archive.writestr("SCIAuto/" + name, name.encode("ascii"))
        inputs = self.root / "inputs"
        with patch.object(distribution, "RUNTIME_SHA256", hashlib.sha256(bundle.read_bytes()).hexdigest()):
            distribution.extract_inputs(bundle, inputs)
        self.assertEqual({p.name: p.read_bytes() for p in inputs.iterdir()}, {n: n.encode("ascii") for n in names})

    def test_upgrade_is_built_from_a_fixed_commit_for_push_and_release(self):
        from release.tests.clean import baseline
        self.assertEqual(baseline.COMMIT, "a224062abe514e82703a5abd93b0b8b803fed300")
        self.assertRegex(distribution.RUNTIME_SHA256, "^[0-9a-f]{64}$")
        self.assertEqual(distribution.runtime_url(), "https://github.com/Frrrrred/SCIAuto/releases/download/"
                         + distribution.RUNTIME_TAG + "/" + distribution.STEM + "-offline-quick.zip")
        root = Path(__file__).resolve().parents[2]
        workflow = (root / ".github/workflows/fresh-desktop.yml").read_text(encoding="utf8")
        self.assertIn("fetch-depth: 0", workflow)
        self.assertIn("distribution.py --runtime-url", workflow)
        self.assertNotIn("/download/v1.0.0-r13/", workflow)
        self.assertIn("pypdf==5.9.0 tzdata==2026.6", workflow)
        windows = (root / "release/tests/clean/windows.ps1").read_text(encoding="utf8")
        self.assertNotIn("seed.zip", windows)
        self.assertLess(windows.index("baseline.py"), windows.index("Write-Check 'upgradeR13'"))

    def test_rebuilt_payload_must_match_its_source_manifest_and_helper(self):
        from release.tests.clean import baseline
        sha = lambda data: hashlib.sha256(data).hexdigest()
        helper = b"synthetic setup"
        def fixture(inner=helper, revision=baseline.COMMIT):
            wheel = io.BytesIO()
            with ZipFile(wheel, "w") as archive:
                archive.writestr("release/desktop/local_setup.py", inner)
            manifest = dict(version="1.0.0", applicationCommit=revision, distributionCommit=revision,
                            wheel=baseline.WHEEL, wheelSHA256=sha(wheel.getvalue()), localSetupSHA256=sha(helper))
            data = json.dumps(manifest).encode()
            (self.root / "components.json").write_bytes(data)
            (self.root / baseline.WHEEL).write_bytes(wheel.getvalue())
            (self.root / "local_setup.py").write_bytes(helper)
            return sha(data)
        with patch.object(baseline, "SETUP_SHA256", sha(helper)):
            digest = fixture()
            self.assertEqual(set(baseline.verified_payload(self.root, digest)),
                             {"components.json", "local_setup.py", baseline.WHEEL})
            for name in ("components.json", "local_setup.py", baseline.WHEEL):
                with self.subTest(name=name), self.assertRaises(ValueError):
                    digest = fixture()
                    (self.root / name).write_bytes(b"changed")
                    baseline.verified_payload(self.root, digest)
            with self.assertRaises(ValueError):
                baseline.verified_payload(self.root, fixture(revision="b" * 40))
            with self.assertRaises(ValueError):
                baseline.verified_payload(self.root, fixture(inner=b"other script"))
        with self.assertRaises(ValueError):
            baseline.verified_payload(self.root, fixture())
