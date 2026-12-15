"""Offline research-turn tests using the host approval store and an isolated model stub."""
from contextlib import contextmanager
from dataclasses import replace
import json
from pathlib import Path
import sqlite3
import tempfile
from types import SimpleNamespace as NS
import unittest
from unittest.mock import patch

from workbench import agent_tools, jobs, parallel_subagents, research_turn, tool_permissions, turn_permission, turns
from workbench.event_log import host_control_write_scope, host_db_tx_scope


TOOL = "sciauto_delegate_subagent"


class TurnDiagnostics(unittest.TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        (self.root / ".sciauto").mkdir()
        db = self.db = sqlite3.connect(self.root / ".sciauto" / "project.sqlite3")
        self.addCleanup(db.close)
        db.row_factory = sqlite3.Row
        db.execute("CREATE TABLE jobs(id TEXT PRIMARY KEY, chat TEXT, actor TEXT, generation INTEGER)")
        db.execute("INSERT INTO jobs VALUES ('test-diagnostic','chat','actor',1)")
        model = NS(id="test-offline")
        self.task = jobs.Task("test-diagnostic", NS(sid="actor", generation=1), "chat",
                              NS(items=[model]), model, "private-draft", project_path=self.root,
                              turn={"options":{"mode":"research"}, "maxRequests":4})
        self.who = tool_permissions.scope(self.task.chat, self.task.lease)
        self.enterContext(patch.dict(agent_tools._TASK_BINDINGS))
        agent_tools.bind_task_db(db, self.task)
        self.project = NS(path=self.root, db=self.root / ".sciauto" / "project.sqlite3", transaction=self.transaction)
        self.host = NS(project=self.project, live=NS(check=lambda:None),
                       _check=lambda conn, task: turn_permission.validate(conn, task.id))
        self.body = dict(model=model.id, messages=[dict(role="user", content=self.task.prompt)],
                         tools=[{"name":TOOL}, {"name":"sciauto_read_file"}])
        self.asked = []
        self.sent = []
        self.children = []

    @contextmanager
    def transaction(self, **kwargs):
        with host_control_write_scope(self.project.db), host_db_tx_scope(self.project.db), self.db:
            yield self.db

    def simulate(self, decision, *, pressure=0.10, errors=True, steps=2):
        def answer():
            row = self.db.execute("SELECT * FROM tool_requests WHERE status='pending'").fetchone()
            self.assertIsNotNone(row)
            self.assertEqual(row["tool"], TOOL)
            self.asked.append(json.loads(row["input"]))
            if decision == "timeout":
                self.enterContext(patch.object(tool_permissions, "time", return_value=row["expires"] + 1))
                return
            with self.transaction():
                tool_permissions.answer(self.db, self.who, row["id"], decision, row["revision"])

        def request(payload):
            if parallel_subagents.current_lane.get():
                self.children.append(payload)
                return "end_turn", [dict(type="text", text="check-input-schema")]
            self.sent.append(payload)
            if len(self.sent) <= steps:
                return "tool_use", [dict(type="tool_use", id=f"read-{len(self.sent)}",
                                          name="sciauto_read_file", input={"path":f"private-{len(self.sent)}.csv"})]
            return "end_turn", [dict(type="text", text="main finished")]

        original = agent_tools.execute_tool

        def execute(ctx, name, args):
            if name == "sciauto_read_file":
                return json.dumps(dict(ok=not errors, content="private-record"))
            return original(ctx, name, args)

        def approve(call):
            if call["name"] == TOOL:
                if decision == "automatic":
                    return True
                return turn_permission.wait(self.host, self.task, call, self.body)

        with patch.object(turn_permission, "sleep", side_effect=lambda _: answer()), \
             patch.object(agent_tools, "execute_tool", side_effect=execute), \
             patch.object(research_turn, "_live_utilization_ratio", return_value=pressure), \
             patch.object(research_turn, "_sync_boundary_progress"):
            return research_turn.run(self.task, self.body, request, lambda:None, approve=approve,
                                     record_result=lambda r: jobs.Jobs._tool_result(self.host, self.task, r))

    def test_double_failure_forces_consent_even_with_allow_and_reserves_final_request(self):
        tool_permissions.set_policy(self.db, self.who, TOOL, "allow", 0)
        reply = self.simulate("allow")
        self.assertEqual(len(self.asked), 1)
        self.assertEqual(self.asked[0]["justification_category"], "deadlock_pivot")
        self.assertEqual(len(self.children), 1)
        child = self.children[0]
        self.assertNotIn("tools", child)
        self.assertNotIn("private", json.dumps(child))
        self.assertEqual(child["model"], self.task.model.id)
        self.assertEqual(len(self.sent) + len(self.children), 4)
        self.assertNotIn("tools", self.sent[-1])
        self.assertIn("check-input-schema", json.dumps(self.sent[-1]))
        self.assertEqual(len(reply.delegations), 1)
        self.assertEqual(reply.final[0]["text"], "main finished")

    def test_soft_pressure_decline_is_not_a_failure_or_a_charge_and_never_reasks(self):
        reply = self.simulate("deny", pressure=.78, errors=False)
        self.assertEqual([x["justification_category"] for x in self.asked], ["clean_context_window"])
        self.assertEqual(reply.final[0]["text"], "main finished")
        self.assertEqual(reply.consecutive_failures, 0)
        self.assertEqual(self.children, [])
        self.assertIn("tools", self.sent[-1])
        turn_permission.validate(self.db, self.task.id)
        self.assertEqual(self.db.execute("SELECT status FROM tool_requests").fetchone()[0], "denied")
        tool_permissions.request(self.db, self.who, self.task.id, "ordinary", TOOL, {})
        self.db.execute("UPDATE tool_requests SET status='denied'")
        with self.assertRaises(tool_permissions.ToolDenied):
            turn_permission.validate(self.db, self.task.id)

    def test_only_one_call_left_for_main_reply(self):
        self.task.turn["maxRequests"] = 3
        self.simulate("allow")
        self.assertFalse(self.asked or self.children)

    def test_isolated_error_is_not_a_deadlock(self):
        self.simulate("allow", steps=1)
        self.assertFalse(self.asked or self.children)

    def test_expired_optional_approval_does_not_interrupt_or_claim_success(self):
        reply = self.simulate("timeout")
        self.assertEqual(len(self.asked), 1)
        self.assertFalse(self.children)
        self.assertEqual(reply.final[0]["text"], "main finished")
        with self.transaction():
            turn_permission.validate(self.db, self.task.id)
            turn_permission.settle(self.db, self.task.id, "done")
        self.assertEqual(self.db.execute("SELECT status FROM tool_requests").fetchone()[0], "expired")

    def test_unconditional_boolean_approval_cannot_dispatch_a_diagnostic(self):
        reply = self.simulate("automatic", pressure=.78, errors=False)
        self.assertFalse(self.children)
        self.assertIn("未批准", json.dumps(self.sent[-1], ensure_ascii=False))
        self.assertEqual(reply.final[0]["text"], "main finished")

    def test_accepted_context_diagnostic_uses_project_threshold_and_has_one_round(self):
        self.task.turn["handoffPolicy"] = {"softWatermarkPct": 66, "hardWatermarkPct": 80}
        reply = self.simulate("allow", pressure=.71, errors=False, steps=1)
        self.assertEqual([r["justification_category"] for r in self.asked], ["clean_context_window"])
        self.assertEqual(len(self.children), 1)
        self.assertEqual(len(reply.delegations), 1)

    def test_forged_host_request_and_replay_are_rejected_and_new_job_asks_again(self):
        request = turn_permission.DiagnosticRequest(dict(role="x", objective="synthetic"))
        with self.assertRaises(tool_permissions.ToolDenied):
            turn_permission.wait(self.host, self.task, dict(request), self.body)

        def answer(_):
            row = self.db.execute("SELECT * FROM tool_requests WHERE status='pending'").fetchone()
            self.assertIsNotNone(row)
            self.asked.append(row["id"])
            with self.transaction():
                tool_permissions.answer(self.db, self.who, row["id"], "allow", row["revision"])

        with patch.object(turn_permission, "sleep", side_effect=answer):
            self.assertTrue(turn_permission.wait(self.host, self.task, request, self.body))
            with self.assertRaises(PermissionError):
                turn_permission.wait(self.host, self.task, request, self.body)
            other = replace(self.task, id="second-job")
            self.db.execute("INSERT INTO jobs VALUES (?, 'chat', 'actor', 1)", (other.id,))
            self.assertTrue(turn_permission.wait(self.host, other, request, self.body))
        self.assertEqual(len(set(self.asked)), 2)
        with self.transaction():
            row = tool_permissions.get(self.db, self.who, self.asked[-1])
            tool_permissions.answer(self.db, self.who, row["id"], "revoke", row["revision"])
        with self.assertRaises(tool_permissions.ToolDenied):
            turn_permission.validate(self.db, other.id)

    def test_pack_refresh_updates_approval_menu_before_real_parallel_dispatch(self):
        self.task.catalogue.items.append(NS(id="other-offline"))
        agent_tools._TASK_BINDINGS[self.task.id]["project_id"] = "fixture"
        opts = dict(mode="research", effort="default", chatId="chat", projectId="fixture",
                    workspacePath=str(self.root))
        body = turns.configure(self.body | {"messages":[dict(role="user", content="说明原则")]}, opts)
        parallel = "sciauto_delegate_parallel"
        self.assertNotIn(parallel, [t["name"] for t in body["tools"]])
        tasks = [dict(role="辅助分析", objective="分析 " + item.id, model=item.id,
                      justification_category="parallel_speedup", data_access_level="none")
                 for item in self.task.catalogue.items]
        actions = iter([("sciauto_activate_toolpack", {"packs":["parallel_agents"]}),
                        (parallel, {"tasks":tasks})])

        def request(payload):
            if parallel_subagents.current_lane.get():
                self.children.append(payload["model"])
                return "end_turn", [dict(type="text", text="synthetic result")]
            action = next(actions, None)
            if action is None:
                return "end_turn", [dict(type="text", text="main finished")]
            name, args = action
            self.assertIn(name, [t["name"] for t in payload["tools"]])
            return "tool_use", [dict(type="tool_use", id=name, name=name, input=args)]

        def answer(_):
            row = self.db.execute("SELECT * FROM tool_requests WHERE status='pending'").fetchone()
            with self.transaction():
                tool_permissions.answer(self.db, self.who, row["id"], "allow", row["revision"])

        with patch.object(turn_permission, "sleep", side_effect=answer):
            reply = research_turn.run(
                self.task, body, request, lambda:None,
                approve=lambda call: turn_permission.wait(self.host, self.task, call, body),
                record_result=lambda result: jobs.Jobs._tool_result(self.host, self.task, result))
        self.assertCountEqual(self.children, ["test-offline", "other-offline"])
        self.assertEqual(len(reply.delegations), 2)

    def test_denied_policy_suppresses_diagnosis(self):
        tool_permissions.set_policy(self.db, self.who, TOOL, "deny", 0)
        reply = self.simulate("allow")
        self.assertFalse(self.asked or self.children)
        self.assertEqual(reply.final[0]["text"], "main finished")

    def test_no_diagnostic_on_hard_watermark_or_disabled_review(self):
        self.simulate("allow", pressure=.95, errors=False)
        self.assertFalse(self.asked or self.children)
        self.sent.clear()
        self.task.turn["reviewerPolicy"] = {"mode":"off"}
        self.simulate("allow")
        self.assertFalse(self.asked or self.children)
