"""A saved preview must never become an input to another research step."""
import json
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import patch

from workbench import agent_tools, dag_executor as dag, dag_receipts, goal_plan


class DataflowTests(TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(TemporaryDirectory()))
        self.ctx = agent_tools.ToolContext(project_path=self.root, chat_id="chat", job_id="job")
        self.source = self.root / "in.txt"
        self.output = self.root / "out.txt"
        self.nodes = [
            dict(id="read", tool="sciauto_read_file", args={"path": "in.txt"}),
            dict(id="write", tool="sciauto_write_file", after=["read"], outputs=["out.txt"],
                 args={"path": "out.txt", "content": "report={{nodes.read.output.content}}"}),
        ]

    def first_wave(self, n=5000, *, text=None):
        self.source.write_text("x" * n if text is None else text)
        state = dag._build_or_merge_workflow_state(
            self.root, self.ctx, dict(workflow_id="test", nodes=self.nodes))
        dag._run_waves(self.root, self.ctx, state, 1, one_wave=True)
        self.assertEqual(state["done"], ["read"])
        return dag.load_workflow_state(self.root, "test")

    def resume(self):
        return dag.execute_dag_workflow(self.ctx, dict(workflow_id="test", action="resume"))

    def test_exact_binding_and_large_structured_results_keep_their_types(self):
        for n in (3999, 4000, 4001, 5003, 16000):
            with self.subTest(n=n):
                value = "图" * (n - 1) + "!"
                state = {"done": []}
                result = dict(ok=True, content=value, rows=[{"text": value}], info={"text": value})
                dag._project_node(state, None, self.nodes[0], result, None)
                self.assertLessEqual(len(state["nodeOutputs"]["read"]["content"]), 4000)
                args = {k: "{{nodes.read.output." + k + "}}" for k in ("content", "rows", "info")}
                args["joined"] = "value={{nodes.read.output.rows.0.text}}"
                state = json.loads(json.dumps(state))
                bound = dag._resolved_step(dict(args=args), state)["args"]
                self.assertEqual(bound["content"], value)
                self.assertEqual(bound["rows"], result["rows"])
                self.assertEqual(bound["info"], result["info"])
                self.assertEqual(bound["joined"], "value=" + value)
                bound["rows"].clear()
                self.assertEqual(state["events"][0]["detail"]["result"]["rows"], result["rows"])

    def test_file_to_file_reopen_preserves_suffix_and_invalidates_changed_tail(self):
        state = self.first_wave()
        state["nodeReceipts"]["read"].pop("resultSha", None)  # legacy receipt with full tool event
        dag.save_workflow_state(self.root, state)
        self.assertEqual(self.resume()["status"], "complete")
        self.assertEqual(self.output.read_text(), "report=1: " + "x" * 5000)
        self.assertEqual(self.resume()["waves"], [])
        self.source.write_text("x" * 4999 + "z")
        self.assertEqual(self.resume()["status"], "complete")
        self.assertEqual(self.output.read_text(), "report=1: " + "x" * 4999 + "z")

    def test_missing_event_uses_only_the_matching_completed_operation(self):
        state = self.first_wave()
        state["nodeReceipts"]["read"].pop("resultSha", None)
        state["events"].clear()
        dag.save_workflow_state(self.root, state)
        self.assertEqual(self.resume()["status"], "complete")
        self.assertEqual(self.output.read_text(), "report=1: " + "x" * 5000)
        self.assertEqual(self.resume()["waves"], [])
        state = dag.load_workflow_state(self.root, "test")
        self.assertEqual(json.dumps(state).count("x" * 5000), 1)

    def test_crash_between_commit_and_projection_does_not_repeat_the_read(self):
        with patch.object(dag, "_project_node", side_effect=OSError("power loss")):
            with self.assertRaisesRegex(OSError, "power loss"):
                self.first_wave()
        with patch.object(agent_tools, "execute_tool", wraps=agent_tools.execute_tool) as tools:
            self.assertEqual(self.resume()["status"], "complete")
        self.assertEqual([call.args[1] for call in tools.call_args_list], ["sciauto_write_file"])
        self.assertEqual(self.output.read_text(), "report=1: " + "x" * 5000)

    def test_truncated_event_with_identical_operation_is_recovered_from_receipt(self):
        state = self.first_wave()
        state["events"][0]["detail"]["result"] = state["nodeOutputs"]["read"]
        dag.save_workflow_state(self.root, state)
        self.assertEqual(self.resume()["status"], "complete")
        self.assertEqual(self.output.read_text(), "report=1: " + "x" * 5000)

    def test_legacy_preview_with_matching_operation_is_recovered_and_upgraded_once(self):
        state = self.first_wave()
        state["nodeReceipts"]["read"].pop("resultSha")
        state["events"][0]["detail"]["result"] = state["nodeOutputs"]["read"]
        dag.save_workflow_state(self.root, state)
        self.assertEqual(self.resume()["status"], "complete")
        self.assertEqual(self.output.read_text(), "report=1: " + "x" * 5000)
        with patch.object(dag_receipts, "completed_result", side_effect=AssertionError):
            self.assertEqual(self.resume()["waves"], [])
        state = dag.load_workflow_state(self.root, "test")
        self.assertEqual(json.dumps(state).count("x" * 5000), 1)

    def test_legacy_preview_boundary_requires_evidence_when_sqlite_result_missing(self):
        state = self.first_wave()
        state["nodeReceipts"]["read"].pop("resultSha")
        state["events"][0]["detail"]["result"] = state["nodeOutputs"]["read"]
        with dag_receipts.transaction(self.root, self.ctx) as db:
            db.execute("UPDATE dag_operations SET result=NULL WHERE node='read'")
        dag.save_workflow_state(self.root, state)
        self.assertEqual(self.resume()["nodeStates"]["write"], "failed")
        self.assertFalse(self.output.exists())

    def test_legacy_exact_boundary_with_sqlite_result_is_accepted(self):
        state = self.first_wave(3997)
        state["nodeReceipts"]["read"].pop("resultSha")
        dag.save_workflow_state(self.root, state)
        self.assertEqual(self.resume()["status"], "complete")
        self.assertEqual(self.output.read_text(), "report=1: " + "x" * 3997)

    def test_legacy_complete_raw_event_survives_a_missing_database_result(self):
        state = self.first_wave()
        state["nodeReceipts"]["read"].pop("resultSha")
        with dag_receipts.transaction(self.root, self.ctx) as db:
            db.execute("UPDATE dag_operations SET result=NULL WHERE node='read'")
        dag.save_workflow_state(self.root, state)
        self.assertEqual(self.resume()["status"], "complete")
        self.assertEqual(self.output.read_text(), "report=1: " + "x" * 5000)

    def test_unverified_large_text_page_cannot_release_its_clipped_line(self):
        state = self.first_wave((8 << 20) + 1)
        raw = state["events"][0]["detail"]["result"]
        self.assertTrue(raw["truncated"])
        self.assertEqual(len(raw["content"]), 32000)
        self.assertEqual(self.resume()["nodeStates"]["write"], "failed")
        self.assertFalse(self.output.exists())
        state["nodeReceipts"]["read"].pop("resultSha")
        raw.pop("contentTruncated", None)
        with self.assertRaisesRegex(ValueError, "截断"):
            dag._resolved_step(self.nodes[1], state)

    def test_explicit_large_text_page_can_be_bound_even_if_more_pages_follow(self):
        self.nodes[0]["args"].update(start_line=1, end_line=1)
        state = self.first_wave(text="chosen\n" + "x" * (8 << 20))
        self.assertTrue(state["events"][0]["detail"]["result"]["truncated"])
        self.assertEqual(self.resume()["status"], "complete")
        self.assertEqual(self.output.read_text(), "report=1: chosen")
        state["nodeReceipts"]["read"].pop("resultSha")
        state["events"][0]["detail"]["result"].pop("contentTruncated")
        self.assertEqual(dag._resolved_step(self.nodes[1], state)["args"]["content"], "report=1: chosen")

    def test_explicit_page_cannot_silently_drop_requested_rows_above_the_limit(self):
        self.nodes[0]["args"].update(start_line=1, end_line=2001)
        state = self.first_wave(text="v\n" * 2001 + "x" * (8 << 20))
        self.assertEqual(self.resume()["nodeStates"]["write"], "failed")
        self.assertFalse(self.output.exists())
        state["nodeReceipts"]["read"].pop("resultSha")
        state["events"][0]["detail"]["result"].pop("contentTruncated")
        with self.assertRaisesRegex(ValueError, "截断"):
            dag._resolved_step(self.nodes[1], state)

    def test_legacy_page_with_more_lines_and_a_clipped_first_line_is_not_complete(self):
        self.nodes[0]["args"].update(start_line=1, end_line=1)
        state = self.first_wave(text="v" * 32000 + "\n" + "x" * (8 << 20))
        state["nodeReceipts"]["read"].pop("resultSha")
        raw = state["events"][0]["detail"]["result"]
        raw.pop("contentTruncated")
        self.assertGreater(raw["totalLines"], raw["endLine"])
        self.assertEqual(len(raw["content"]), 32000)
        with self.assertRaisesRegex(ValueError, "截断"):
            dag._resolved_step(self.nodes[1], state)

    def test_default_two_hundred_lines_are_not_an_explicit_page(self):
        self.first_wave(text="line\n" * 201)
        self.assertEqual(self.resume()["nodeStates"]["write"], "failed")
        self.assertFalse(self.output.exists())

    def test_explicit_small_text_page_is_still_available(self):
        self.nodes[0]["args"].update(start_line=2, end_line=2)
        self.first_wave(text="a\nb\nc")
        self.assertEqual(self.resume()["status"], "complete")
        self.assertEqual(self.output.read_text(), "report=2: b")

    def test_unmarked_legacy_file_at_the_ceiling_cannot_prove_completeness(self):
        state = self.first_wave(15998)
        state["nodeReceipts"]["read"].pop("resultSha", None)
        state["events"][0]["detail"]["result"].pop("contentTruncated", None)
        self.assertEqual(dag._resolved_step(dict(args={"n": "{{nodes.read.output.totalLines}}"}), state)["args"]["n"], 1)
        with self.assertRaisesRegex(ValueError, "截断"):
            dag._resolved_step(self.nodes[1], state)

    def test_mismatched_event_and_missing_receipt_cannot_fall_back_to_preview(self):
        state = self.first_wave()
        state["events"][0]["detail"]["result"]["operationId"] = "retired"
        with dag_receipts.transaction(self.root, self.ctx) as db:
            db.execute("UPDATE dag_operations SET state='unknown' WHERE node='read'")
        dag.save_workflow_state(self.root, state)
        self.assertEqual(self.resume()["nodeStates"]["write"], "failed")
        self.assertFalse(self.output.exists())

    def test_invalidated_event_remains_in_history_but_cannot_be_reused(self):
        state = self.first_wave()
        state["nodeEpochs"]["read"] = 1
        with self.assertRaises(ValueError):
            dag._resolved_step(self.nodes[1], state)
        state["nodeEpochs"]["read"] = 0
        goal_plan.retire_node_result(state, "read", "changed")
        self.assertTrue(state["events"])
        with self.assertRaises(ValueError):
            dag._resolved_step(self.nodes[1], state)

    def test_unverified_legacy_results_never_release_dependent_arguments(self):
        state = self.first_wave()
        state["nodeReceipts"]["read"].pop("resultSha", None)
        raw = state["events"][0]["detail"]["result"]
        for mismatch in (dict(ok=False), dict(error="partial"), dict(effectState="accepted"),
                         dict(inputSha="other"), dict(attempt=99)):
            with self.subTest(mismatch=mismatch), patch.dict(raw, mismatch), self.assertRaises(ValueError):
                dag._resolved_step(self.nodes[1], state)

    def test_read_limit_is_explicit_and_blocks_truncated_bindings(self):
        self.first_wave(15997)  # line number prefix makes exactly 16,000 characters
        self.assertEqual(self.resume()["status"], "complete")
        self.assertEqual(self.output.read_text(), "report=1: " + "x" * 15997)
        self.source.write_text("y" * 15998)
        self.assertEqual(self.resume()["nodeStates"]["write"], "failed")
        self.assertEqual(self.output.read_text(), "report=1: " + "x" * 15997)
        state = dag.load_workflow_state(self.root, "test")
        self.assertIn("截断", state["events"][-1]["detail"]["result"]["error"])
