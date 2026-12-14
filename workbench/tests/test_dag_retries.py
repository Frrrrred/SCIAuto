"""A failed operation is retried only after its receipt has reached the graph."""
import json
from pathlib import Path
import tempfile
from threading import Event
import unittest
from unittest.mock import patch

from workbench import agent_tools, dag_executor as dag, dag_receipts, goal_plan
from workbench.services import async_jobs


class DagRetries(unittest.TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.ctx = agent_tools.ToolContext(project_path=self.root, chat_id="chat", job_id="job")
        self.node = dict(id="run", tool="sciauto_write_file", args={"path": "result", "content": "ok"})
        self.nodes = [self.node, dict(id="next", tool="sciauto_write_file", after=["run"],
                                      args={"path": "finished", "content": "done"})]

    def run_dag(self, action, **args):
        return dag.execute_dag_workflow(self.ctx, dict(workflow_id="study", action=action, **args))

    def receipt(self):
        return dag.load_workflow_state(self.root, "study")["nodeReceipts"]["run"]

    def control(self, action):
        def apply(state):
            goal_plan.apply_node_action(state, "run", action)
            return state

        dag.update_workflow_state_atomic(self.root, "study", apply)

    def test_skip_then_retry_replaces_a_failed_receipt(self):
        failure = json.dumps(dict(ok=False, error="temporary failure"))
        with patch.object(agent_tools, "execute_tool", return_value=failure):
            self.assertEqual(self.run_dag("execute", nodes=self.nodes)["nodeStates"]["run"], "failed")
        self.control("skip")
        self.control("retry")
        self.assertEqual(self.run_dag("resume")["status"], "complete")
        self.assertEqual((self.root / "finished").read_text(), "done")

    def test_skip_then_retry_never_replaces_an_uncertain_effect(self):
        with patch.object(agent_tools, "execute_tool", side_effect=TimeoutError("no acknowledgement")) as send:
            self.assertEqual(self.run_dag("execute", nodes=self.nodes)["nodeStates"]["run"], "effect_unknown")
            self.control("skip")
            self.control("retry")
            self.assertEqual(self.run_dag("resume")["nodeStates"]["run"], "effect_unknown")
            send.assert_called_once()

    def test_changed_output_invalidates_completed_node(self):
        self.assertEqual(self.run_dag("execute", nodes=self.nodes)["status"], "complete")
        self.assertFalse(self.run_dag("resume")["waves"])
        (self.root / "result").write_text("changed")
        self.assertEqual(self.run_dag("resume")["done"], ["run", "next"])
        self.assertEqual((self.root / "result").read_text(), "ok")

    def test_missing_input_does_not_lose_a_successful_sibling(self):
        for workers in (1, 2):
            with self.subTest(workers=workers), patch(
                "workbench.hooks_pkg.parallel_policy.effective_wave_workers", return_value=workers
            ):
                data = f"data-{workers}"
                target = f"result-{workers}"
                workflow = f"wave{workers}"
                nodes = [dict(id="read", tool="sciauto_read_file", args={"path": data}),
                         dict(id="write", tool="sciauto_write_file", args={"path": target, "content": "ok"})]
                result = dag.execute_dag_workflow(self.ctx, dict(action="execute", workflow_id=workflow,
                                                                 nodes=nodes, max_concurrency=2))
                self.assertEqual(result["nodeStates"], {"read": "failed"})
                self.assertEqual(result["done"], ["write"])
                state = dag.load_workflow_state(self.root, workflow)
                self.assertEqual([e["detail"]["id"] for e in state["events"]], ["read", "write"])
                (self.root / data).write_text("present")
                resumed = dag.execute_dag_workflow(self.ctx, dict(action="resume", workflow_id=workflow))
                self.assertEqual(resumed["status"], "complete")
                self.assertEqual([w["nodes"] for w in resumed["waves"]], [["read"]])

    def test_plan_and_execution_serialize_declared_reads_between_writers(self):
        self.nodes[1].update(inputs=["result"], after=[])
        self.nodes.append(dict(id="other", tool="sciauto_write_file", args={"path": "other", "content": "ok"}))
        plan = self.run_dag("plan_validate", nodes=self.nodes, max_concurrency=3)
        expected = [["run", "other"], ["next"]]
        self.assertEqual([w["nodes"] for w in plan["plannedWaves"]], expected)
        result = self.run_dag("execute", nodes=self.nodes, max_concurrency=3)
        self.assertEqual([w["nodes"] for w in result["waves"]], expected)
        self.assertEqual(result["status"], "complete")
        self.assertFalse(self.run_dag("resume")["waves"])

    def test_resolved_destination_cannot_race_a_reader(self):
        self.nodes[1]["args"]["path"] = "{{nodes.run.output.path}}.txt"
        self.nodes.append(dict(id="read", tool="sciauto_read_file", after=["run"], args={"path": "result.txt"}))
        self.nodes.append(dict(id="other", tool="sciauto_write_file", after=["run"],
                               args={"path": "other", "content": "ok"}))
        result = self.run_dag("execute", nodes=self.nodes, max_concurrency=2)
        self.assertEqual([w["nodes"] for w in result["waves"]], [["run"], ["next", "other"], ["read"]])
        self.assertEqual(result["status"], "complete")
        self.assertEqual((self.root / "result.txt").read_text(), "done")
        self.assertFalse(self.run_dag("resume")["waves"])

    def test_missing_upstream_field_cannot_be_persisted_as_a_literal(self):
        self.nodes[1]["args"]["content"] = "source={{nodes.run.output.missing}}"
        result = self.run_dag("execute", nodes=self.nodes)
        self.assertEqual(result["nodeStates"], {"next": "failed"})
        self.assertFalse((self.root / "finished").exists())
        args = {"path": "finished", "content": "source={{nodes.run.output.path}}"}
        dag.mutate_workflow_graph(self.root, "study", "update_node", node_id="next", node_spec={"args": args})
        self.assertEqual(self.run_dag("resume")["status"], "complete")
        self.assertEqual((self.root / "finished").read_text(), "source=result")

    def test_rerun_does_not_request_recovery_of_an_unrelated_stale_branch(self):
        self.nodes.append(dict(id="other", tool="sciauto_write_file", args={"path": "other", "content": "ok"}))
        self.assertEqual(self.run_dag("execute", nodes=self.nodes)["status"], "complete")
        args = {"path": "result", "content": "updated"}
        dag.mutate_workflow_graph(self.root, "study", "update_node", node_id="run", node_spec={"args": args})
        result = self.run_dag("rerun_node", node_id="other")
        self.assertEqual(result["invalidatedDownstream"], [])
        self.assertEqual(result["status"], "complete")
        self.assertEqual((self.root / "result").read_text(), "updated")

    def test_failed_async_job_retries_once_with_a_new_id_after_polling(self):
        release = Event()
        calls = []

        def job(root, args):
            calls.append(args)
            if len(calls) == 1:
                release.wait(timeout=10)
                return dict(ok=False, error="temporary failure")
            return dict(ok=True)

        self.enterContext(patch.dict(async_jobs._RUNNERS, dag_retry=job))
        self.node.update(tool="sciauto_async_job", args={"action": "submit", "kind": "dag_retry"})
        try:
            self.assertEqual(self.run_dag("execute", nodes=self.nodes)["nodeStates"]["run"], "accepted")
            first = self.receipt()
            self.assertEqual(self.run_dag("resume")["nodeStates"]["run"], "accepted")
        finally:
            release.set()
            async_jobs.wait_for_job(self.root, self.receipt()["jobId"])
        self.assertEqual(self.run_dag("resume")["nodeStates"]["run"], "failed")
        self.assertFalse((self.root / "finished").exists())

        retried = self.run_dag("resume")
        second = self.receipt()
        async_jobs.wait_for_job(self.root, second["jobId"])
        self.assertNotEqual(first["jobId"], second["jobId"])
        self.assertNotEqual(first["operationId"], second["operationId"])
        if retried["status"] != "complete":
            self.assertEqual(retried["nodeStates"]["run"], "accepted")
        self.assertEqual(self.run_dag("resume")["status"], "complete")
        self.assertEqual((self.root / "finished").read_text(), "done")
        self.assertEqual(len(calls), 2)

    def test_restart_projects_an_unseen_failure_without_duplicate_dispatch(self):
        self.assertEqual(self.run_dag("execute", nodes=self.nodes)["status"], "complete")
        save = dag.save_workflow_state

        def interrupted(root, state):
            if state["nodeStates"].get("run") == "failed":
                raise OSError("checkpoint unavailable")
            return save(root, state)

        failure = json.dumps(dict(ok=False, error="temporary failure"))
        with patch.object(agent_tools, "execute_tool", return_value=failure) as dispatch:
            with patch.object(dag, "save_workflow_state", interrupted), self.assertRaisesRegex(OSError, "checkpoint"):
                self.run_dag("rerun_node", node_id="run")
            self.assertEqual(self.run_dag("resume")["nodeStates"]["run"], "failed")
            dispatch.assert_called_once()
        previous = self.receipt()["operationId"]
        self.assertEqual(self.run_dag("resume")["status"], "complete")
        self.assertNotEqual(self.receipt()["operationId"], previous)
        history = dag_receipts.history(self.root, "study", "run")
        self.assertEqual([e["accepted"] for e in history if e["kind"] == "receipt"], [True, False, True])

    def test_recovery_rejects_modified_output_after_receipt_commit(self):
        save = dag.save_workflow_state

        def interrupted(root, state):
            if "run" in state["done"]:
                raise OSError("checkpoint unavailable")
            return save(root, state)

        with patch.object(dag, "save_workflow_state", interrupted), self.assertRaisesRegex(OSError, "checkpoint"):
            self.run_dag("execute", nodes=self.nodes)
        (self.root / "result").write_text("changed")
        self.assertEqual(self.run_dag("resume")["nodeStates"]["run"], "effect_unknown")
        self.assertEqual((self.root / "result").read_text(), "changed")
        self.assertFalse((self.root / "finished").exists())
        self.assertEqual(self.run_dag("rerun_node", node_id="run")["status"], "complete")
        self.assertEqual((self.root / "result").read_text(), "ok")
