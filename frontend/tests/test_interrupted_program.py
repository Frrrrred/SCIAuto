"""A crash permit is single-use and bound to a reviewed, live calculation."""
from pathlib import Path
import os
import signal
import shutil
import subprocess
import sys
import time
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import patch

from local_backend import Library
from workbench import dag_executor as dag, execution_policy

CODE = """import random, time
random.seed(19)
def step(state, index):
    print('step',index,flush=True)
    if index == 3:
        time.sleep(1.5)
    return state + random.randrange(100)
print('result',sci_run_batches(5,0,step))
"""
R_CODE = """set.seed(19)
step <- function(state, index) {
    cat('step', index, '\\n')
    if (index == 3) Sys.sleep(5)
    state + index
}
cat('result', sci_run_batches(5, 0, step), '\\n')
"""


def run_in_sandbox(root, *, kind, code, timeout_sec, document=None):
    from docker.sandbox_runner import _execute_sandbox_inner
    return _execute_sandbox_inner(root, kind, dict(code=code, document=document), timeout_sec, "science")


def enable_sandbox(case):
    case.enterContext(patch("workbench.container_rpc.can_use_project_sandbox", return_value=True))
    case.enterContext(patch("workbench.container_rpc.try_project_sandbox_exec", side_effect=run_in_sandbox))


def action(lib, pid, chat, op="workflow-node", **options):
    return lib.lab_resources(pid, "r18-front", dict(
        action=op, workflowId="series", chat=chat, nodeOp=options.pop("nodeOp","run_next_wave"), **options))


def dispatch(home, pid, chat, authorize):
    lib = Library(Path(home), [])
    rev = action(lib, pid, chat, "workflow-topology")["workflowRevision"]
    review = action(lib, pid, chat, workflowRevision=rev)["programReview"]
    approval = dict(reviewId=review["reviewId"], workflowRevision=rev, nodes=["mc"])
    if authorize:
        approval["recoverInterrupted"] = ["mc"]
    return action(lib, pid, chat, workflowRevision=rev, programApproval=approval)


