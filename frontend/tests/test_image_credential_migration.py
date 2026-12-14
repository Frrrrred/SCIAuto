"""Explicit settings migration on synthetic personal databases and dedicated credential slots."""
import pathlib as _sciauto_pathlib, sys as _sciauto_sys
_SCIAUTO_REPO_ROOT = _sciauto_pathlib.Path(__file__).resolve().parents[2]
if str(_SCIAUTO_REPO_ROOT) not in _sciauto_sys.path:
    _sciauto_sys.path.insert(0, str(_SCIAUTO_REPO_ROOT))
from frontend.tests._paths import FRONTEND_DIR as _FE_PATH, REPO_ROOT as _REPO_PATH  # noqa: E402
from contextlib import closing, redirect_stderr, redirect_stdout
import io
import os
from pathlib import Path
import sqlite3
import subprocess
import sys
import tempfile
import threading
import unittest
from unittest.mock import patch
from types import SimpleNamespace

from image_slot_test_support import isolated_slots
from local_backend import Library
import local_images as images
import local_image_secrets as migration
from sciauto import image_secret_slots as slots
from workbench.project import Busy

OLD = "SCI-FIXTURE-LEGACY-" + "x"*42
NEW = "SCI-FIXTURE-LATEST-" + "z"*45
ORIGIN = "https://images.example"
MODEL = "lab-image"
ROUTE = {"baseUrl":ORIGIN, "model":MODEL, "admitRoute":True}


class SlotCrashRecovery(unittest.TestCase):
    @unittest.skipUnless(os.name == "posix", "POSIX credential files")
    def test_crashed_writer_reclaims_only_matching_private_slot(self):
        root = Path(self.enterContext(tempfile.TemporaryDirectory())) / "creds"
        self.enterContext(patch.dict(os.environ, SCIAUTO_CREDENTIAL_DIR=str(root)))
        key = "a"*64
        slots.write(key, b"original-fixture")
        code = ("import os; from sciauto import image_secret_slots as s; "
                "os.replace=lambda *a, **kw: os._exit(79); s.write('a'*64,b'pending-fixture')")
        for operation in ("read", "rotate", "remove"):
            self.assertEqual(79, subprocess.run([sys.executable, "-B", "-c", code]).returncode)
            orphan, = root.glob(".sciauto-personal-images-a*.tmp")
            self.assertEqual(0o600, orphan.stat().st_mode & 0o777)
            unrelated = root / (".sciauto-personal-images-"+"b"*64+"-"+"0"*32+".tmp")
            unrelated.write_bytes(b"other-slot")
            unrelated.chmod(0o600)
            if operation == "read":
                self.assertEqual(b"original-fixture", slots.read(key))
            elif operation == "rotate":
                slots.write(key, b"rotated-fixture")
                self.assertEqual(b"rotated-fixture", slots.read(key))
            else:
                slots.remove(key)
                with self.assertRaises(ValueError):
                    slots.read(key)
            self.assertFalse(orphan.exists())
            self.assertEqual(b"other-slot", unrelated.read_bytes())


