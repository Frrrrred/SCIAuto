from unittest import TestCase
from unittest.mock import patch
import local_ssh_transport as ssh
from local_ssh_transport import project_request
from frontend.tests import test_remote_blocks as fixture


class BatchLink(TestCase):
    def setUp(self):
        self.c=fixture.BlockSync()
        self.addCleanup(self.c.doCleanups)
        self.c.setUp()
        (self.c.src/"analysis.py").write_text("print(sci_run_batches(3,0,lambda state,i:state+i))")
        self.c.finish()
        self.request=dict(batchScript="analysis.py",batchAttempt="b"*32,command=["python3","./analysis.py"])

    def test_progress_validates_project_and_records(self):
        initial=self.c.call("batch-progress",batchScript="analysis.py")
        self.assertEqual(initial["completed"],0)
        self.assertFalse(initial["available"])
        with self.assertRaises(ValueError):
            self.c.call("batch-progress",batchScript="../test.py")
        with self.assertRaises(ValueError):
            self.c.call("run-command",batchScript="analysis.py",command=["python3","./analysis.py"])

    def test_lost_reply_recovers_the_exit_receipt_on_reopen_without_starting_another_task(self):
        import json
        from local_backend import Library

        operations = []
        def local(row, password, command, data, timeout, **kw):
            length, payload = data.split(b"\n", 1)
            request = json.loads(payload[int(length):])
            operations.append(request["op"])
            response = self.c.dispatch(row, password, request)
            if request["op"] == "run-command":
                raise TimeoutError("reply lost after completion")
            return json.dumps({"ok": dict(response, intent=request["intent"])}).encode()

        with patch.object(ssh, "project_request", project_request), patch.object(ssh, "exchange", side_effect=local):
            with self.assertRaises(TimeoutError):
                self.c.call("run-command", **self.request, priorAttempt=None)
            self.c.lib = Library(self.c.base/"client", [])
            result = self.c.call("batch-progress", batchScript=self.request["batchScript"])
        self.assertEqual(operations, ["run-command", "batch-progress"])
        self.assertEqual(result["attempt"], self.request["batchAttempt"])
        self.assertEqual(result["exitCode"], 0)
        self.assertTrue(result["finished"])
        self.assertFalse(result["available"])

    def test_shipped_workstation_program_runs_without_installed_sciauto(self):
        import subprocess
        import sys
        # Run only the isolated peer payload against the temporary peer home.
        bootstrap = """import sys, pathlib, json
r = sys.stdin.buffer
program = r.read(int(r.readline()))
ns = {"__name__":"standalone_peer"}
exec(program, ns)
request = json.loads(r.read())
output = ns["dispatch"](pathlib.Path.cwd(), request)
print(json.dumps({"ok": dict(output, intent=request["intent"])}))
"""
        def local(row,password,command,data,timeout,**kw):
            reply = subprocess.run([sys.executable, "-I", "-B", "-c", bootstrap], input=data, cwd=self.c.home,
                                   capture_output=True, timeout=20)
            self.assertEqual(reply.returncode, 0, reply.stderr)
            return reply.stdout
        with patch.object(ssh,"project_request",project_request), patch.object(ssh,"exchange",side_effect=local):
            result = self.c.call("run-command", **self.request, priorAttempt=None)
            self.assertEqual(result["exitCode"],0)
            self.assertEqual(result["stdout"].strip(),"6")
            status = self.c.call("batch-progress",batchScript="analysis.py")
            self.assertTrue(status["finished"])
            self.assertEqual(status["attempt"],self.request["batchAttempt"])

    def test_portable_peer_receives_runtime_and_blocks_bad_mixes(self):
        def local(row,password,command,data,timeout,**kw):
            content=data.split(b"\n",1)[1]
            self.assertIn(b"batchPrelude",content)
            return b'{"ok":{"intent":"aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa","exitCode":0}}'
        args=dict(self.request,intent="a"*32,op="run-command")
        with patch.object(ssh,"exchange",side_effect=local):
            self.assertEqual(project_request({},"",args)["exitCode"],0)
            with self.assertRaises(ValueError):
                project_request({},"",dict(args,script="echo x"))
