"""Recover a workflow after a real coordinator exit, through the local RPC boundary."""
from pathlib import Path
import os
import sqlite3
import subprocess
import sys
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import patch

from local_backend import Library
from sciauto.contracts import DomainError
from workbench import agent_tools, dag_executor as dag, dag_receipts


def crash(folder, pid, chat, point):
    library = Library(Path(folder), [])
    original = dag.save_workflow_state

    def checkpoint(root, state):
        if state.get("done") and point != "upstream":
            os._exit(74)
        return original(root, state)

    def dispatch(*args):
        if point == "upstream" and args[2].get("path") == "next.txt":
            os._exit(74)
        if point in ("dispatch", "write"):
            os._exit(73)
        return actual(*args)

    actual = agent_tools.execute_tool
    first = dict(id="source", tool="sciauto_read_file", args={"path": "sample.txt"})
    if point in ("write", "written", "upstream"):
        first.update(tool="sciauto_write_file", args={"path": "output.txt", "content": "test"})
    with patch.object(dag, "save_workflow_state", checkpoint), patch.object(agent_tools, "execute_tool", dispatch):
        library.lab_resources(pid, "r18-front", dict(action="workflow-create", workflowId="study",
            chat=chat, executeNow=True, nodes=[first,
                dict(id="publish", tool="sciauto_write_file", args={"path": "next.txt", "content": "never"},
                     requiresHumanApproval=point == "gate", after=["source"])]))


