"""A real running tool must not hold up the workflow or mission progress requests."""
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from tempfile import TemporaryDirectory
import time
from unittest import TestCase
from unittest.mock import patch

from local_backend import Library
from sciauto.contracts import DomainError
from workbench import agent_tools, dag_executor as dag, mission_control


CODE = """import time
def step(state, index):
    if index == 3:
        time.sleep(6)
    return state + index
print(sci_run_batches(4, 0, step))
"""


class LiveProgram(TestCase):
    def setUp(self):
        self.lib = Library(Path(self.enterContext(TemporaryDirectory())), [])
        project = self.lib.create("Live")
        self.pid, self.root = project["id"], Path(project["workdir"])
        self.chat = self.lib.new_chat(self.pid)["id"]
        (self.root / "seed.txt").write_text("47")

    def topology(self):
        return self.lib.lab_resources(self.pid, "r18-front", dict(
            action="workflow-topology", workflowId="series", chat=self.chat))

    def card(self):
        snapshot = mission_control.snapshot_mission_control(self.lib, self.pid)
        return next(m for m in snapshot["missions"] if m["kind"] == "dag")

    def action(self, action="workflow-node", **options):
        return self.lib.lab_resources(self.pid, "r18-front", dict(
            action=action, workflowId="series", chat=self.chat, nodeOp="resume_workflow", **options))

    def test_user_reviews_exact_code_before_run_and_input_change_needs_a_new_review(self):
        code = "print(sci_run_batches(3,0,lambda n,i:n+i))"
        node = dict(id="mc", tool="sciauto_run_python", inputs=["seed.txt"],
                    args=dict(code=code, checkpoint_id="approved", use_docker=False))
        check = dict(id="check", after=["mc"], tool="sciauto_read_file", args={"path":"seed.txt"})
        self.action("workflow-create", nodes=[node,check])
        rev = self.topology()["workflowRevision"]
        result = self.action(workflowRevision=rev)
        self.assertFalse(result["ok"])
        review = result["programReview"]
        self.assertEqual(review["workflowRevision"], rev)
        self.assertEqual(review["nodes"][0]["code"], code)
        self.assertEqual(review["nodes"][0]["inputs"], ["seed.txt"])
        self.assertFalse((self.root/".sciauto-progress").exists())
        approval = dict(reviewId=review["reviewId"], workflowRevision=rev, nodes=["mc"])
        (self.root / "seed.txt").write_text("new")
        with self.assertRaises(DomainError):
            self.action(workflowRevision=rev, programApproval=approval)
        self.assertEqual(self.topology()["workflowRevision"], rev)
        approval["reviewId"] = self.action(workflowRevision=rev)["programReview"]["reviewId"]
        done = self.action(workflowRevision=rev, programApproval=approval)["topology"]
        self.assertEqual(done["nodes"][0]["programProgress"]["completed"], 3)
        with self.assertRaises(DomainError):
            self.action(workflowRevision=rev, programApproval=approval)

    def test_downstream_code_is_reviewed_only_after_upstream_read_completes(self):
        read = dict(id="read", tool="sciauto_read_file", args={"path":"seed.txt"})
        code = "print(sci_run_batches(2,0,lambda n,i:n+i))"
        node = dict(id="mc", after=["read"], tool="sciauto_run_python",
                    args=dict(code=code, checkpoint_id="approved", use_docker=False))
        self.action("workflow-create", nodes=[read,node])
        review = self.action()["programReview"]
        self.assertEqual(review["workflowRevision"], self.topology()["workflowRevision"])
        self.assertEqual(self.topology()["nodes"][0]["status"], "done")
        self.assertFalse((self.root/".sciauto-progress").exists())
        approval = dict(reviewId=review["reviewId"], workflowRevision=review["workflowRevision"], nodes=["mc"])
        reply = self.action(workflowRevision=review["workflowRevision"], programApproval=approval)
        self.assertEqual(reply["topology"]["nodes"][1]["status"], "done")

    def test_launcher_replacement_invalidates_review_before_command(self):
        node = dict(id="mc",tool="sciauto_run_python",inputs=["seed.txt"],
                    args=dict(code="print(42)", checkpoint_id="launcher",use_docker=False))
        check=dict(id="check", after=["mc"], tool="sciauto_read_file",args={"path":"seed.txt"})
        self.action("workflow-create",nodes=[node,check])
        launcher=self.root.parent/"fixture-python.exe"
        launcher.touch()
        with patch("workbench.runtime_paths.locate_science_python",return_value=str(launcher)), \
                patch.object(agent_tools,"_run_guarded_process",return_value=(0,"unexpected","")) as run:
            review=self.action()["programReview"]
            rev=review["workflowRevision"]
            approval=dict(reviewId=review["reviewId"], workflowRevision=rev, nodes=["mc"])
            launcher.write_bytes(b"replacement")
            with self.assertRaises(DomainError):
                self.action(workflowRevision=rev,programApproval=approval)
            run.assert_not_called()

    def test_mandatory_sandbox_is_known_at_review_and_cannot_grant_host_recovery(self):
        node=dict(id="mc",tool="sciauto_run_python",args=dict(code=CODE,checkpoint_id="sandbox",use_docker=False))
        check=dict(id="check",after=["mc"],tool="sciauto_read_file",args={"path":"seed.txt"})
        self.action("workflow-create",nodes=[node,check])
        with patch.object(agent_tools,"_host_has_real_scancel",return_value=True), \
                patch("workbench.container_rpc.can_use_project_sandbox",return_value=False):
            step=self.action()["programReview"]["nodes"][0]
        self.assertEqual(step["environment"],"sandbox")
        self.assertFalse(step["canRecoverInterrupted"])

    def test_changed_input_at_dispatch_does_not_claim_an_unstarted_program(self):
        node = dict(id="mc", tool="sciauto_run_python", inputs=["seed.txt"],
                    args=dict(code="print(42)", checkpoint_id="late-edit", use_docker=False))
        check = dict(id="check", after=["mc"], tool="sciauto_read_file", args={"path": "seed.txt"})
        self.action("workflow-create", nodes=[node, check])
        review = self.action()["programReview"]
        rev = review["workflowRevision"]
        approval = dict(reviewId=review["reviewId"], workflowRevision=rev, nodes=["mc"])
        dispatch = dag._dispatch_wave

        def change_then_run(*args, **kwargs):
            (self.root / "seed.txt").write_text("changed after verification")
            return dispatch(*args, **kwargs)

        with patch.object(dag, "_dispatch_wave", change_then_run), patch.object(
                dag.dag_receipts, "claim", wraps=dag.dag_receipts.claim) as claim:
            self.action(workflowRevision=rev, programApproval=approval)
            claim.assert_not_called()
        self.assertFalse((self.root / ".sciauto-progress").exists())

    def test_changed_input_after_claim_cannot_become_new_checkpoint_baseline(self):
        node = dict(id="mc", tool="sciauto_run_python", inputs=["seed.txt"],
                    args=dict(code="print(sci_run_batches(2,0,lambda n,i:n+i))",
                              checkpoint_id="after-claim", use_docker=False))
        check = dict(id="check", after=["mc"], tool="sciauto_read_file", args={"path": "seed.txt"})
        self.action("workflow-create", nodes=[node, check])
        review = self.action()["programReview"]
        rev = review["workflowRevision"]
        approval = dict(reviewId=review["reviewId"], workflowRevision=rev, nodes=["mc"])
        execute = dag._execute_claim

        def edit_before_tool(*args, **kwargs):
            (self.root / "seed.txt").write_text("edited after claim")
            return execute(*args, **kwargs)

        with patch.object(dag, "_execute_claim", edit_before_tool):
            response = self.action(workflowRevision=rev, programApproval=approval)
        self.assertFalse(list(self.root.glob(".sciauto-progress/*.bin")))
        self.assertNotEqual(response["topology"]["nodes"][0]["status"], "done")

    def test_gate_approval_opens_review_without_replaying_the_gate(self):
        node = dict(id="mc", tool="sciauto_run_python", requiresHumanApproval=True,
                    args=dict(code="print(sci_run_batches(2,0,lambda n,i:n+i))",
                              checkpoint_id="gated", use_docker=False))
        check = dict(id="check", after=["mc"], tool="sciauto_read_file", args={"path": "seed.txt"})
        self.action("workflow-create", nodes=[node, check])
        self.action()
        response = self.lib.lab_resources(self.pid, "r18-front", dict(
            action="workflow-node", workflowId="series", chat=self.chat, node="mc",
            nodeOp="approve_gate", executeNow=True))
        self.assertIn("programReview", response)
        review = response["programReview"]
        self.assertEqual(review["continuation"], "resume_workflow")
        self.assertFalse(list(self.root.glob(".sciauto-progress/*.bin")))
        rev = review["workflowRevision"]
        approval = dict(reviewId=review["reviewId"], workflowRevision=rev, nodes=["mc"])
        result = self.action(workflowRevision=rev, programApproval=approval)
        self.assertEqual(result["topology"]["nodes"][0]["status"], "done")

    def run_series(self):
        with self.lib.selected(self.pid) as (opened, lease, _):
            ctx = agent_tools.ToolContext(self.root, self.chat, "live-run", lease=lease,
                guard=lambda: opened.check(lease, "write"), consent_source="human_named",
                named_targets=("sciauto_run_python",))
            ctx.host_project = opened
            node = dict(id="mc", tool="sciauto_run_python", inputs=["seed.txt"],
                        args=dict(code=CODE, checkpoint_id="mc", use_docker=False))
            check = dict(id="confirm", after=["mc"], tool="sciauto_read_file", args={"path": "seed.txt"})
            return dag.execute_dag_workflow(ctx, dict(action="execute", workflow_id="series", nodes=[node, check]))

    def test_running_readers_do_not_wait_for_writes_or_change_revisions(self):
        with ThreadPoolExecutor(3) as pool:
            worker = pool.submit(self.run_series)
            until = time.monotonic() + 15
            while not list(self.root.glob(".sciauto-progress/*.bin")):
                if worker.done() or time.monotonic() > until:
                    self.fail(str(worker.result(timeout=1))[:500])
                time.sleep(.04)
            time.sleep(.1)
            path = self.root / ".sciauto/workflows/series.json"
            before = path.read_bytes()
            view, mission = pool.submit(self.topology), pool.submit(self.card)
            topology = view.result(timeout=4)
            card = mission.result(timeout=1)
            self.assertFalse(worker.done())
            self.assertEqual(before, path.read_bytes())
            progress = topology["nodes"][0]["programProgress"]
            self.assertEqual(card["programProgress"], progress)
            self.assertEqual(card["workflowLabel"], "运行中")
            self.assertEqual((progress["completed"], progress["total"]), (2, 4))
            self.assertTrue(progress["active"])
            self.assertNotIn("code", progress)
            self.assertTrue(worker.result(timeout=15)["ok"])
        saved = self.topology()["nodes"][0]["programProgress"]
        self.assertEqual(saved["completed"], 4)
        self.assertFalse(saved["active"])
        (self.root / "seed.txt").write_text("changed")
        self.assertNotIn("programProgress", self.topology()["nodes"][0])
        self.assertNotIn("programProgress", self.card())
