from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

from local_backend import Library
from workbench.project import Busy
from workbench.provenance import ProvenanceLedger


class RewindConfirmation(unittest.TestCase):
    def setUp(self):
        home = Path(self.enterContext(TemporaryDirectory()))
        self.lib = Library(home, [])
        project = self.lib.create("time")
        self.key = project["id"]
        self.root = Path(project["workdir"])
        self.chat = self.lib.new_chat(self.key)["id"]
        self.file = self.root/"analysis.txt"
        self.file.write_bytes(b"original")
        self.cp = self.call("checkpoint")["checkpoint"]["id"]

    def call(self, action, mode="full_atomic", **args):
        return self.lib.lab_resources(self.key,"r12-rewind-"+action,
            dict(chat=self.chat, checkpointId=getattr(self,"cp",None), mode=mode, **args))

    def test_history_summary_uses_one_read_without_loading_manifests_or_component_bodies(self):
        from unittest.mock import patch
        from workbench.checkpoints import CheckpointManager
        self.file.write_bytes(b"before restore")
        self.call("apply", confirmation=self.call("preview")["confirmation"], reason="review")
        self.call("checkpoint", label="different")
        full = self.call("list")
        self.assertEqual(len(full["checkpoints"]), 2)
        fork, = full["forks"]
        self.assertIn("turns", fork)
        self.assertIn("fileManifest", full["checkpoints"][0])
        opened = []
        connect = CheckpointManager._connect
        def tracked(manager):
            statements = []
            db = connect(manager)
            db.set_trace_callback(statements.append)
            opened.append(statements)
            return db
        with patch.object(CheckpointManager, "_connect", tracked), \
             patch.object(CheckpointManager, "_decode_row", side_effect=AssertionError("loaded a full checkpoint")), \
             patch.object(CheckpointManager, "list_forks", side_effect=AssertionError("loaded full forks")):
            summary = self.call("list", summaryOnly=True)
        reads = [batch for batch in opened if any("FROM checkpoints" in s or "FROM fork_history" in s for s in batch)]
        self.assertEqual(len(reads), 1)
        keys = ("id","chatId","turnId","label","fileCount","createdAt")
        self.assertEqual(summary["checkpoints"], [{k:c[k] for k in keys} for c in full["checkpoints"]])
        keys = ("id","createdAt","fileCount","abandonedChat","mode","targetCheckpointId","reason","filesOnly")
        self.assertEqual(summary["forks"], [dict({k:fork[k] for k in keys}, turnCount=len(fork["turns"]))])
        self.assertEqual(summary["forks"][0]["fileCount"], 1)
        other = self.lib.new_chat(self.key)["id"]
        self.assertEqual(self.lib.lab_resources(self.key,"r12-rewind-list",dict(chat=other,summaryOnly=True)),
                         dict(checkpoints=[],forks=[]))

    def test_history_lists_only_branches_owned_by_the_selected_authorization(self):
        for _ in range(3):
            self.call("apply", "chat_only", confirmation=self.call("preview","chat_only")["confirmation"])
        valid, other, expired = self.call("list")["forks"]
        with self.lib.selected(self.key) as (project, _, __):
            with project.transaction(write=True) as db:
                db.execute("UPDATE rewind_fork_components SET actor='different' WHERE fork=?", (other["id"],))
                db.execute("UPDATE rewind_fork_components SET generation=generation+1 WHERE fork=?", (expired["id"],))
        for compact in (False, True):
            with self.subTest(compact=compact):
                row, = self.call("list", summaryOnly=compact)["forks"]
                self.assertEqual((row["id"],row["abandonedChat"]), (valid["id"],valid["abandonedChat"]))

    def test_full_checkpoint_requires_complete_inventory_and_legacy_preserves_extras(self):
        from contextlib import closing
        import os
        from unittest.mock import patch
        from workbench.checkpoints import CheckpointManager
        manager = CheckpointManager(self.root)
        folder = self.root / "observations"
        folder.mkdir()
        member = folder / "results.txt"
        member.write_bytes(b"observations")
        scan = os.scandir
        def read_directory(path):
            if Path(path) == folder:
                raise PermissionError("fixture: temporarily unavailable")
            return scan(path)
        def capture():
            return manager.create_checkpoint(chat_id=self.chat, turn_id="fixture")
        before = manager.cas.list_refs()
        with patch("workbench.checkpoints.os.scandir", side_effect=read_directory):
            with self.assertRaises(PermissionError):
                capture()
        with patch.object(manager.cas, "put_stream", side_effect=["0" * 64, OSError("fixture: read failure")]):
            with self.assertRaises(OSError):
                capture()
        self.assertEqual(before, manager.cas.list_refs())
        with self.assertRaises(TypeError):
            manager.create_checkpoint(chat_id=self.chat, turn_id="unpublished", notebooks={"bad": object()})
        self.assertEqual(before, manager.cas.list_refs())
        self.assertEqual([self.cp], [cp["id"] for cp in manager.list_checkpoints()])
        self.assertIn("observations/results.txt", capture()["fileManifest"])
        self.assertIn("observations/results.txt", manager.preview_rewind(self.cp)["filesToRemove"])
        with closing(manager._connect()) as db, db:
            db.execute("UPDATE checkpoints SET full_inventory_verified=0 WHERE id=?", (self.cp,))
        self.assertNotIn("observations/results.txt", manager.preview_rewind(self.cp)["filesToRemove"])
        self.file.write_bytes(b"modified")
        token = self.call("preview")["confirmation"]
        self.call("apply", confirmation=token)
        self.assertEqual(b"original", self.file.read_bytes())
        self.assertEqual(b"observations", member.read_bytes())

    def test_nested_project_is_excluded_and_historical_rewind_is_atomic(self):
        from workbench.checkpoints import CheckpointManager, NestedProject
        manager = CheckpointManager(self.root)
        nested = self.root / "child"
        nested.mkdir()
        child_file = nested / "notes.txt"
        child_file.write_bytes(b"child-before")
        old = manager.create_checkpoint(chat_id=self.chat, turn_id="old")
        marker = nested / ".sciauto"
        marker.mkdir()
        (marker / "sentinel").write_bytes(b"controls")
        child_file.write_bytes(b"independent")
        (nested / "new").write_bytes(b"new")
        self.file.write_bytes(b"parent-edit")
        for files in (None, ["analysis.txt", "child/notes.txt"]):
            current = manager.create_checkpoint(chat_id=self.chat, turn_id="now", files=files)
            self.assertNotIn("child/notes.txt", current["fileManifest"])
            self.assertNotIn("child/new", current["fileManifest"])
        with self.assertRaises(NestedProject):
            manager.apply_rewind(old["id"])
        self.assertEqual(self.file.read_bytes(), b"parent-edit")
        manager.apply_rewind(self.cp)
        self.assertEqual(self.file.read_bytes(), b"original")
        self.assertEqual(child_file.read_bytes(), b"independent")
        self.assertEqual((nested / "new").read_bytes(), b"new")
        self.assertEqual((marker / "sentinel").read_bytes(), b"controls")

    def test_nested_harness_controls_excluded_before_read(self):
        import local_rewind
        from workbench import rewind_journal
        from workbench.checkpoints import CheckpointManager, NestedProject
        folder = self.root / "harness" / "task"
        (folder / ".sciauto").mkdir(parents=True)
        state = folder / "state.json"
        state.write_bytes(b"independent control")
        self.assertEqual(local_rewind.harness_refs(self.root, self.chat), {})
        with self.assertRaises(NestedProject):
            rewind_journal.control_path(CheckpointManager(self.root), "task")
        self.assertEqual(state.read_bytes(), b"independent control")

    def test_recovery_rechecks_all_roots_before_first_move(self):
        from contextlib import closing
        from workbench import rewind_journal
        from workbench.checkpoints import CheckpointManager, NestedProject
        from workbench.project import Project
        manager = CheckpointManager(self.root)
        folder = self.root / "later"
        folder.mkdir()
        nested = folder / "notes"
        nested.write_bytes(b"child")
        fork = "fork-0123456789abcdef"
        rewind_journal.prepare(manager, fork, {"filesToRemove":["later/notes", "analysis.txt"],
                                              "filesToRestore":[]}, "test")
        (folder / ".sciauto").mkdir()
        with self.assertRaises(NestedProject):
            Project(self.root)
        self.assertFalse(self.file.exists())
        self.assertFalse(nested.exists())
        self.assertTrue((rewind_journal.staging(manager, fork) / "0").exists())
        with closing(manager._connect()) as db:
            self.assertEqual(db.execute("SELECT count(*) FROM rewind_pending").fetchone()[0], 1)

    def test_legacy_checkpoint_offers_only_file_restore(self):
        from workbench.checkpoints import CheckpointManager
        manager = CheckpointManager(self.root)
        old = manager.create_checkpoint(chat_id=self.chat, turn_id="old",
                                        notebooks={"cells": ["old"]}, figures={"chart": "old"})
        self.cp = old["id"]
        self.file.write_bytes(b"edited")
        for mode in ("full_atomic", "chat_only"):
            with self.subTest(mode=mode):
                preview = self.call("preview", mode)
                self.assertIs(preview["applicable"], False)
                self.assertNotIn("confirmation", preview)
                self.assertTrue(preview["componentStatus"])
                with self.assertRaises(ValueError):
                    self.call("apply", mode)
        self.assertEqual(self.file.read_bytes(), b"edited")
        self.assertEqual(manager.list_forks(self.chat), [])
        preview = self.call("preview", "artifacts_only")
        self.assertIs(preview["applicable"], True)
        self.assertIs(preview["filesOnly"], True)
        self.assertEqual((preview["notebooksAffected"], preview["figuresAffected"]), (0, 0))
        result = self.call("apply", "artifacts_only", confirmation=preview["confirmation"])
        self.assertIs(result["filesOnly"], True)
        self.assertEqual(result["activeChat"], self.chat)
        self.assertIsNone(result["abandonedChat"])
        self.assertIsNone(result["notebooks"])
        self.assertIsNone(result["figures"])
        self.assertEqual(result["cleanupPending"], [])
        self.assertEqual(self.file.read_bytes(), b"original")
        fork, = self.call("list")["forks"]
        legacy, = self.call("list", summaryOnly=True)["forks"]
        self.assertTrue(legacy["filesOnly"])
        self.assertEqual((legacy["turnCount"],legacy["abandonedChat"]), (0,None))
        self.assertEqual((fork["id"], fork["mode"], fork["targetCheckpointId"]),
                         (result["forkId"], "artifacts_only", self.cp))

    def test_edit_during_fork_capture_aborts_before_publication(self):
        from unittest.mock import patch
        from workbench.checkpoints import CheckpointManager
        manager = CheckpointManager(self.root)
        saved = CheckpointManager._capture_manifest
        self.file.write_bytes(b"draft A")
        def capture_then_edit(instance):
            result = saved(instance)
            self.file.write_bytes(b"draft B")
            return result
        for mode in ("artifacts_only", "full_atomic"):
            with self.subTest(mode=mode):
                self.file.write_bytes(b"draft A")
                token = self.call("preview", mode)["confirmation"]
                refs = manager.cas.list_refs()
                with patch.object(CheckpointManager, "_capture_manifest", capture_then_edit):
                    with self.assertRaises(Busy):
                        self.call("apply", mode, confirmation=token)
                self.assertEqual(self.file.read_bytes(), b"draft B")
                self.assertEqual(manager.list_forks(self.chat), [])
                self.assertEqual(refs, manager.cas.list_refs())
                self.assertFalse(list(manager.sciauto_dir.glob("rewind-fork-*")))
        self.call("apply", confirmation=self.call("preview")["confirmation"])
        self.assertEqual(self.file.read_bytes(), b"original")
        fork, = self.call("list")["forks"]
        self.assertEqual((fork["mode"], fork["targetCheckpointId"]), ("full_atomic", self.cp))

    def test_file_set_changed_during_capture_rejects_restore(self):
        from unittest.mock import patch
        from workbench.checkpoints import CheckpointManager
        saved = CheckpointManager._capture_manifest
        extra = self.root / "external.txt"
        def capture_then_toggle(instance):
            result = saved(instance)
            if extra.exists():
                extra.unlink()
            else:
                extra.write_bytes(b"external")
            return result
        self.file.write_bytes(b"draft")
        for added in (True, False):
            with self.subTest(added=added):
                token = self.call("preview")["confirmation"]
                with patch.object(CheckpointManager, "_capture_manifest", capture_then_toggle):
                    with self.assertRaises(Busy):
                        self.call("apply", confirmation=token)
                self.assertEqual(extra.exists(), added)
                self.assertEqual(self.file.read_bytes(), b"draft")
                self.assertEqual(self.call("list")["forks"], [])

    def test_file_content_drift_even_when_affected_names_match(self):
        for mode, git in (("full_atomic", False), ("artifacts_only", True)):
            if git: (self.root/".git").mkdir()
            self.file.write_bytes(b"draft A")
            token = self.call("preview",mode)["confirmation"]
            self.file.write_bytes(b"draft B")
            with self.assertRaises(Busy): self.call("apply",mode,confirmation=token)
            self.assertEqual(b"draft B",self.file.read_bytes())
            self.assertEqual([],self.call("list")["forks"])

    def test_legacy_checkpoint_preserves_redirected_parent(self):
        from contextlib import closing
        from workbench.checkpoints import CheckpointManager
        manager = CheckpointManager(self.root)
        folder = self.root / "observations"
        folder.mkdir()
        (folder / "value").write_bytes(b"preserve me")
        cp = manager.create_checkpoint(chat_id=self.chat, turn_id="old")
        with closing(manager._connect()) as db, db:
            db.execute("UPDATE checkpoints SET full_inventory_verified=0 WHERE id=?", (cp["id"],))
        preserved = self.root / "archived"
        folder.rename(preserved)
        folder.symlink_to(preserved, target_is_directory=True)
        with self.assertRaises(PermissionError):
            manager.preview_rewind(cp["id"])
        self.assertTrue(folder.is_symlink())
        self.assertEqual(b"preserve me", (preserved / "value").read_bytes())

    def test_chat_mode_single_use_and_irrelevant_files(self):
        token=self.call("preview","chat_only")["confirmation"]
        self.file.write_bytes(b"new content")
        def attempt(_):
            try: return self.call("apply","chat_only",confirmation=token)["forkId"]
            except Busy: return None
        with ThreadPoolExecutor(2) as pool: results=list(pool.map(attempt,range(2)))
        self.assertEqual(1,sum(bool(x) for x in results))
        self.assertEqual(1,len(self.call("list")["forks"]))
        self.assertEqual(b"new content",self.file.read_bytes())

    def test_new_completed_turn_invalidates_dialogue_preview(self):
        token=self.call("preview","chat_only")["confirmation"]
        with self.lib.selected(self.key) as (project,lease,jobs):
            with project.transaction(write=True) as db:
                db.execute("INSERT INTO jobs(id,chat,actor,generation,model,label,status,stopped) VALUES(?,?,?,?,?,?,?,0)",
                           ("experiment",self.chat,lease.sid,lease.generation,"fixture","later turn","done"))
                db.execute("INSERT INTO messages(job,role,text) VALUES('experiment','assistant','Independent result')")
        with self.assertRaises(Busy): self.call("apply","chat_only",confirmation=token)
        self.assertEqual([],self.call("list")["forks"])
        with self.lib.selected(self.key) as (project,_,__):
            with project.transaction() as db:
                self.assertEqual("Independent result",db.execute("SELECT text FROM messages WHERE job='experiment'").fetchone()[0])

    def test_lock_lifecycle_invalidates_old_confirmation(self):
        with TemporaryDirectory() as vault:
            from unittest.mock import patch
            with patch.dict("os.environ",SCIAUTO_BLIND_VAULT_DIR=vault):
                token=self.call("preview")["confirmation"]
                p=self.root/"holdout.dat"; p.write_bytes(b"fixture")
                ledger=ProvenanceLedger(self.root)
                ledger.set_blind_lock("holdout.dat",reason="holdout")
                with self.assertRaises(PermissionError): self.call("apply",confirmation=token)
                ledger.unblind("holdout.dat",approved_by="fixture",rationale="test ended")
                p.unlink()
                with self.assertRaises(Busy): self.call("apply",confirmation=token)
                self.assertEqual([],self.call("list")["forks"])
