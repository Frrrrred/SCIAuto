"""Cold recovery with an explicitly selected, independently retained receipt."""
import hashlib
import io
import json
import os
from pathlib import Path
import sys
import tempfile
from unittest import TestCase
from unittest.mock import patch

from workbench import project_recovery as recovery
from workbench.project import Project


class ColdReceipt(TestCase):
    def setUp(self):
        base = Path(self.enterContext(tempfile.TemporaryDirectory())).resolve()
        self.source, self.snapshot, self.target = base/"原 工程", base/"快照", base/"新 工程"
        self.proof = base/"独立 保管"/"回执.json"
        self.proof.parent.mkdir()
        with Project.create(self.source) as project:
            self.pid = project.id
        (self.source/"file.txt").write_bytes(b"original")

    def backup(self):
        return recovery.backup(self.source, self.snapshot, self.pid, receipt=self.proof, offline=True)

    def cli(self, *args):
        with patch.object(sys, "argv", ["recovery", *map(str, args)]), patch.object(sys, "stdout", io.StringIO()) as out:
            self.assertEqual(recovery.main(), 0, out.getvalue())
        return json.loads(out.getvalue())

    def test_cli_round_trip_and_compatibility(self):
        proof = ["--receipt", self.proof]
        identity = ["--project-id", self.pid, "--offline"]
        result = self.cli("backup", self.source, self.snapshot, *identity, *proof)
        digest = hashlib.sha256((self.snapshot/"manifest.json").read_bytes()).hexdigest()
        self.assertEqual(result["sha256"], digest)
        self.assertEqual(json.loads(self.proof.read_bytes()), dict(
            format="sciauto.project.cold-receipt.v1", projectId=self.pid, sha256=digest))
        self.assertEqual(result, self.cli("verify", self.snapshot, *proof, "--against", self.source))
        self.assertEqual(result, self.cli("verify", self.snapshot, "--sha256", digest))
        restored = self.cli("restore", self.snapshot, self.target, *identity, "--rebind", *proof)
        self.assertEqual(restored["sourceProjectId"], self.pid)
        self.assertNotEqual(restored["projectId"], self.pid)
        self.assertEqual((self.target/"file.txt").read_bytes(), b"original")
        self.assertEqual(result, recovery.verify(self.snapshot, receipt=self.proof, against=self.source))

    def test_must_choose_one_trust_source_and_keep_restore_consent(self):
        with self.assertRaises(ValueError):
            recovery.backup(self.source, self.snapshot, self.pid, receipt=self.proof)
        self.assertFalse(self.proof.exists())
        digest = self.backup()["sha256"]
        for args in ([], ["--sha256", digest, "--receipt", self.proof]):
            with patch.object(sys, "stderr", io.StringIO()), self.assertRaises(SystemExit) as error:
                self.cli("verify", self.snapshot, *args)
            self.assertEqual(error.exception.code, 2)
        for values in ({}, dict(sha256=digest, receipt=self.proof)):
            with self.assertRaises(ValueError):
                recovery.verify(self.snapshot, **values)
        for consent in (dict(offline=True), dict(rebind=True)):
            with self.assertRaises(ValueError):
                recovery.restore(self.snapshot, self.target, self.pid, receipt=self.proof, **consent)
        for pid, offline, rebind in [(self.pid, False, True), (self.pid, True, False), ("0"*32, True, True)]:
            with self.assertRaises(ValueError):
                recovery.restore(self.snapshot, self.target, pid, receipt=self.proof, offline=offline, rebind=rebind)
        self.assertFalse(self.target.exists())

    def test_ordinary_manifest_alone_does_not_make_a_directory_a_cold_snapshot(self):
        other = self.proof.parent/"manifest.json"
        other.write_bytes(b"unrelated records")
        result = self.backup()
        self.assertEqual(result, recovery.verify(self.snapshot, receipt=self.proof))
        self.assertEqual(other.read_bytes(), b"unrelated records")

    def test_receipt_cannot_be_replaced_between_read_and_ownership_check(self):
        self.backup()
        read = recovery.rule_files.read

        def swap(root, name, **kwargs):
            result = read(root, name, **kwargs)
            if name == self.proof.name:
                self.proof.rename(self.proof.with_suffix(".old"))
                self.proof.write_bytes(b"replaced")
            return result

        with patch.object(recovery.rule_files, "read", swap), self.assertRaisesRegex(ValueError, "回执"):
            recovery.verify(self.snapshot, receipt=self.proof)

    def test_cannot_add_a_receipt_to_an_unrelated_historical_snapshot(self):
        old = self.snapshot.with_name("旧 备份")
        saved = recovery.backup(self.source, old, self.pid, offline=True)
        self.proof = old/"other.json"
        with self.assertRaisesRegex(ValueError, "回执"):
            self.backup()
        self.assertFalse(self.proof.exists())
        self.assertFalse(self.snapshot.exists())
        self.assertEqual(recovery.verify(old, saved["sha256"]), saved)

    def test_replaced_receipt_directory_cannot_redirect_publication(self):
        save = recovery._save_receipt

        def switch(*args):
            self.proof.parent.rename(self.proof.parent.with_name("original"))
            self.proof.parent.mkdir()
            save(*args)

        with patch.object(recovery, "_save_receipt", switch), self.assertRaisesRegex(ValueError, "目录身份"):
            self.backup()
        self.assertFalse(self.proof.exists())
        self.assertFalse(self.snapshot.exists())

    def test_publication_collision_preserves_other_file_and_withholds_snapshot(self):
        publish = recovery.files._publish

        def collide(staged, dest, parent):
            if dest == self.proof:
                self.proof.write_bytes(b"arrived later")
            publish(staged, dest, parent)

        with patch.object(recovery.files, "_publish", collide), self.assertRaises(FileExistsError):
            self.backup()
        self.assertEqual(self.proof.read_bytes(), b"arrived later")
        self.assertFalse(self.snapshot.exists())

    def test_no_overwriting_or_self_issued_receipt(self):
        self.proof.write_bytes(b"keep")
        for path in (self.proof, self.source/"receipt.json", self.snapshot, self.snapshot.parent/"receipt.json"):
            with self.subTest(path=path), self.assertRaises(ValueError):
                recovery.backup(self.source, self.snapshot, self.pid, receipt=path, offline=True)
            self.assertFalse(self.snapshot.exists())
        self.assertEqual(self.proof.read_bytes(), b"keep")
        self.assertFalse((self.source/"receipt.json").exists())

    def test_wrong_receipt_cannot_fall_back_to_the_manifest(self):
        self.backup()
        data = json.loads(self.proof.read_bytes())
        for field, value in (("projectId", "1"*32), ("sha256", "0"*64), ("format", "future"),
                             ("extra", "typo"), ("sha256", None)):
            self.proof.write_text(json.dumps(dict(data, **{field:value})), encoding="utf8")
            with self.subTest(field=field), self.assertRaises(ValueError):
                recovery.verify(self.snapshot, receipt=self.proof)
        for raw in [b"[]", b"{}", b"!"*8192, (self.snapshot/"manifest.json").read_bytes(),
                    b'{"sha256":"x",' + json.dumps(data).encode()[1:]]:
            self.proof.write_bytes(raw)
            with self.assertRaises(ValueError):
                recovery.verify(self.snapshot, receipt=self.proof)

    def test_unsafe_paths_and_multiple_links_refused(self):
        self.backup()
        with self.assertRaisesRegex(ValueError, "回执"):
            recovery.verify(self.snapshot, receipt=self.proof.with_suffix(".missing"))
        for path in (self.snapshot.parent/"copy.json", self.source/"copy.json"):
            path.write_bytes(self.proof.read_bytes())
            with self.assertRaises(ValueError):
                recovery.verify(self.snapshot, receipt=path)
        with patch.object(recovery, "file_owner", return_value="other"), self.assertRaisesRegex(ValueError, "回执"):
            recovery.verify(self.snapshot, receipt=self.proof)
        os.link(self.proof, self.proof.with_suffix(".linked"))
        with self.assertRaises(ValueError):
            recovery.verify(self.snapshot, receipt=self.proof)

    def test_snapshot_and_reference_remain_independent(self):
        self.backup()
        (self.source/"file.txt").write_bytes(b"newer")
        with self.assertRaises(ValueError):
            recovery.verify(self.snapshot, receipt=self.proof, against=self.source)
        payload = self.snapshot/"payload/file.txt"
        payload.write_bytes(b"changed")
        with self.assertRaises(ValueError):
            recovery.restore(self.snapshot, self.target, self.pid, offline=True, rebind=True, receipt=self.proof)
        manifest = self.snapshot/"manifest.json"
        changed = json.loads(manifest.read_bytes())
        changed["files"]["file.txt"] = hashlib.sha256(payload.read_bytes()).hexdigest()
        manifest.write_text(json.dumps(changed), encoding="utf8")
        with self.assertRaises(ValueError):
            recovery.restore(self.snapshot, self.target, self.pid, offline=True, rebind=True, receipt=self.proof)
        self.assertFalse(self.target.exists())
        self.assertEqual((self.source/"file.txt").read_bytes(), b"newer")
