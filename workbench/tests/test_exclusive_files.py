"""Exercise the macOS publication path on a real POSIX filesystem."""
import errno
import os
from pathlib import Path
import sys
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from workbench import exclusive_files


@unittest.skipUnless(sys.platform in ("darwin", "linux"), "requires exclusive rename")
class ExclusivePublication(unittest.TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(TemporaryDirectory()))
        self.src = self.directory("staging")
        self.dst = self.directory("out")
        if sys.platform == "linux":
            from workbench.scaffold_linux import rename_new
            self.enterContext(patch.object(exclusive_files, "_mac_rename_new", rename_new))
            self.enterContext(patch.object(sys, "platform", "darwin"))

    def directory(self, name):
        path = self.root / name
        path.mkdir()
        fd = os.open(path, os.O_RDONLY | os.O_DIRECTORY)
        self.addCleanup(os.close, fd)
        return fd

    def test_no_overwrite_and_same_file_receipt_across_directories(self):
        original = self.root / "out/result"
        original.write_bytes(b"original")
        (self.root / "out/link").symlink_to(original)
        with exclusive_files.staging(self.src) as (fd, publish):
            os.write(fd, b"new output")
            before = os.fstat(fd)
            for target in ("result", "link"):
                with self.assertRaises(FileExistsError):
                    publish(target, self.dst)
            publish("next", self.dst)
            # The caller may exit before the staging context can unwind.
            self.assertEqual(os.fstat(fd).st_nlink, 1)
            self.assertTrue(os.path.samestat(before, (self.root / "out/next").stat()))
            with self.assertRaises(RuntimeError):
                publish("duplicate", self.dst)
        new = self.root / "out/next"
        self.assertTrue(os.path.samestat(before, new.stat()))
        self.assertEqual(new.stat().st_nlink, 1)
        self.assertEqual(new.read_bytes(), b"new output")
        self.assertEqual(original.read_bytes(), b"original")
        self.assertTrue((self.root / "out/link").is_symlink())
        self.assertEqual(list((self.root / "staging").iterdir()), [])

    def test_failure_never_exposes_a_partial_file(self):
        with self.assertRaises(OSError) as failure:
            with exclusive_files.staging(self.src) as (fd, publish):
                os.write(fd, b"incomplete")
                with patch.object(exclusive_files, "_mac_rename_new", side_effect=OSError(errno.EXDEV, "cross-device")):
                    publish("partial", self.dst)
        self.assertEqual(failure.exception.errno, errno.EXDEV)
        self.assertEqual(list((self.root / "out").iterdir()), [])
        self.assertEqual(list((self.root / "staging").iterdir()), [])

    def test_invalid_target_cannot_escape_destination(self):
        with exclusive_files.staging(self.src) as (fd, publish):
            os.write(fd, b"complete")
            for target in ("../escape", str(self.root / "escape"), "", ".", "..", "name\0alias"):
                with self.assertRaises(ValueError):
                    publish(target, self.dst)
        self.assertFalse((self.root / "escape").exists())
        self.assertEqual(list((self.root / "staging").iterdir()), [])

    def test_substituted_source_is_neither_published_nor_removed(self):
        with exclusive_files.staging(self.src) as (fd, publish):
            os.write(fd, b"original")
            scratch, = (self.root / "staging").iterdir()
            self.assertEqual(scratch.stat().st_mode & 0o077, 0)
            payload, = scratch.iterdir()
            payload.rename(scratch / "moved")
            payload.write_bytes(b"replacement")
            with self.assertRaises(PermissionError):
                publish("result", self.dst)
        self.assertFalse((self.root / "out/result").exists())
        self.assertEqual(payload.read_bytes(), b"replacement")
        self.assertEqual((scratch / "moved").read_bytes(), b"original")