class MigrationTests(unittest.TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.enterContext(isolated_slots(self.root))
        self.enterContext(patch.dict(os.environ, {"SCIAUTO_IMAGES_API_KEY":"", "SCIAUTO_BLIND_VAULT_DIR":str(self.root/"blind")}))
        self.enterContext(patch("sciauto.image_credentials.revision",return_value=None))
        self.lib = Library(self.root / "personal-a", [])
        self.lib.personal_id()
        self.path = self.lib.personal_path / ".sciauto" / "project.sqlite3"

    def save(self, text=NEW, lib=None, **changes):
        return images.configure_provider(lib or self.lib,"save", ROUTE | changes | {"apiKey":text})

    def db(self):
        return closing(sqlite3.connect(self.path, isolation_level=None))

    def legacy(self, mode="delete", revision=False):
        with self.db() as db:
            self.assertEqual(db.execute("PRAGMA journal_mode=" + mode).fetchone()[0],mode)
            db.execute("PRAGMA secure_delete=OFF")
            db.execute("CREATE TABLE image_provider_config(id INTEGER PRIMARY KEY,base_url TEXT,model TEXT,api_key TEXT)")
            db.execute("INSERT INTO image_provider_config VALUES(1,?,?,?)",(ORIGIN,MODEL,OLD))
            if revision:
                db.execute("ALTER TABLE image_provider_config ADD COLUMN revision TEXT")
                db.execute("ALTER TABLE image_provider_config ADD COLUMN admit_route INTEGER DEFAULT 0")
                db.execute("UPDATE image_provider_config SET revision='prior-version',admit_route=1")
            db.execute(migration.SETTINGS)
            db.execute("INSERT INTO image_provider_settings VALUES('quality','high')")

    def get(self, lib=None):
        return images._saved_provider(lib or self.lib,include_key=True)

    def clean_files(self, *markers):
        dest = self.root / "new-backup.sqlite3"
        with self.db() as db, closing(sqlite3.connect(dest)) as backup:
            db.backup(backup)
        for p in (self.path,dest,*self.path.parent.glob("project.sqlite3-*")):
            if p.is_file():
                data = p.read_bytes()
                for marker in markers:
                    self.assertNotIn(marker.encode(),data, p.name)

    def test_old_schema_is_read_only_until_explicit_migration(self):
        self.legacy()
        before = self.path.read_bytes()
        status = images.configure_provider(self.lib,"status",{})
        self.assertTrue(status["migrationRequired"])
        with self.assertRaises(PermissionError):
            images.request_image(SimpleNamespace(),None,{},lambda send:self.fail("dispatch"),self.lib)
        self.assertEqual(self.path.read_bytes(),before)
        output = io.StringIO()
        mutations = []
        with (redirect_stdout(output), redirect_stderr(output),
              patch("workbench.project.record_host_sql_tx",side_effect=lambda path, ops:mutations.append(repr(ops)))):
            result = images.configure_provider(self.lib,"migrate",{})
        self.assertEqual((result["quality"],result["configured"],result["dispatchStatus"]),("high",True,"unverified"))
        self.assertEqual(self.get()["api_key"],OLD)
        self.assertIsNone(self.get()["revision"])
        self.assertNotIn(OLD,output.getvalue()+"".join(mutations))
        self.clean_files(OLD)
        with self.db() as db:
            db.execute("BEGIN IMMEDIATE")
            db.execute("UPDATE image_provider_settings SET value='medium' WHERE key='quality'")
            journal = Path(str(self.path)+"-journal")
            self.assertTrue(journal.is_file())
            self.assertNotIn(OLD.encode(), journal.read_bytes())
            db.rollback()
        slot = self.get()["slot_ref"]
        images.configure_provider(self.lib,"migrate",{})
        self.assertEqual(self.get()["slot_ref"],slot)

    def test_wal_reader_holds_activation_until_cleanup_can_finish(self):
        self.legacy("wal", revision=True)
        with self.db() as reader:
            reader.execute("BEGIN")
            reader.execute("SELECT model FROM image_provider_config").fetchone()
            with self.assertRaises((Busy,sqlite3.OperationalError)):
                images.configure_provider(self.lib,"migrate",{})
            self.assertTrue(images.provider_status(self.lib)["providerStatus"]["migrationRequired"])
            with self.assertRaises(ValueError):
                self.get()
            reader.rollback()
        result = images.configure_provider(self.lib,"migrate",{})
        self.assertEqual(result["dispatchStatus"], "admitted")
        self.assertEqual(self.get()["revision"], "prior-version")
        with self.db() as writer:
            writer.execute("UPDATE image_provider_settings SET value='low' WHERE key='quality'")
            self.assertTrue(Path(str(self.path)+"-wal").is_file())
            self.clean_files(OLD)

    def test_persist_journal_from_old_writer_is_cleared_by_sqlite(self):
        self.legacy("persist")
        with self.db() as old:
            old.execute("PRAGMA journal_mode=PERSIST")
            old.execute("UPDATE image_provider_config SET api_key=?", (NEW,))
            old.execute("UPDATE image_provider_config SET api_key=?", (OLD,))
        journal = Path(str(self.path)+"-journal")
        self.assertTrue(journal.is_file())
        images.configure_provider(self.lib,"migrate",{})
        self.assertEqual(self.get()["api_key"],OLD)
        self.clean_files(OLD,NEW)

    def test_two_libraries_rotation_binding_and_lengths(self):
        other = Library(self.root/"personal-b",[])
        self.save(OLD,lib=other)
        with other.profile_scope(None) as (project,_):
            b = self.get(other)
            other_slot = slots.slot(project,b["base_url"],b["model"],b["slot_ref"])
        for n in (4,2558,2559,2560,2561,4096):
            val = ("SYNTHETIC!x" * 400)[:n]
            self.save(val)
            self.assertEqual(self.get()["api_key"],val)
            self.assertNotIn(val,repr(images.provider_status(self.lib)))
            self.assertEqual(slots.read(other_slot), OLD.encode())
        self.save(NEW,model="second-model")
        self.assertEqual(self.get()["model"],"second-model")
        self.clean_files(NEW)
        with self.db() as db:
            db.execute("UPDATE image_provider_config SET slot_ref=?", (b["slot_ref"],))
        with self.assertRaises(ValueError):
            self.get()
        images.configure_provider(self.lib,"clear",{})
        self.assertEqual(self.get(other)["api_key"],OLD)

    def test_legacy_writer_between_transactions_cannot_lose_new_key(self):
        from contextlib import contextmanager
        self.legacy()
        normal = migration._transaction
        changed = False
        @contextmanager
        def interleaved(project, lease, write=False):
            nonlocal changed
            with normal(project,lease,write) as db:
                yield db
            if write and not changed:
                changed = True
                with self.db() as old_client:
                    old_client.execute("UPDATE image_provider_config SET api_key=? WHERE id=1",(NEW,))
        with patch.object(migration,"_transaction",interleaved), self.assertRaises(Busy):
            images.configure_provider(self.lib,"clear",{})
        with self.db() as db:
            self.assertEqual(db.execute("SELECT api_key FROM image_provider_config").fetchone()[0],NEW)
        images.configure_provider(self.lib,"migrate",{})
        self.assertEqual(self.get()["api_key"],NEW)

    def test_unreadable_staging_and_uncertain_commit_recovery(self):
        self.save(OLD)
        old = self.get()
        with patch.object(migration.secrets,"token_hex",return_value=old["slot_ref"]), self.assertRaises(Busy):
            self.save()
        self.assertEqual(self.get()["api_key"],OLD)
        with patch.object(slots,"read",return_value=b"wrong fixture"), self.assertRaises(ValueError):
            self.save()
        self.assertEqual(self.get()["slot_ref"],old["slot_ref"])
        with self.db() as db:
            self.assertGreater(db.execute("SELECT count(*) FROM image_credential_gc").fetchone()[0],0)
        real = migration._collect
        counts = []
        def stop_after_switch(project,db):
            counts.append(1)
            if len(counts)==2:
                raise OSError("synthetic stop")
            real(project,db)
        with patch.object(migration,"_collect",stop_after_switch), self.assertRaises(OSError):
            self.save()
        reopened = Library(self.root/"personal-a",[])
        self.assertEqual(self.get(reopened)["api_key"],NEW)
        images.configure_provider(reopened,"migrate",{})
        with self.db() as db:
            self.assertEqual(db.execute("SELECT count(*) FROM image_credential_gc").fetchone()[0],0)
        self.clean_files(OLD, NEW)

    def test_process_exit_before_and_after_database_switch(self):
        self.save(OLD)
        child = """import os,sys
from pathlib import Path
from image_slot_test_support import isolated_slots
from local_backend import Library
import local_images as images, local_image_secrets as migration
from sciauto import image_secret_slots as slots
from unittest.mock import patch
root=Path(sys.argv[1]); mode=sys.argv[2]; lib=Library(root/'personal-a',[])
old_write=slots.write
def before(*args):
    old_write(*args)
    os._exit(47)
old_collect=migration._collect
calls=[]
def after(*args):
    calls.append(1)
    if len(calls)==2: os._exit(48)
    old_collect(*args)
with isolated_slots(root), patch.object(slots,'write',before if mode=='before' else old_write), patch.object(migration,'_collect',after if mode=='after' else old_collect):
    images.configure_provider(lib,'save',{'baseUrl':'https://images.example','model':'lab-image','apiKey':'synthetic-process-choice','admitRoute':True})
"""
        repo = _REPO_PATH
        env = os.environ | {"PYTHONPATH": os.pathsep.join((str(repo),str(repo/"frontend")))}
        for mode, code, expected in (("before",47,OLD), ("after",48,"synthetic-process-choice")):
            proc = subprocess.run([sys.executable,"-B","-c",child,str(self.root),mode], env=env,
                                  capture_output=True,timeout=60)
            self.assertEqual((proc.returncode,proc.stdout,proc.stderr),(code,b"",b""))
            fresh = Library(self.root/"personal-a",[])
            self.assertEqual(self.get(fresh)["api_key"],expected)
            images.configure_provider(fresh,"migrate",{})
            with self.db() as db:
                self.assertEqual(db.execute("SELECT count(*) FROM image_credential_gc").fetchone()[0],0)
        self.clean_files(OLD,"synthetic-process-choice")

    def test_store_offline_and_unreadable_config_never_fall_back(self):
        self.save(OLD)
        with patch.object(slots,"write",side_effect=OSError(NEW)), self.assertRaises(ValueError) as failed:
            self.save()
        self.assertNotIn(NEW,str(failed.exception))
        self.assertEqual(self.get()["api_key"],OLD)
        with (patch.dict(os.environ, {"SCIAUTO_IMAGES_API_KEY":"other-synthetic-source"}),
              patch.object(slots,"read",side_effect=OSError(OLD)),
              patch.object(images,"_request_custom_provider") as transport,
              patch.object(images.local_openai_images,"read") as official):
            with self.assertRaises(ValueError) as failed:
                images.request_image(SimpleNamespace(image_route_authority=lambda *args:True),None,{},None,self.lib)
            self.assertNotIn(OLD,str(failed.exception))
            transport.assert_not_called()
            official.assert_not_called()

    def test_clear_unpublishes_before_retrying_retired_slot_cleanup(self):
        self.save(OLD)
        with patch.object(slots,"remove",side_effect=OSError("offline")):
            with self.assertRaises(ValueError):
                self.save(NEW)
            with self.assertRaises(ValueError):
                images.configure_provider(self.lib,"clear",{})
        self.assertIsNone(self.get())
        images.configure_provider(self.lib,"migrate",{})
        with self.db() as db:
            self.assertEqual(db.execute("SELECT count(*) FROM image_credential_gc").fetchone()[0],0)

    def test_save_clear_race_resolves_to_one_complete_committed_state(self):
        self.save(OLD)
        gate = threading.Barrier(2)
        outcomes = []
        def change(op):
            try:
                gate.wait(5)
                if op == "save":
                    self.save()
                else:
                    images.configure_provider(self.lib,"clear",{})
                outcomes.append("committed")
            except Busy:
                outcomes.append("conflict")
        threads = [threading.Thread(target=change,args=(op,)) for op in ("save","clear")]
        for th in threads:
            th.start()
        for th in threads:
            th.join(15)
        self.assertEqual(len(outcomes),2)
        self.assertIn("committed",outcomes)
        images.configure_provider(self.lib,"migrate",{})
        current = self.get()
        self.assertTrue(current is None or current["api_key"] == NEW)
        self.clean_files(OLD,NEW)
