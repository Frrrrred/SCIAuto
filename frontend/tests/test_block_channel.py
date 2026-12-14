"""Run the portable SSH transfer protocol over local child pipes."""
import json
import os
from pathlib import Path
import subprocess
import sys
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import patch

import local_ssh_transport as ssh


class Channel(TestCase):
    def setUp(self):
        self.home=Path(self.enterContext(TemporaryDirectory()))
        self.row={"version":"1","_trustedKey":["k","v"]}
        self.args=dict(intent="a"*32,source="b"*32,credential="c"*64,expected=0,
                       op="block-plan",keys=[],_streamScope="test")
        self.spawned=[]
        spawn=subprocess.Popen
        def child(argv,**kw):
            cmd="import sys; r=sys.stdin.buffer; exec(compile(r.read(int(r.readline())), '<peer>', 'exec'))"
            kw["env"]=dict(os.environ,HOME=str(self.home),USERPROFILE=str(self.home))
            p=spawn([sys.executable,"-IB","-c",cmd,"--transfer"],**kw)
            self.spawned.append(p)
            return p
        self.enterContext(patch.object(ssh,"arguments",return_value=(["fixture"],{})))
        self.enterContext(patch.object(subprocess,"Popen",side_effect=child))

    def test_transfer_reuses_a_pinned_process_and_expires_it_at_the_boundary(self):
        self.addCleanup(ssh.close_block_channels)
        for i in range(3):
            self.assertEqual(ssh.project_request(self.row,"",self.args)["missing"],[])
        self.assertEqual(len(self.spawned),1)
        for changed in (dict(_streamScope="another"),dict(expected=1),dict(credential="d"*64)):
            ssh.project_request(self.row,"",dict(self.args,**changed))
        self.assertEqual(len(self.spawned),4)
        ssh.close_block_channels()
        self.assertTrue(all(p.poll() is not None for p in self.spawned))

    def test_dead_connection_is_replaced_before_next_request(self):
        self.addCleanup(ssh.close_block_channels)
        ssh.project_request(self.row,"",self.args)
        proc,=self.spawned
        proc.kill()
        proc.wait(3)
        self.assertEqual(ssh.project_request(self.row,"",self.args)["missing"],[])
        self.assertEqual(len(self.spawned),2)

    def test_legacy_single_exchange_still_works_without_a_saved_pin(self):
        with patch.object(ssh,"exchange",return_value=json.dumps({"ok":{"intent":self.args["intent"]}}).encode()) as run:
            ssh.project_request({},"",self.args)
            run.assert_called_once()
            self.assertNotIn(b'"_streamScope"',run.call_args.args[3])
