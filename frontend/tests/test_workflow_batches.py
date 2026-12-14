"""Long DAGs can stop at a wave boundary or recover a submitted local job."""
import os
from pathlib import Path
import subprocess
import sys
from tempfile import TemporaryDirectory
from threading import Event
from unittest import TestCase
from unittest.mock import patch

from local_backend import Library
from sciauto.contracts import DomainError
from workbench import agent_tools, dag_executor as dag
from workbench.services import async_jobs


def advance(seed, n=30000):
    value = int(str(seed).split(": ")[-1])
    for _ in range(n):
        value = (1664525 * value + 1013904223) % 2**32
    return value


def nodes():
    steps = [dict(id="seed", tool="sciauto_read_file", args={"path": "seed.txt"})]
    parent, field = "seed", "content"
    for name in ("first", "second", "third"):
        step = dict(id=name, tool="sciauto_async_job", after=[parent], inputs=["seed.txt"],
                    args=dict(action="submit", kind="batch_test", job_args={
                        "value": "{{nodes." + parent + ".output." + field + "}}"}))
        steps.append(step)
        parent, field = name, "value"
    steps.append(dict(id="save", tool="sciauto_write_file", after=["third"],
                      args={"path": "result.txt", "content": "value={{nodes.third.output.value}}"}))
    return steps


def submit_authorized(lib, project, chat, action):
    """The original user has approved the test runner. Reopening has no such grant."""
    with lib.selected(project) as (opened, lease, _):
        ctx = agent_tools.ToolContext(project_path=opened.path, chat_id=chat, job_id="local-batch",
                                      lease=lease, guard=lambda: opened.check(lease, "write"),
                                      consent_source="human_named", named_targets=("sciauto_async_job",))
        ctx.host_project = opened
        dag.execute_dag_workflow(ctx, dict(action=action, workflow_id="series", nodes=nodes()))


def interrupt(home, project, chat):
    """Finish the first real worker, then exit before its coordinator sees completion."""
    lib = Library(Path(home), [])
    release = Event()

    def worker(root, args):
        if not release.wait(15):
            raise TimeoutError("not acknowledged")
        return {"ok": True, "value": advance(args["value"])}

    async_jobs.register_runner("batch_test", worker)
    submit_authorized(lib, project, chat, "execute")
    with lib.selected(project) as (opened, _, _):
        state = dag.load_workflow_state(opened.path, "series")
        release.set()
        job = async_jobs.wait_for_job(opened.path, state["nodeReceipts"]["first"]["jobId"])
        if job["status"] == "succeeded":
            os._exit(73)
        raise AssertionError(job.get("error"))


