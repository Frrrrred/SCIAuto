"""Large, transient project members. Never use an existing study as a fixture."""
from contextlib import contextmanager
import hashlib
import os
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
from unittest import TestCase
from unittest.mock import patch

from workbench import file_evidence, identity, member_io, rule_files


class _Observed:
    """A real project handle with optional short, truncated or overlong reads."""
    def __init__(self, source, requests, scenario):
        self.source, self.requests, self.scenario = source, requests, scenario
        self.extra = scenario == "long"

    def fileno(self):
        if self.source.tell() and hasattr(self.scenario, "fileno"):
            return self.scenario.fileno()
        return self.source.fileno()

    def readable(self):
        return self.source.readable()

    def readinto(self, buffer):
        self.requests.append(len(buffer))
        if self.scenario == "unavailable":
            return None
        if self.scenario == "truncated" and self.source.tell():
            return 0
        if self.scenario in ("short", "truncated"):
            buffer = memoryview(buffer)[:3]
        count = self.source.readinto(buffer)
        if not count and self.extra:
            buffer[0], self.extra = 5, False
            return 1
        return count


@contextmanager
def observe(scenario="ordinary"):
    requests = []
    original = member_io.open_file

    @contextmanager
    def measured(*args, **kwargs):
        with original(*args, **kwargs) as src:
            yield _Observed(src, requests, scenario)

    with patch.object(member_io, "open_file", measured):
        yield requests


class LargeEvidence(TestCase):
    def setUp(self):
        root = Path(self.enterContext(TemporaryDirectory())).resolve()
        self.project = SimpleNamespace(path=root, key=identity.directory_key(root))
        folder = root / "数据 目录"
        folder.mkdir()
        self.data = folder / "样例 01.raw"
        self.rel = self.data.relative_to(root).as_posix()

    def check(self, full=True, **kwargs):
        return file_evidence.FileCheck(self.project, full, **kwargs)

    def test_budget_deferred_then_one_bounded_hash_across_workflows(self):
        block = bytes(range(256)) * 4096
        expected = hashlib.sha256()
        with self.data.open("xb") as out:
            for _ in range(33):
                out.write(block)
                expected.update(block)
            out.write(b"end")
            expected.update(b"end")
        with observe() as requests:
            with self.assertRaises(file_evidence.Deferred):
                self.check(False).digest(self.data)
            self.assertFalse(requests)
            batch = self.check()
            for _ in range(2):
                view = self.check(batch=batch)
                self.assertEqual(view.digest(self.data), expected.hexdigest())
                self.assertEqual(view.sizes(), {self.rel:33*len(block)+3})
                view.finish()
            batch.finish()
        self.assertLessEqual(max(requests), 1 << 20)
        self.assertLessEqual(sum(requests), 34 << 20)
        self.assertEqual(batch.sizes(), view.sizes())
        with member_io.open_file(self.project.path, self.rel, self.project.key) as src:
            self.assertEqual(batch.files[self.data][0], rule_files.signature(os.fstat(src.fileno())))

    def test_short_reads_empty_members_and_mismatched_eof(self):
        self.data.write_bytes(b"")
        self.assertEqual(self.check().digest(self.data), hashlib.sha256(b"").hexdigest())
        payload = b"data under review"
        self.data.write_bytes(payload)
        with observe("short"):
            self.assertEqual(self.check().digest(self.data), hashlib.sha256(payload).hexdigest())
        for scenario in ("truncated", "long", "unavailable"):
            check = self.check()
            with self.subTest(scenario=scenario), observe(scenario), self.assertRaises(file_evidence.Changed):
                check.digest(self.data)
            self.assertFalse(check.files)

    def test_transient_handle_swap_cannot_be_hidden_by_an_unchanged_original_path(self):
        self.data.write_bytes(b"first")
        alternate = self.data.with_suffix(".alternate")
        alternate.write_bytes(b"other")
        check = self.check()
        with alternate.open("rb") as replacement, observe(replacement), self.assertRaises(file_evidence.Changed):
            check.digest(self.data)
        self.assertFalse(check.files)
        self.assertFalse(check.sizes())

    def test_same_identity_size_and_backdated_mtime_cannot_mask_edits(self):
        self.data.write_bytes(b"first")
        batch = self.check()
        view = self.check(batch=batch)
        baseline = view.digest(self.data)
        original = self.data.stat()
        self.data.write_bytes(b"other")
        os.utime(self.data, ns=(original.st_atime_ns,original.st_mtime_ns))
        current = self.data.stat()
        self.assertTrue(os.path.samestat(original, current))
        self.assertEqual(current.st_mtime_ns, original.st_mtime_ns)
        self.assertEqual(current.st_size, original.st_size)
        for check in (view, batch):
            with self.subTest(shared=check is batch), self.assertRaises(file_evidence.Changed):
                check.finish()
        self.assertNotEqual(self.check().digest(self.data),baseline)

    def test_same_bytes_replacement_new_hardlink_and_subproject_fail_closed(self):
        payload = b"same bytes"
        self.data.write_bytes(payload)
        original = self.data.stat()
        check = self.check()
        check.digest(self.data)
        swap = self.data.with_suffix(".swap")
        swap.write_bytes(payload)
        os.utime(swap, ns=(original.st_atime_ns, original.st_mtime_ns))
        os.replace(swap,self.data)
        with self.assertRaises(file_evidence.Changed):
            check.finish()
        check = self.check()
        check.digest(self.data)
        alias = self.data.with_suffix(".alias")
        os.link(self.data, alias)
        with self.assertRaises(PermissionError):
            check.finish()
        alias.unlink()
        nested = self.check()
        nested.digest(self.data)
        (self.data.parent/".sciauto").mkdir()
        with self.assertRaises(PermissionError):
            nested.finish()

    def test_size_is_from_observed_handle_even_after_path_changes(self):
        self.data.write_bytes(b"123")
        check = self.check()
        check.digest(self.data)
        self.data.write_bytes(b"longer")
        self.assertEqual(check.sizes(), {self.rel:3})
        with self.assertRaises(file_evidence.Changed):
            check.finish()
