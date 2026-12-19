"""Offline environment transfer. The only engine is the in-memory archive fixture."""
from contextlib import redirect_stderr, redirect_stdout
import io
import json
import os
from pathlib import Path
import stat
import subprocess
import sys
from types import SimpleNamespace
from unittest import TestCase
from unittest.mock import patch

from release.desktop import environment_bundle as bundle
from release.tests import test_environment_bundle as fixture


class VerificationFile(TestCase):
    def setUp(self):
        self.lab = fixture.BundleTests()
        self.addCleanup(self.lab.doCleanups)
        self.lab.setUp()
        self.directory = self.lab.root / "科研 离线包"
        self.proof = self.lab.root / "科研 离线包.environment-trust.json"

    def cli(self, action, *extra, engine=None):
        stream = io.StringIO()
        with patch.object(bundle, "Docker", return_value=engine) as launched, redirect_stdout(stream):
            bundle.main([action, str(self.directory), "--runtime", str(self.lab.runtime), *extra])
        self.assertEqual(launched.call_count, int(engine is not None))
        return json.loads(stream.getvalue())

    def export(self, *extra):
        return self.cli("export", "--trusted-images", "--roles", "workbench,paper", *extra,
                        engine=self.lab.source)

    def test_default_external_file_and_offline_verifier_then_import(self):
        result = self.export()
        self.assertEqual(result["verificationFile"], self.proof.name)
        self.assertEqual(self.proof.read_bytes(), (json.dumps({
            "schemaVersion": 1, "kind": "sciauto-environment-verification",
            "manifestSHA256": fixture.sha((self.directory / bundle.LOCK).read_bytes())
        }, sort_keys=True, indent=2) + "\n").encode("ascii"))
        self.assertEqual(len(list(self.directory.iterdir())), 3)
        options = ["--verification-file", str(self.proof)]
        checked = subprocess.run([sys.executable, "-ISB", str(Path(bundle.__file__).resolve()),
                                  "verify", str(self.directory), "--runtime", str(self.lab.runtime), *options],
                                 cwd=self.lab.root, capture_output=True, timeout=20)
        self.assertEqual(checked.returncode, 0, checked.stderr)
        self.assertEqual(json.loads(checked.stdout)["sha256"], result["sha256"])
        restored = self.cli("import", *options, engine=self.lab.target)
        self.assertEqual((restored["trustSource"], restored["sha256"]), ("file", result["sha256"]))
        self.assertEqual(restored["roles"], ["workbench", "paper"])
        self.assertEqual(len(self.lab.target.loaded), 2)

    def test_export_uses_explicit_path_and_refuses_collision(self):
        path = self.lab.root / "受信渠道" / "transfer.json"
        path.parent.mkdir()
        path.write_bytes(b"original")
        with self.assertRaises(FileExistsError):
            self.export("--verification-file", str(path))
        self.assertFalse(self.directory.exists())
        self.assertEqual(path.read_bytes(), b"original")
        alternate = path.with_name("current.json")
        self.export("--verification-file", str(alternate))
        self.assertFalse(self.proof.exists())
        self.assertTrue(alternate.is_file())
        with self.assertRaises(ValueError):
            self.cli("verify", "--verification-file", str(alternate), "--roles", "science")

    def test_no_sibling_autotrust_or_ambiguous_proof(self):
        result = self.export()
        with redirect_stderr(io.StringIO()), patch.object(bundle, "Docker") as engine:
            for extra in ([], ["--verification-file", str(self.proof), "--sha256", result["sha256"]]):
                with self.assertRaises(SystemExit):
                    bundle.main(["import", str(self.directory), "--runtime", str(self.lab.runtime), *extra])
            engine.assert_not_called()

    def test_reject_inside_package_and_hardlink_to_embedded_proof(self):
        embedded = self.directory / "proof.json"
        with self.assertRaises(ValueError):
            self.export("--verification-file", str(embedded))
        self.assertFalse(self.directory.exists())
        self.export()
        embedded.write_bytes(self.proof.read_bytes())
        link = self.lab.root / "alias.json"
        os.link(embedded, link)
        for proof in (embedded, self.directory / bundle.LOCK, link):
            with self.subTest(proof=proof), self.assertRaises(ValueError):
                self.cli("verify", "--verification-file", str(proof))

    def test_renamed_wrong_or_ambiguous_file_never_loads_images(self):
        self.export()
        data = json.loads(self.proof.read_bytes())
        for change in ({"kind":"sciauto-science-verification"}, {"schemaVersion":True},
                       {"manifestSHA256":"0"*64}, {"extra":0}):
            self.proof.write_bytes((json.dumps(data | change, sort_keys=True, indent=2)+"\n").encode("ascii"))
            with self.subTest(change=change), self.assertRaises(ValueError):
                self.cli("import", "--verification-file", str(self.proof), engine=self.lab.target)
            self.assertFalse(self.lab.target.loaded)
        valid = (json.dumps(data, sort_keys=True, indent=2)+"\n").encode("ascii")
        duplicate = valid.replace(b'"schemaVersion": 1', b'"schemaVersion": 1, "schemaVersion": 1')
        for malformed in (valid + b" " * 2048, b"\xff", duplicate, b'[]'):
            self.proof.write_bytes(malformed)
            with self.assertRaises(ValueError):
                self.cli("verify", "--verification-file", str(self.proof))

    def test_missing_delivery_directory_is_detected_before_copying_images(self):
        path = self.lab.root / "not-created" / "separate.json"
        with patch.object(self.lab.source, "save", side_effect=AssertionError("unnecessary image copy")):
            with self.assertRaises((ValueError, FileNotFoundError)):
                self.export("--verification-file", str(path))
        self.assertFalse(self.directory.exists())

    def test_physically_nested_file_is_not_independent(self):
        self.export()
        path = self.directory / "inside.json"
        path.write_bytes(self.proof.read_bytes())
        original = Path.resolve
        with patch.object(Path, "resolve", lambda p: path if p == self.proof else original(p)):
            with self.assertRaisesRegex(ValueError, "包目录外"):
                bundle.verification_digest(self.directory, self.proof)

    def test_size_boundary_and_reparse_attribute(self):
        info = SimpleNamespace(st_mode=stat.S_IFREG, st_nlink=1, st_size=2048)
        self.assertTrue(bundle._regular_proof(info))
        info.st_size += 1
        self.assertFalse(bundle._regular_proof(info))
        info.st_size = 256
        info.st_file_attributes = stat.FILE_ATTRIBUTE_REPARSE_POINT
        self.assertFalse(bundle._regular_proof(info))

    def test_replacement_or_growth_while_opening(self):
        self.export()
        data = self.proof.read_bytes()
        with patch.object(bundle, "PROOF_LIMIT", len(data)):
            self.assertEqual(bundle.verification_digest(self.directory, self.proof),
                             json.loads(data)["manifestSHA256"])
        with patch.object(os.path, "samestat", return_value=False):
            with self.assertRaisesRegex(ValueError, "已改变"):
                bundle.verification_digest(self.directory, self.proof)
        with self.proof.open("rb") as original:
            stream = io.BytesIO(data + b"!")
            stream.fileno = original.fileno
            with patch.object(bundle, "PROOF_LIMIT", len(data)), patch.object(Path, "open", return_value=stream):
                with self.assertRaises(ValueError):
                    bundle.verification_digest(self.directory, self.proof)

    def test_mismatched_proof_stops_before_engine_access(self):
        self.export()
        proof = json.loads(self.proof.read_bytes()) | {"manifestSHA256": "1"*64}
        self.proof.write_bytes((json.dumps(proof, sort_keys=True, indent=2)+"\n").encode("ascii"))
        with patch.object(bundle, "Docker") as engine, self.assertRaisesRegex(ValueError, "不匹配"):
            bundle.main(["import", str(self.directory), "--runtime", str(self.lab.runtime),
                         "--verification-file", str(self.proof)])
        engine.assert_not_called()

    def test_lock_and_tar_tampering_rejected_without_engine_write(self):
        self.export()
        for name in (bundle.LOCK, "paper.tar"):
            path = self.directory / name
            original = path.read_bytes()
            path.write_bytes(original[:-1] + b"!")
            with self.assertRaises(ValueError):
                self.cli("import", "--verification-file", str(self.proof), engine=self.lab.target)
            path.write_bytes(original)
        self.assertFalse(self.lab.target.loaded)

    def test_failed_publication_leaves_no_orphan_verifier(self):
        with patch.object(Path, "rename", side_effect=OSError("busy")), self.assertRaises(OSError):
            self.export()
        self.assertFalse(self.directory.exists())
        self.assertFalse(self.proof.exists())