class InterruptedProgram(TestCase):
    def setUp(self):
        self.home = Path(self.enterContext(TemporaryDirectory()))
        self.enterContext(patch.dict(os.environ, SCIAUTO_BLIND_VAULT_DIR=str(self.home/"vault")))
        self.base = self.home/"projects"
        self.lib = Library(self.base, [])
        info = self.lib.create("simulation")
        self.root, self.pid = Path(info["workdir"]), info["id"]
        self.chat = self.lib.new_chat(self.pid)["id"]
        (self.root/"seed.txt").write_text("19")
        self.is_r = self._testMethodName in (
            "test_r_resumes_only_after_interpreter_exit", "test_container_sigterm_revokes_live_r_resume")
        if self.is_r:
            self.enterContext(patch.dict(os.environ, SCIAUTO_CONTAINER_MODE="1"))
            enable_sandbox(self)
        node = dict(id="mc",tool="sciauto_run_r" if self.is_r else "sciauto_run_python",inputs=["seed.txt"],
                    args=dict(code=R_CODE if self.is_r else CODE,checkpoint_id="study"))
        if not self.is_r:
            node["args"]["use_docker"] = False
        follow = dict(id="next",after=["mc"],tool="sciauto_read_file",args={"path":"seed.txt"})
        self.rpc("workflow-create", nodes=[node,follow])

    def rpc(self, operation="workflow-node", **kw):
        return action(self.lib,self.pid,self.chat,operation,**kw)

    def reopen(self):
        self.lib = Library(self.base, [])
        revision = self.rpc("workflow-topology")["workflowRevision"]
        return self.rpc(nodeOp="recover_checkpoint",workflowRevision=revision)["recovery"]

    def test_opt_in_is_distinct_from_a_normal_retry(self):
        rev = self.rpc("workflow-topology")["workflowRevision"]
        node = self.rpc(workflowRevision=rev)["programReview"]["nodes"][0]
        self.assertEqual(node["retries"],0)
        self.assertIs(node["canRecoverInterrupted"],True)

    def interrupt(self, *, stop=False):
        if os.name != "nt" and not self.is_r:
            self.skipTest("Windows Job stops the interpreter together with the desktop")
        child = subprocess.Popen([sys.executable,"-B","-m","frontend.tests.test_interrupted_program",
                                  str(self.base),self.pid,self.chat,"r" if self.is_r else "python"],
                                 start_new_session=self.is_r)
        try:
            end = time.monotonic()+22
            while time.monotonic()<end and child.poll() is None:
                if list(execution_policy.control_directory(self.root).glob("resume-*.json")):
                    break
                time.sleep(.05)
            self.assertIsNone(child.poll())
            self.assertTrue(list(execution_policy.control_directory(self.root).glob("resume-*.json")))
            if self.is_r:
                if stop:
                    child.terminate()
                else:
                    child.kill()
                child.wait(timeout=5)
                if not stop:
                    self.assertEqual(self.reopen()["state"], "active")
        finally:
            if self.is_r:
                try:
                    os.killpg(child.pid, signal.SIGKILL)
                except ProcessLookupError:
                    pass
            else:
                child.kill()
            child.wait(timeout=5)

    def test_r_resumes_only_after_interpreter_exit(self):
        if os.name != "posix" or not shutil.which("Rscript"):
            self.skipTest("requires a POSIX scientific sandbox with R")
        self.interrupt()
        self.assertEqual(self.reopen()["restored"], ["mc"])
        result = dag.load_workflow_state(self.root,"series")["nodeOutputs"]["mc"]
        self.assertTrue(result["checkpoint"]["resumedAfterInterruption"])
        self.assertNotIn("step 2", result["stdout"])
        self.assertIn("step 3", result["stdout"])
        self.assertIn("result 15", result["stdout"])

    def test_container_sigterm_revokes_live_r_resume(self):
        if os.name != "posix" or not shutil.which("Rscript"):
            self.skipTest("requires a POSIX scientific sandbox with R")
        self.interrupt(stop=True)
        self.assertEqual(self.reopen()["restored"], [])
        self.assertTrue((self.home / "vault" / "program-stop").is_file())
        self.assertNotIn("mc", dag.load_workflow_state(self.root, "series")["done"])

    def test_interrupted_desktop_reopens_only_the_approved_node_once(self):
        self.interrupt()
        result = self.reopen()
        self.assertEqual(result["restored"],["mc"])
        state = dag.load_workflow_state(self.root,"series")
        self.assertEqual(state["done"],["mc"])
        self.assertEqual(state["nodeReceipts"]["mc"]["attempt"],2)
        self.assertIn("step 3",state["nodeOutputs"]["mc"]["stdout"])
        self.assertNotIn("step 2",state["nodeOutputs"]["mc"]["stdout"])
        self.assertIn("result 237",state["nodeOutputs"]["mc"]["stdout"])
        self.assertEqual(self.reopen()["restored"],[])
        self.assertFalse(list(execution_policy.control_directory(self.root).glob("resume-*.json")))

    def test_changed_input_never_restarts(self):
        self.interrupt()
        (self.root/"seed.txt").write_text("81")
        self.assertEqual(self.reopen()["restored"],[])

    def test_guarded_file_change_blocks_recovery(self):
        self.interrupt()
        (self.root/".sciauto"/"unknown").write_bytes(b"other")
        self.assertEqual(self.reopen()["restored"],[])
        self.assertEqual((self.root/".sciauto"/"unknown").read_bytes(), b"other")

    def test_intentional_stop_revokes_the_automatic_grant(self):
        from release.desktop import local_setup
        self.enterContext(patch.dict(os.environ,SCIAUTO_BROWSER_URL_FILE=str(self.home/"browser-url")))
        self.interrupt()
        (self.home/"local-server.json").write_bytes(b"{}")
        with patch.object(local_setup, "_stop_recorded_process"):
            local_setup.stop_local_python_workbench(self.home, only_if_inactive=True)
            self.assertFalse((self.home/"program-stop").exists())
            local_setup.stop_local_python_workbench(self.home)
        self.assertEqual(len((self.home/"program-stop").read_bytes()), 32)
        self.assertEqual(self.reopen()["restored"],[])

    def test_replacing_the_checkpoint_after_a_crash_requires_review(self):
        self.interrupt()
        slot, = (self.root/".sciauto-progress").glob("*.bin")
        slot.write_bytes(slot.read_bytes()+b"other")
        self.assertEqual(self.reopen()["restored"],[])

    def test_no_automatic_permission_for_an_unreviewed_or_completed_step(self):
        with patch("workbench.program_recovery._Watcher") as watcher:
            dispatch(self.base, self.pid,self.chat,False)
            watcher.assert_not_called()
        self.assertFalse(list(execution_policy.control_directory(self.root).glob("resume-*.json")))
        self.assertEqual(self.reopen()["restored"],[])


if __name__=="__main__":
    owner = TestCase()
    if sys.argv[4] == "r":
        from threading import Thread
        from local_server import _serve
        enable_sandbox(owner)

        class OfflineServer:
            def serve_forever(self):
                # Exercise the real signal boundary without listening on any ports.
                task = Thread(target=dispatch, args=(*sys.argv[1:4], True), daemon=True)
                task.start()
                task.join(timeout=30)

        _serve(OfflineServer())
    else:
        dispatch(*sys.argv[1:4],True)
