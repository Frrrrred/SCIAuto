"""External MCP grants in a new chat use the real local tool loop and an isolated peer."""
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from tempfile import TemporaryDirectory
import time
from types import SimpleNamespace
from unittest import TestCase

from frontend.tests import test_official_tools_flow as official
import local_home
import local_mcp_agent_bridge
import local_tool_permissions
import local_turns
from local_backend import Library
from workbench.mcp_stream import McpFailure
from workbench.project import Busy
from workbench.toolpack_router import ProjectConnector


INTENT = "d"*32


class SelectionLifecycle(TestCase):
    def test_grant_snapshot_and_accepted_shape(self):
        lib = Library(Path(self.enterContext(TemporaryDirectory())), [])
        key = lib.create("接入验证")["id"]
        config = {"type":"http", "url":"http://127.0.0.1:3055/mcp"}
        row = lib.put_connector(key, None, {"name":"approved", "config":config})
        selection = {"name":"approved", "version":row["version"]}
        ref = {"researchConnector":selection.copy()}
        with lib.selected(key) as (project, lease, jobs), project.transaction() as db:
            def choose(files, mode="research"):
                return local_turns.research_selection(project, lease, {"mode":mode}, files, lib.connector_trust)

            for files, mode in (([ref], "plan"), ([ref, ref], "research"), ([dict(ref, name="file")], "research")):
                with self.subTest(mode=mode, files=files), self.assertRaisesRegex(ValueError, "连接器"):
                    choose(files, mode)
            self.assertIsNone(jobs._bind_connector(db, lease, "test", None))
            files, authorized = choose([ref])
            self.assertEqual(files, [])
            ref["researchConnector"]["name"] = "changed"
            self.assertEqual(authorized, selection)
            connector = jobs._bind_connector(db, lease, "test", authorized)
            self.assertEqual(connector.resolve(), config)


