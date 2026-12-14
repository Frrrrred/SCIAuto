"""Terminal lifetime tests with no external connection or shell requirement."""
import os
import unittest
from unittest.mock import Mock, patch

import local_terminal as terminal
from local_ssh_terminal import RemotePool


class TerminalLifetime(unittest.TestCase):
    @unittest.skipUnless(os.name == "nt", "Windows Job objects")
    def test_missing_runtime_releases_every_job(self):
        from .win_metrics import _read
        with patch.object(terminal, "command", side_effect=FileNotFoundError("missing runtime")), \
                patch.object(terminal, "Lock", wraps=terminal.Lock) as lock, \
                patch.object(terminal, "Thread", wraps=terminal.Thread) as reader:
            start = _read(os.getpid())[2]
            for _ in range(64):
                with self.assertRaisesRegex(FileNotFoundError, "missing runtime"):
                    terminal.Session(80, 24)
            self.assertLessEqual(_read(os.getpid())[2] - start, 2)
            reader.assert_not_called()
            lock.assert_not_called()

    def test_partial_job_setup_unwinds_allocations(self):
        released = Mock()
        def incomplete(stack):
            stack.callback(released)
            raise OSError("job setup")
        with patch.object(terminal.jobs, "new_job", incomplete), self.assertRaisesRegex(OSError, "job setup"):
            terminal.Session(80, 24)
        released.assert_called_once()

    @unittest.skipUnless(os.name == "nt", "Windows terminal helper")
    def test_failed_reader_start_reaps_child_and_closes_pipes(self):
        child = Mock(_handle=30)
        with patch.object(terminal, "command", return_value=["a", "b", "c", "d"]), \
                patch.object(terminal.subprocess, "Popen", return_value=child), \
                patch.object(terminal.jobs, "assign", return_value=True), \
                patch.object(terminal.jobs, "stop_job") as stop, \
                patch.object(terminal.Thread, "start", side_effect=RuntimeError("reader")), \
                self.assertRaisesRegex(RuntimeError, "reader"):
            terminal.Session(80, 24)
        stop.assert_called_once()
        child.wait.assert_called_once()
        child.stdin.close.assert_called_once()
        child.stdout.close.assert_called_once()

    @unittest.skipIf(os.name == "nt", "POSIX PTY")
    def test_chunk_boundaries_do_not_corrupt_unicode_or_drop_partial_writes(self):
        raw = "数据".encode()
        child = terminal.Session.__new__(terminal.Session)
        child._append_chunk = Mock()
        child._remote_pipe = False
        child._pty_master = 100
        with patch.object(os, "read", side_effect=[raw[:1], raw[1:4], raw[4:], b""]):
            child.collect()
        self.assertEqual("".join(call.args[0] for call in child._append_chunk.call_args_list), "数据")
        with patch.object(os, "write", side_effect=[2, 4]) as write:
            child.send({"kind": "input", "text": "数据"})
        self.assertEqual([bytes(call.args[1]) for call in write.call_args_list], [raw, raw[2:]])

    @unittest.skipIf(os.name == "nt", "POSIX PTY")
    def test_pty_reopened_without_descriptors_or_reader_threads(self):
        import sys
        descriptors = "/proc/self/fd"
        before = len(os.listdir(descriptors)) if os.path.isdir(descriptors) else None
        for _ in range(10):
            child = terminal.Session(80, 24, [sys.executable, "-I", "-B", "-c", "print('数据')"])
            try:
                child.reader.join(4)
                self.assertIn("数据", child.output(0)["text"])
            finally:
                child.stop()
            self.assertFalse(child.reader.is_alive())
            self.assertIsNotNone(child.proc.poll())
            child.stop()
        if before is not None:
            self.assertLessEqual(len(os.listdir(descriptors)), before)

    def test_failing_terminal_never_skips_later_releases(self):
        pool = RemotePool()
        first, second = pool.space("first", "v"), pool.space("second", "v")
        broken, sibling, other = Mock(), Mock(), Mock()
        broken.stop.side_effect = OSError("termination")
        first.sessions.update(broken=broken, sibling=sibling)
        second.sessions.update(other=other)
        with self.assertRaisesRegex(OSError, "termination"):
            pool.close_all()
        pool.close_all()
        for child in (broken, sibling, other):
            child.stop.assert_called_once()
        self.assertFalse(pool.spaces)
        self.assertTrue(first.shutdown and second.shutdown)

    def test_invalidating_one_version_drains_only_its_sessions_on_error(self):
        pool = RemotePool()
        a, b, c = Mock(), Mock(), Mock()
        a.stop.side_effect = RuntimeError("timeout")
        for name, version, child in [("a", "v", a), ("b", "v", b), ("c", "v2", c)]:
            pool.space(name, version).sessions[name] = child
        with self.assertRaisesRegex(RuntimeError, "timeout"):
            pool.invalidate("v")
        self.assertEqual(list(pool.spaces), [("v2", "c")])
        b.stop.assert_called_once()
        c.stop.assert_not_called()
        pool.close_all()
        c.stop.assert_called_once()
