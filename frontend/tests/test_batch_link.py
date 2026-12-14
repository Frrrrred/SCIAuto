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

    def test_portable_peer_receives_runtime_and_blocks_bad_mixes(self):
        def local(row,password,command,data,timeout,**kw):
            content=data.split(b"\n",1)[1]
            self.assertIn(b"batchPrelude",content)
            return b'{"ok":{"intent":"aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa","exitCode":0}}'
        args=dict(self.request,intent="a"*32,op="run-command")
        with patch.object(ssh,"exchange",side_effect=local):
            self.assertEqual(project_request({},"",args)["exitCode"],0)
            with self.assertRaises(ValueError):
                project_request({},"",dict(args,op="gpu-submit",script="echo x"))