class Batches(TestCase):
    def setUp(self):
        self.home = Path(self.enterContext(TemporaryDirectory()))
        self.lib = Library(self.home, [])
        project = self.lib.create("Series")
        self.root = Path(project["workdir"])
        self.project = project["id"]
        self.chat = self.lib.new_chat(self.project)["id"]
        (self.root / "seed.txt").write_text("47")

    def rpc(self, action, **args):
        return self.lib.lab_resources(self.project, "r18-front", dict(
            action=action, workflowId="series", chat=self.chat, **args))

    def summary(self):
        return self.rpc("workflows-list")["workflows"][0]

    def op(self, op="run_next_wave", revision=None):
        return self.rpc("workflow-node", nodeOp=op, workflowRevision=revision or self.summary()["workflowRevision"])

    def interrupt_first(self):
        child = subprocess.run([sys.executable, "-B", "-m", "frontend.tests.test_workflow_batches",
                                str(self.home), self.project, self.chat], timeout=35, capture_output=True)
        self.assertEqual(child.returncode, 73, child.stderr)

    def test_changed_input_rejects_finished_job(self):
        self.interrupt_first()
        (self.root / "seed.txt").write_text("89")
        self.assertEqual(self.op("recover_checkpoint")["recovery"]["state"], "review")
        self.assertEqual(self.summary()["done"], [])
        self.assertEqual(self.summary()["unsettledNodes"]["first"]["state"], "effect_unknown")
        self.assertFalse((self.root / "result.txt").exists())
        self.rpc("workflow-node", nodeOp="requeue_reviewed", node="first", executeNow=False,
                 workflowRevision=self.summary()["workflowRevision"])
        self.op()
        self.assertEqual(self.summary()["done"], ["seed"])
        self.assertFalse((self.root / "result.txt").exists())

    def test_failed_job_is_not_a_successful_checkpoint(self):
        release = Event()

        def worker(root, args):
            release.wait(10)
            return {"ok": False, "error": "solver diverged"}

        with patch.dict(async_jobs._RUNNERS, batch_test=worker):
            try:
                submit_authorized(self.lib, self.project, self.chat, "execute")
            finally:
                release.set()
            job_id = dag.load_workflow_state(self.root, "series")["nodeReceipts"]["first"]["jobId"]
            async_jobs.wait_for_job(self.root, job_id)
        self.assertEqual(self.op("recover_checkpoint")["recovery"]["state"], "review")
        state = dag.load_workflow_state(self.root, "series")
        self.assertEqual(state["nodeStates"]["first"], "failed")
        self.assertEqual(state["nodeReceipts"]["first"]["error"], "solver diverged")
        self.assertEqual(state["done"], ["seed"])
        with self.assertRaises(DomainError):
            self.op()
        self.assertFalse((self.root / "result.txt").exists())

    def test_reopen_after_job_completion_does_not_submit_or_advance(self):
        self.interrupt_first()
        prior = self.summary()
        with patch.object(agent_tools, "execute_tool", side_effect=AssertionError("no dispatch")) as send:
            restored = self.op("recover_checkpoint")["recovery"]
            self.assertEqual(restored["restored"], ["first"])
            self.assertEqual(self.summary()["done"], ["seed", "first"])
            self.assertEqual(self.op("recover_checkpoint", prior["workflowRevision"])["recovery"]["restored"], [])
            send.assert_not_called()
        with self.assertRaises(DomainError):
            self.op(revision=prior["workflowRevision"])
        self.run_remaining()

    def run_remaining(self):
        calls = []
        for name in ("second", "third"):
            release = Event()

            def worker(root, args):
                calls.append(int(args["value"]))
                self.assertTrue(release.wait(10))
                return {"ok": True, "value": advance(args["value"])}

            with patch.dict(async_jobs._RUNNERS, batch_test=worker):
                try:
                    submit_authorized(self.lib, self.project, self.chat, "resume")
                    state = dag.load_workflow_state(self.root, "series")
                    job_id = state["nodeReceipts"][name]["jobId"]
                    with self.assertRaises(DomainError):
                        self.op()
                    self.assertEqual(self.op("recover_checkpoint")["recovery"]["state"], "waiting")
                    self.assertEqual(state["updatedAt"], dag.load_workflow_state(self.root, "series")["updatedAt"])
                finally:
                    release.set()
                async_jobs.wait_for_job(self.root, job_id)
                self.assertEqual(self.op("recover_checkpoint")["recovery"]["restored"], [name])
        self.assertEqual(calls, [advance(47), advance(47, 60000)])
        self.assertFalse((self.root / "result.txt").exists())
        self.op()
        self.assertEqual(self.summary()["status"], "complete")
        self.assertEqual((self.root / "result.txt").read_text(), "value=" + str(advance(47, 90000)))

    def test_one_wave_honors_parallel_dependencies_and_input_changes(self):
        read = lambda key: dict(id=key, tool="sciauto_read_file", args={"path": "seed.txt"})
        end = dict(id="save", tool="sciauto_write_file", after=["left", "right"],
                   args={"path": "result.txt", "content": "value={{nodes.left.output.content}}"})
        self.rpc("workflow-create", nodes=[read("left"), read("right"), end])
        prior = self.summary()["workflowRevision"]
        with self.assertRaises(DomainError):
            self.rpc("workflow-node", nodeOp="run_next_wave")
        self.op()
        self.assertEqual(self.summary()["done"], ["left", "right"])
        with self.assertRaises(DomainError):
            self.op(revision=prior)
        with self.assertRaises(DomainError):
            self.op("resume_workflow", prior)
        (self.root / "seed.txt").write_text("89")
        self.op()
        self.assertFalse((self.root / "result.txt").exists())
        self.assertEqual(self.summary()["done"], ["left", "right"])
        self.op()
        self.assertEqual((self.root / "result.txt").read_text(), "value=1: 89")


if __name__ == "__main__":
    interrupt(*sys.argv[1:])
