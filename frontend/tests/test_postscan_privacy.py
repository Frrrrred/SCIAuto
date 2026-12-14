"""Offline regressions for connector storage, project exports and archive budgets."""
from contextlib import closing
import io
import json
import sqlite3
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import patch
from zipfile import ZipFile

from local_backend import Library
from release import report_privacy
from workbench import research_contracts as contracts


def archive(entries):
    buf = io.BytesIO()
    with ZipFile(buf, "w") as z:
        for name, value in entries:
            z.writestr(name, value)
    return buf.getvalue()


class Privacy(TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(TemporaryDirectory()))

    def test_connector_replacement(self):
        lib = Library(self.root, [])
        key = lib.create("fixture")["id"]
        marker = "offline-synthetic-connector-value"
        cfg = {"type":"http","url":"https://example.invalid/mcp"}
        valid = cfg | {"headers":{"Authorization":"Bearer ${SCIAUTO_MCP_TEST}"}}
        for scope in (None, key):
            for bad in (cfg | {"headers":{"Authorization":marker}},
                        cfg | {"url":cfg["url"]+"?token="+marker},
                        cfg | {"url":"https://reader@example.invalid/"},
                        {"type":"stdio","command":"fixture","env":{"KEY":marker}}):
                with self.assertRaises(ValueError):
                    lib.put_connector(scope,None,{"name":"fixture","config":bad})
            item = lib.put_connector(scope,None,{"name":"fixture","config":valid})
            with lib.profile_scope(scope) as (project, lease):
                path = project.db
                with project.transaction(write=True) as db:
                    db.execute("UPDATE mcp_connectors SET config=?",(json.dumps(cfg | {"headers":{"Authorization":marker}}),))
            reopened = Library(self.root,[])
            hidden = reopened.connectors(scope)["items"][0]
            self.assertTrue(hidden["migrationRequired"])
            self.assertNotIn(marker,json.dumps(hidden))
            reopened.put_connector(scope,item["version"],{"name":"fixture","config":valid})
            self.assertEqual(reopened.connectors(scope)["items"][0]["config"],valid)
            dest = self.root / ("project.bak" if scope else "personal.bak")
            with closing(sqlite3.connect(path)) as src, closing(sqlite3.connect(dest)) as backup:
                src.backup(backup)
            for p in [dest,*path.parent.glob(path.name+"*")]:
                self.assertNotIn(marker.encode(),p.read_bytes())

    def test_pending_cleanup_after_last_delete_and_reader_listing(self):
        import local_connectors
        from workbench.project import Busy
        from workbench.tests.lease_fixtures import lease_fixture, grant_fixture
        lib = Library(self.root,[])
        key = lib.create("project")["id"]
        cfg = {"type":"http","url":"https://example.invalid"}
        item = lib.put_connector(key,None,{"name":"archive","config":cfg})
        marker = "synthetic-legacy-privacy-test"
        with lib.profile_scope(key) as (project,owner):
            sid = "S-1-5-21-9001-9002-9003-9004"
            grant_fixture(project,owner,sid,"reader")
            reader = lease_fixture(project,sid)
            with project.transaction(write=True) as db:
                db.execute("UPDATE mcp_connectors SET config=?",(json.dumps(cfg|{"headers":{"Authorization":marker}}),))
            self.assertNotIn(marker,json.dumps(local_connectors.listing(project,reader)))
            with self.assertRaises(PermissionError):
                local_connectors.remove(project,reader,item["version"],item["name"])
            with patch.object(local_connectors,"compact",side_effect=Busy("fixture busy")):
                self.assertTrue(lib.drop_connector(key,item["version"],item["name"])["cleanupPending"])
            self.assertTrue(lib.connectors(key)["cleanupPending"])
            with project.transaction() as db,self.assertRaises(Busy):
                local_connectors.backup_ready(db)
            reopened = Library(self.root,[])
            for _ in range(2):
                self.assertFalse(reopened.cleanup_connectors(key)["cleanupPending"])
            with project.transaction() as db:
                local_connectors.backup_ready(db)
            self.assertEqual(reopened.connectors(key)["items"],[])
            for p in project.db.parent.glob(project.db.name+"*"):
                self.assertNotIn(marker.encode(),p.read_bytes())

    def test_manifest_budget_before_json_parsing(self):
        from workbench.archive_budget import ArchiveBudget
        path = self.root/"manifest.zip"
        path.write_bytes(archive([("manifest.json",b" "*48)]))
        with patch("workbench.archive_budget.ArchiveBudget",return_value=ArchiveBudget(manifest=32)):
            result = contracts.verify_evidence_bundle(path)
        self.assertFalse(result["ok"])
        self.assertIn("清单超限",result["error"])

    def test_snapshot_exclusions_and_required_original(self):
        for name in (".env",".env.example","key.pem","notes.md"):
            (self.root/name).write_text("fixture")
        result = contracts.export_evidence_bundle(self.root)
        with ZipFile(self.root/result["path"]) as z:
            self.assertEqual(set(z.namelist()),{"workspace/.env.example","workspace/notes.md","manifest.json"})
            self.assertTrue({".env","key.pem"} <= {i["path"] for i in json.loads(z.read("manifest.json"))["omitted"]})
        with self.assertRaises(ValueError):
            contracts.export_evidence_bundle(self.root,run_record={"required":[{"path":".env","sha":"0"*64}]})

    def test_changed_member_preserves_destination(self):
        (self.root/"notes.md").write_text("original")
        out = self.root/"out.zip"
        out.write_bytes(b"previous")
        from workbench import member_io
        with patch.object(member_io,"open_file",side_effect=PermissionError("fixture changed")):
            with self.assertRaises(PermissionError):
                contracts.export_evidence_bundle(self.root,"out.zip")
        self.assertEqual(out.read_bytes(),b"previous")
        self.assertFalse(list(self.root.glob("*.partial")))

    def test_held_parent_and_leaf_during_snapshot(self):
        folder = self.root/"paper"
        folder.mkdir()
        leaf = folder/"notes.md"
        leaf.write_text("original")
        dest = self.root/"previous.zip"
        dest.write_bytes(b"prior")
        for source in (leaf,folder):
            with self.subTest(source=source):
                moved = source.with_suffix(".moved")
                def change(rel):
                    if rel == "paper/notes.md":
                        source.rename(moved)
                        if source == folder:
                            folder.mkdir()
                        leaf.write_text("replacement")
                    return None
                try:
                    with self.assertRaises((PermissionError,OSError)):
                        contracts.export_evidence_bundle(self.root,"previous.zip",read_staged=change)
                    self.assertEqual(dest.read_bytes(),b"prior")
                finally:
                    if moved.exists():
                        leaf.unlink(missing_ok=True)
                        if source == folder:
                            folder.rmdir()
                        moved.rename(source)
                self.assertEqual(leaf.read_text(),"original")

    def test_shared_archive_limits(self):
        from workbench.archive_budget import ArchiveBudget
        inner = archive([("a",b"123"),("b",b"45")])
        data = archive([("inner.zip",inner)])
        def check(**limits):
            report_privacy.check_stream(io.BytesIO(data),budget=ArchiveBudget(**limits))
        check(members=3,expanded=len(inner)+5,depth=2)
        for limits in (dict(members=2),dict(expanded=len(inner)+4),dict(depth=1)):
            with self.subTest(limits=limits), self.assertRaises(ValueError):
                check(**limits)
