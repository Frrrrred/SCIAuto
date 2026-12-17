"""Installation and upgrade checks use disposable personal folders, never the host profile."""
from contextlib import closing
from pathlib import Path
import sqlite3
import stat
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import patch

from frontend import local_lab_r16
from local_backend import Library
from local_storage_check import preflight
from workbench import process_monitor


class StoragePreflight(TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(TemporaryDirectory())).resolve()
        self.lib = Library(self.root, [])
        self.db = self.lib.personal_path / ".sciauto" / "project.sqlite3"

    def existing(self, sql=""):
        self.lib.personal_id()
        if sql:
            with closing(sqlite3.connect(self.db)) as db:
                db.executescript(sql)

    def check(self, code, ok=False):
        before = set(self.root.rglob("*"))
        result = preflight(self.lib)
        self.assertEqual(before, set(self.root.rglob("*")))
        self.assertEqual(result["code"], code)
        self.assertEqual(result["status"], "ok" if ok else "error")
        self.assertNotIn(str(self.root), str(result))
        self.assertNotIn("do-not-display", str(result))
        self.assertTrue(result["guidance"])

    def test_clean_install_checks_writes_without_initializing_a_profile(self):
        self.check("fresh", True)
        self.assertFalse(self.lib.personal_path.exists())
        with patch("local_storage_check.TemporaryDirectory", side_effect=PermissionError("do-not-display")):
            self.check("unwritable")

    def test_current_profiles_created_by_the_production_writers_are_compatible(self):
        fields = dict(alias="lab", hostName="node.invalid", user="user", port=22, note="")
        row = self.lib.put_ssh(None, fields)
        self.check("compatible", True)
        self.lib.put_ssh(row["version"], dict(fields, note="lab note"))
        self.lib.set_appearance("dark", None)
        self.lib.put_connector(None, None, dict(name="fixture", config=dict(type="stdio", command="fixture", args=[])))
        self.check("compatible", True)

    def test_optional_execution_identity_needs_a_generation_and_a_unique_version(self):
        self.existing("CREATE TABLE ssh_execution_versions(version TEXT PRIMARY KEY, note TEXT)")
        self.check("incompatible")
        self.assertIn("SSH", preflight(self.lib)["detail"])

    def test_upgrade_checks_metadata_only_and_accepts_migratable_preferences(self):
        self.existing("""
            CREATE TABLE desktop_preferences(id INTEGER PRIMARY KEY, locale TEXT, sound TEXT,
                notifications INTEGER, version TEXT);
            CREATE TABLE ssh_hosts(alias TEXT PRIMARY KEY COLLATE NOCASE, user TEXT NOT NULL, hostName TEXT NOT NULL,
                port INTEGER NOT NULL, note TEXT NOT NULL, version TEXT NOT NULL, hostKey TEXT NOT NULL DEFAULT '');
            CREATE TRIGGER no_insert BEFORE INSERT ON ssh_hosts BEGIN
                SELECT RAISE(FAIL, 'do-not-display'); END;
            CREATE TABLE ssh_host_trust(host TEXT NOT NULL, port INTEGER NOT NULL, key_type TEXT NOT NULL, public_key TEXT NOT NULL,
                PRIMARY KEY(host,port));
        """)
        before = self.db.read_bytes()
        self.check("compatible", True)
        self.assertEqual(before, self.db.read_bytes())

    def test_reject_missing_columns_incompatible_keys_and_required_extensions(self):
        self.existing()
        for fields in ("alias TEXT PRIMARY KEY, port INTEGER",
                       "alias TEXT, user TEXT, hostName TEXT, port INTEGER, note TEXT, version TEXT",
                       "alias TEXT PRIMARY KEY, user TEXT, hostName TEXT, port INTEGER, note TEXT, version TEXT,"
                       " additional TEXT NOT NULL DEFAULT NULL"):
            with self.subTest(fields=fields):
                with closing(sqlite3.connect(self.db)) as db:
                    db.executescript(f"DROP TABLE IF EXISTS ssh_hosts; CREATE TABLE ssh_hosts({fields})")
                self.check("incompatible")

    def test_cannot_certify_a_different_owner(self):
        self.existing("UPDATE project SET owner='do-not-display'")
        self.check("identity")

    def test_rejects_linked_storage_or_changed_directory_owner(self):
        self.existing()
        with patch("local_storage_check.file_owner", return_value="do-not-display"):
            self.check("identity")
        (self.root / "second-link").hardlink_to(self.db)
        self.check("identity")

    def test_no_space_for_trial_write_is_reported_without_disclosing_details(self):
        failure = sqlite3.OperationalError("do-not-display")
        failure.sqlite_errorcode = sqlite3.SQLITE_FULL
        with patch("local_storage_check.sqlite3.connect", side_effect=failure):
            self.check("unwritable")

    def test_new_generated_columns_must_not_replace_writable_fields(self):
        if sqlite3.sqlite_version_info < (3, 31):
            self.skipTest("SQLite build predates generated columns")
        self.existing("""
            CREATE TABLE appearance(id INTEGER PRIMARY KEY, theme TEXT, version TEXT, alias TEXT AS (theme));
        """)
        self.check("compatible", True)
        with closing(sqlite3.connect(self.db)) as db:
            db.executescript("""
                DROP TABLE appearance;
                CREATE TABLE appearance(id INTEGER PRIMARY KEY, theme TEXT AS (version), version TEXT);
            """)
        self.check("incompatible")

    def test_missing_grant_or_incomplete_project_is_detected(self):
        self.existing("DELETE FROM grants")
        self.check("identity")
        with closing(sqlite3.connect(self.db)) as db:
            db.execute("DROP TABLE grants")
        self.check("incomplete")

    def test_locked_or_readonly_database_is_not_reported_ready(self):
        self.existing()
        with closing(sqlite3.connect(self.db)) as db:
            db.execute("BEGIN EXCLUSIVE")
            self.check("busy")
        self.db.chmod(stat.S_IREAD)
        try:
            self.check("unwritable")
        finally:
            self.db.chmod(stat.S_IREAD | stat.S_IWRITE)

    def test_corrupt_and_missing_files_are_not_recreated(self):
        self.lib.personal_path.mkdir()
        self.check("incomplete")
        self.db.parent.mkdir()
        self.db.write_bytes(b"do-not-display")
        self.check("invalid")
        self.assertEqual(self.db.read_bytes(), b"do-not-display")

    def test_doctor_refresh_rechecks_after_issue_is_resolved(self):
        self.existing("CREATE TABLE ssh_host_trust(host TEXT PRIMARY KEY)")
        self.enterContext(patch.dict(local_lab_r16._DOCTOR_CACHE, clear=True))
        self.enterContext(patch.object(process_monitor, "doctor_check", return_value={"checks":[], "ok":True}))
        self.enterContext(patch.object(process_monitor, "gateway_observations", return_value=0))
        self.enterContext(patch.object(process_monitor, "diagnostic_runtime", return_value=(False, ())))

        def doctor(refresh):
            return local_lab_r16.handle_r16_resource(self.lib, "", "r16-doctor", {"refresh":refresh})

        result = doctor(False)
        self.assertFalse(result["ok"])
        self.assertEqual(result["checks"][-1]["id"], "personal_storage")
        self.assertIn("SSH", result["checks"][-1]["detail"])
        self.assertEqual(self.lib.storage_preflight, result["checks"][-1])
        with closing(sqlite3.connect(self.db)) as db:
            db.execute("DROP TABLE ssh_host_trust")
        result = doctor(True)
        self.assertTrue(result["ok"])
        self.assertEqual(result["checks"][-1]["status"], "ok")
        self.assertEqual(self.lib.storage_preflight, result["checks"][-1])
        self.assertEqual(len(result["checks"]), 1)
