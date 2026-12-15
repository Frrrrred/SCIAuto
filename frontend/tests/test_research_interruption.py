"""Crash only a dedicated test process, without Python exception cleanup or a live user project."""
import base64
import io
import os
from pathlib import Path
import subprocess
import sys
from unittest import TestCase
from unittest.mock import patch
import zipfile

from frontend.tests import test_paper_revision as papers, test_result_versions as versions
from local_backend import Library
from sciauto.contracts import DomainError


def _child(home, pid, chat, revision, key, boundary):
    import local_result_versions as records
    from tools.check_research_workflow import offline
    sys.addaudithook(offline)
    home = Path(home)
    case = papers.flow.Publication() if boundary == "paper" else versions.Versions()
    case.lib = Library(home/"projects", [])
    case.pid, case.chat, case.revision = pid, chat, revision

    def stop():
        os._exit(73)  # skip context manager exits, SQLite commit and Python finalizers

    if boundary == "paper":
        case.version = key
        editor = papers.Revision()
        editor.case = case
        _, args = editor.prepare([0])
        retain = records.retain_pdf
        def cut(*a):
            retain(*a)
            stop()
        with patch.object(records, "retain_pdf", cut):
            editor.commit(args)
    else:
        plan = case.review(key)
        write = records.edits.write_checked
        def interrupt(fd, before, after):
            if boundary == "backup":
                stop()
            write(fd, before, after)
            if boundary == "first" or after == b"17":
                stop()
        with patch.object(records.edits, "write_checked", interrupt):
            case.apply(plan)
    raise AssertionError("crash point not reached")


class ProcessExit(TestCase):
    def interrupt(self, case, key, boundary):
        root = Path(__file__).resolve().parents[2]
        script = ("import sys; sys.path[:0] = sys.argv[1:4]; "
                  "from frontend.tests.test_research_interruption import _child; _child(*sys.argv[4:])")
        result = subprocess.run([sys.executable, "-I", "-B", "-X", "utf8", "-c", script,
                                 root, root/"frontend", root/"frontend/tests", case.home, case.pid,
                                 case.chat, case.revision, key, boundary], cwd=case.home,
                                capture_output=True, timeout=60)
        self.assertEqual(result.returncode, 73, result.stderr.decode("utf8", "replace")[-900:])
        case.lib = Library(case.home/"projects", [])
        with case.lib.selected(case.pid) as (project, _, _), project.transaction() as db:
            self.assertEqual(db.execute("PRAGMA integrity_check").fetchone()[0], "ok")
            self.assertFalse(db.execute("PRAGMA foreign_key_check").fetchall())

    def test_manual_recovery_before_between_and_after_two_writes(self):
        case = versions.Versions()
        self.addCleanup(case.doCleanups)
        case.setUp()
        key = case.both()["sourceId"]
        total = case.root / "total.txt"
        checkpoint = case.root / ".sciauto/workflows/series.json"
        inputs = case.src.read_bytes(), checkpoint.read_bytes()
        for boundary in ("backup", "first", "both"):
            with self.subTest(boundary=boundary):
                self.interrupt(case, key, boundary)
                pending = case.versions()[0]
                self.assertEqual(pending["status"], "pending")
                self.assertEqual(case.output.read_bytes(), versions.flow.OLD if boundary=="backup" else versions.flow.NEW)
                self.assertEqual(total.read_bytes(), b"17" if boundary=="both" else b"15")
                raw = case.call("backup", versionId=pending["id"])["base64"]
                with zipfile.ZipFile(io.BytesIO(base64.b64decode(raw))) as bundle:
                    self.assertEqual(bundle.read("before/means.csv"), versions.flow.OLD)
                    self.assertEqual(bundle.read("before/total.txt"), b"15")
                with self.assertRaises(DomainError):
                    case.review(key)
                restore = case.review(pending["id"], "restore")
                self.assertTrue(restore["recovery"])
                self.assertEqual(case.apply(restore)["status"], "recovered")
                with self.assertRaises(DomainError):
                    case.apply(restore)
                self.assertEqual((case.output.read_bytes(), total.read_bytes()), (versions.flow.OLD, b"15"))
                self.assertEqual((case.src.read_bytes(), checkpoint.read_bytes()), inputs)

    def test_manuscript_crash_after_pdf_insert_preserves_previous_version(self):
        # Compiler output is a fixture. The draft, archive, commit and restart are real.
        editor = papers.Revision()
        self.addCleanup(editor.doCleanups)
        editor.setUp()
        case = editor.case
        before = case.call("versions")
        self.interrupt(case, case.version, "paper")
        self.assertEqual(case.call("versions"), before)
        self.assertEqual(case.desk()["source"], editor.baseline["source"])
        self.assertEqual(case.desk()["package"], editor.baseline["package"])
        _, args = editor.prepare([0])
        self.assertEqual(editor.commit(args)["rev"], 4)
        self.assertEqual(case.desk()["source"], papers.BODY.replace("2.00", "3"))
        self.assertEqual(editor.protected, (case.src.read_bytes(), case.output.read_bytes(), case.checkpoint.read_bytes()))
