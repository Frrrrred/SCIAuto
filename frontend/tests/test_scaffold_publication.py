"""Desktop scaffold acceptance with synthetic sources and disposable project trees."""
import base64
import io
import os
import subprocess
import sys
from pathlib import Path
import tarfile
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from local_backend import Library
from workbench import file_handles, process_handoff, scaffold_writer
from workbench.scaffold_writer import Writer


class ScaffoldPublicationTests(unittest.TestCase):
    def setUp(self):
        self.temp = Path(self.enterContext(TemporaryDirectory()))
        self.lib = Library(self.temp / "library", [])
        row = self.lib.create("scaffold")
        self.key, self.root = row["id"], Path(row["workdir"])

    def run_scaffold(self, **options):
        return self.lib.lab_resources(self.key, "r16-handoff", {"action": "vibe-scaffold", **options})

    def stage(self, name, raw):
        return self.lib.stage_attachment(self.key, name, base64.b64encode(raw).decode())["attachment"]

    def members(self):
        return {p.relative_to(self.root).as_posix(): p.read_bytes() for p in self.root.rglob("*")
                if p.is_file() and ".sciauto" not in p.relative_to(self.root).parts}

    def archive(self, items):
        buf = io.BytesIO()
        with tarfile.open(fileobj=buf, mode="w:gz") as tar:
            for name, data in items:
                info = tarfile.TarInfo(name)
                info.size = len(data)
                tar.addfile(info, io.BytesIO(data))
        return self.stage("paper.tar.gz", buf.getvalue())

    def test_existing_handwritten_documents_templates_and_repeat_are_byte_stable(self):
        docs = self.root / "docs"
        docs.mkdir(exist_ok=True)
        prefix = b"\xef\xbb\xbfnotes\r\n"
        (self.root / "Process.md").write_bytes(prefix)
        (docs / "HANDOFF.md").write_bytes(b"separate note\n")
        (docs / "ENV.md").write_bytes(b"custom environment\r\n")
        (self.root / "SCIAuto.md").write_bytes(b"legacy rules")
        control = self.root / ".sciauto" / "AGENTS.md"
        control.write_bytes(b"custom rules\r\n")
        source = self.stage("example.tex", b"reference bytes")
        before = self.members()
        result = self.run_scaffold(sourceAttachment=source)
        after = self.members()
        visible_new = {p for p in after.keys() - before.keys()
                       if not any(part.startswith(".sciauto-vibe-") for part in Path(p).parts)}
        self.assertEqual(set(result["created"]), visible_new)
        self.assertEqual(set(result["updated"]), {p for p in before if after[p] != before[p]})
        self.assertIn("docs/ENV.md", result["unchanged"])
        self.assertEqual(result["extractedRefFiles"], ["example.tex"])
        self.assertEqual((self.root / "ref-papers/example/example.tex").read_bytes(), b"reference bytes")
        progress = (self.root / "Process.md").read_bytes()
        self.assertTrue(progress.startswith(prefix))
        self.assertNotIn(b"\n", progress.replace(b"\r\n", b""))
        self.assertTrue((docs / "HANDOFF.md").read_bytes().startswith(b"separate note\n"))
        self.assertEqual((docs / "ENV.md").read_bytes(), b"custom environment\r\n")
        self.assertEqual((self.root / "SCIAuto.md").read_bytes(), b"legacy rules")
        self.assertEqual(control.read_bytes(), b"custom rules\r\n")
        with (docs / "HANDOFF.md").open("ab") as output:
            output.write(b"manual trailing note\n")
        before = self.members()
        times = {p: (self.root / p).stat().st_mtime_ns for p in before}
        repeated = self.run_scaffold(sourceAttachment=source)
        self.assertTrue(repeated["ok"])
        self.assertEqual(repeated["created"], [])
        self.assertEqual(repeated["updated"], [])
        self.assertCountEqual(repeated["unchanged"], result["created"] + result["updated"] + result["unchanged"])
        self.assertEqual(before, self.members())
        self.assertEqual(times, {p: (self.root / p).stat().st_mtime_ns for p in before})
        bib = self.stage("references.bib", b"bibliography")
        self.assertEqual(self.run_scaffold(sourceAttachment=bib)["extractedRefFiles"], ["references.bib"])

    def test_entire_archive_is_checked_before_any_publication(self):
        source = self.archive([("main.tex", b"first"), ("tables/second.tex", b"second")])
        old = self.root / "ref-papers/paper/tables/second.tex"
        old.parent.mkdir(parents=True, exist_ok=True)
        old.write_bytes(b"handwritten")
        before = self.members()
        with self.assertRaises(FileExistsError):
            self.run_scaffold(sourceAttachment=source)
        self.assertEqual(before, self.members())
        self.assertFalse((self.root / ".sciauto/AGENTS.md").exists())
        old.write_bytes(b"second")
        self.assertEqual(self.run_scaffold(sourceAttachment=source)["extractedRefFiles"],
                         ["main.tex", "tables/second.tex"])
        self.assertEqual((self.root / "ref-papers/paper/main.tex").read_bytes(), b"first")

    def test_only_selected_sources_and_known_parent_types_are_accepted(self):
        sample = self.temp / "example.tex"
        sample.write_bytes(b"outside sample")
        with self.assertRaises(PermissionError):
            self.run_scaffold(arxivSourcePath=str(sample))
        source = self.stage("example.tex", b"inside")
        foreign = self.lib.create("other")["id"]
        with self.assertRaises(PermissionError):
            self.lib.lab_resources(foreign, "r16-handoff", {"action":"vibe-scaffold","sourceAttachment":source})
        with self.assertRaises(PermissionError):
            self.run_scaffold(sourceAttachment={**source, "sha256": "0"*64})
        (self.root / "docs").write_bytes(b"existing ordinary file")
        before = self.members()
        with self.assertRaises((ValueError, OSError)):
            self.run_scaffold(sourceAttachment=source)
        self.assertEqual(before, self.members())
        self.assertEqual(sample.read_bytes(), b"outside sample")

    def test_conflicting_handoff_marker_and_redirected_parent_fail_before_writes(self):
        docs = self.root / "docs"
        docs.mkdir()
        handoff = docs / "HANDOFF.md"
        handoff.write_text(process_handoff.BEGIN, encoding="utf-8")
        before = self.members()
        with self.assertRaises(ValueError):
            self.run_scaffold()
        self.assertEqual(before, self.members())
        handoff.unlink()
        docs.rmdir()
        outside = self.temp / "outside"
        outside.mkdir()
        sentinel = outside / "ENV.md"
        sentinel.write_bytes(b"outside notes")
        try:
            docs.symlink_to(outside, target_is_directory=True)
        except OSError:
            return
        with self.assertRaises(OSError):
            self.run_scaffold()
        self.assertFalse((self.root / "AGENTS.md").exists())
        self.assertEqual({p.name: p.read_bytes() for p in outside.iterdir()}, {"ENV.md": b"outside notes"})

    def test_interrupted_commit_preserves_independent_version_and_can_resume(self):
        source = self.archive([("main.tex", b"sample"), ("figures/info.bib", b"bibliography")])
        put = Writer.put
        def interrupt(writer, prefix, name, data, model=None):
            if name == "main.tex":
                (self.root / "docs/ENV.md").write_bytes(b"independent revision")
                raise OSError("injected write interruption")
            return put(writer, prefix, name, data, model)
        with patch.object(Writer, "put", interrupt), self.assertRaises(OSError):
            self.run_scaffold(sourceAttachment=source)
        self.assertEqual((self.root / "docs/ENV.md").read_bytes(), b"independent revision")
        self.assertFalse((self.root / "ref-papers/paper/main.tex").exists())
        self.assertFalse(list(self.root.rglob("*.part")))
        self.assertTrue(self.run_scaffold(sourceAttachment=source)["ok"])
        self.assertEqual((self.root / "docs/ENV.md").read_bytes(), b"independent revision")
        self.assertEqual((self.root / "ref-papers/paper/figures/info.bib").read_bytes(), b"bibliography")

    def test_short_write_restores_only_the_pinned_original_and_retry_completes(self):
        handoff = self.root / "Process.md"
        original = b"\xef\xbb\xbfmanual note\r\n"
        handoff.write_bytes(original)
        put = Writer.put
        def short(writer, prefix, name, data, model=None):
            if name != "candidate":
                return put(writer, prefix, name, data, model)
            if os.name == "nt":
                write = file_handles.write_bytes
                def fail(fd, content):
                    write(fd, content[:40])
                    raise OSError("injected short write")
                with patch.object(file_handles, "write_bytes", fail):
                    return put(writer, prefix, name, data, model)
            run = subprocess.run
            def truncate(*args, **kwargs):
                kwargs["input"] = kwargs["input"][:-1]
                return run(*args, **kwargs)
            with patch.object(scaffold_writer.subprocess, "run", truncate):
                return put(writer, prefix, name, data, model)
        with patch.object(Writer, "put", short), self.assertRaises(OSError):
            self.run_scaffold()
        self.assertEqual(handoff.read_bytes(), original)
        self.assertTrue(self.run_scaffold()["ok"])
        self.assertTrue(handoff.read_bytes().startswith(original))
        self.assertEqual(handoff.read_bytes().count(process_handoff.BEGIN.encode()), 1)

    def test_template_policy_and_internal_name_conflicts_precede_publication(self):
        for topic in ("\x00", "x"*65537):
            with self.subTest(length=len(topic)), self.assertRaises(ValueError):
                self.run_scaffold(topic=topic)
        buf = io.BytesIO()
        with tarfile.open(fileobj=buf, mode="w:gz") as tar:
            info = tarfile.TarInfo("main.tex")
            info.size = 1
            tar.addfile(info, io.BytesIO(b"x"))
        attachment = self.stage("README.md.tar.gz", buf.getvalue())
        before = self.members()
        with self.assertRaises(ValueError):
            self.run_scaffold(sourceAttachment=attachment)
        self.assertEqual(self.members(), before)
        self.assertFalse((self.root / "ref-papers").exists())
        self.assertFalse((self.root / "AGENTS.md").exists())
        self.assertFalse((self.root / ".sciauto/AGENTS.md").exists())

    def test_protected_handoff_is_refused_before_templates_or_imports(self):
        from workbench import manuscript_io
        path = self.root / "Process.md"
        path.write_bytes(b"review in progress")
        before = self.members()
        with patch.object(manuscript_io.hooks, "_list_blind_locks_readonly", return_value=["Process.md"]):
            with self.assertRaises(PermissionError):
                self.run_scaffold()
        self.assertEqual(before, self.members())

    def test_replaced_parent_during_publication_leaves_other_content_intact(self):
        docs = self.root / "docs"
        docs.mkdir()
        (docs / "memo").write_bytes(b"original")
        moved = self.temp / "moved"
        put = Writer.put
        def change(writer, prefix, name, data, model=None):
            if name == "ENV.md":
                try:
                    docs.rename(moved)
                except PermissionError:
                    raise OSError("directory is pinned")
                docs.mkdir()
                (docs / "memo").write_bytes(b"second")
            return put(writer, prefix, name, data, model)
        with patch.object(Writer, "put", change), self.assertRaises((OSError, RuntimeError)):
            self.run_scaffold()
        if moved.exists():
            self.assertEqual({p.name: p.read_bytes() for p in moved.iterdir()}, {"memo": b"original"})
            self.assertEqual((docs / "memo").read_bytes(), b"second")
        else:
            self.assertEqual({p.name: p.read_bytes() for p in docs.iterdir()}, {"memo": b"original"})

    def test_control_receipt_destination_is_preflighted_with_existing_rules(self):
        control = self.root / ".sciauto"
        (control / "AGENTS.md").write_bytes(b"research rules")
        (self.root / "Process.md").write_bytes(b"manual handoff")
        preflight = Writer.preflight
        def reject_control(writer, prefix, model=None):
            if prefix == ".sciauto":
                raise PermissionError("receipt storage is unavailable")
            return preflight(writer, prefix, model)
        before = self.members()
        with patch.object(Writer, "preflight", reject_control), self.assertRaises(PermissionError):
            self.run_scaffold()
        self.assertEqual(before, self.members())
        self.assertFalse((self.root / "docs").exists())
        self.assertEqual((control / "AGENTS.md").read_bytes(), b"research rules")

    def crash_worker(self, project, checkpoint):
        cmd = [sys.executable, "-B", "-c",
               "from frontend.tests.test_scaffold_publication import crash_at; import sys; crash_at(*sys.argv[1:])",
               str(self.lib.root), project, checkpoint]
        worker = subprocess.run(cmd, cwd=Path(__file__).resolve().parents[2], capture_output=True, timeout=50)
        self.assertEqual(worker.returncode, 73, worker.stderr.decode(errors="replace"))

    def test_restarts_after_each_real_process_exit(self):
        from hashlib import sha256
        for checkpoint in ("prepared", "claimed", "published"):
            with self.subTest(checkpoint=checkpoint):
                row = self.lib.create("handoff-" + checkpoint)
                root = Path(row["workdir"])
                doc = root / "Process.md"
                raw = b"review note\r\n"
                doc.write_bytes(raw)
                self.crash_worker(row["id"], checkpoint)
                self.assertEqual(doc.exists(), checkpoint != "claimed")
                if checkpoint == "prepared":
                    self.assertEqual(doc.read_bytes(), raw)
                result = self.lib.lab_resources(row["id"], "r16-handoff", {"action":"vibe-scaffold"})
                self.assertTrue(result["ok"])
                self.assertEqual(doc.read_bytes().count(process_handoff.BEGIN.encode()), 1)
                self.assertTrue(doc.read_bytes().startswith(raw))
                saved, = result["recoveryPaths"]
                self.assertEqual((root / saved).read_bytes(), raw)
                before = (sha256(doc.read_bytes()).hexdigest(), doc.stat().st_mtime_ns)
                repeated = self.lib.lab_resources(row["id"], "r16-handoff", {"action":"vibe-scaffold"})
                self.assertEqual(repeated["recoveryPaths"], [saved])
                self.assertEqual(before, (sha256(doc.read_bytes()).hexdigest(), doc.stat().st_mtime_ns))

    def test_revoked_lease_stops_the_next_publication(self):
        put = Writer.put
        revoked = False
        def revoke(writer, prefix, name, data, model=None):
            nonlocal revoked
            if not revoked:
                with self.lib.selected(self.key) as (project, lease, _), project.transaction(write=True) as db:
                    db.execute("UPDATE grants SET generation=generation+1 WHERE sid=?", (lease.sid,))
                revoked = True
            return put(writer, prefix, name, data, model)
        with patch.object(Writer, "put", revoke), self.assertRaises(PermissionError):
            self.run_scaffold()
        self.assertTrue(revoked)
        self.assertFalse((self.root / "AGENTS.md").exists())
        self.assertFalse((self.root / ".sciauto/AGENTS.md").exists())

    def test_recovery_does_not_reuse_a_revoked_generation(self):
        doc = self.root / "Process.md"
        doc.write_bytes(b"research notes")
        self.crash_worker(self.key, "claimed")
        with self.lib.selected(self.key) as (project, lease, _), project.transaction(write=True) as db:
            db.execute("UPDATE grants SET generation=generation+1 WHERE sid=?", (lease.sid,))
        txn, = self.root.glob(".sciauto-vibe-process-*")
        with self.assertRaisesRegex(RuntimeError, txn.name):
            self.run_scaffold()
        self.assertFalse(doc.exists())
        self.assertEqual((txn / "original").read_bytes(), b"research notes")

    def test_missing_registered_journal_or_untrusted_completion_preserves_original(self):
        doc = self.root / "Process.md"
        doc.write_bytes(b"original report")
        self.crash_worker(self.key, "claimed")
        txn, = self.root.glob(".sciauto-vibe-process-*")
        # A missing registered journal cannot be interpreted as a new, empty handoff.
        moved = self.temp / "archived-journal"
        txn.rename(moved)
        with self.assertRaisesRegex(RuntimeError, txn.name):
            self.run_scaffold()
        self.assertFalse(doc.exists())
        self.assertEqual((moved / "original").read_bytes(), b"original report")
        moved.rename(txn)
        marker = txn / "complete"
        marker.write_text("0"*64, encoding="ascii")
        with self.assertRaisesRegex(RuntimeError, txn.name):
            self.run_scaffold()
        self.assertFalse(doc.exists())
        marker.unlink()
        self.assertTrue(self.run_scaffold()["ok"])
        self.assertTrue(doc.read_bytes().startswith(b"original report"))

    @unittest.skipIf(os.name == "nt", "Linux mode preservation")
    def test_incompatible_original_mode_is_refused_before_first_directory(self):
        doc = self.root / "Process.md"
        doc.write_bytes(b"manual")
        doc.chmod(0o4600)
        with self.assertRaises(OSError):
            self.run_scaffold()
        self.assertEqual(doc.read_bytes(), b"manual")
        self.assertFalse((self.root / "docs").exists())
        self.assertFalse((self.root / "AGENTS.md").exists())

    def test_new_revision_is_preserved_at_claimed_name_and_reported(self):
        doc = self.root / "Process.md"
        doc.write_bytes(b"author note")
        move = Writer.move
        def another_writer(writer, prefix, name, dest, target, expected):
            if name == "candidate" and target == doc.name:
                with doc.open("xb") as stream:
                    stream.write(b"new revision")
            return move(writer, prefix, name, dest, target, expected)
        with patch.object(Writer, "move", another_writer), self.assertRaises(RuntimeError) as caught:
            self.run_scaffold()
        self.assertEqual(doc.read_bytes(), b"new revision")
        backups = list(self.root.glob(".sciauto-vibe-process-*/original"))
        self.assertEqual(len(backups), 1)
        self.assertEqual(backups[0].read_bytes(), b"author note")
        self.assertIn(backups[0].parent.name, str(caught.exception))
        with self.assertRaises(RuntimeError):
            self.run_scaffold()
        self.assertEqual(doc.read_bytes(), b"new revision")

    def test_relocated_original_is_preserved(self):
        doc = self.root / "Process.md"
        doc.write_bytes(b"author note")
        archive = self.temp / "archived-note.md"
        move = Writer.move
        def file_away(writer, prefix, name, dest, target, expected):
            if name == doc.name:
                doc.rename(archive)
                doc.write_bytes(b"replacement note")
            return move(writer, prefix, name, dest, target, expected)
        with patch.object(Writer, "move", file_away), self.assertRaises((RuntimeError, OSError)):
            self.run_scaffold()
        self.assertEqual(doc.read_bytes(), b"replacement note")
        self.assertEqual(archive.read_bytes(), b"author note")

    @unittest.skipIf(os.name == "nt", "Linux kernel confinement")
    def test_missing_isolation_fails_before_writes(self):
        before = self.members()
        def unsupported(writer, request, data=b""):
            self.assertEqual(request["op"], "ready")
            raise OSError("kernel unavailable")
        with patch.object(Writer, "_linux", unsupported), self.assertRaises(OSError):
            self.run_scaffold()
        self.assertEqual(before, self.members())
        self.assertFalse((self.root / "docs").exists())


def crash_at(library_root, project, checkpoint):
    real = Writer.move
    def stop(writer, prefix, name, dest, target, expected):
        if name == "Process.md" and checkpoint == "prepared":
            os._exit(73)
        result = real(writer, prefix, name, dest, target, expected)
        if (name, target, checkpoint) in (("Process.md", "original", "claimed"),
                                           ("candidate", "Process.md", "published")):
            os._exit(73)
        return result
    with patch.object(Writer, "move", stop):
        Library(Path(library_root), []).lab_resources(project, "r16-handoff", {"action":"vibe-scaffold"})
