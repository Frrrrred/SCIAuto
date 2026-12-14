from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase
import local_ssh
from local_backend import Library
from workbench.project import Busy


class SSHProfiles(TestCase):
    def test_upgrade_retains_legacy_host_keys_without_exposing_them(self):
        root = Path(self.enterContext(TemporaryDirectory()))
        lib = Library(root, [])
        fields = dict(alias="lab", hostName="node.invalid", user="observer", port=22, note="旧主机")
        old = lib.put_ssh(None, fields)
        with lib.profile_scope(None) as (project, _), project.transaction(write=True) as db:
            db.execute("ALTER TABLE ssh_hosts ADD COLUMN hostKey TEXT NOT NULL DEFAULT ''")
            db.execute("UPDATE ssh_hosts SET hostKey='legacy-value' WHERE alias='lab'")

        lib = Library(root, [])
        new = lib.put_ssh(None, fields | {"alias": "other", "note": "新主机"})
        edited = lib.put_ssh(old["version"], fields | {"note": "已更新"})
        self.assertEqual([edited, new], Library(root, []).ssh_hosts()["items"])
        with self.assertRaises(Busy):
            lib.put_ssh(None, fields | {"alias": "LAB"})
        with lib.profile_scope(None) as (project, lease), project.transaction() as db:
            project.authorize(db, lease, "manage")
            self.assertEqual(edited, local_ssh.selected(db, "lab", edited["version"]))
            self.assertEqual({"lab": "legacy-value", "other": ""}, dict(db.execute("SELECT alias,hostKey FROM ssh_hosts")))
        lib.drop_ssh("other", new["version"])
        self.assertEqual([edited], lib.ssh_hosts()["items"])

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
