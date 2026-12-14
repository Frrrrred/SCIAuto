from workbench.tests.lease_fixtures import expire_fixture, grant_fixture, lease_fixture
from contextlib import closing
import json
import sqlite3
from unittest.mock import patch
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase

from local_backend import Library
from workbench.project import Busy, Project
import local_subagents as profiles


def fields(name="光谱助手"):
    return dict(name=name, description="归纳光谱", prompt="先读单位。", skills=["spectra"],
                mcpServers=[{"name":"archive","config":{"type":"http","url":"https://example.invalid/api",
                                                         "headers":{"X-Mode":"${MODE}"}}}])


class Profiles(TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(TemporaryDirectory()))
        self.lib = Library(self.root, [])
        self.key = self.lib.create("示例")["id"]

    def save(self, project, data, prior=None):
        prior = prior or {"filename":None,"version":None}
        return self.lib.save_subagent(project,prior["filename"],prior["version"],data)

    def test_scopes_and_refresh(self):
        self.assertEqual([],self.lib.subagents(None)["items"])
        self.assertFalse(self.lib.personal_path.exists())
        host = self.save(None,fields())
        project = self.save(self.key,fields())
        reopened = Library(self.root,[])
        self.assertEqual([project],reopened.subagents(self.key)["items"])
        self.assertEqual([host],reopened.subagents(None)["items"])
        with self.assertRaises(Busy):
            self.save(self.key,fields("跨域"),host)
        with self.assertRaises(PermissionError):
            reopened.subagents(self.lib.personal_id())

    def test_rename_conflicts_and_delete(self):
        base = self.save(self.key,fields())
        edited = self.save(self.key,fields("新名"),base)
        self.assertEqual(base["filename"],edited["filename"])
        self.assertNotEqual(base["version"],edited["version"])
        for action in (lambda:self.save(self.key,fields("旧写"),base),
                       lambda:self.lib.delete_subagent(self.key,base["filename"],base["version"])):
            with self.assertRaises(Busy):action()
        self.assertEqual([edited],self.lib.subagents(self.key)["items"])
        self.lib.delete_subagent(self.key,edited["filename"],edited["version"])
        self.assertEqual([],self.lib.subagents(self.key)["items"])

    def test_duplicate_or_concurrent_name(self):
        def make(name):
            try:return self.save(self.key,fields(name))["filename"]
            except FileExistsError:return None
        with ThreadPoolExecutor(2) as pool:
            rows=list(pool.map(make,["ABC","Ａｂｃ"]))
        self.assertEqual(1,sum(bool(row) for row in rows))

    def test_utf16_limits_and_shape(self):
        long = fields("🌠"*32) | {"prompt":"图"*50000}
        self.assertEqual(long["prompt"],self.save(self.key,long)["prompt"])
        for changes in ({"name":"🌠"*33},{"name":"A：B"},{"name":"a/b"},{"name":"-a"},
                        {"description":" "},{"prompt":"🌠"*25001},{"skills":["a"]*51},
                        {"skills":"a"},{"mcpServers":[{"name":"bad","config":{"type":"exec"}}]},
                        {"mcpServers":[{"name":"bad","config":{"type":"http","url":"file:///x"}}]}):
            with self.subTest(changes=list(changes)),self.assertRaises(ValueError):
                self.save(self.key,fields()|changes)

    def test_failed_first_operation_does_not_publish_personal_project(self):
        token="a"*32
        with self.assertRaises(ValueError):self.save(None,fields(" "))
        with self.assertRaises(Busy):self.lib.save_subagent(None,token,token,fields())
        with self.assertRaises(Busy):self.lib.delete_subagent(None,token,token)
        self.assertFalse(self.lib.personal_path.exists())

    def test_project_connection_uses_references_only(self):
        data=fields()
        data["mcpServers"][0]["config"]["headers"]={"Authorization":"Bearer synthetic-example"}
        with self.assertRaisesRegex(ValueError,"引用"):self.save(self.key,data)
        self.assertEqual([],self.lib.subagents(self.key)["items"])
        self.assertEqual(data["mcpServers"],self.save(None,data)["mcpServers"])
        data["mcpServers"][0]["config"]["headers"]={"Authorization":"Bearer ${TEST_TOKEN}"}
        self.assertEqual(data["mcpServers"],self.save(self.key,data)["mcpServers"])
        data["mcpServers"][0]["config"]["url"]="https://demo:synthetic@example.invalid/mcp"
        with self.assertRaisesRegex(ValueError,"URL"):self.save(self.key,data)

    def test_vector_and_object_boundaries(self):
        config={"type":"stdio","command":"synthetic","args":["a"]*128,"env":{str(i):"a" for i in range(64)}}
        data=fields()|{"skills":["skill-"+str(i) for i in range(50)],
                       "mcpServers":[{"name":"s","config":config}]}
        stored=self.save(None,data)
        self.assertTrue(stored["valid"])
        self.assertEqual(data["mcpServers"],stored["mcpServers"])
        for change in ({"args":["a"]*129},{"env":dict(config["env"],more="a")},{"env":[]},{"args":{}},
                       {"extra":True},{"type":"foo","url":"https://example.invalid"}):
            with self.subTest(change=list(change)),self.assertRaises(profiles.InvalidProfile):
                profiles.connection(config|change)
        for cfg in ({"type":"http","url":"http:///empty"},{"type":"file","url":"https://example.invalid"},
                    {"type":"sse","url":"https://example.invalid","foo":True}):
            with self.assertRaises(profiles.InvalidProfile):profiles.connection(cfg)
        for invalid in (fields()|{"unknown":""},[],None):
            with self.assertRaises(profiles.InvalidProfile):profiles.validated(invalid)
        for invalid in ({"name":"x","unrecognized":True},[],{"name":"bad/"}):
            with self.assertRaises(profiles.InvalidProfile):profiles.server_name(invalid)

    def test_utf8_storage_byte_limit(self):
        args=["a"*2000]*250
        data=fields("计量")|{"mcpServers":[{"name":str(i),"config":{"type":"stdio","command":"local",
                    "args":args[i*125:i*125+125]}} for i in range(2)]}
        remaining=512000-len(json.dumps(data,ensure_ascii=False).encode("utf8"))
        data["prompt"]+="a"*remaining
        _,content=profiles.validated(data)
        self.assertIn("计量",content)
        self.assertEqual(512000,len(content.encode("utf8")))
        with self.assertRaises(profiles.InvalidProfile):profiles.validated(data|{"prompt":data["prompt"]+"a"})

    def test_partial_and_invalid_identity_never_create(self):
        for filename,version in ((None,"a"*32),("b"*32,None),("bad","a"*32)):
            with self.assertRaises(profiles.InvalidProfile):
                self.lib.save_subagent(None,filename,version,fields())
            self.assertFalse(self.lib.personal_path.exists())
            with self.assertRaises(profiles.InvalidProfile):
                self.lib.save_subagent(self.key,filename,version,fields())
        self.assertEqual([],self.lib.subagents(self.key)["items"])

    def test_writers_reserve_project_until_commit(self):
        with Project.open(self.root/"示例") as project:
            lease=project.enter()
            original=project.authorize
            def concurrent_writer(db,actor,operation):
                original(db,actor,operation)
                with closing(sqlite3.connect(project.db,timeout=0)) as competing:
                    with self.assertRaisesRegex(sqlite3.OperationalError,"locked"):
                        competing.execute("BEGIN IMMEDIATE")
                    competing.rollback()
            with patch.object(project,"authorize",side_effect=concurrent_writer):
                saved=profiles.store(project,lease,None,None,profiles.validated(fields()))
                result=profiles.remove(project,lease,saved["filename"],saved["version"])
            self.assertEqual({"removed":True},result)

    def test_reader_and_revoked_lease(self):
        sid="S-1-5-21-9001-9002-9003-9004"
        with Project.open(self.root/"示例") as p:
            owner=p.enter()
            grant_fixture(p, owner,sid,"reader")
            reader=lease_fixture(p, sid)
            self.assertFalse(profiles.listing(p,reader)["canWrite"])

            with self.assertRaises(PermissionError):profiles.store(p,reader,None,None,profiles.validated(fields()))
            grant_fixture(p, owner,sid,"editor")
            editor=lease_fixture(p, sid)
            item=profiles.store(p,editor,None,None,profiles.validated(fields()))
            expire_fixture(p, owner,sid)
            with self.assertRaises(PermissionError):profiles.remove(p,editor,item["filename"],item["version"])
            with self.assertRaises(PermissionError):profiles.listing(p,editor)
