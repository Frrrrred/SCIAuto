"""Reflect adoption, history and send-time validation in disposable local projects."""
from contextlib import closing
import subprocess
import sys
from pathlib import Path
import sqlite3
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import patch
from uuid import UUID

import local_memory
from workbench import knowledge_history as history, memory_policy
from workbench.memory_fabric import MemoryFabric
from workbench.project import AccessDenied, Busy, Project


def source(row):
    return {k: row[k] for k in ("filename", "version", "title")}


class KnowledgeHistory(TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(TemporaryDirectory())) / "synthetic"
        self.project = self.enterContext(Project.create(self.root))
        self.lease = self.project.enter()
        self.fields = dict(title="Analysis rules", body="Report units", description="", type="reference")
        self.note = local_memory.save(self.project, self.lease, None, None, self.fields)

    def write(self, function, *args, **kwargs):
        with self.project.transaction(write=True) as db:
            self.project.authorize(db, self.lease, "write")
            return function(db, *args, **kwargs)

    def adopt(self, previous=None, **changes):
        settings = dict(filename=None, version=None, title="Summary", body="Check units",
                        sources=[source(self.note)], query="How do I report the analysis?")
        if previous:
            settings.update(filename=previous["filename"], version=previous["version"])
        return self.write(history.adopt, **(settings | changes))

    def test_no_schema_on_read_and_failed_adoption_rolls_back(self):
        with self.project.transaction() as db:
            tables = list(db.execute("SELECT name FROM sqlite_master ORDER BY name"))
            self.assertEqual(history.listing(db), [])
            self.assertIsNone(memory_policy.current(db, "0" * 32))
        with self.assertRaisesRegex(RuntimeError, "after writing"):
            with self.project.transaction(write=True) as db:
                history.adopt(db, filename=None, version=None, title="A", body="B",
                              query="C", sources=[source(self.note)])
                raise RuntimeError("after writing")
        with self.project.transaction() as db:
            self.assertEqual(list(db.execute("SELECT name FROM sqlite_master ORDER BY name")), tables)
            self.assertEqual(history.listing(db), [])

    def test_append_only_versions_concurrency_and_reopening(self):
        first = self.adopt()
        key = first["filename"]
        self.assertRegex(key, r"^[0-9a-f]{32}$")
        second = self.adopt(first, body="Always report units")
        with self.assertRaises(Busy):
            self.adopt(first, body="Stale edit")
        with self.assertRaises(Busy):
            self.write(history.archive, key, first["version"])
        archived = self.write(history.archive, key, second["version"])
        self.assertEqual(archived["status"], "archived")
        with self.project.transaction() as db:
            self.assertIsNone(memory_policy.current(db, key))
            self.assertEqual(history.listing(db), [archived])
        with self.assertRaises((Busy, ValueError)):
            self.write(history.restore, key, archived["version"], archived["version"])
        restored = self.write(history.restore, key, archived["version"], first["version"])
        self.assertEqual((restored["status"], restored["body"]), ("current", first["body"]))
        with closing(sqlite3.connect(self.project.db.as_uri() + "?mode=ro", uri=True)) as db:
            rows = history.history(db, key)
            self.assertEqual(history.active(db), [restored])
        self.assertEqual(rows, [restored, archived, second, first])
        self.assertEqual([r["revision"] for r in rows], [4, 3, 2, 1])
        self.assertEqual(len({r["version"] for r in rows}), 4)
        reopened = subprocess.run(
            [sys.executable, "-B", "-c",
             "import sqlite3,sys; from workbench.knowledge_history import active; "
             "db=sqlite3.connect(sys.argv[1],uri=True); print(active(db)[0]['version'])",
             self.project.db.as_uri() + "?mode=ro"],
            cwd=Path(__file__).resolve().parents[2], timeout=15, capture_output=True, text=True, check=True)
        self.assertEqual(reopened.stdout.strip(), restored["version"])
        with self.assertRaises((Busy, ValueError)):
            self.write(history.restore, key, restored["version"], archived["version"])

    def test_visible_versions_and_consent_do_not_follow_revisions(self):
        first = self.adopt()
        key, version = first["filename"], first["version"]
        rows = local_memory.listing(self.project, self.lease)["entries"]
        entry, = [r for r in rows if r.get("sourceKind") == "synthesis"]
        self.assertEqual(source(entry), source(first))
        versions = local_memory.listing(self.project, self.lease, versions_for={key})["entries"]
        self.assertEqual(versions, [{"filename": key, "version": version}])
        with self.project.transaction() as db:
            def versions_only(operation, table, column, *_):
                if operation == sqlite3.SQLITE_READ and table == "memory_synthesis" and column in ("body", "query"):
                    return sqlite3.SQLITE_DENY
                return sqlite3.SQLITE_OK
            db.set_authorizer(versions_only)
            result = local_memory.listing(self.project, self.lease, versions_for={key}, db=db)
            self.assertEqual(result["entries"], versions)
        policy = self.write(memory_policy.change, self.lease, key, version, 0, True)
        claim = memory_policy.claim(entry, policy["notes"][key], policy["project"])
        with self.project.transaction() as db:
            self.assertIn(first["body"], memory_policy.context(db, self.lease, [claim]))
        second = self.adopt(first, body="Different conclusions")
        with self.project.transaction() as db:
            with self.assertRaises(AccessDenied):
                memory_policy.context(db, self.lease, [claim])
            self.assertFalse(memory_policy.valid(policy, dict(claim, version=second["version"])))
            self.assertIn(second["body"], memory_policy.context(db, self.lease, [dict(second, mode="explicit")]))

    def test_stale_source_cannot_be_used_for_send_or_restore(self):
        first = self.adopt()
        key = first["filename"]
        updated = local_memory.save(self.project, self.lease, self.note["filename"], self.note["version"],
                                    dict(self.fields, body="New rules"))
        with self.assertRaises(Busy):
            self.adopt()
        with self.project.transaction() as db:
            self.assertEqual(history.listing(db)[0]["status"], "stale")
            self.assertIsNone(memory_policy.current(db, key))
            with self.assertRaises(AccessDenied):
                memory_policy.context(db, self.lease, [dict(first, mode="explicit")])
        current = self.adopt(first, sources=[source(updated)])
        with self.assertRaises(Busy):
            self.write(history.restore, key, current["version"], first["version"])
        local_memory.remove(self.project, self.lease, updated["filename"], updated["version"])
        self.assertEqual(local_memory.listing(self.project, self.lease)["entries"], [])
        self.assertEqual(self.write(history.archive, key, current["version"])["status"], "archived")

    def test_no_recursive_sources_or_filename_collisions(self):
        first = self.adopt()
        bad_sources = [[], [source(first)], [source(self.note)] * 2, [dict(source(self.note), title="Fake")],
                       [dict(source(self.note), body="extra")], [None], [source(self.note)] * 33]
        for refs in bad_sources:
            with self.assertRaises((ValueError, Busy)):
                self.adopt(sources=refs)
        with patch("workbench.knowledge_history.uuid4", return_value=UUID(hex=self.note["filename"])):
            with self.assertRaises(Busy):
                self.adopt()
        with patch("local_memory.uuid4", return_value=UUID(hex=first["filename"])):
            with self.assertRaises(Busy):
                local_memory.save(self.project, self.lease, None, None, self.fields)
        with self.assertRaises(Busy):
            local_memory.remove(self.project, self.lease, first["filename"], first["version"])
        with self.assertRaises(Busy):
            local_memory.save(self.project, self.lease, first["filename"], first["version"], self.fields)

    def test_input_bounds_and_incomplete_version_are_rejected(self):
        for kwargs in [dict(title=""), dict(body="\x00"), dict(query=" "), dict(title="🙂" * 121),
                       dict(body="X" * 8001), dict(query="Y" * 513), dict(filename="a" * 32), dict(version="b" * 32)]:
            with self.assertRaises(ValueError):
                self.adopt(**kwargs)
        card = self.adopt(title="🙂" * 120, body="A" * 8000, query="测" * 512)
        self.assertEqual(len(card["title"]), 120)

    def test_fabric_drift_is_detected_without_mutating_or_trusting_cached_approval(self):
        data = self.root / "summary.txt"
        data.write_bytes(b"Observed = 5\n")
        fabric = MemoryFabric(self.root)
        approved = fabric.propose_memory(title="Measured", body="Observed 5", claim_type="verified_observation",
                                         provenance={"file_line": "summary.txt:L1"}, created_by="user", auto_approve=True)
        note = local_memory.record(memory_policy.fabric_row(approved))
        self.assertTrue(history.fabric_current(self.root, approved, {}))
        self.assertFalse(history.fabric_current(self.root, dict(approved, review_state="proposed"), {}))
        self.assertFalse(history.fabric_current(self.root, dict(approved, needsClassification=True), {}))
        both = [source(self.note), source(note)]
        card = self.adopt(sources=both)
        data.write_bytes(b"Observed = 9\n")
        self.assertFalse(history.fabric_current(self.root, approved, {}))
        with self.project.transaction() as db:
            self.assertEqual(history.history(db, card["filename"])[0]["status"], "stale")
            self.assertIsNone(memory_policy.current(db, card["filename"]))
        self.assertEqual(fabric.get_entry(approved["id"])["review_state"], "approved")
        rows = local_memory.listing(self.project, self.lease, approved_fabric_entries=[approved])["entries"]
        self.assertFalse([r for r in rows if r.get("sourceKind") == "synthesis"])
        with self.assertRaises(Busy):
            self.adopt(sources=both)
