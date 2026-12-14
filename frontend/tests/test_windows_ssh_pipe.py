"""Standalone Windows SSH transport, using only test-owned Python processes."""
from contextlib import ExitStack
import os
import sys
from tempfile import TemporaryDirectory
from time import monotonic, sleep
from unittest import TestCase, skipUnless
from unittest.mock import patch
from uuid import uuid4

import local_terminal as terminal


# Acknowledge each write. Split a UTF-8 character across the first handshake
# so the reader cannot mistake a pipe chunk for a complete string or JSON line.
_PEER = r"""
import os, subprocess, sys
assert sys.argv[1:] == ["-tt"]
assert os.environ["TERM"] == "xterm-256color"
assert not ({"NODE_OPTIONS", "NODE_PATH"} & set(os.environ))
marker = "\u8fdc".encode("utf-8")
os.write(2, b"ready>" + marker[:1])
first = sys.stdin.buffer.readline()
os.write(1, marker[1:] + first.rstrip(b"\n") + b">")
second = sys.stdin.buffer.readline()
child = subprocess.Popen([sys.executable, "-IB", "-c", "import time; time.sleep(15)"])
os.write(1, second.rstrip(b"\n") + b"done>")
child.wait()
"""


@skipUnless(os.name == "nt", "Windows Job objects and standalone SSH pipes")
class StandaloneSshPipe(TestCase):
    def setUp(self):
        empty = self.enterContext(TemporaryDirectory())
        self.enterContext(patch.dict(os.environ, SCIAUTO_PTY_RESOURCES=empty))

    def wait_for_output(self, session, cursor, suffix):
        deadline = monotonic() + 6
        while monotonic() < deadline:
            result = session.output(cursor)
            if result["text"].endswith(suffix):
                return result
            if result["closed"]:
                self.fail(f"Fixture exited before {suffix!r}: {result!r}")
            sleep(0.02)
        self.fail(f"Timed out waiting for {suffix!r}: {session.output(cursor)!r}")

    def test_interactive_utf8_stream_and_job_tree_cleanup_without_node_pty(self):
        import _winapi

        env = dict(os.environ, NODE_OPTIONS="fixture", NODE_PATH="fixture")
        program = [sys.executable, "-IBu", "-c", _PEER, "-tt"]
        pool = terminal.Terminals()
        self.addCleanup(pool.close_all)
        key = pool.create(uuid4().hex, 80, 24, factory=lambda cols, rows:
                          terminal.Session(cols, rows, program, environment=env))["session"]
        session = pool.sessions[key]
        connection = pool.attach(key)["connection"]
        prompt = self.wait_for_output(session, 0, "ready>")
        self.assertEqual(prompt["text"], "ready>")
        self.assertEqual(pool.resize(connection, 100, 32), {"cols": 100, "rows": 32})
        for _ in range(2):
            self.assertEqual(pool.write(connection, 1, "程验收🧪\n"), {"sequence": 1})
        first = self.wait_for_output(session, prompt["cursor"], ">")
        self.assertEqual(first["text"], "远程验收🧪>")
        pool.write(connection, 2, "second\n")
        second = self.wait_for_output(session, first["cursor"], "done>")
        self.assertEqual(second["text"], "seconddone>")
        self.assertFalse(second["closed"])
        with ExitStack() as stack:
            handles = terminal.jobs.member_handles(session.job, stack)
            self.assertGreaterEqual(len(handles), 2)
            self.assertEqual(pool.close(key), {"closed": True})
            for handle in handles:
                self.assertEqual(_winapi.WaitForSingleObject(handle, 0), _winapi.WAIT_OBJECT_0)
        self.assertFalse(session.reader.is_alive())
        self.assertTrue(session.proc.stdin.closed and session.proc.stdout.closed)
        self.assertTrue(session.output(second["cursor"])["closed"])
        with self.assertRaises(KeyError):
            pool.read(connection, 0)
        session.stop()  # Idempotent after the tab has already reaped the process.

    def test_missing_helper_never_starts_a_local_shell_or_noninteractive_client(self):
        with patch.object(terminal.subprocess, "Popen", side_effect=AssertionError("unexpected process")) as launch:
            for program in (None, [], ["cmd.exe", "/d"], ["ssh", "-T"], ["ssh", "host-tt"]):
                with self.subTest(program=program), self.assertRaises(FileNotFoundError):
                    terminal.Session(80, 24, program)
            launch.assert_not_called()
