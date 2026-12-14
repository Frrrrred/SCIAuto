from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase
from local_backend import Library
from workbench.project import Busy


class SSHProfiles(TestCase):
    def test_edit_export_and_conflict_without_opening_remote_connections(self):
        root=Path(self.enterContext(TemporaryDirectory()))
        lib=Library(root,[])
        fields=dict(alias="lab",hostName="127.0.0.1",user="observer",port=2203,note="合成")
        self.assertEqual([],lib.ssh_hosts()["items"])
        row=lib.put_ssh(None,fields)
        self.assertEqual(fields,{key:row[key] for key in fields})
        self.assertIn("    Port 2203",lib.ssh_export("lab",row["version"])["text"])
        changed=lib.put_ssh(row["version"],fields|{"port":2222})
        with self.assertRaises(Busy):lib.ssh_export("lab",row["version"])
        with self.assertRaises(ValueError):lib.put_ssh(None,fields|{"alias":"bad\nProxyCommand"})
        lib.drop_ssh("lab",changed["version"])
        self.assertEqual([],lib.ssh_hosts()["items"])
