from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import patch

from local_backend import Library
import local_ssh
import local_ssh_transport as transport
import subprocess
from workbench.project import Busy


class HostConnection(TestCase):
    def setUp(self):
        self.lib=Library(Path(self.enterContext(TemporaryDirectory())),[])
        self.row=self.lib.put_ssh(None,dict(alias="sample",hostName="compute.example.invalid",
                                           user="research",port=2202,note="fixture"))

    def test_only_registered_version_is_checked(self):
        calls=[]
        def identify(row,password):
            calls.append((row["alias"],row["user"],row["hostName"],row["port"]))
            return "node-a"
        with patch.object(local_ssh,"identify",identify):
            result=self.lib.ssh_identity("sample",self.row["version"])
            self.assertEqual(result,dict(alias="sample",version=self.row["version"],host="node-a"))
            self.lib.drop_ssh("sample",self.row["version"])
            with self.assertRaises(Busy):self.lib.ssh_identity("sample",self.row["version"])
        self.assertEqual(calls,[("sample","research","compute.example.invalid",2202)])

    def test_profile_removed_during_check(self):
        def removing(_,password):
            self.lib.drop_ssh("sample",self.row["version"])
            return "node-a"
        with patch.object(local_ssh,"identify",removing):
            with self.assertRaises(Busy):self.lib.ssh_identity("sample",self.row["version"])

    def test_clients_parse_strict_target_without_contacting_it(self):
        for password in ("","offline-fixture"):
            args,env=transport.arguments(self.row,password)
            proc=subprocess.run([args[0],"-G",*args[1:]],env=env,capture_output=True,timeout=6)
            self.assertEqual(0,proc.returncode,proc.stderr)
            config=dict(line.split(" ",1) for line in proc.stdout.decode().splitlines() if " " in line)
            self.assertEqual("true",config["stricthostkeychecking"])
            self.assertEqual("2202",config["port"])
            self.assertEqual("research",config["user"])
            self.assertEqual("no",config["forwardagent"])

    def test_identity_reply_requires_one_host_name(self):
        self.assertEqual(local_ssh.identity_reply(b"node-a\r\n"),"node-a")
        for raw in (b"",b"node-a\nsecond",b"<html>",b"node-\xff",b"a"*254):
            with self.subTest(raw=raw),self.assertRaises(ValueError):
                local_ssh.identity_reply(raw)
