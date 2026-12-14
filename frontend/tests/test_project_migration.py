from contextlib import closing
import json
import os
import sqlite3
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch
from uuid import uuid4

from local_backend import Library
from workbench.project import Busy, Project


class ProjectMigration(unittest.TestCase):
    def setUp(self):
        area = self.enterContext(tempfile.TemporaryDirectory())
        self.source = Library(Path(area)/"source", [])
        self.target = Library(Path(area)/"receiver", [])
        self.enterContext(patch.dict(os.environ, SCIAUTO_HOST_LIBRARIES=json.dumps({"receiver":str(self.target.root)})))
        self.entry = self.source.create("source")
        self.path = Path(self.entry["workdir"])
        (self.path/"空目录").mkdir()
        (self.path/"sample.bin").write_bytes(bytes(range(256)))
        (self.path/".sciauto/AGENTS.md").write_bytes("工程专用指令".encode())
        self.intent = uuid4().hex
        with Project.open(self.path) as project, project.transaction(write=True) as db:
            db.execute("INSERT INTO chats VALUES('chat',?,NULL,NULL)", (project.owner,))
            db.execute("INSERT INTO jobs(id,chat,actor,generation,model,label,status) VALUES('job','chat',?,1,'m','m','done')", (project.owner,))
            db.execute("INSERT INTO messages(job,role,text) VALUES('job','assistant','历史回复')")
            db.execute("INSERT INTO grants VALUES('S-1-5-21-1-2-3-1001','reader',2)")
        self.source.save_memory(self.entry["id"],None,None,dict(title="记忆",type="project",description="",body="保留此内容"))

    def migrate(self, history=True, **change):
        target, = self.source.migration_targets()
        args = dict(target=target["id"],stamp=target["stamp"],name="副本",history=history,intent=self.intent)
        return self.source.migrate_project(self.entry["id"],**(args|change))

    def test_wide_project_under_bounded_file_descriptors(self):
        if os.name == "posix":
            import resource
            limit = resource.getrlimit(resource.RLIMIT_NOFILE)
            cap = min(64, limit[0]) if limit[0] != resource.RLIM_INFINITY else 64
            self.addCleanup(resource.setrlimit, resource.RLIMIT_NOFILE, limit)
            resource.setrlimit(resource.RLIMIT_NOFILE, (cap,limit[1]))
            self.assertLessEqual(resource.getrlimit(resource.RLIMIT_NOFILE)[0], 64)
        expected = {"part-%03d" % i: i.to_bytes(2,"big") for i in range(200)}
        for name, data in expected.items():
            (self.path/name).write_bytes(data)
        self.migrate()
        copy = self.target.root / "副本"
        self.assertEqual(expected, {p.name:p.read_bytes() for p in copy.glob("part-*")})
        self.assertTrue((copy/"空目录").is_dir())

    def test_routing_data_survives_both_migrations(self):
        import json
        raw = json.dumps({"phases":{"coding":{"prefer":["local-model"],"allow_downgrade":False}}}).encode()
        (self.path/".sciauto/routing.json").write_bytes(raw)
        for history in (True, False):
            name = "Route" + str(history)
            self.migrate(history, name=name, intent=uuid4().hex)
            with Project.open(self.target.root/name):
                self.assertEqual(raw, (self.target.root/name/".sciauto/routing.json").read_bytes())
        (self.path/".sciauto/routing.json").write_text('{"secrets":"test"}')
        with self.assertRaises((Busy, ValueError)):
            self.migrate(name="BadRoute",intent=uuid4().hex)

    def test_history_and_identity(self):
        result = self.migrate()
        self.assertEqual(result, self.migrate())
        dest = self.target.root/"副本"
        self.assertEqual((dest/".sciauto/AGENTS.md").read_bytes(),"工程专用指令".encode())
        self.assertTrue((dest/"空目录").is_dir())
        self.assertEqual((dest/"sample.bin").read_bytes(),bytes(range(256)))
        self.assertNotEqual(result["project"],self.entry["id"])
        with Project.open(dest) as project, project.transaction() as db:
            self.assertEqual(db.execute("SELECT text FROM messages").fetchone()[0],"历史回复")
            self.assertEqual(db.execute("SELECT count(*) FROM grants").fetchone()[0],1)
            self.assertEqual(db.execute("SELECT count(*) FROM project_memory").fetchone()[0],1)
        with self.assertRaises((Busy,FileExistsError)):
            self.migrate(intent=uuid4().hex)
        with self.assertRaises((Busy,FileExistsError)):
            self.migrate(history=False)

    def test_legacy_identity_without_creation_timestamp(self):
        with closing(sqlite3.connect(self.path/".sciauto/project.sqlite3")) as db, db:
            db.execute("ALTER TABLE project DROP COLUMN created_at")
        result=self.migrate()
        with Project.open(self.target.root/"副本") as target:
            self.assertEqual(target.id,result["project"])
            self.assertIsNotNone(target.created_at)

    def test_original_default_leaves_history_at_source(self):
        self.migrate(False)
        with Project.open(self.target.root/"副本") as project, project.transaction() as db:
            self.assertEqual(db.execute("SELECT count(*) FROM chats").fetchone()[0],0)
            self.assertEqual(db.execute("SELECT count(*) FROM project_memory").fetchone()[0],1)
        with Project.open(self.path) as project, project.transaction() as db:
            self.assertEqual(db.execute("SELECT count(*) FROM messages").fetchone()[0],1)

    def test_busy_and_stale_target(self):
        with self.assertRaises((Busy,PermissionError)):
            self.migrate(stamp="invalid")
        with self.assertRaises(ValueError):
            self.migrate(name="../outside")
        with Project.open(self.path) as project, project.transaction(write=True) as db:
            db.execute("UPDATE jobs SET status='sent'")
        with self.assertRaises(Busy):
            self.migrate()
        self.assertEqual(list(self.target.root.iterdir()),[])

    def test_protected_member_aborts_without_publication(self):
        os.link(self.path/"sample.bin",self.path/"second.bin")
        with self.assertRaises(PermissionError):
            self.migrate()
        self.assertEqual(list(self.target.root.iterdir()),[])
