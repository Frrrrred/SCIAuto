from workbench.tests.lease_fixtures import expire_fixture, grant_fixture, lease_fixture
from pathlib import Path
import tempfile
import unittest

from workbench.project import Project, AccessDenied
from workbench.identity import current_sid


class ProjectContract(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.path = Path(temp.name) / "research"
        self.project = Project.create(self.path)
        self.addCleanup(self.project.close)

    def test_owner_from_windows_survives_reopen(self):
        owner = self.project.enter()
        self.assertEqual(current_sid(), owner.sid)
        self.assertEqual("owner", owner.role)
        with Project.open(self.path) as again:
            self.assertEqual(owner.project, again.enter().project)
        with self.assertRaises(FileExistsError):
            Project.create(self.path)

    def test_owner_snapshot_cannot_reuse_a_lease_or_outlive_revocation(self):
        import sqlite3
        from unittest.mock import patch
        with self.project.owner_snapshot() as (lease, db):
            self.project.authorize(db, lease)
            with self.assertRaises(sqlite3.OperationalError):
                db.execute("UPDATE grants SET role=role")
        with self.assertRaises(AccessDenied):
            self.project.check(lease)
        with patch("workbench.project.current_sid", return_value="not-owner"):
            with self.assertRaises(AccessDenied), self.project.owner_snapshot():
                self.fail("another actor could open the project")
        with self.project.transaction(write=True) as db:
            db.execute("UPDATE grants SET role='reader'")
        with self.assertRaises(AccessDenied), self.project.owner_snapshot():
            self.fail("revoked owner could open the project")

    def test_grants_have_generations_and_owners_cannot_be_reassigned(self):
        owner = self.project.enter()
        guest = "S-1-5-21-123-234-345-1001"
        with self.assertRaises(AccessDenied):
            lease_fixture(self.project, guest)
        grant_fixture(self.project, owner, guest, "reader")
        old = lease_fixture(self.project, guest)
        self.project.check(old)
        with self.assertRaises(AccessDenied):
            self.project.check(old, "write")
        with self.assertRaises(AccessDenied):
            grant_fixture(self.project, old, current_sid(), "editor")
        expire_fixture(self.project, owner, guest)
        grant_fixture(self.project, owner, guest, "editor")
        with self.assertRaises(AccessDenied):
            self.project.check(old)
        self.project.check(lease_fixture(self.project, guest), "write")

    def test_unregistered_or_copied_directory_cannot_be_adopted(self):
        import shutil
        new = self.path.parent / "copy"
        shutil.copytree(self.path, new)
        with self.assertRaises(AccessDenied), Project.open(new):
            self.fail("copied project opened")
        with self.assertRaises(FileNotFoundError), Project.open(self.path.parent / "missing"):
            self.fail("unregistered project created")
