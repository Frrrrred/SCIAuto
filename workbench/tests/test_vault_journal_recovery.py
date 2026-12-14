"""Inject interruptions in isolated workspaces and reopen the real ledger."""
from contextlib import closing
from hashlib import sha256
import os
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import patch

from workbench import provenance as p


class VaultRecovery(TestCase):
    def setUp(self):
        tmp = Path(self.enterContext(TemporaryDirectory()))
        self.enterContext(patch.dict(os.environ, SCIAUTO_BLIND_VAULT_DIR=str(tmp / "vault")))
        self.enterContext(patch.object(p, "_get_vault_master_key", return_value=os.urandom(32)))
        self.root = tmp / "workspace"
        self.root.mkdir()
        self.item = self.root / "held.csv"
        self.item.write_bytes(b"v1")
        self.ledger = p.ProvenanceLedger(self.root)
        self.ledger.set_blind_lock("held.csv", reason="sample")
        self.manifest = self.ledger._load_manifest()
        self.meta = self.manifest["files"]["held.csv"]
        self.blob = self.ledger._blobs_dir / self.meta["blob"]

    def test_relocking_missing_placeholder_retains_original_for_release(self):
        self.item.unlink()
        self.ledger.set_blind_lock("held.csv", reason="repeat")
        ledger = p.ProvenanceLedger(self.root)
        self.assertTrue(ledger.is_blind_locked("held.csv"))
        ledger.unblind("held.csv", approved_by="review", rationale="recover deleted placeholder")
        self.assertEqual(self.item.read_bytes(), b"v1")
        self.assertNotIn("held.csv", ledger._load_manifest()["files"])

    def test_relocking_at_capacity_does_not_count_placeholder_as_new_content(self):
        with patch.object(p, "MAX_TOTAL_BLIND_VAULT_BYTES", len(b"v1")):
            self.ledger.set_blind_lock("held.csv", reason="repeat")
            extra = self.root / "extra.csv"
            extra.write_bytes(b"v2")
            with self.assertRaises(ValueError):
                self.ledger.set_blind_lock("extra.csv", reason="new")
            self.assertFalse(self.ledger.is_blind_locked("extra.csv"))
            self.assertEqual(extra.read_bytes(), b"v2")
        self.restore(self.ledger, b"v1")

    def test_over_capacity_directory_leaves_no_unreferenced_ciphertext(self):
        folder = self.root / "batch"
        folder.mkdir()
        (folder / "a.csv").write_bytes(b"rowA")
        (folder / "b.csv").write_bytes(b"rowB")
        before = set(self.ledger._blobs_dir.iterdir())
        with patch.object(p, "MAX_TOTAL_BLIND_VAULT_BYTES", 7):
            with self.assertRaises(ValueError):
                self.ledger.set_blind_lock("batch", reason="capacity")
        self.assertEqual(self.ledger._load_manifest(), self.manifest)
        self.assertEqual((folder / "a.csv").read_bytes(), b"rowA")
        self.assertEqual((folder / "b.csv").read_bytes(), b"rowB")
        self.assertEqual(set(self.ledger._blobs_dir.iterdir()), before)
        self.restore(self.ledger, b"v1")

    def test_failed_manifest_write_removes_only_unpublished_blobs(self):
        item = self.root / "new.csv"
        item.write_bytes(b"v2")
        before = set(self.ledger._blobs_dir.iterdir())
        with patch.object(self.ledger, "_save_manifest", side_effect=OSError("full")):
            with self.assertRaisesRegex(OSError, "full"):
                self.ledger.set_blind_lock("new.csv", reason="failed")
        self.assertEqual(set(self.ledger._blobs_dir.iterdir()), before)
        self.assertEqual(item.read_bytes(), b"v2")
        self.restore(self.ledger, b"v1")

    def test_late_manifest_error_retains_newly_published_ciphertext(self):
        item = self.root / "new.csv"
        item.write_bytes(b"v2")
        save = self.ledger._save_manifest

        def fail_after_save(data):
            save(data)
            raise OSError("published")

        with patch.object(self.ledger, "_save_manifest", fail_after_save):
            with self.assertRaisesRegex(OSError, "published"):
                self.ledger.set_blind_lock("new.csv", reason="failed")
        meta = self.ledger._load_manifest()["files"]["new.csv"]
        self.assertTrue((self.ledger._blobs_dir / meta["blob"]).is_file())
        self.assertEqual(item.read_bytes(), b"v2")
        self.restore(p.ProvenanceLedger(self.root), b"v1")

    def test_single_file_and_cas_capacity_rejection_preserve_unlocked_input(self):
        item = self.root / "large.csv"
        item.write_bytes(b"1234")
        digest = sha256(b"1234").hexdigest()
        obj = self.ledger.meta_dir / "objects" / digest[:2] / digest
        obj.parent.mkdir(parents=True, exist_ok=True)
        obj.write_bytes(b"cached")
        for setting, limit in (("MAX_SINGLE_BLIND_FILE_BYTES", 3), ("MAX_TOTAL_BLIND_VAULT_BYTES", 7)):
            with self.subTest(setting=setting), patch.object(p, setting, limit):
                with self.assertRaises(ValueError):
                    self.ledger.set_blind_lock("large.csv", reason="capacity")
                self.assertEqual(self.ledger._load_manifest(), self.manifest)
                self.assertEqual(item.read_bytes(), b"1234")
                self.assertEqual(obj.read_bytes(), b"cached")
                self.assertFalse(self.ledger.is_blind_locked("large.csv"))

    def test_changed_cas_survives_lock_publication(self):
        item = self.root / "edit.csv"
        item.write_bytes(b"v2")
        digest = sha256(b"v2").hexdigest()
        obj = self.ledger.meta_dir / "objects" / digest[:2] / digest
        obj.parent.mkdir(parents=True, exist_ok=True)
        obj.write_bytes(b"cached")
        save = self.ledger._save_manifest

        def publish(data):
            save(data)
            if data["rule_states"]["edit.csv"] == "sequestering":
                obj.write_bytes(b"replaced")

        with patch.object(self.ledger, "_save_manifest", publish):
            with self.assertRaises(PermissionError):
                self.ledger.set_blind_lock("edit.csv", reason="concurrent")
        self.assertEqual(obj.read_bytes(), b"replaced")
        self.assertEqual(item.read_bytes(), b"v2")
        obj.write_bytes(b"cached")
        ledger = p.ProvenanceLedger(self.root)
        self.assertFalse(obj.exists())
        ledger.unblind("edit.csv", approved_by="review", rationale="reconciled")
        self.assertEqual(item.read_bytes(), b"v2")
        self.assertEqual(obj.read_bytes(), b"cached")

    def interrupt(self, raw=b"v1", *, unlocked=False):
        self.manifest["rule_states"]["held.csv"] = "unblinding_pre_db"
        self.meta["status"] = "unblinding"
        self.item.write_bytes(raw)
        self.ledger._save_manifest(self.manifest)
        if unlocked:
            with closing(self.ledger._connect()) as db, db:
                db.execute("UPDATE blind_locks SET locked=0")
            p._INPROC_BLIND_LOCKS.pop(self.ledger._mem_key, None)

    def restore(self, ledger, expected):
        self.assertTrue(ledger.is_blind_locked("held.csv"))
        self.assertEqual(self.item.read_bytes(), p.BLIND_PLACEHOLDER_BYTES)
        ledger.unblind("held.csv", approved_by="review", rationale="test recovery")
        self.assertEqual(self.item.read_bytes(), expected)

    def test_missing_lock_and_ownership_are_recovered(self):
        with closing(self.ledger._connect()) as db, db:
            db.execute("DELETE FROM blind_locks")
            db.execute("DELETE FROM path_ownership")
        p._INPROC_BLIND_LOCKS.pop(self.ledger._mem_key, None)
        ledger = p.ProvenanceLedger(self.root)
        self.assertEqual(ledger.classify_path("held.csv")["class"], "blinded_holdout")
        self.restore(ledger, b"v1")

    def test_legacy_locked_file_before_its_placeholder_is_recovered(self):
        self.manifest["rule_states"]["held.csv"] = "sequestering"
        self.assertEqual(self.meta["status"], "locked")
        self.item.write_bytes(b"v1")
        self.ledger._save_manifest(self.manifest)
        self.restore(p.ProvenanceLedger(self.root), b"v1")

    def test_second_edit_during_manifest_publication_is_not_overwritten(self):
        item = self.root / "edit.csv"
        item.write_bytes(b"v1")
        save = self.ledger._save_manifest
        edits = iter([b"v2", b"v3"])
        def edit_during_save(data):
            save(data)
            changed = next(edits, None)
            if changed:
                item.write_bytes(changed)
        with patch.object(self.ledger, "_save_manifest", edit_during_save):
            with self.assertRaises(PermissionError):
                self.ledger.set_blind_lock("edit.csv", reason="race")
        self.assertEqual(item.read_bytes(), b"v3")
        ledger = p.ProvenanceLedger(self.root)
        self.assertEqual(item.read_bytes(), p.BLIND_PLACEHOLDER_BYTES)
        ledger.unblind("edit.csv", approved_by="review", rationale="test recovery")
        self.assertEqual(item.read_bytes(), b"v3")

    def test_interrupted_unblind_preserves_a_newer_edit_through_another_crash(self):
        self.interrupt(b"new edit")
        save = p.ProvenanceLedger._save_manifest
        def crash_after_mask(ledger, data):
            if self.item.read_bytes() == p.BLIND_PLACEHOLDER_BYTES:
                raise OSError("power loss")
            return save(ledger, data)
        with patch.object(p.ProvenanceLedger, "_save_manifest", crash_after_mask):
            with self.assertRaisesRegex(OSError, "power loss"):
                p.ProvenanceLedger(self.root)
        ledger = p.ProvenanceLedger(self.root)
        self.assertEqual(ledger._load_manifest()["files"]["held.csv"]["size"], len(b"new edit"))
        self.restore(ledger, b"new edit")

    def test_failed_publication_never_discards_a_file_or_its_cas(self):
        raw = b"new edit"
        digest = sha256(raw).hexdigest()
        obj = self.ledger.meta_dir / "objects" / digest[:2] / digest
        obj.parent.mkdir(parents=True, exist_ok=True)
        obj.write_bytes(b"cached")
        self.interrupt(raw)
        with patch.object(p.ProvenanceLedger, "_save_manifest", side_effect=OSError("full")):
            with self.assertRaisesRegex(OSError, "full"):
                p.ProvenanceLedger(self.root)
        self.assertEqual(self.item.read_bytes(), raw)
        self.assertEqual(obj.read_bytes(), b"cached")
        ledger = p.ProvenanceLedger(self.root)
        self.assertFalse(obj.exists())
        self.restore(ledger, raw)
        self.assertEqual(obj.read_bytes(), b"cached")

    def test_torn_ciphertext_does_not_replace_the_only_verified_original(self):
        self.interrupt()
        self.blob.write_bytes(b"torn")
        with self.assertRaises(PermissionError):
            p.ProvenanceLedger(self.root)
        self.assertEqual(self.item.read_bytes(), b"v1")

    def test_unlock_cleanup_waits_for_durable_manifest(self):
        self.interrupt(unlocked=True)
        with patch.object(p.ProvenanceLedger, "_save_manifest", side_effect=OSError("full")):
            with self.assertRaisesRegex(OSError, "full"):
                p.ProvenanceLedger(self.root)
        self.assertTrue(self.blob.exists())
        ledger = p.ProvenanceLedger(self.root)
        self.assertFalse(ledger.is_blind_locked("held.csv"))
        self.assertFalse(self.blob.exists())
        self.assertFalse(ledger._load_manifest()["files"])
        self.assertEqual(self.item.read_bytes(), b"v1")

    def test_invalid_relative_path_is_refused_without_overwriting_neighbors(self):
        outside = self.root.parent / "neighbor.csv"
        outside.write_bytes(b"neighbor")
        self.interrupt()
        self.meta["status"] = "sequestering"
        self.manifest["files"]["../neighbor.csv"] = self.meta
        self.manifest["rules"]["held.csv"].append("../neighbor.csv")
        self.ledger._save_manifest(self.manifest)
        with self.assertRaises((ValueError, PermissionError)):
            p.ProvenanceLedger(self.root)
        self.assertEqual(outside.read_bytes(), b"neighbor")
        self.assertEqual(self.item.read_bytes(), b"v1")

    def test_recovery_keeps_the_last_encrypted_cas_copy_until_release_is_verified(self):
        digest = sha256(b"v1").hexdigest()
        obj = self.ledger.meta_dir / "objects" / digest[:2] / digest
        obj.parent.mkdir(parents=True, exist_ok=True)
        mac, cipher = p._vault_encrypt_blob(b"history")
        blob = self.ledger._cas_blobs_dir / (digest + ".enc")
        blob.write_bytes(cipher)
        self.manifest["cas_objects"][digest].update(blob=blob.name, plain_mac=mac)
        self.interrupt(unlocked=True)
        with self.assertRaises(PermissionError):
            p.ProvenanceLedger(self.root)
        self.assertEqual(blob.read_bytes(), cipher)
        self.assertTrue(self.blob.is_file())
        obj.write_bytes(b"history")
        p.ProvenanceLedger(self.root)
        self.assertFalse(blob.exists())
        self.assertEqual(obj.read_bytes(), b"history")

    def test_missing_permission_to_finish_a_sequester_retains_the_placeholder(self):
        self.manifest["rule_states"]["held.csv"] = "sequestering"
        self.meta["status"] = "sequestering"
        self.ledger._save_manifest(self.manifest)
        with closing(self.ledger._connect()) as db, db:
            db.execute("DELETE FROM blind_locks")
        p._INPROC_BLIND_LOCKS.pop(self.ledger._mem_key, None)
        self.restore(p.ProvenanceLedger(self.root), b"v1")

    def test_corrupt_blob_reference_cannot_remove_an_unrelated_file(self):
        other = self.ledger._vault_dir / "retain.enc"
        other.write_bytes(b"independent")
        self.meta["blob"] = "../retain.enc"
        self.interrupt(unlocked=True)
        with self.assertRaises((ValueError, PermissionError)):
            p.ProvenanceLedger(self.root)
        self.assertEqual(other.read_bytes(), b"independent")