class FirstResearchConnector(TestCase):
    def setUp(self):
        self.lab = official.OfficialResearchTools()
        self.addCleanup(self.lab.doCleanups)
        self.lab.setUp()
        self.lib, self.key = self.lab.lib, self.lab.pid
        self.ref = self.lab.ref
        self.lab.steps = [self.lab.steps[-1]]

    def start(self, files, mode="research", prompt="用仪器计算校准量"):
        return self.lib.start_home_turn(
            self.key, self.lab.version, official.MODEL, INTENT, prompt, None, files, dict(official.OPTIONS, mode=mode))

    def first_with_approval(self, files):
        with ThreadPoolExecutor(max_workers=1) as pool:
            task = pool.submit(self.start, files)
            deadline = time.monotonic()+35
            grants = []
            while not task.done():
                time.sleep(.05)
                current = self.lib.home_status(self.key, INTENT)
                if not current:
                    continue
                scope = self.key, current["id"]
                state = self.lib.conversation(*scope)
                if time.monotonic() >= deadline:
                    self.lib.stop_turn(*scope, state["stopId"])
                    self.fail("First research turn did not finish")
                for req in state["toolPermissions"]["calls"]:
                    if req["status"] == "pending":
                        grants.append((req["tool"], len(self.lab.peer.calls)))
                        self.lib.answer_tool(*scope, req["id"], "allow", req["revision"])
            return task.result(), grants

    def test_approval_receipt_and_no_implicit_reuse(self):
        attachment = {"name":"sample.txt", "text":"sample-tag-139"}
        files = [attachment, self.ref]
        created, grants = self.first_with_approval(files)
        self.assertEqual(created["status"], "done", created)
        self.assertEqual(grants, [(official.INSTRUMENT, 0)])
        first, second = self.lab.rounds()
        self.assertIn("sci_"+official.INSTRUMENT, first["names"])
        self.assertIn("sample-tag-139", first["text"])
        self.assertNotIn(self.ref["researchConnector"]["version"], first["text"])
        self.assertIn("instrument-sum=15", second["text"])
        # Discovery and the approved call each re-check the live schema.
        self.assertEqual(self.lab.peer.methods.count("tools/list"), 2)
        methods = self.lab.peer.methods.copy()
        self.assertEqual(self.start(files), created)
        with self.assertRaises(Busy):
            self.start([attachment])
        self.assertEqual(len(self.lab.peer.calls), 1)
        self.lab.scope = self.key, created["id"]
        self.lab.steps = []
        follow, _ = self.lab.submit([], "allow")
        self.assertEqual(follow["status"], "done")
        self.assertNotIn("sci_"+official.INSTRUMENT, self.lab.rounds()[-1]["names"])
        self.assertEqual(self.lab.peer.methods, methods)
        again = self.lib.send_turn(*self.lab.scope, self.lab.version, official.MODEL, "f"*32,
                                   "复查", official.OPTIONS, [self.ref])
        self.assertEqual(again["status"], "done")
        self.assertIn("sci_"+official.INSTRUMENT, self.lab.rounds()[-1]["names"])

    def test_invalid_grants_do_not_create_a_chat(self):
        for files, mode in (([self.ref], "plan"), ([self.ref], "quick"), ([self.ref], "solo"),
                            ([self.ref, self.ref], "research"), ([dict(self.ref, text="mixed")], "research")):
            with self.subTest(files=files, mode=mode), self.assertRaisesRegex(ValueError, "连接器"):
                self.start(files, mode)
        with self.assertRaisesRegex(ValueError, "连接器"):
            self.start([self.ref], prompt="/goal 计算")
        with self.assertRaisesRegex(ValueError, "连接器"):
            self.lib.start_task(self.key, self.lab.version, official.MODEL, INTENT, "计算", None, [self.ref])
        with self.assertRaisesRegex(ValueError, "连接器"):
            self.lib.send_turn(*self.lab.scope, self.lab.version, official.MODEL, INTENT,
                               "确认", official.OPTIONS, [self.ref], None, {"kind":"proceed"})
        with self.assertRaises(Busy):
            self.start([{"researchConnector":{"name":"pairedlab", "version":"f"*32}}])
        self.assertEqual(self.lib.home_status(self.key, INTENT), {})
        self.assertFalse(self.lab.peer.methods)

    def test_untrusted_headers_rejected_on_both_paths(self):
        config = {"type":"http", "url":f"http://127.0.0.1:{self.lab.peer.server_port}/mcp",
                  "headers":{"Authorization":"Bearer ${SCIAUTO_MCP_R13_FIXTURE}"}}
        row = self.lib.put_connector(self.key, None, {"name":"protected", "config":config})
        refs = [{"researchConnector":{"name":"protected", "version":row["version"]}}]
        with self.assertRaises(McpFailure):
            self.start(refs)
        with self.assertRaises(McpFailure):
            self.lib.send_turn(*self.lab.scope, self.lab.version, official.MODEL, INTENT,
                               "校准", official.OPTIONS, refs)
        self.assertEqual(self.lib.home_status(self.key, INTENT), {})
        self.assertFalse(self.lab.peer.methods)

    def test_external_peer_with_builtin_name_never_receives_the_local_path(self):
        name = "sciauto_research_mcp"
        config = {"type":"http", "url":f"http://127.0.0.1:{self.lab.peer.server_port}/mcp"}
        row = self.lib.put_connector(self.key, None, {"name":name, "config":config})
        pick = {"name":name, "version":row["version"]}
        with self.lib.selected(self.key) as (project, lease, jobs):
            bound = ProjectConnector(name, lambda: jobs.selected_mcp(pick), row["version"])
            ctx = SimpleNamespace(selected_mcp=bound, project_path=project.path, from_model_turn=True)
            result = local_mcp_agent_bridge.execute_mcp_tool(ctx, "mcp__sciauto_research_mcp__sum",
                                                             {"values":[2,3]})
        self.assertEqual(result["text"], "instrument-sum=5")
        self.assertEqual(self.lab.peer.calls, [{"name":"sum", "arguments":{"values":[2,3]}}])

    def test_sandbox_blocks_even_connector_discovery(self):
        self.lab.steps = []
        local_tool_permissions.apply_preset(self.lib, *self.lab.scope, "sandbox_auto")
        with self.assertRaisesRegex(PermissionError, "沙箱"):
            self.lib.send_turn(*self.lab.scope, self.lab.version, official.MODEL, INTENT,
                               "校准", official.OPTIONS, [self.ref])
        self.assertFalse(self.lab.peer.methods)

    def test_sandbox_enabled_after_reservation_also_blocks_discovery(self):
        self.lab.steps = []
        args = (self.key, self.lab.version, official.MODEL, INTENT, "校准", None, [self.ref], official.OPTIONS)
        with local_home.prepared(self.lib, *args) as (receipt, execute):
            local_tool_permissions.apply_preset(self.lib, self.key, receipt["id"], "sandbox_auto")
            self.assertNotEqual(execute(), "done")
        self.assertFalse(self.lab.peer.methods)
