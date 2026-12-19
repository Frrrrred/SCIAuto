"""New files must belong to the user even with a group as the Windows token owner."""
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase

from workbench import file_handles, project_recovery as recovery
from workbench.identity import current_sid, file_owner
from workbench.project import Project


class PrivateCreation(TestCase):
    def test_owner_chain_from_creation_through_backup_and_restore(self):
        base = Path(self.enterContext(TemporaryDirectory())).resolve()
        root, snapshot, new = base / "中文 工程", base / "Cold", base / "Result"
        trust = base / "separate"
        trust.mkdir()
        receipt = trust / "trust.json"
        with Project.create(root) as project:
            identity = project.id
        db = Path(".sciauto/project.sqlite3")
        original = (root / db).read_bytes()
        recovery.backup(root, snapshot, identity, offline=True, receipt=receipt)
        recovery.verify(snapshot, against=root, receipt=receipt)
        recovery.restore(snapshot, new, identity, offline=True, rebind=True, receipt=receipt)
        with Project.open(new) as restored:
            self.assertNotEqual(restored.id, identity)
        self.assertEqual(original, (root / db).read_bytes())
        self.assertEqual(file_owner(receipt), current_sid())
        for path in (root, snapshot / "payload", new):
            for member in (path, path / ".sciauto", path / db):
                self.assertEqual(file_owner(member), current_sid(), str(member))

    def test_private_create_is_exclusive_and_writes_binary(self):
        path = Path(self.enterContext(TemporaryDirectory())).resolve() / "new"
        with file_handles.private_new(path) as fd:
            file_handles.write_bytes(fd, b"\x00\r\n\xff")
        with self.assertRaises(FileExistsError):
            with file_handles.private_new(path):
                self.fail("overwrote an existing file")
        self.assertEqual(path.read_bytes(), b"\x00\r\n\xff")
        self.assertEqual(file_owner(path), current_sid())
