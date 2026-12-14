"""Exercise real files, SQLite receipts and resumptions in isolated projects."""
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from workbench import agent_tools, dag_executor as dag, dag_receipts


class DagWaveRecovery(unittest.TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.ctx = agent_tools.ToolContext(project_path=self.root, chat_id="chat", job_id="job")
        self.nodes = [dict(id=name, tool="sciauto_write_file", outputs=["same.txt"],
                           args={"path": "same.txt", "content": name}) for name in ("early", "last")]

    def run_dag(self, action="resume", **args):
        return dag.execute_dag_workflow(self.ctx, dict(workflow_id="study", action=action, **args))

    def dispatches(self, node):
        return [e["operationId"] for e in dag_receipts.history(self.root, "study", node)
                if e["kind"] == "dispatch"]

    def test_last_writer_stays_current_across_resume_and_external_edit(self):
        result = self.run_dag("execute", nodes=self.nodes)
        self.assertEqual([w["nodes"] for w in result["waves"]], [["early"], ["last"]])
        self.assertNotEqual(result["outputDigests"]["early"], result["outputDigests"]["last"])
        for _ in range(3):
            self.assertEqual(self.run_dag()["waves"], [])
        target = self.root / "same.txt"
        target.write_text("external")
        self.assertEqual([w["nodes"] for w in self.run_dag()["waves"]], [["last"]])
        self.assertEqual(target.read_text(), "last")
        self.assertEqual(self.run_dag()["waves"], [])
        self.assertEqual(len(self.dispatches("early")), 1)
        self.assertEqual(len(self.dispatches("last")), 2)

    def test_deleted_writer_cannot_hide_missing_output_of_surviving_node(self):
        self.nodes.append(dict(id="other", tool="sciauto_write_file", args={"path": "other", "content": "ok"}))
        self.run_dag("execute", nodes=self.nodes)
        dag.mutate_workflow_graph(self.root, "study", "delete_node", node_id="last")
        (self.root / "same.txt").rename(self.root / "moved.txt")
        self.assertEqual([w["nodes"] for w in self.run_dag()["waves"]], [["early"]])
        self.assertEqual((self.root / "same.txt").read_text(), "early")
        self.assertEqual((self.root / "moved.txt").read_text(), "last")

    def test_retargeted_writer_releases_old_path(self):
        self.run_dag("execute", nodes=self.nodes)
        dag.mutate_workflow_graph(self.root, "study", "update_node", node_id="last",
                                  node_spec=dict(outputs=["new"], args={"path": "new", "content": "last"}))
        self.assertEqual(self.run_dag()["status"], "complete")
        self.assertEqual((self.root / "same.txt").read_text(), "early")
        self.assertEqual((self.root / "new").read_text(), "last")
        self.assertEqual(self.run_dag()["waves"], [])

    def interrupt_overwrite(self):
        save = dag.save_workflow_state

        def interrupt(root, state):
            if "last" in state["done"]:
                raise OSError("checkpoint unavailable")
            return save(root, state)

        with patch.object(dag, "save_workflow_state", interrupt), self.assertRaisesRegex(OSError, "checkpoint"):
            self.run_dag("execute", nodes=self.nodes)
        self.assertEqual(dag.load_workflow_state(self.root, "study")["done"], ["early"])

    def test_interrupted_overwrite_does_not_replay_previous_writer(self):
        self.interrupt_overwrite()
        self.assertEqual(self.run_dag()["status"], "complete")
        self.assertEqual((self.root / "same.txt").read_text(), "last")
        self.assertEqual(self.run_dag()["waves"], [])
        for node in self.nodes:
            self.assertEqual(len(self.dispatches(node["id"])), 1)

    def test_unverified_overwrite_preserves_later_manual_change(self):
        self.interrupt_overwrite()
        target = self.root / "same.txt"
        target.write_text("manual")
        for _ in range(2):
            self.assertEqual(self.run_dag()["nodeStates"], {"last": "effect_unknown"})
            self.assertEqual(target.read_text(), "manual")
        self.assertEqual(self.run_dag("rerun_node", node_id="last")["status"], "complete")
        self.assertEqual(target.read_text(), "last")
        self.assertEqual(len(self.dispatches("early")), 1)

    def test_non_boolean_success_cannot_release_downstream_nodes(self):
        self.nodes[0].pop("outputs")
        self.nodes[1]["after"] = ["early"]
        with patch.object(agent_tools, "execute_tool", return_value='{"ok": "false"}') as send:
            result = self.run_dag("execute", nodes=self.nodes)
            self.assertEqual(result["nodeStates"], {"early": "effect_unknown"})
            self.assertFalse(result["done"])
            self.assertEqual(self.run_dag()["nodeStates"], {"early": "effect_unknown"})
            send.assert_called_once()

    def test_timeout_without_success_flag_is_not_a_retryable_failure(self):
        with patch.object(agent_tools, "execute_tool", return_value='{"error": "timed out"}') as send:
            self.assertEqual(self.run_dag("execute", nodes=self.nodes)["nodeStates"], {"early": "effect_unknown"})
            self.assertEqual(self.run_dag()["nodeStates"], {"early": "effect_unknown"})
            send.assert_called_once()

    def test_recovery_queries_a_callable_even_if_its_cache_is_empty(self):
        class Lookup(dict):
            def __call__(self, ctx, operation):
                self[operation] = ctx.call_id
                return dict(operationId=operation, ok=True)

        lookup = Lookup()
        self.ctx.dag_reconcilers = {"sciauto_write_file": lookup}
        self.nodes[0].pop("outputs")
        self.nodes[1]["requiresHumanApproval"] = True
        with patch.object(agent_tools, "execute_tool", side_effect=TimeoutError()) as send:
            self.run_dag("execute", nodes=self.nodes)
            self.assertEqual(self.run_dag()["done"], ["early"])
            self.assertEqual(list(lookup), self.dispatches("early"))
            send.assert_called_once()

    def test_active_workflow_preserves_origin_chat(self):
        self.run_dag("execute", nodes=self.nodes)
        self.assertEqual(dag.list_active_workflows(self.root, "other"), [])
        row = dag.list_active_workflows(self.root, "chat")[0]
        self.assertEqual(row.get("chatId"), "chat")
        self.assertTrue(row["hasCompletedOutputs"])
        state = dag.load_workflow_state(self.root, "study")
        self.assertEqual(row["workflowRevision"], dag.workflow_revision(state))
        state["tasks"]["early"]["args"]["content"] = "changed"
        self.assertNotEqual(row["workflowRevision"], dag.workflow_revision(state))

    def test_gate_override_keeps_output_contract_of_legacy_pending_action(self):
        self.nodes[0]["requiresHumanApproval"] = True
        self.nodes[1]["after"] = ["early"]
        self.run_dag("execute", nodes=self.nodes)
        state = dag.load_workflow_state(self.root, "study")
        state.pop("retryActions")
        self.assertFalse(dag.list_active_workflows(self.root, "chat")[0]["hasCompletedOutputs"])
        dag.approve_gate(self.root, state, "early", override_args={"path": "same.txt", "content": "edited"})
        self.assertEqual(state["pending"][0]["outputs"], ["same.txt"])
        self.assertEqual(state["pending"][0]["args"]["content"], "edited")

    def test_batch_approval_can_fail_without_persisting_a_partial_gate(self):
        for node in self.nodes:
            node.update(requiresHumanApproval=True)
        self.run_dag("execute", nodes=self.nodes)
        state = dag.load_workflow_state(self.root, "study")
        dag.approve_gate(self.root, state, "early")
        with self.assertRaises(ValueError):
            dag.approve_gate(self.root, state, "missing")
        self.assertIn("early", state["approvedGates"])
        self.assertEqual(dag.load_workflow_state(self.root, "study")["approvedGates"], {})
