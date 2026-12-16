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
    def test_archived_job_allows_file_retrieval_but_no_workstation_execution(self):
        from unittest.mock import patch
        root=Path(self.migrate()["directory"])
        self.assertNotIn("archived",self.action("list-artifacts"))
        (root/".sciauto-gpu").mkdir()
        for reply in (self.action("list-artifacts"), self.migrate()):
            self.assertTrue(reply["archived"])
            self.assertIn("旧调度",reply["reason"])
        raw=b'{"legacy":"output"}'
        (root/"gpu-result.json").write_bytes(raw)
        output=self.action("download-artifact", artifact="gpu-result.json")
        self.assertEqual(base64.b64decode(output["data"]), raw)
        with patch.object(peer, "run_command_task", return_value={}) as launch:
            with self.assertRaisesRegex(ValueError,"旧调度"):
                self.action("run-command", command=["fixture"])
            launch.assert_not_called()
        with self.assertRaisesRegex(ValueError,"旧调度"):
            self.action("run")
        status=self.action("batch-progress",batchScript="study.py",expected=0)
        self.assertFalse(status["available"])
        self.assertEqual(status["mode"],"archive")

    def test_management_host_refuses_execution_without_breaking_file_access(self):
        from unittest.mock import patch
        self.migrate()
        with patch.object(peer.socket,"gethostname",return_value="login02.example.invalid"):
            with self.assertRaisesRegex(ValueError,"工作站"):
                self.action("run")
            self.assertEqual(self.action("list-artifacts")["artifacts"][0]["path"],"files/counts.csv")

    def test_python3_script_uses_verified_peer_interpreter_if_alias_absent(self):
        from unittest.mock import patch
        script = b"print(sum(range(5)))"
        self.files["analysis.py"] = base64.b64encode(script).decode()
        self.migrate()
        request = ["python3", "./analysis.py"]
        real_run = peer.subprocess.run
        def checked_run(argv, **kwargs):
            self.assertEqual(argv[0],peer.sys.executable)
            return real_run(argv,**kwargs)
        with patch("shutil.which", return_value=None), patch.object(peer.subprocess,"run",side_effect=checked_run) as launch:
            result = self.action("run-command", command=request)
            self.assertEqual(launch.call_args.args[0],[peer.sys.executable,"./analysis.py"])
        self.assertEqual(result["command"],request)
        self.assertEqual((result["exitCode"],result["stdout"].strip()),(0,"10"))

    def test_explicit_executable_and_available_python3_are_preserved(self):
        from unittest.mock import patch
        from types import SimpleNamespace
        self.migrate()
        for command, found in ((["custom", "x"],None), (["python3", "./analysis.py"],"/bin/python3")):
            with self.subTest(command=command), patch("shutil.which", return_value=found), patch.object(
                    peer.subprocess,"run",return_value=SimpleNamespace(stdout="",stderr="",returncode=0)) as launch:
                result = peer.run_command_task(Path(self.home)/("sciauto-r3-"+self.intent),dict(command=command))
                self.assertEqual(launch.call_args.args[0],command)
                self.assertEqual(result["command"],command)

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
        message={"op":"read","credential":self.owner,"intent":self.intent}
        self.assertEqual(wire(message)["kind"],"FileNotFoundError")
        self.assertEqual(wire(dict(message,credential=self.reader))["error"],"access-denied")
        self.assertEqual(wire(dict(message,op="run"))["ok"]["intent"],self.intent)
        self.assertEqual(wire(dict(message,intent="bad"))["kind"],"ValueError")

    def test_deprecated_requests_cannot_reach_workstation_execution(self):
        from unittest.mock import patch
        self.migrate()
        with patch.object(peer, "workstation_task") as start:
            for op in ("gpu-submit", "gpu-status", "gpu-cancel", "gpu-preflight", "gpu-read"):
                with self.subTest(op=op), self.assertRaisesRegex(ValueError, "unknown operation"):
                    self.action(op)
            start.assert_not_called()

    def test_managed_environment_prohibits_compute_and_returns_actionable_detail(self):
        from unittest.mock import patch
        self.migrate()
        request = peer.encoded(dict(op="run",intent=self.intent,credential=self.owner))
        for env in ({"SCIAUTO_SLURM_LOGIN_NODES":"compute17"}, {"SLURM_JOB_ID":"123"}):
            with self.subTest(env=env), patch.dict(peer.os.environ, env), patch.object(
                    peer.socket,"gethostname",return_value="compute17.example.invalid"), patch.object(Path,"home",return_value=self.home):
                result = json.loads(peer._answer(request))
                self.assertIn("独立工作站", result["detail"])
                self.assertNotIn("提交", result["detail"])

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
