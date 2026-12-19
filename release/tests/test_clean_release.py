"""Contracts for the artifacts delivered to a fresh machine."""
import hashlib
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

    def test_upgrade_rejects_changed_prior_release_before_unpack(self):
        bundle = self.root / "prior.zip"
        bundle.write_bytes(b"untrusted")
        with self.assertRaisesRegex(ValueError, "bootstrap"):
            with distribution.prior_release(bundle):
                self.fail("Unverified previous release opened")

    def test_build_only_takes_the_two_archives_from_verified_prior_release(self):
        bundle = self.root / "prior.zip"
        names = {"python-3.13.17-amd64.zip", "SCIAutoOpenSSH.zip"}
        with ZipFile(bundle, "w") as archive:
            for name in names | {"local_setup.py", "legacy.whl"}:
                archive.writestr("SCIAuto/" + name, name.encode("ascii"))
        inputs = self.root / "inputs"
        with patch.object(distribution, "R13_INPUT", hashlib.sha256(bundle.read_bytes()).hexdigest()):
            distribution.extract_inputs(bundle, inputs)
        self.assertEqual({p.name: p.read_bytes() for p in inputs.iterdir()}, {n: n.encode("ascii") for n in names})
