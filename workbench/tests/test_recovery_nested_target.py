"""A backup or restore must never stage files inside a different cold snapshot."""
from pathlib import Path
import tempfile
from unittest import TestCase
from unittest.mock import patch

from workbench import project_recovery as recovery
from workbench.project import Project


class NestedTarget(TestCase):
    def setUp(self):
        self.base = Path(self.enterContext(tempfile.TemporaryDirectory())).resolve()
        self.source, self.snapshot, self.a = self.make_snapshot("A")
        self.other, self.protected, self.b = self.make_snapshot("B")

    def make_snapshot(self, name):
        source = self.base / ("工程 " + name)
        snapshot = self.base / ("备份 " + name)
        with Project.create(source) as project:
            project_id = project.id
        (source / "data.txt").write_bytes(name.encode())
        return source, snapshot, recovery.backup(source, snapshot, project_id, offline=True)

    def check_snapshots(self):
        for snapshot, result, original in ((self.snapshot, self.a, self.source),
                                           (self.protected, self.b, self.other)):
            self.assertEqual(recovery.verify(snapshot, result["sha256"], against=original), result)

    def test_backup_and_restore_reject_another_snapshot_before_staging(self):
        for parent in (self.protected, self.protected / "payload"):
            for operation in ("backup", "restore"):
                with self.subTest(parent=parent.name, operation=operation):
                    target = parent / ("新 " + operation)
                    with patch.object(recovery.files.tempfile, "TemporaryDirectory",
                                      side_effect=AssertionError("staging inside the snapshot")), \
                            self.assertRaisesRegex(ValueError, "冷备快照"):
                        if operation == "backup":
                            recovery.backup(self.source, target, self.a["projectId"], offline=True)
                        else:
                            recovery.restore(self.snapshot, target, self.a["projectId"], self.a["sha256"],
                                             offline=True, rebind=True)
                    self.assertFalse(target.exists())
                    self.check_snapshots()

    def test_snapshot_markers_appearing_before_publication_abort_the_copy(self):
        folder = self.base / "new"
        folder.mkdir()
        target = folder / "恢复工程"
        with self.assertRaisesRegex(ValueError, "冷备快照"):
            with recovery.files.stage_copy(self.snapshot, target) as stage:
                (stage / "new.txt").write_bytes(b"pending")
                (folder / "manifest.json").write_bytes(b"{}")
                (folder / "payload").mkdir()
        self.assertEqual({p.name for p in folder.iterdir()}, {"manifest.json", "payload"})
        self.check_snapshots()

    def test_ordinary_folders_with_only_one_marker_are_allowed(self):
        for name in ("payload", "manifest.json"):
            with self.subTest(name=name):
                folder = self.base / ("普通 " + name)
                folder.mkdir()
                (folder / name).touch()
                target = folder / "快照"
                result = recovery.backup(self.source, target, self.a["projectId"], offline=True)
                self.assertEqual(recovery.verify(target, result["sha256"]), result)
