from workbench.tests.lease_fixtures import expire_fixture, grant_fixture, lease_fixture
from contextlib import closing
from pathlib import Path
import sqlite3
from unittest.mock import patch
from tempfile import TemporaryDirectory
from unittest import TestCase
from local_backend import Library
import local_connectors
from workbench.project import Busy,Project

ENTRY={"name":"spectra","config":{"type":"sse","url":"http://example.invalid/events"}}

class ConnectorTests(TestCase):
    def setUp(self):
        self.root=Path(self.enterContext(TemporaryDirectory()))
        self.lib=Library(self.root,[])
        self.key=self.lib.create("示例")["id"]

    def test_scoped_create_overwrite_and_remove(self):
        self.assertEqual([],self.lib.connectors(None)["items"])
        self.assertFalse(self.lib.personal_path.exists())
        host=self.lib.put_connector(None,None,ENTRY)
        local=self.lib.put_connector(self.key,None,ENTRY)
        self.assertEqual([host],Library(self.root,[]).connectors(None)["items"])
        self.assertEqual([local],self.lib.connectors(self.key)["items"])
        change=ENTRY|{"config":{"type":"stdio","command":"fixture","args":["offline"]}}
        updated=self.lib.put_connector(self.key,local["version"],change)
        self.assertEqual(change["config"],updated["config"])
        with self.assertRaises(Busy):self.lib.put_connector(self.key,None,ENTRY)
        with self.assertRaises(Busy):self.lib.put_connector(self.key,local["version"],ENTRY)
        with self.assertRaises(Busy):self.lib.drop_connector(self.key,local["version"],"spectra")
        self.assertEqual({"removed":True},self.lib.drop_connector(self.key,updated["version"],"spectra"))
        self.assertEqual([host],self.lib.connectors(None)["items"])

    def test_reader_revocation_and_write_lock(self):
        sid="S-1-5-21-9001-9002-9003-9004"
        name,encoded=local_connectors.entry(ENTRY,True)
        with Project.open(self.root/"示例") as project:
            owner=project.enter()
            grant_fixture(project, owner,sid,"reader")
            reader=lease_fixture(project, sid)
            self.assertFalse(local_connectors.listing(project,reader)["canWrite"])
            with self.assertRaises(PermissionError):local_connectors.store(project,reader,None,name,encoded)
            original=project.authorize
            def check(db,lease,operation):
                original(db,lease,operation)
                with closing(sqlite3.connect(project.db,timeout=0)) as competing:
                    with self.assertRaisesRegex(sqlite3.OperationalError,"locked"):
                        competing.execute("BEGIN IMMEDIATE")
            with patch.object(project,"authorize",side_effect=check):
                entry=local_connectors.store(project,owner,None,name,encoded)
                local_connectors.remove(project,owner,entry["version"],name)
            expire_fixture(project, owner,sid)
            with self.assertRaises(PermissionError):local_connectors.listing(project,reader)

    def test_size_and_encoding_boundaries(self):
        template={"type":"stdio","command":"星图","args":["a"*2048]*126,
                  "env":{str(i):"${SCIAUTO_MCP_"+"v"*3885+"}" for i in range(64)}}
        entry={"name":"size","config":template}
        import json
        size=len(json.dumps(template,ensure_ascii=False).encode("utf8"))

        while size<512000:
            extra="a"*min(2048,512000-size-4)
            template["args"].append(extra)
            size=len(json.dumps(template,ensure_ascii=False).encode("utf8"))
        _,encoded=local_connectors.entry(entry,False)
        self.assertEqual(512000,len(encoded.encode("utf8")))
        self.assertIn("星图",encoded)
        template["command"]+="x"
        with self.assertRaises(ValueError):local_connectors.entry(entry,False)

    def test_invalid_registration_creates_no_scope_or_record(self):
        for entry in ({"name":"x"},dict(ENTRY,other=True),{"name":"n n","config":ENTRY["config"]}):
            with self.assertRaises(ValueError):self.lib.put_connector(None,None,entry)
        with self.assertRaises(Busy):self.lib.drop_connector(None,"f"*32,"missing")
        with self.assertRaises(Busy):self.lib.put_connector(None,"a"*32,ENTRY)
        self.assertFalse(self.lib.personal_path.exists())
        private=ENTRY|{"config":ENTRY["config"]|{"headers":{"Authorization":"Bearer synthetic"}}}
        with self.assertRaises(ValueError):self.lib.put_connector(self.key,None,private)
        credential=ENTRY|{"config":ENTRY["config"]|{"url":"http://demo:synthetic@example.invalid/"}}
        with self.assertRaisesRegex(ValueError,"URL"):self.lib.put_connector(self.key,None,credential)
        self.assertEqual([], self.lib.connectors(self.key)["items"])
