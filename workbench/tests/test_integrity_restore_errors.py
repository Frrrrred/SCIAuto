"""Recovery of inert original files when Windows I/O fails during guard reconciliation."""
import os
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from workbench import hooks


class RestoreOnIOFailure(unittest.TestCase):
    def test_backup_module_can_load_before_workspace_hooks(self):
        import subprocess, sys
        script = """
from workbench.hooks_pkg import backup_and_sqlite_ops
from workbench import hooks
import pathlib, sys
root = pathlib.Path(sys.argv[1])
hooks._atomic_restore_from_bytes(root, b'original', root / 'sample')
"""
        subprocess.run([sys.executable, "-B", "-c", script, str(self.project)],
                       cwd=Path(__file__).resolve().parents[2], check=True, timeout=20)
        self.assertEqual((self.project / "sample").read_bytes(), b"original")

    def test_failed_flush_preserves_destination_for_memory_and_disk_recovery(self):
        import hashlib
        backup, target = self.project / "backup", self.project / "target"
        backup.write_bytes(b"verified bytes")
        digest = hashlib.sha256(backup.read_bytes()).hexdigest()
        for data in (None, backup.read_bytes()):
            target.write_bytes(b"current")
            with self.subTest(inline=data is not None), patch.object(os, "fsync", side_effect=OSError("disk full")):
                with self.assertRaises(OSError):
                    hooks._atomic_restore_from_backup(self.project, backup, target, expected_sha256=digest, inline_bytes=data)
                self.assertEqual(target.read_bytes(), b"current")
                self.assertEqual(set(self.project.iterdir()), {backup, target})

    def test_verified_memory_and_disk_recovery_preserve_required_inode(self):
        import hashlib
        backup = self.project / "backup"
        backup.write_bytes(b"original")
        digest = hashlib.sha256(backup.read_bytes()).hexdigest()
        for data in (None, backup.read_bytes()):
            with self.subTest(inline=data is not None):
                # Recovery can seal the restored file read-only. Each case starts independently.
                target = self.project / ("disk" if data is None else "inline")
                target.write_bytes(b"something longer")
                identity = target.stat()
                with self.assertRaises(PermissionError):
                    hooks._atomic_restore_from_backup(self.project, backup, target, expected_sha256="0"*64,
                                                      inline_bytes=data, preserve_inode=True)
                self.assertEqual(target.read_bytes(), b"something longer")
                hooks._atomic_restore_from_backup(self.project, backup, target, expected_sha256=digest,
                                                  inline_bytes=data, preserve_inode=True)
                self.assertTrue(os.path.samestat(identity, target.stat()))
                self.assertEqual(target.read_bytes(), b"original")

    def test_untouched_object_does_not_trigger_interception(self):
        obj = self.project / ".sciauto" / "objects" / "sample"
        obj.parent.mkdir(parents=True)
        obj.write_bytes(b"kept")
        snap = hooks.capture_raw_guard_snapshot(self.project)
        self.assertIsNone(hooks.enforce_raw_guard_post_check(self.project, snap))
        self.assertEqual(obj.read_bytes(), b"kept")

    def test_recovery_stage_preserves_user_cancellation(self):
        with self.assertRaises(KeyboardInterrupt):
            with hooks._GuardStage(None, "read"):
                raise KeyboardInterrupt

    def test_settled_guard_retries_backup_and_marker_cleanup(self):
        import json, subprocess, sys
        for failure in ("directory", "marker"):
            snap = hooks.capture_raw_guard_snapshot(self.project)
            marker = Path(snap["inflight_file"])
            backup = Path(snap["backup_dir"])
            if failure == "directory":
                context = patch.object(hooks.shutil, "rmtree", side_effect=OSError("fixture cleanup busy"))
            else:
                unlink = Path.unlink
                def checked_unlink(path, *args, **kwargs):
                    if path == marker:
                        raise PermissionError("fixture marker busy")
                    return unlink(path, *args, **kwargs)
                context = patch.object(Path, "unlink", checked_unlink)
            with context:
                self.assertIsNone(hooks.enforce_raw_guard_post_check(self.project, snap))
                self.assertEqual("settled", json.loads(marker.read_text())["state"])
                self.assertIsNone(hooks._is_workspace_emergency_locked(self.project))
            subprocess.run([sys.executable, "-B", "-c",
                "import sys; from pathlib import Path; from workbench import hooks; "
                "assert hooks._is_workspace_emergency_locked(Path(sys.argv[1])) is None",
                str(self.project)],check=True,timeout=20)
            self.assertIsNone(hooks._is_workspace_emergency_locked(self.project))
            self.assertFalse(marker.exists())
            self.assertFalse(backup.exists())

    def test_inline_capture_records_the_exact_observed_version(self):
        import hashlib
        member = self.project / "sample"
        member.write_bytes(b"before")
        original_read = Path.read_bytes
        def concurrent_save(path):
            data = original_read(path)
            if path == member:
                path.write_bytes(b"after")
            return data
        with patch.object(Path, "read_bytes", concurrent_save):
            digest, data, backup, _ = hooks._capture_backup_entry(member,self.project,"test",0,0)
        self.assertEqual(b"before", data)
        self.assertEqual(data, backup.read_bytes())
        self.assertEqual(digest, hashlib.sha256(backup.read_bytes()).hexdigest())
        with patch.object(hooks, "_sha256_file", return_value="bad"), self.assertRaises(OSError):
            hooks._capture_backup_entry(member,self.project,"test",1,0)

    @unittest.skipUnless(os.name == "posix", "POSIX file modes")
    def test_guard_restores_snapshot_and_host_modes_alongside_bytes(self):
        import hashlib, stat
        from workbench.event_log import record_host_file_digest
        root = self.project / "raw"
        root.mkdir()
        files = [root / name for name in ("script", "readonly", "group", "host")]
        modes = (0o750, 0o440, 0o640, 0o640)
        for member, mode in zip(files, modes):
            member.write_bytes(b"snapshot")
            member.chmod(mode)
        snap = hooks.capture_raw_guard_snapshot(self.project)
        files[-1].write_bytes(b"host revision")
        files[-1].chmod(0o444)
        record_host_file_digest(files[-1], hashlib.sha256(b"host revision").hexdigest(), b"host revision")
        for i, member in enumerate(files):
            member.chmod(0o600)
            if i != 1:
                member.write_bytes(b"changed")
        observed = hooks.enforce_raw_guard_post_check(self.project, snap)
        self.assertIsNone(hooks._is_workspace_emergency_locked(self.project), observed)
        for i, (member, mode) in enumerate(zip(files, (*modes[:-1],0o444))):
            self.assertEqual(mode,stat.S_IMODE(member.stat().st_mode))
            self.assertEqual(b"host revision" if i == 3 else b"snapshot",member.read_bytes())

    def setUp(self):
        root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.enterContext(patch.dict(os.environ, SCIAUTO_BLIND_VAULT_DIR=str(root / "vault")))
        self.project = root / "project"
        self.project.mkdir()

    def test_raw_inventory_error_keeps_backup_and_restores_known_originals(self):
        file = self.project / "raw" / "measurement.txt"
        file.parent.mkdir()
        file.write_bytes(b"original")
        snapshot = hooks.capture_raw_guard_snapshot(self.project)
        file.write_bytes(b"changed")
        with patch.object(hooks, "_iter_raw_paths", side_effect=PermissionError("raw inventory busy")):
            reason = hooks.enforce_raw_guard_post_check(self.project, snapshot)
        self.assertEqual(file.read_bytes(), b"original", reason)
        self.assertIn("raw inventory busy", reason)
        self.assertTrue(Path(snapshot["backup_dir"]).is_dir())
        self.assertTrue(hooks._is_workspace_emergency_locked(self.project))

    def test_one_unavailable_record_does_not_skip_other_raw_or_object_files(self):
        for folder, entries in (("raw", "raw_entries"), (".sciauto/objects", "cas_entries")):
            with self.subTest(folder=folder):
                project = self.project / entries
                directory = project / folder
                directory.mkdir(parents=True)
                for name in ("one", "two"):
                    (directory / name).write_bytes(b"original")
                snapshot = hooks.capture_raw_guard_snapshot(project)
                first, second = snapshot[entries]
                for rel in (first, second):
                    (project / rel).write_bytes(b"changed")
                verify = hooks._verify_or_restore_snapshot_entry

                def unavailable(root, rel, *args, **kwargs):
                    if rel == first:
                        raise PermissionError("first record busy")
                    return verify(root, rel, *args, **kwargs)

                with patch.object(hooks, "_verify_or_restore_snapshot_entry", unavailable):
                    reason = hooks.enforce_raw_guard_post_check(project, snapshot)
                self.assertEqual((project / second).read_bytes(), b"original", reason)
                self.assertIn("first record busy", reason)
                self.assertTrue(Path(snapshot["backup_dir"]).is_dir())
                self.assertTrue(hooks._is_workspace_emergency_locked(project))

    def test_unavailable_pre_sweep_still_restores_captured_original(self):
        file = self.project / ".npmrc"
        original = b"# original fixture\r\n"
        file.write_bytes(original)
        snapshot = hooks.capture_raw_guard_snapshot(self.project)
        file.write_bytes(b"# changed fixture\n")
        scan = hooks._iter_persistence_paths
        calls = []
        def fail_once(*args, **kwargs):
            calls.append(1)
            if len(calls) == 1:
                raise PermissionError("synthetic pre-sweep unavailable")
            return scan(*args, **kwargs)
        with patch.object(hooks, "_iter_persistence_paths", fail_once):
            reason = hooks.enforce_raw_guard_post_check(self.project, snapshot)
        self.assertEqual(file.read_bytes(), original, reason)
        self.assertIn("synthetic pre-sweep unavailable", reason)
        self.assertTrue(hooks._is_workspace_emergency_locked(self.project))

    def test_unreadable_environment_manifest_stops_snapshot(self):
        env = self.project / ".venv"
        packages = env / "Lib" / "site-packages"
        packages.mkdir(parents=True)
        (env / "pyvenv.cfg").write_text("# synthetic environment")
        declaration = packages / "example.pth"
        declaration.write_text("# documentation only")
        read = Path.read_text
        def unavailable(path, *args, **kwargs):
            if path == declaration:
                raise PermissionError("synthetic read conflict")
            return read(path, *args, **kwargs)
        with patch.object(Path, "read_text", unavailable), self.assertRaises(PermissionError):
            hooks.capture_raw_guard_snapshot(self.project)

    def test_transient_sharing_conflict_preserves_full_bytes(self):
        file = self.project / "original.txt"
        file.write_bytes(b"changed")
        original = b"\xef\xbb\xbfexact\r\nbytes\n"
        replace = os.replace
        called = []
        def temporarily_busy(src, dest):
            called.append(1)
            if len(called) == 1:
                error = PermissionError("synthetic file in use")
                error.winerror = 32
                raise error
            return replace(src, dest)
        with patch.object(os, "replace", temporarily_busy):
            hooks._atomic_restore_from_bytes(self.project, original, file)
        self.assertEqual(file.read_bytes(), original)
        self.assertEqual(len(called), 2)
