"""Project file checks use a single per-request budget and fail closed on blind-state damage."""
import hashlib
import os
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
from unittest import TestCase
from unittest.mock import patch

from workbench import file_evidence, identity


class Checks(TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(TemporaryDirectory())).resolve()
        self.project = SimpleNamespace(path=self.root, key=identity.directory_key(self.root))
        self.data = self.root / "data.csv"
        self.data.write_bytes(b"x,y\n")

    def test_exact_limit_and_duplicates_do_not_defer_until_the_next_byte(self):
        extra = self.root / "next.txt"
        extra.write_bytes(b"z")
        with patch.object(file_evidence,"AUTO_BYTES",4):
            check = file_evidence.FileCheck(self.project, full=False)
        for _ in range(2):
            self.assertEqual(check.digest(self.data), hashlib.sha256(b"x,y\n").hexdigest())
        with self.assertRaises(file_evidence.Deferred):
            check.digest(extra)

    def test_damaged_blind_ledger_blocks_start_and_late_delivery(self):
        check = file_evidence.FileCheck(self.project, full=True)
        check.digest(self.data)
        control = self.root / ".sciauto"
        control.mkdir()
        (control / "provenance.sqlite3").write_bytes(b"not a sqlite database")
        with self.assertRaises(PermissionError):
            check.finish()
        with self.assertRaises(PermissionError):
            file_evidence.FileCheck(self.project, full=False)

    def test_file_replaced_after_read_cannot_be_certified(self):
        check = file_evidence.FileCheck(self.project, full=True)
        check.digest(self.data)
        self.data.write_bytes(b"x,y\n2,5\n")
        with self.assertRaises(ValueError):
            check.finish()

    def test_conflicting_absence_and_presence_in_one_inspection(self):
        for batch in (None, file_evidence.FileCheck(self.project, full=True)):
            with self.subTest(shared=batch is not None):
                check = file_evidence.FileCheck(self.project, full=True, batch=batch)
                check.digest(self.data)
                with self.assertRaises(file_evidence.Changed):
                    check.note_missing(self.data)
                new = self.root / ("shared.csv" if batch else "single.csv")
                check.note_missing(new)
                new.write_bytes(b"value\n2\n")
                with self.assertRaises(file_evidence.Changed):
                    check.digest(new)
                with self.assertRaises(file_evidence.Changed):
                    (batch or check).finish()

    def test_inspection_never_lends_handles_across_scopes_or_batches(self):
        check = file_evidence.FileCheck(self.project, full=True)
        with self.assertRaisesRegex(RuntimeError, "stopped"):
            with check.hold_reads():
                check.digest(self.data)
                self.assertEqual(check.recheck() is check, os.name == "nt")
                raise RuntimeError("stopped")
        self.assertIsNot(check.recheck(), check)
        self.data.write_bytes(b"b,y\n")
        with self.assertRaises(ValueError), check.hold_reads():
            self.fail("the completed inspection cannot be reused")
        for item in (file_evidence.FileCheck(self.project, full=False),
                     file_evidence.FileCheck(self.project, full=True, batch=check)):
            with self.assertRaises(ValueError), item.hold_reads():
                self.fail("partial and shared checks must stay separate")

    def test_hold_budget_fallback_rechecks_all_files_and_still_checks_blind_state(self):
        check = file_evidence.FileCheck(self.project, full=True)
        with patch.object(file_evidence, "MAX_HELD_READS", 0), check.hold_reads():
            check.digest(self.data)
            with patch.object(file_evidence, "AUTO_BYTES", 0):
                fresh = check.recheck()
            self.assertIsNot(fresh, check)
            self.assertEqual(fresh.digest(self.data), hashlib.sha256(b"x,y\n").hexdigest())
            fresh.finish()
            with patch.object(file_evidence.hooks, "_list_blind_locks_readonly", return_value=["blocked"]):
                with self.assertRaises(PermissionError):
                    check.recheck()
