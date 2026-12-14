"""Persist edits between runs and verify the actual files produced on resume."""
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from workbench import agent_tools, dag_executor as dag, goal_plan


def writer(name, content, *after):
    path = name + ".txt"
    return dict(id=name, tool="sciauto_write_file", after=list(after), outputs=[path],
                args={"path": path, "content": content})


class GraphEditTests(unittest.TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.ctx = agent_tools.ToolContext(project_path=self.root, chat_id="chat", job_id="job")
        self.nodes = [writer("source", "v1"), writer("summary", "old", "source"), writer("other", "stay")]
        result = self.run_dag("execute", nodes=self.nodes)
        self.assertEqual(result["status"], "complete", result)
        self.original = self.state()["nodeReceipts"]

    def run_dag(self, action, **args):
        return dag.execute_dag_workflow(self.ctx, dict(workflow_id="study", action=action, **args))

    def state(self):
        return dag.load_workflow_state(self.root, "study")

    def edit(self, node, **spec):
        dag.mutate_workflow_graph(self.root, "study", "update_node", node_id=node, node_spec=spec)

    def test_completed_leaf_edit_retires_the_old_result_before_resume(self):
        self.edit("summary", args={"path": "summary.txt", "content": "new"})
        state = self.state()
        self.assertEqual(state["status"], "ready")
        self.assertNotIn("summary", state["done"])
        for slot in ("nodeReceipts", "outputDigests", "nodeOutputs"):
            self.assertNotIn("summary", state[slot])
        snapshot = state["historicalSnapshots"]["summary"][-1]
        self.assertEqual(snapshot["detail"]["result"]["operationId"], self.original["summary"]["operationId"])
        self.assertEqual(self.run_dag("resume")["status"], "complete")
        self.assertEqual((self.root / "summary.txt").read_text(), "new")

    def test_downstream_edit_survives_upstream_edit_and_restart(self):
        self.edit("summary", args={"path": "summary.txt", "content": "updated"})
        self.edit("source", args={"path": "source.txt", "content": "v2"})
        state = dag.run_workflow_from_rpc(self.root, "study")
        self.assertEqual(state["status"], "complete")
        self.assertEqual((self.root / "source.txt").read_text(), "v2")
        self.assertEqual((self.root / "summary.txt").read_text(), "updated")
        self.assertEqual(state["nodeReceipts"]["other"], self.original["other"])
        self.assertEqual(len(state["historicalSnapshots"]["summary"]), 1)
        self.assertFalse(self.run_dag("resume")["waves"])

    def test_rename_does_not_repeat_a_successful_branch(self):
        self.edit("source", title="Edited display name")
        self.assertEqual(self.state()["tasks"]["source"]["title"], "Edited display name")
        self.assertFalse(self.run_dag("resume")["waves"])
        self.assertEqual(self.state()["nodeReceipts"], self.original)

    def test_reverting_dependency_does_not_replay_an_older_generation(self):
        for dependency in ("other", "source"):
            self.edit("summary", after=[dependency])
            self.assertEqual(self.run_dag("resume")["status"], "complete")
        receipts = self.state()["nodeReceipts"]
        self.assertNotEqual(receipts["summary"]["operationId"], self.original["summary"]["operationId"])
        for key in ("other", "source"):
            self.assertEqual(receipts[key], self.original[key])

    def test_reusing_deleted_node_id_requires_new_evidence(self):
        dag.mutate_workflow_graph(self.root, "study", "delete_node", node_id="summary")
        dag.mutate_workflow_graph(self.root, "study", "add_node", node_spec=self.nodes[1])
        self.assertEqual(self.run_dag("resume")["status"], "complete")
        receipt = self.state()["nodeReceipts"]["summary"]
        self.assertNotEqual(receipt["operationId"], self.original["summary"]["operationId"])

    def test_unchanged_output_contract_survives_a_node_edit(self):
        self.edit("summary", args={"path": "different.txt", "content": "changed"})
        result = self.run_dag("resume")
        self.assertEqual(result["nodeStates"].get("summary"), "failed")
        self.assertNotIn("summary", result["done"])
        self.assertEqual((self.root / "summary.txt").read_text(), "old")

    def test_explicit_rerun_with_identical_file_bytes_is_verifiable(self):
        result = self.run_dag("rerun_node", node_id="summary")
        self.assertEqual(result["status"], "complete")
        receipt = self.state()["nodeReceipts"]["summary"]
        self.assertNotEqual(receipt["operationId"], self.original["summary"]["operationId"])
        self.assertEqual(receipt["outputDigests"], self.original["summary"]["outputDigests"])

    def test_reordering_edits_does_not_restore_the_old_destination(self):
        self.edit("summary", args={"path": "new.txt", "content": "updated"}, outputs=["new.txt"])
        self.edit("source", after=["other"])
        result = self.run_dag("resume")
        self.assertEqual(result["status"], "complete")
        self.assertEqual((self.root / "new.txt").read_text(), "updated")
        self.assertEqual((self.root / "summary.txt").read_text(), "old")
        self.assertEqual(set(self.state()["outputDigests"]["summary"]), {"new.txt"})

    def test_acknowledging_the_wrong_file_contents_does_not_prove_a_write(self):
        def wrong_write(ctx, tool, args):
            (self.root / args["path"]).write_text("bad")
            return json.dumps(dict(ok=True, path=args["path"], bytes=3))

        with patch.object(agent_tools, "execute_tool", wrong_write):
            result = self.run_dag("rerun_node", node_id="summary")
        self.assertEqual(result["status"], "blocked")
        self.assertNotIn("summary", result["done"])

    def test_dependency_edit_revokes_approval_without_rerunning_siblings(self):
        self.edit("summary", requiresHumanApproval=True)
        self.assertEqual(self.run_dag("resume")["status"], "awaiting_human_gate")
        dag.mutate_workflow_graph(self.root, "study", "approve_gate", node_id="summary")
        self.assertEqual(self.run_dag("resume")["status"], "complete")
        self.edit("source", args={"path": "source.txt", "content": "v3"})
        result = self.run_dag("resume")
        self.assertEqual(result["status"], "awaiting_human_gate")
        self.assertNotIn("summary", result["approvedGates"])
        self.assertEqual(self.state()["nodeReceipts"]["other"], self.original["other"])


class PendingEditTests(unittest.TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.ctx = agent_tools.ToolContext(project_path=self.root, chat_id="c", job_id="j")
        self.nodes = [writer("draft", "first"), writer("review", "second", "draft"), writer("other", "third")]
        for row in self.nodes:
            row["requiresHumanApproval"] = True
        state = dag._build_or_merge_workflow_state(self.root, self.ctx, dict(workflow_id="pending", nodes=self.nodes))
        dag.save_workflow_state(self.root, state)

    def mutate(self, action, node="draft", **spec):
        return dag.mutate_workflow_graph(self.root, "pending", action, node_id=node, node_spec=spec)[0]

    def test_upstream_change_requires_fresh_approval_even_before_the_first_run(self):
        for key in ("review", "other", "draft"):
            self.mutate("approve_gate", key)
        self.mutate("update_node", args={"path": "draft.txt", "content": "second version"})
        self.mutate("approve_gate")
        result = dag.run_workflow_from_rpc(self.root, "pending")
        self.assertEqual(result["status"], "awaiting_human_gate")
        self.assertEqual(result["nodeStates"]["review"], "awaiting_human_gate")
        self.assertFalse((self.root / "review.txt").exists())
        self.assertEqual((self.root / "other.txt").read_text(), "third")

    def test_pending_only_legacy_outputs_survive_argument_edit(self):
        state = dag.load_workflow_state(self.root, "pending")
        state.pop("retryActions")
        state["tasks"]["draft"].pop("outputs", None)
        dag.save_workflow_state(self.root, state)
        edited = self.mutate("update_node", args={"path": "wrong.txt", "content": "changed"})
        self.assertEqual(edited["retryActions"]["draft"]["outputs"], ["draft.txt"])
        self.mutate("approve_gate")
        result = dag.run_workflow_from_rpc(self.root, "pending")
        self.assertEqual(result["nodeStates"]["draft"], "failed")

    def test_gate_status_tracks_remaining_waiting_nodes(self):
        dag.run_workflow_from_rpc(self.root, "pending")
        state = self.mutate("update_node", requiresHumanApproval=False)
        self.assertNotIn("draft", state["nodeStates"])
        self.assertEqual(state["status"], "awaiting_human_gate")
        state = self.mutate("toggle_breakpoint", "other")
        self.assertEqual(state["status"], "ready")
        self.assertEqual(dag.list_active_workflows(self.root, "c")[0]["gatedNodes"], [])

    def test_invalid_edits_leave_the_checkpoint_unchanged(self):
        before = dag.load_workflow_state(self.root, "pending")
        for spec in (dict(after=["draft"]), dict(after=["review"]), dict(after=["unknown"]),
                     dict(tool="sciauto_dag_workflow"), dict(after="other"), dict(args=["bad"]),
                     dict(outputs=["../outside"])):
            with self.subTest(spec=spec):
                with self.assertRaises(ValueError):
                    self.mutate("update_node", title="should not persist", **spec)
                self.assertEqual(dag.load_workflow_state(self.root, "pending"), before)

    def test_delete_replaces_a_dependency_in_order_without_duplicates(self):
        self.mutate("add_node", "finish", **writer("finish", "last", "other", "review", "draft"))
        state = self.mutate("delete_node", "review")
        self.assertEqual(state["tasks"]["finish"]["after"], ["other", "draft"])
        self.assertNotIn("review", state["retryActions"])
        self.assertEqual([row["id"] for row in state["pending"]], ["draft", "other", "finish"])

    def test_repeated_definition_cannot_change_an_approved_output_contract(self):
        self.mutate("approve_gate", "draft")
        self.nodes[0]["outputs"] = ["other.txt"]
        with self.assertRaises(ValueError):
            dag.execute_dag_workflow(self.ctx, dict(workflow_id="pending", action="execute", nodes=self.nodes))
        self.assertFalse((self.root / "draft.txt").exists())

    def test_toggle_off_revokes_an_existing_approval(self):
        self.mutate("approve_gate")
        state = self.mutate("toggle_breakpoint")
        self.assertNotIn("draft", state["approvedGates"])
        self.assertNotIn("requiresHumanApproval", state["tasks"]["draft"])

    def test_gate_override_invalidates_preapproval_of_dependent_action(self):
        self.mutate("approve_gate", "review")
        dag.mutate_workflow_graph(self.root, "pending", "approve_gate", node_id="draft",
                                  override_args={"path": "draft.txt", "content": "revised"})
        state = dag.run_workflow_from_rpc(self.root, "pending")
        self.assertEqual((self.root / "draft.txt").read_text(), "revised")
        self.assertNotIn("review", state["approvedGates"])
        self.assertFalse((self.root / "review.txt").exists())

    def test_single_gate_approval_does_not_clear_other_waits(self):
        dag.run_workflow_from_rpc(self.root, "pending")
        state = self.mutate("approve_gate")
        self.assertEqual(state["status"], "awaiting_human_gate")
        self.assertEqual(dag.list_active_workflows(self.root, "c")[0]["gatedNodes"], ["other"])

    def test_conflicting_node_identifiers_are_rejected_before_writes(self):
        before = dag.load_workflow_state(self.root, "pending")
        with self.assertRaises(ValueError):
            self.mutate("update_node", id="other", title="conflict")
        self.assertEqual(dag.load_workflow_state(self.root, "pending"), before)

    def test_duplicate_definition_never_overwrites_the_first_contract(self):
        duplicate = dict(self.nodes[0], outputs=["other.txt"])
        with self.assertRaises(ValueError):
            dag.execute_dag_workflow(self.ctx, dict(workflow_id="new", action="execute", nodes=self.nodes + [duplicate]))
        with self.assertRaises(FileNotFoundError):
            dag.load_workflow_state(self.root, "new")

    def test_unnamed_preview_does_not_merge_a_real_workflow_with_the_preview_id(self):
        state = dag.load_workflow_state(self.root, "pending")
        state["id"] = "preview_wf"
        dag.save_workflow_state(self.root, state)
        nodes = [writer("input", "tmp"), writer("output", "tmp", "input")]
        preview = dag.execute_dag_workflow(self.ctx, dict(action="plan_validate", nodes=nodes))
        self.assertEqual([node["id"] for node in preview["topology"]["nodes"]], ["input", "output"])
        self.assertEqual(dag.load_workflow_state(self.root, "preview_wf"), state)

    def test_readonly_actions_normalize_before_the_dispatch_lock(self):
        before = set(self.root.rglob("*"))
        result = dag.execute_dag_workflow(self.ctx, dict(action=" STATUS "))
        self.assertEqual([wf["id"] for wf in result["workflows"]], ["pending"])
        self.ctx.plan_mode = True
        denied = dag.execute_dag_workflow(self.ctx, dict(action="execute", nodes=self.nodes))
        self.assertEqual(denied["code"], "PLAN_MODE_READONLY")
        self.assertEqual(set(self.root.rglob("*")), before)

    def test_omitting_action_reuses_unchanged_approved_contract(self):
        self.mutate("approve_gate")
        result = dag.execute_dag_workflow(self.ctx, dict(workflow_id="pending", nodes=self.nodes))
        self.assertIn("draft", result["done"])
        self.assertEqual((self.root / "draft.txt").read_text(), "first")

    def test_explicit_invalid_actions_cannot_execute(self):
        nodes = [writer("start", "new"), writer("end", "new", "start")]
        for action in (None, False, "", 0, [], "unknown"):
            with self.subTest(action=action):
                with self.assertRaisesRegex(ValueError, "动作"):
                    dag.execute_dag_workflow(self.ctx, dict(workflow_id="invalid", action=action, nodes=nodes))
                self.assertFalse((self.root / "start.txt").exists())

    def test_non_string_rerun_target_cannot_resolve_to_a_named_node(self):
        self.mutate("add_node", "True", **writer("True", "named"))
        args = dict(workflow_id="pending", action="rerun_node", node_id=True)
        with self.assertRaisesRegex(ValueError, "节点"):
            dag.execute_dag_workflow(self.ctx, args)
        self.assertFalse((self.root / "True.txt").exists())

    def queue_revision(self):
        args = {"path": "draft.txt", "content": "second version"}
        result = dag.execute_dag_workflow(self.ctx, dict(workflow_id="pending", action="rerun_node",
                                                       node_id="draft", override_args=args))
        self.assertEqual(result["status"], "awaiting_human_gate")

    def test_approval_can_explicitly_restore_the_original_arguments(self):
        self.queue_revision()
        dag.mutate_workflow_graph(self.root, "pending", "approve_gate", node_id="draft",
                                  override_args=self.nodes[0]["args"])
        dag.run_workflow_from_rpc(self.root, "pending")
        self.assertEqual((self.root / "draft.txt").read_text(), "first")

    def test_resubmitting_a_graph_preserves_the_reviewed_retry(self):
        self.queue_revision()
        self.mutate("approve_gate")
        dag.execute_dag_workflow(self.ctx, dict(workflow_id="pending", nodes=self.nodes))
        self.assertEqual((self.root / "draft.txt").read_text(), "second version")

    def test_gate_override_preserves_json_argument_types(self):
        self.mutate("update_node", args={"options": [1]})
        self.mutate("approve_gate", "review")
        state, _ = dag.mutate_workflow_graph(self.root, "pending", "approve_gate", node_id="draft",
                                             override_args={"options": [True]})
        self.assertIs(state["pending"][0]["args"]["options"][0], True)
        self.assertNotIn("review", state["approvedGates"])

    def test_resubmission_cannot_substitute_boolean_for_integer(self):
        self.mutate("update_node", args={"flag": 1})
        self.nodes[0]["args"] = {"flag": True}
        with self.assertRaisesRegex(ValueError, "不能改写"):
            dag.execute_dag_workflow(self.ctx, dict(workflow_id="pending", nodes=self.nodes))

    def test_gate_detail_shows_explicitly_cleared_rerun_arguments(self):
        original = dag.load_workflow_state(self.root, "pending")
        self.assertEqual(goal_plan.inspect_node_detail(original, "draft")["args"], self.nodes[0]["args"])
        dag.execute_dag_workflow(self.ctx, dict(workflow_id="pending", action="rerun_node",
                                                node_id="draft", override_args={}))
        state = dag.load_workflow_state(self.root, "pending")
        detail = goal_plan.inspect_node_detail(state, "draft")
        self.assertEqual(detail["scheduledAction"]["args"], {})
        self.assertEqual(detail["args"], {})
        state.pop("retryActions")
        self.assertEqual(goal_plan.inspect_node_detail(state, "draft")["args"], {})
