"""An ordinary DAG may not consume or replace files mid-adoption, even across chats."""
from unittest import TestCase
from unittest.mock import patch

from frontend.tests import test_checkpoint_reopen as reopen, test_result_versions as results
import local_result_versions as versions
from sciauto.contracts import DomainError
from workbench import agent_tools, dag_executor as dag, dag_receipts, rule_files


def reader(path):
    return dict(id="read", tool="sciauto_read_file", args=dict(path=path))


def follow():
    return dict(id="next", after=["read"], tool="sciauto_read_file", args=dict(path="sample.txt"))


class PendingFiles(TestCase):
    setUp = reopen.Reopen.setUp
    rpc = reopen.Reopen.rpc
    interrupt = reopen.Reopen.interrupt
    recover = reopen.Reopen.recover
    summary = reopen.Reopen.summary

    def stage(self, path):
        target = self.root/path
        data = target.read_bytes()
        row = dict(path=path, fileKey=rule_files.identity(target.stat()), beforeSha256=versions.sha(data),
                   afterSha256=versions.sha(b"new"), beforeBytes=len(data), afterBytes=3)
        change = dict(intent="adopt", sourceId="b"*32, files=[row])
        with self.library.selected(self.project) as (project, _, _), project.transaction(write=True) as db:
            return versions.stage(db, (self.chat, "other", "a"*64), change, {path:data})

    def run_flow(self, key, first):
        return self.rpc("workflow-create", workflowId=key, executeNow=True, nodes=[first, follow()])

    def test_pending_cross_chat_input_blocks_preview_and_execution_but_not_disjoint_files(self):
        (self.root/"source").mkdir()
        (self.root/"source"/"a.txt").write_bytes(b"old")
        self.stage("source/a.txt")
        old_chat = self.chat
        self.chat = self.library.new_chat(self.project)["id"]
        self.assertEqual(self.run_flow("free", reader("sample.txt"))["topology"]["status"], "complete")
        with self.library.selected(self.project) as (project, lease, _):
            ctx = agent_tools.ToolContext(project_path=self.root, chat_id=self.chat, lease=lease, job_id="preview",
                                          guard=lambda: project.check(lease, "read"))
            with self.assertRaisesRegex(DomainError, "恢复"):
                dag.execute_dag_workflow(ctx, dict(action="plan_validate", nodes=[reader("source/a.txt"), follow()]))
        for key, node in (("input", reader("source\\a.txt")),
                          ("declared", dict(reader("sample.txt"), inputs=["source/a.txt"])),
                          ("scope", dict(reader("sample.txt"), writeScope=["source"])),
                          ("output", dict(reader("sample.txt"), outputs=["source/a.txt"], writeScope=["other.txt"])),
                          ("writer", dict(id="read", tool="sciauto_write_file",
                                          args=dict(path="source/a.txt", content="bad")))):
            with self.subTest(key=key), patch.object(agent_tools, "execute_tool") as called:
                with self.assertRaisesRegex(DomainError, "恢复") as caught:
                    self.run_flow(key, node)
                self.assertNotIn(old_chat, str(caught.exception))
                called.assert_not_called()
        self.assertEqual((self.root/"source"/"a.txt").read_bytes(), b"old")

    def test_unbound_preview_cannot_discover_pending_files(self):
        self.stage("sample.txt")
        ctx = agent_tools.ToolContext(project_path=self.root, chat_id=self.chat, job_id="preview")
        with self.assertRaisesRegex(PermissionError, "授权"):
            dag.execute_dag_workflow(ctx, dict(action="plan_validate", nodes=[reader("sample.txt"), follow()]))

    def test_later_pending_input_leaves_completed_wave_projected_once(self):
        (self.root/"ready.txt").write_bytes(b"ready")
        self.stage("sample.txt")
        with self.assertRaisesRegex(DomainError, "恢复"):
            self.run_flow("waves", reader("ready.txt"))
        state = dag.load_workflow_state(self.root, "waves")
        self.assertEqual(state["done"], ["read"])
        self.assertEqual(state["status"], "blocked")
        self.assertNotIn("runningNodes", state)
        self.assertEqual(dag_receipts.history(self.root, "waves", "next"), [])

    def test_pending_after_script_review_never_reaches_dispatch(self):
        node = dict(id="read", tool="sciauto_run_python", args=dict(code="print(1)", checkpoint_id="check",
                    checkpoint_inputs=["sample.txt"], use_docker=False), outputs=["report.txt"])
        self.rpc("workflow-create", workflowId="review", nodes=[node, follow()])
        def resume(**kwargs):
            return self.rpc("workflow-node", workflowId="review", nodeOp="resume_workflow", **kwargs)
        ticket = resume()["programReview"]
        approval = dict(reviewId=ticket["reviewId"], workflowRevision=ticket["workflowRevision"], nodes=["read"])
        self.stage("sample.txt")
        with patch.object(agent_tools, "execute_tool") as execute:
            with self.assertRaisesRegex(DomainError, "恢复"):
                resume(programApproval=approval, workflowRevision=ticket["workflowRevision"])
            with self.assertRaisesRegex(DomainError, "恢复"):
                resume()
            execute.assert_not_called()
        self.assertEqual(dag_receipts.history(self.root, "review", "read"), [])

    def test_late_pending_after_checkpoint_cannot_create_a_dispatch(self):
        original = dag.save_workflow_state
        def interrupt(root, state):
            saved = original(root, state)
            if state.get("runningNodes") == ["read"]:
                self.stage("sample.txt")
            return saved
        with patch.object(dag, "save_workflow_state", interrupt), patch.object(agent_tools, "execute_tool") as call:
            reply = self.run_flow("late", reader("sample.txt"))
        call.assert_not_called()
        self.assertEqual(reply["topology"]["status"], "blocked")
        self.assertEqual(dag_receipts.history(self.root, "late", "read"), [])

    def test_running_read_prevents_another_flow_staging_the_same_file(self):
        real = agent_tools.execute_tool
        def race(ctx, tool, args):
            with self.assertRaisesRegex(DomainError, "执行"):
                self.stage("sample.txt")
            return real(ctx, tool, args)
        with patch.object(agent_tools, "execute_tool", race):
            reply = self.run_flow("live", reader("sample.txt"))
        self.assertEqual(reply["topology"]["status"], "complete")

    def test_reopen_cannot_project_finished_receipt_while_input_is_unsettled(self):
        revision = self.interrupt("receipt")
        self.stage("sample.txt")
        with self.assertRaisesRegex(DomainError, "恢复"):
            self.recover(revision)
        self.assertEqual(self.summary()["workflowRevision"], revision)
        self.assertFalse((self.root/"next.txt").exists())

    def test_manual_recovery_unblocks_other_flow_after_a_real_partial_write(self):
        case = results.Versions()
        self.addCleanup(case.doCleanups)
        case.setUp()
        plan = case.both()
        write = versions.edits.write_checked
        def stop(fd, before, after):
            if after == b"17":
                raise SystemExit
            write(fd, before, after)
        with patch.object(versions.edits, "write_checked", stop), self.assertRaises(SystemExit):
            case.apply(plan)
        pending, = case.versions()
        def rpc(action, **args):
            return case.lib.lab_resources(case.pid, "r18-front", dict(action=action, chat=case.chat,
                                          workflowId="dependent", **args))
        rpc("workflow-create", nodes=[reader("means.csv"), dict(follow(), args=dict(path="total.txt"))])
        with self.assertRaisesRegex(DomainError, "恢复"):
            rpc("workflow-node", nodeOp="resume_workflow")
        self.assertEqual(case.apply(case.review(pending["id"], "restore"))["status"], "recovered")
        reply = rpc("workflow-node", nodeOp="resume_workflow")
        self.assertEqual(reply["topology"]["status"], "complete")
        self.assertEqual(case.output.read_bytes(), results.flow.OLD)
        self.assertEqual((case.root/"total.txt").read_bytes(), b"15")
