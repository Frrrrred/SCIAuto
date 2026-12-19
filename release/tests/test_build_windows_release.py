"""Packaging gates for a frozen desktop snapshot, with no host install or downloads."""
import hashlib
import os
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import patch
from zipfile import ZipFile

from release.desktop import build_windows_release as builder


class WindowsRelease(TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(TemporaryDirectory(prefix="发布 测试 ")))
        self.quick = self.root / "portable.zip"
        self.extracted = self.root / "exe"
        self.extracted.mkdir()
        self.payload = {"components.json": b"{}", "wheel.whl": b"application",
                        "SCIAutoOpenSSH.zip": b"client", "SCIAuto.exe": b"program"}
        self.pins = {k: hashlib.sha256(v).hexdigest() for k, v in self.payload.items()}
        self.bundle()

    def bundle(self):
        with ZipFile(self.quick, "w") as archive:
            for name, data in self.payload.items():
                archive.writestr("SCIAuto/" + name, data)
                (self.extracted / name).write_bytes(data)

    def test_zip_and_exe_must_agree_and_match_inputs(self):
        builder.verify_payload(self.quick, self.extracted, self.pins)
        (self.extracted / "wheel.whl").write_bytes(b"stale")
        with self.assertRaises(ValueError):
            builder.verify_payload(self.quick, self.extracted, self.pins)
        self.payload["wheel.whl"] = b"stale"
        self.bundle()
        with self.assertRaises(ValueError):
            builder.verify_payload(self.quick, self.extracted, self.pins)

    def test_offline_package_requires_python_and_no_duplicate_members(self):
        with self.assertRaises(ValueError):
            builder.verify_payload(self.quick, self.extracted, {**self.pins, "python.zip": "a" * 64})
        with self.assertWarns(UserWarning), ZipFile(self.quick, "a") as archive:
            archive.writestr("SCIAuto/wheel.whl", self.payload["wheel.whl"])
        with self.assertRaises(ValueError):
            builder.verify_payload(self.quick, self.extracted, self.pins)

    def test_cannot_mix_a_new_build_with_prior_output_or_an_unfrozen_revision(self):
        with self.assertRaises(FileExistsError):
            builder.build("a" * 40, self.root, self.extracted)
        for invalid in ("HEAD", "123abcd", "--all", "g" * 40):
            with self.subTest(invalid=invalid), self.assertRaises(ValueError):
                builder.build(invalid, self.root, self.root / "fresh")
        self.assertFalse((self.root / "fresh").exists())

    def test_build_does_not_inherit_user_configuration_or_credentials(self):
        values = {"USERPROFILE": "personal", "PYTHONPATH": "extra", "API_KEY": "dummy", "WINDIR": "Windows"}
        with patch.dict(os.environ, values, clear=True):
            env = builder.build_env(self.root)
        self.assertEqual(env["WINDIR"], "Windows")
        for key in ("USERPROFILE", "APPDATA", "LOCALAPPDATA", "TEMP"):
            self.assertEqual(env[key], str(self.root))
        self.assertEqual(env["PIP_NO_INDEX"], "1")
        self.assertNotIn("API_KEY", env)
        self.assertNotIn("PYTHONPATH", env)
