"""Session-scoped sandbox dispatch with harmless inputs and observable executor boundaries."""
import json
import os
from pathlib import Path
import tempfile
from types import SimpleNamespace
from uuid import uuid4
import unittest
from unittest.mock import patch

from local_backend import Library
import local_tool_permissions
from workbench import agent_tools, research_turn


class SandboxDispatch(unittest.TestCase):
    def setUp(self):
        self.tmp = self.enterContext(tempfile.TemporaryDirectory())
        self.home = Path(self.tmp)
        self.enterContext(patch.dict(os.environ, {"SCIAUTO_BLIND_VAULT_DIR": str(self.home / "vault")}))
        self.lib = Library(self.home / "library", [])
        self.project = self.lib.create("sandbox")
        self.key = self.project["id"]
        self.chat = self.lib.new_chat(self.key)["id"]
        local_tool_permissions.apply_preset(self.lib, self.key, self.chat, "sandbox_auto")

    def dispatch(self, tool, args):
        with self.lib.selected(self.key) as (project, lease, _jobs):
            ctx = agent_tools.ToolContext(project.path, self.chat, "job", lease=lease, from_model_turn=True)
            return json.loads(agent_tools.execute_tool(ctx, tool, args))

    def test_reopened_session_routes_all_three_executors_to_container(self):
        self.lib = Library(self.home / "library", [])
        calls = [
            ("sciauto_run_python", {"code": "print(2+3)", "use_docker": False}),
            ("sciauto_notebook_cell", {"notebook_path": "result.ipynb", "code": "print(2+3)"}),
            ("sciauto_run_command", {"argv": ["python", "--version"]}),
        ]
        with patch.object(agent_tools, "_host_has_real_scancel", return_value=False), \
             patch.object(agent_tools, "_run_guarded_process") as host, \
             patch.object(agent_tools, "_run_staged_docker_exec", return_value=(0, "5", "")) as container:
            for tool, args in calls:
                with self.subTest(tool=tool):
                    result = self.dispatch(tool, args)
                    self.assertTrue(result.get("ok"), result)
            host.assert_not_called()
            self.assertEqual(container.call_count, 3)

    @unittest.skipUnless(os.environ.get("SCIAUTO_TEST_OFFLINE_SANDBOX") == "1", "requires the local offline image")
    def test_real_research_turn_offline_arithmetic(self):
        with self.lib.selected(self.key) as (project, lease, _jobs):
            task = SimpleNamespace(id=str(uuid4()), chat=self.chat, lease=lease, project_path=project.path, turn={})
            with project.transaction() as db:
                agent_tools.bind_task_db(db, task)
            self.addCleanup(agent_tools._TASK_BINDINGS.pop, task.id, None)
            call = {"id": "local", "name": "sciauto_run_python", "input": {"code": "print(2+3)", "use_docker": False}}
            launch = agent_tools._run_guarded_process
            def offline_only(argv, *args, **kwargs):
                self.assertEqual(argv[:2], ["docker", "run"])
                self.assertEqual(argv[argv.index("--network") + 1], "none")
                self.assertEqual(argv[argv.index("--pull") + 1], "never")
                return launch(argv, *args, **kwargs)
            with patch.object(agent_tools, "_run_guarded_process", side_effect=offline_only) as seen:
                out = research_turn._execute_one_call(research_turn.Reply(), task, call, lambda: project.check(lease), None, None, None)
            result = json.loads(out["content"])
            self.assertTrue(result.get("ok"), result)
            self.assertEqual(result["stdout"].strip(), "5")
            seen.assert_called_once()

    def test_missing_container_never_falls_back_to_host(self):
        with patch.object(agent_tools, "_run_guarded_process") as host, \
             patch.object(agent_tools, "_run_staged_docker_exec", side_effect=FileNotFoundError("offline executor")):
            result = self.dispatch("sciauto_run_python", {"code": "print(5)"})
            self.assertFalse(result.get("ok"), result)
            host.assert_not_called()

    def test_legacy_and_custom_policy_preserve_execution_boundary(self):
        from workbench import tool_permissions as permits
        with self.lib.selected(self.key) as (project, lease, _jobs), project.transaction(write=True) as db:
            who = permits.scope(self.chat, lease)
            db.execute("DELETE FROM tool_permission_presets WHERE " + permits.SCOPE, who)
            db.execute("UPDATE tool_policies SET mode='allow' WHERE " + permits.SCOPE, who)
            self.assertTrue(permits.sandbox_required(db, who))
            self.assertEqual(permits.policy(db, who, "sciauto_read_unknown")["mode"], "deny")
            for name in ("sciauto_run_python", "sciauto_notebook_cell", "sciauto_run_command"):
                db.execute("UPDATE tool_policies SET mode='ask' WHERE " + permits.SCOPE + " AND tool=?", (*who, name))
            self.assertTrue(permits.sandbox_required(db, who))
            self.assertEqual(permits.policy(db, who, "terminal")["mode"], "deny")
            self.assertEqual(permits.policy(db, who, "sciauto_mcp_summary")["mode"], "deny")
        snap = local_tool_permissions.apply_preset(self.lib, self.key, self.chat, "sandbox_auto")
        rev = snap["policies"]["sciauto_run_python"]["revision"]
        edited = local_tool_permissions.set_policy(self.lib, self.key, self.chat, "sciauto_run_python", "ask", rev)
        self.assertTrue(edited["sandboxOnly"])
        self.assertEqual(edited["preset"], "custom")
        local_tool_permissions.apply_preset(self.lib, self.key, self.chat, "ask")
        self.assertFalse(self.lib.conversation(self.key, self.chat)["toolPermissions"]["sandboxOnly"])

    def test_custom_map_does_not_advertise_sandbox(self):
        from workbench import interactive_controls
        names = ["sciauto_run_python", "terminal"]
        modes = interactive_controls.preset_tool_modes("sandbox_auto", names)
        policies = {name: {"mode": mode} for name, mode in modes.items()}
        self.assertEqual(local_tool_permissions.effective_preset(dict.fromkeys(names), policies), "custom")

    @unittest.skipUnless(os.environ.get("SCIAUTO_TEST_OFFLINE_SANDBOX") == "1", "requires the local offline image")
    def test_persistent_notebook_reuses_offline_panel(self):
        self.addCleanup(self.lib.notebooks.close_all)
        with self.lib.selected(self.key) as (project, lease, _jobs):
            ctx = agent_tools.ToolContext(project.path, self.chat, "job", lease=lease, from_model_turn=True,
                                         panel_notebook=lambda **kw: self.lib.agent_notebook(project, lease, **kw))
            for code in ("sandbox_value = 8", "print(sandbox_value+1)"):
                out = json.loads(agent_tools.execute_tool(ctx, "sciauto_persistent_notebook_cell",
                                     {"notebook_path": "result.ipynb", "code": code}))
                self.assertTrue(out["ok"], out)
            self.assertEqual(out["stdout"].strip(), "9")

    def test_direct_connector_rechecks_after_wait_for_workspace(self):
        from contextlib import contextmanager
        from unittest.mock import Mock
        local_tool_permissions.apply_preset(self.lib, self.key, self.chat, "ask")
        from workbench.event_log import get_workspace_guard_lock as real_lock
        first = True
        @contextmanager
        def acquire_after_switch(path):
            local_tool_permissions.apply_preset(self.lib, self.key, self.chat, "sandbox_auto")
            with real_lock(path):
                yield
        def switch_on_entry(path):
            nonlocal first
            if first:
                first = False
                return acquire_after_switch(path)
            return real_lock(path)
        with self.lib.selected(self.key) as (project, lease, _jobs):
            task = SimpleNamespace(id=str(uuid4()), chat=self.chat, lease=lease, project_path=project.path, turn={})
            reply = research_turn.Reply()
            connector = Mock()
            call = {"id": "local", "name": research_turn.MCP["name"], "input": {}}
            with patch("workbench.event_log.get_workspace_guard_lock", side_effect=switch_on_entry), \
                 patch.object(reply, "dispatch") as dispatch, self.assertRaises(PermissionError):
                research_turn._execute_one_call(reply, task, call, lambda: None, connector, None, None)
            dispatch.assert_not_called()
            connector.assert_not_called()

    def test_changed_grant_blocks_execution(self):
        with self.lib.selected(self.key) as (project, lease, _jobs):
            ctx = agent_tools.ToolContext(project.path, self.chat, "job", lease=lease, from_model_turn=True)
            with project.transaction(write=True) as db:
                db.execute("UPDATE grants SET generation=generation+1 WHERE sid=?", (lease.sid,))
            with patch.object(agent_tools, "_run_guarded_process") as process, patch.object(agent_tools, "_run_staged_docker_exec") as staged:
                result = json.loads(agent_tools.execute_tool(ctx, "sciauto_run_python", {"code": "print(5)"}))
                self.assertFalse(result["ok"])
                process.assert_not_called()
                staged.assert_not_called()

    def test_unsupported_tool_cannot_be_auto_granted(self):
        snapshot = self.lib.conversation(self.key, self.chat)["toolPermissions"]
        self.assertEqual(snapshot["preset"], "sandbox_auto")
        self.assertEqual(snapshot["policies"]["sciauto_mcp_summary"]["mode"], "deny")
        with patch.object(agent_tools, "_run_guarded_process") as host:
            result = self.dispatch("sciauto_persistent_notebook_cell", {"notebook_path": "x.ipynb", "code": "print(1)"})
            self.assertFalse(result.get("ok"), result)
            host.assert_not_called()