class Reopen(TestCase):
    def setUp(self):
        self.home = Path(self.enterContext(TemporaryDirectory()))
        self.library = Library(self.home, [])
        project = self.library.create("Resume")
        self.root = Path(project["workdir"])
        self.project = project["id"]
        self.chat = self.library.new_chat(self.project)["id"]
        (self.root / "sample.txt").write_text("data")

    def rpc(self, action, **args):
        return self.library.lab_resources(self.project, "r18-front", dict(action=action, chat=self.chat, **args))

    def interrupt(self, point):
        child = subprocess.run([sys.executable, "-B", "-m", "frontend.tests.test_checkpoint_reopen",
                                str(self.home), self.project, self.chat, point], capture_output=True, timeout=45)
        self.assertEqual(child.returncode, 73 if point in ("dispatch", "write") else 74, child.stderr)
        return self.summary()["workflowRevision"]

    def summary(self):
        row, = self.rpc("workflows-list")["workflows"]
        return row

    def recover(self, revision):
        return self.rpc("workflow-node", nodeOp="recover_checkpoint", workflowId="study", workflowRevision=revision)

    def test_project_durable_receipt_without_replay(self):
        rev = self.interrupt("receipt")
        with patch.object(agent_tools, "execute_tool", side_effect=AssertionError("no replay")) as dispatch:
            result = self.recover(rev)
            self.assertEqual(result["recovery"]["restored"], ["source"])
            self.assertEqual(self.summary()["done"], ["source"])
            self.assertEqual(self.recover(rev)["recovery"]["restored"], [])
            dispatch.assert_not_called()
        self.assertFalse((self.root/"next.txt").exists())

    def test_only_interrupted_read_can_redispatch(self):
        rev = self.interrupt("dispatch")
        with patch.object(agent_tools, "execute_tool", wraps=agent_tools.execute_tool) as dispatch:
            self.assertEqual(self.recover(rev)["recovery"]["restored"], ["source"])
            self.assertEqual(dispatch.call_count, 1)
            self.assertEqual(dispatch.call_args.args[1], "sciauto_read_file")
        self.assertFalse((self.root/"next.txt").exists())

    def test_unknown_write_never_replays(self):
        rev = self.interrupt("write")
        with patch.object(agent_tools, "execute_tool") as dispatch:
            self.assertEqual(self.recover(rev)["recovery"]["state"], "review")
            self.assertEqual(self.summary()["unsettledNodes"]["source"]["state"], "effect_unknown")
            dispatch.assert_not_called()

    def test_busy_commit_never_strands_a_recovered_read_in_the_live_process(self):
        revision = self.interrupt("dispatch")
        reader = sqlite3.connect(self.root / ".sciauto/project.sqlite3", isolation_level=None)
        self.addCleanup(reader.close)
        record = dag_receipts.record

        def block_commit(db, *args):
            result = record(db, *args)
            db.execute("PRAGMA busy_timeout=25")
            if not reader.in_transaction:
                reader.execute("BEGIN")
                reader.execute("SELECT state FROM dag_operations").fetchall()
            return result

        with patch.object(dag_receipts, "record", block_commit):
            self.assertEqual(self.recover(revision)["recovery"]["state"], "active")
        reader.rollback()
        self.assertEqual(self.summary()["workflowRevision"], revision)
        self.assertEqual(self.recover(revision)["recovery"]["restored"], ["source"])
        self.assertFalse((self.root / "next.txt").exists())

    def test_rail_locks_before_snapshot_but_read_only_dashboard_never_takes_writer_guard(self):
        from workbench import event_log, mission_control, session_plan
        from workbench.project import Project

        guard = event_log.get_workspace_guard_lock(self.root)
        original = Project.transaction
        order = []

        def transaction(project, **kwargs):
            if not kwargs.get("write"):
                order.append("read")
            return original(project, **kwargs)

        def acquire():
            order.append("guard")
            return real_acquire()

        real_acquire = guard.acquire
        with self.library.selected(self.project) as (project, lease, _):
            with patch.object(guard, "acquire", acquire), patch.object(Project, "transaction", transaction):
                session_plan._read_db_rail_part(project, lease, self.chat)
                self.assertLess(order.index("guard"), order.index("read"))
                order.clear()
                # Mission Control must not wait on the wave's guard, even if
                # the memory store would normally need initialization.
                fabric = mission_control.memory_fabric
                with patch.object(fabric, "MemoryFabric", wraps=fabric.MemoryFabric) as opened:
                    mission_control._project_snapshot(dict(id=self.project, workdir=str(self.root)), {}, [], [])
                    opened.assert_called_once_with(self.root, read_only=True)
                self.assertIn("read", order)
                self.assertNotIn("guard", order)

    def test_changed_input_refuses_reuse(self):
        rev = self.interrupt("receipt")
        (self.root/"sample.txt").write_text("new")
        with patch.object(agent_tools, "execute_tool") as dispatch:
            self.assertEqual(self.recover(rev)["recovery"]["state"], "review")
            self.assertEqual(self.summary()["done"], [])
            dispatch.assert_not_called()

    def test_changed_output_is_preserved_and_held(self):
        rev = self.interrupt("written")
        output = self.root / "output.txt"
        self.assertEqual(output.read_text(), "test")
        output.write_text("manual changes")
        with patch.object(agent_tools, "execute_tool") as dispatch:
            self.assertEqual(self.recover(rev)["recovery"]["state"], "review")
            self.assertEqual(self.summary()["done"], [])
            self.assertEqual(output.read_text(), "manual changes")
            dispatch.assert_not_called()

    def test_human_gate_survives_reopening_and_manual_resume(self):
        rev = self.interrupt("gate")
        with patch.object(agent_tools, "execute_tool") as dispatch:
            self.assertEqual(self.recover(rev)["recovery"]["restored"], ["source"])
            self.rpc("workflow-node", nodeOp="resume_workflow", workflowId="study")
            self.assertEqual(self.summary()["gatedNodes"], ["publish"])
            dispatch.assert_not_called()

    def test_locked_or_changed_checkpoint_is_not_recovered(self):
        rev = self.interrupt("receipt")
        with dag.workflow_lock(self.root, "study"):
            self.assertEqual(self.recover(rev)["recovery"]["state"], "active")
        self.assertEqual(self.recover("0"*64)["recovery"]["state"], "changed")
        self.assertEqual(self.summary()["workflowRevision"], rev)

    def test_incomplete_running_checkpoints_require_review_without_writes(self):
        self.interrupt("dispatch")
        original = dag.load_workflow_state(self.root, "study", include_relay=False)
        with patch.object(agent_tools, "execute_tool", side_effect=AssertionError("no replay")) as dispatch:
            for field in ("runningGeneration", "runningNodes", "ledgerVersion"):
                with self.subTest(missing=field):
                    state = dict(original)
                    state.pop(field)
                    dag.save_workflow_state(self.root, state)
                    revision = self.summary()["workflowRevision"]
                    self.assertEqual(self.recover(revision)["recovery"], {"state": "review", "restored": []})
                    self.assertEqual(self.summary()["workflowRevision"], revision)
            dispatch.assert_not_called()

    def test_changed_read_after_dispatch_can_resume_with_new_contents(self):
        rev = self.interrupt("dispatch")
        (self.root / "sample.txt").write_text("new")
        with patch.object(agent_tools, "execute_tool", wraps=agent_tools.execute_tool) as dispatch:
            self.assertEqual(self.recover(rev)["recovery"]["state"], "review")
            dispatch.assert_not_called()
            self.rpc("workflow-node", nodeOp="resume_workflow", workflowId="study")
            self.assertEqual(self.summary()["done"], ["source", "publish"])
            self.assertEqual(dispatch.call_count, 2)
            result = dag.load_workflow_state(self.root, "study")["nodeOutputs"]["source"]
            self.assertIn("new", str(result))

    def test_review_requeue_is_bound_to_unknown_checkpoint(self):
        self.recover(self.interrupt("write"))
        args = dict(nodeOp="requeue_reviewed", node="source", workflowId="study", executeNow=False,
                    workflowRevision=self.summary()["workflowRevision"])
        with self.assertRaises(DomainError):
            self.rpc("workflow-node", **dict(args, workflowRevision="0"*64))
        self.rpc("workflow-node", **args)
        self.assertFalse((self.root / "output.txt").exists())
        self.rpc("workflow-node", nodeOp="resume_workflow", workflowId="study")
        self.assertEqual(self.summary()["status"], "complete")
        with self.assertRaises(DomainError):
            self.rpc("workflow-node", **args)
        self.assertEqual(self.summary()["status"], "complete")

    def test_changed_earlier_output_keeps_backup_notice(self):
        rev = self.interrupt("upstream")
        (self.root / "output.txt").write_text("manual")
        self.assertEqual(self.recover(rev)["recovery"]["state"], "review")
        self.assertTrue(self.summary()["hasCompletedOutputs"])
        self.assertEqual((self.root / "output.txt").read_text(), "manual")
        self.assertEqual(self.summary()["unsettledNodes"]["publish"]["state"], "effect_unknown")
        self.rpc("workflow-node", nodeOp="requeue_reviewed", node="publish", workflowId="study",
                 workflowRevision=self.summary()["workflowRevision"])
        self.assertFalse((self.root / "next.txt").exists())
        self.rpc("workflow-node", nodeOp="resume_workflow", workflowId="study")
        # Requeueing a descendant must not grant permission to overwrite a manual edit.
        self.assertEqual(self.summary()["status"], "blocked")
        self.assertEqual((self.root / "output.txt").read_text(), "manual")
        (self.root / "output.txt").rename(self.root / "manual-backup.txt")
        self.rpc("workflow-node", nodeOp="resume_workflow", workflowId="study")
        self.assertEqual(self.summary()["status"], "complete")

    def test_handoff_metadata_does_not_change_checkpoint_revision(self):
        rev = self.interrupt("receipt")
        with patch.object(dag, "relay_memberships", return_value={"study": "other"}):
            self.assertEqual(self.recover(rev)["recovery"]["restored"], ["source"])


if __name__ == "__main__":
    crash(*sys.argv[1:])
