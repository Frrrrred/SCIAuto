"""Exercise the portable peer independently of an SSH server."""
import base64
import hashlib
import json
from pathlib import Path
import tempfile
import unittest

import remote_project_runtime as peer


class RemoteProjectTest(unittest.TestCase):
    def setUp(self):
        self.home=Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.owner="a"*64
        self.reader="b"*64
        self.intent="1"*32
        self.raw=b"sample,count\na,2\nb,3\nc,7\n"
        self.files={"counts.csv":base64.b64encode(self.raw).decode()}
        self.manifest={"source":"2"*32,"title":"demo","memory":[],"chats":[],"jobs":[],"messages":[],"directories":[]}
    def action(self,op,credential=None,**extra):
        return peer.dispatch(self.home,dict(op=op,intent=self.intent,credential=credential or self.owner,**extra))
    def migrate(self):
        return self.action("migrate",files=self.files,manifest=self.manifest)
    def test_replay_checks_payload_and_does_not_replace_project(self):
        first=self.migrate()
        self.assertEqual(first,self.migrate())
        self.files["counts.csv"]=""
        with self.assertRaises(ValueError):self.migrate()
    def test_roundtrip(self):
        migration=self.migrate()
        self.assertEqual(migration["files"]["counts.csv"],hashlib.sha256(self.raw).hexdigest())
        run=self.action("run")
        self.assertEqual(self.action("run"),run)
        data=base64.b64decode(self.action("read")["data"])
        self.assertEqual(run["sha256"],hashlib.sha256(data).hexdigest())
        self.assertEqual(json.loads(data)["statistics"],dict(rows=3,total=12,mean=4,minimum=2,maximum=7))
    def test_publication_failure_keeps_recoverable_receipt_without_reexecuting_command(self):
        from contextlib import closing
        from unittest.mock import patch
        import sqlite3
        root=Path(self.migrate()["directory"])
        self.action("run")
        (root/"last-command-result.json").write_bytes(b"previous")
        with closing(peer.database(root)) as db, db:
            db.execute("CREATE TRIGGER fail_publication BEFORE UPDATE OF state ON task_claims "
                       "WHEN NEW.state='published' BEGIN SELECT RAISE(ABORT,'fixture interruption'); END")
        with patch.object(peer,"run_command_task",return_value={"exitCode":7}) as run:
            with self.assertRaises(sqlite3.DatabaseError):
                self.action("run-command",command=["fixture"])
            self.assertEqual((root/"last-command-result.json").read_bytes(),b"previous")
            with closing(peer.database(root)) as db, db:
                self.assertEqual(db.execute("SELECT state FROM task_claims WHERE operation='run-command'").fetchone()[0],"ready")
                db.execute("DROP TRIGGER fail_publication")
            self.action("list-artifacts")
            run.assert_called_once()
            self.assertEqual(json.loads((root/"last-command-result.json").read_bytes()),{"exitCode":7})
            with closing(peer.database(root)) as db:
                self.assertEqual(db.execute("SELECT COUNT(*) FROM task_publications").fetchone()[0],0)

    def test_peer_stdio_returns_project_errors_and_denials(self):
        import io,types
        from unittest.mock import patch
        self.migrate()
        def wire(req):
            out=types.SimpleNamespace(buffer=io.BytesIO())
            inp=types.SimpleNamespace(buffer=io.BytesIO(json.dumps(req).encode()))
            with patch.object(peer.sys,"stdin",inp),patch.object(peer.sys,"stdout",out),patch.object(peer.os,"umask"),patch.object(Path,"home",return_value=self.home):
                peer.main()
            return json.loads(out.buffer.getvalue())
        message={"op":"gpu-read","credential":self.owner,"intent":self.intent}
        self.assertEqual(wire(message)["kind"],"FileNotFoundError")
        self.assertEqual(wire(dict(message,credential=self.reader))["error"],"access-denied")
        self.assertEqual(wire(dict(message,op="run"))["ok"]["intent"],self.intent)
        self.assertEqual(wire(dict(message,intent="bad"))["detail"],"invalid project")

    def test_grant_and_revoke_same_reader(self):
        self.migrate()
        self.action("run")
        with self.assertRaises(PermissionError):self.action("read",self.reader)
        digest=hashlib.sha256(self.reader.encode()).hexdigest()
        granted=self.action("grant",reader=digest,expected=0)
        self.assertEqual(granted,{"reader":True,"generation":1})
        self.assertEqual(self.action("grant",reader=digest,expected=0),granted)
        with self.assertRaises(ValueError):self.action("grant",reader=digest,expected=9)
        self.assertTrue(self.action("read",self.reader)["data"])
        with self.assertRaises(PermissionError):self.action("revoke",self.reader)
        self.action("revoke",expected=1)
        with self.assertRaises(PermissionError):self.action("read",self.reader)
        self.assertTrue(self.action("read")["data"])
    def test_rejects_unsafe_paths_before_publication(self):
        for name in ("../escape","/escape","a/../escape","a\\bad",".sciauto/key"):
            self.files={name:""}
            with self.subTest(name=name),self.assertRaises(ValueError):self.migrate()
        self.assertFalse((self.home.parent/"escape").exists())
