"""Exercise the registered job tool with a real temporary workspace, never a scheduler."""
import os
from concurrent.futures import ThreadPoolExecutor, wait
from threading import Event
from pathlib import Path
import sqlite3
from tempfile import TemporaryDirectory
from types import SimpleNamespace
from unittest import TestCase
from unittest.mock import Mock, patch

from sciauto import fs_atomic
from workbench import agent_tools, cluster_and_browser_tools as cluster, slurm_observations as observations


class SlurmJobContract(TestCase):
    def setUp(self):
        self.enterContext(patch.dict(os.environ, SCIAUTO_SLURM_LOGIN_NODES="", SCIAUTO_SLURM_WORKSPACE=""))
        self.root = Path(self.enterContext(TemporaryDirectory()))
        self.ctx = agent_tools.ToolContext(self.root, "session", "draft", lease=SimpleNamespace(sid="actor", generation=1))
        self.db = self.root / ".sciauto" / "project.sqlite3"
        self.db.parent.mkdir()
        self.proof = dict(node="node03", partition="gpu", state="IDLE", queueEmpty=True, checkedAt="2026-01-02T00:00:00Z",
                          cpuCapacity=16, gpuCapacity=4, available={"gpus":4,"cpus":16})

    def call(self, action="preflight", **args):
        return cluster.HANDLERS["sciauto_slurm_job"](self.ctx, dict(args, action=action))

    def observe(self, **overrides):
        info = dict(host="fixture", directory="/data/team", idleCheck=dict(self.proof, **overrides))
        db = sqlite3.connect(self.db)
        try:
            with db:
                db.execute("CREATE TABLE IF NOT EXISTS chats(id TEXT, actor TEXT)")
                db.execute("INSERT INTO chats VALUES('session','actor')")
                observations.begin(db, "session", self.ctx.lease, "attempt")
                observations.finish(db, "session", self.ctx.lease, "attempt", info)
        finally:
            db.close()

    def test_multiple_listings_prefer_busy_and_scope_by_partition(self):
        rows = """
        Sat Nov 28 19:00:00 2026
        PARTITION AVAIL TIMELIMIT NODES STATE NODELIST
        gpu* up infinite 5 idle node[01-03,07],node09
        gpu up infinite 2 alloc node02,node02
        gpu down infinite 1 idle node09
        gpu up infinite 1 idle login01
        debug up infinite 1 idle other
        NODELIST NODES PARTITION STATE CPUS
        node03 1 gpu idle* 4
        node07 1 gpu idle 4
        ---
        ---SQUEUE---
        extra 1 gpu idle 4
        """
        self.assertEqual(cluster.parse_sinfo_idle_nodes(rows,"gpu"), (["node01","node07"],["node02","node09","node03"]))
        hint = self.call(partition="gpu",mock_sinfo=rows)
        self.assertEqual(hint["selectedNode"],"node01")
        self.assertFalse(hint["schedulerVerified"])
        self.assertFalse(self.call(target_node="node02",mock_sinfo=rows)["ok"])
        self.assertFalse((self.root/"slurm").exists())

    def test_host_format_and_headerless_node_list_ignore_other_jobs(self):
        text = "node1|gpu*|idle|up\nnode2|gpu|idle|down\nnode3 1 gpu mix 4\nJOBID USER\njob 1 gpu idle"
        self.assertEqual(cluster.parse_sinfo_idle_nodes(text,"gpu"), (["node1"],["node2","node3"]))
        self.assertEqual(cluster.parse_sinfo_idle_nodes(""), ([],[]))

    def test_invalid_or_excessive_ranges_cannot_select_a_partial_target(self):
        for node in ("g[2-1]","g[1-300]","g[1-2-3]","g[2,]","g[1-0000001]","g[1-2",","):
            with self.subTest(node=node), self.assertRaises(ValueError):
                self.call(target_node=node)
        self.assertEqual(self.call(target_node="a01,b[2,3-4]")["selectedNode"],"a01,b2,b3,b4")

    def test_offline_draft_preserves_checkpoint_and_does_not_submit(self):
        result = self.call("submit-sbatch", mock_sinfo="gpu up infinite 2 idle node[03-04]", job_name="my job",
                           remote_workdir="/data/team", partition="gpu", gpus=0, cpus_per_task=3,
                           checkpoint_path="/data/team/model.pt", command="python experiment.py")
        self.assertEqual(result["mode"],"offline-preview")
        self.assertFalse(result["submitted"] or result["schedulerVerified"] or result["pathAuthorized"])
        self.assertEqual(result["sbatchScriptPath"],"slurm/my_job.sbatch")
        text = (self.root/result["sbatchScriptPath"]).read_text(encoding="utf8")
        self.assertIn("#SBATCH --partition=gpu\n#SBATCH --nodelist=node03\n#SBATCH --cpus-per-task=3",text)
        self.assertNotIn("--gres",text)
        self.assertIn("--resume /data/team/model.pt",text)
        self.assertTrue(text.endswith("python experiment.py $RESUME_ARGS\n"))
        self.assertFalse(self.ctx.file_changes[0]["existed_before"])

    def test_identical_retry_does_not_replace_a_draft_or_register_another_edit(self):
        self.observe()
        path = self.root/"slurm"/"sciauto_job.sbatch"
        path.parent.mkdir()
        path.touch()
        first = self.call("submit-sbatch")
        self.assertEqual(first["checkpointPath"],"/data/team/checkpoints/latest.pt")
        self.assertTrue(first["schedulerVerified"] and first["pathAuthorized"])
        self.assertTrue(self.ctx.file_changes[0]["existed_before"])
        with patch.object(fs_atomic,"atomic_write_bytes",side_effect=AssertionError("unnecessary rewrite")):
            self.assertEqual(self.call("submit-sbatch"),first)
        self.assertEqual(len(self.ctx.file_changes),1)
        self.assertIn("--gres=gpu:1",path.read_text(encoding="utf8"))

    def test_first_write_serializes_retries_but_not_other_projects(self):
        # Windows can resolve a not-yet-created file with and without its long-path prefix.
        # Emulate the spelling change on every platform while the first publish is paused.
        second = Path(self.enterContext(TemporaryDirectory()))
        paused, resume, retry_started = Event(), Event(), Event()
        write, key = fs_atomic.atomic_write_bytes, fs_atomic._norm_key

        def normalized(path):
            spelling = key(path)
            return "extended:" + spelling if paused.is_set() and not path.exists() else spelling

        def publish(path, data):
            if not paused.is_set():
                paused.set()
                if not resume.wait(8):
                    raise TimeoutError("publication timeout")
            write(path, data)

        def draft(root, retry=False):
            ctx = agent_tools.ToolContext(root, "session", "draft")
            if retry:
                retry_started.set()
            output = cluster.HANDLERS["sciauto_slurm_job"](ctx, {
                "action":"submit-sbatch", "target_node":"node03", "remote_workdir":"/data/team",
            })
            self.assertTrue(output["ok"])
            return len(ctx.file_changes)

        with patch.object(fs_atomic, "_norm_key", normalized), patch.object(fs_atomic, "atomic_write_bytes", publish), \
                ThreadPoolExecutor(max_workers=3) as pool:
            first = pool.submit(draft, self.root)
            try:
                self.assertTrue(paused.wait(4))
                retry = pool.submit(draft, self.root, True)
                self.assertTrue(retry_started.wait(4))
                self.assertEqual(pool.submit(draft, second).result(timeout=4), 1)
                wait([retry], timeout=0.1)
            finally:
                resume.set()
            self.assertEqual(first.result() + retry.result(), 1)

    def test_interrupted_publication_preserves_previous_draft_and_history(self):
        self.observe()
        name = self.call("submit-sbatch")["sbatchScriptPath"]
        path = self.root/name
        before = path.read_bytes()
        with patch.object(fs_atomic.os,"replace",side_effect=OSError("fixture interruption")), self.assertRaises(OSError):
            self.call("submit-sbatch",command="python other.py")
        self.assertEqual(path.read_bytes(),before)
        self.assertEqual([p.name for p in path.parent.iterdir()],[path.name])
        self.assertEqual(len(self.ctx.file_changes),1)

    def test_resource_bounds_and_proof_scope(self):
        self.observe()
        self.assertTrue(self.call(target_node="node03",gpus=4,cpus_per_task=16)["schedulerVerified"])
        for req in (dict(gpus=5),dict(cpus_per_task=17)):
            result = self.call(**req)
            self.assertTrue(result["nodeIdleObserved"])
            self.assertFalse(result["schedulerVerified"] or result["ok"])
        for req in (dict(partition="cpu"),dict(target_node="node02")):
            self.assertFalse(self.call(**req)["schedulerVerified"])
        for req in (dict(gpus=-1),dict(cpus_per_task=65),dict(gpus=True),dict(cpus_per_task=0),dict(gpus=9)):
            with self.subTest(req=req),self.assertRaises(ValueError):
                self.call(**req)
        with patch.object(observations.time,"time",return_value=observations.time.time()+observations.DISPLAY_SECONDS+1):
            self.assertFalse(self.call()["schedulerVerified"])
        self.ctx.chat_id = "other"
        self.assertFalse(self.call()["schedulerVerified"])

    def test_shared_capacity_does_not_label_a_busy_node_as_idle(self):
        self.observe(state="MIXED", queueEmpty=False, available={"gpus":1,"cpus":2})
        result = self.call(gpus=1, cpus_per_task=2)
        self.assertTrue(result["schedulerVerified"])
        self.assertFalse(result["nodeIdleObserved"])
        self.assertEqual(result["idleNodes"],[])
        self.assertEqual(result["selectedNode"],"node03")
        self.assertFalse(self.call(gpus=2)["ok"])
        self.observe(state="MIXED", queueEmpty=False, available={})
        self.assertFalse(self.call(gpus=1)["schedulerVerified"])

    def test_inconsistent_proofs_do_not_upgrade_preview_hints(self):
        for invalid in (dict(state="DOWN"), dict(queueEmpty=False), dict(node=""), dict(checkedAt=None)):
            self.observe(**invalid)
            result = self.call(mock_sinfo="gpu up infinite 1 idle node04")
            self.assertFalse(result["schedulerVerified"],invalid)
            self.assertIsNone(result["checkedAt"])
            self.assertEqual(result["selectedNode"],"node04")
        self.observe(available={"gpus":True})
        self.assertFalse(self.call(gpus=1)["schedulerVerified"])
        self.observe(available="unknown")
        self.assertFalse(self.call(gpus=1)["schedulerVerified"])
        self.observe(available={})
        self.assertTrue(self.call(gpus=4)["schedulerVerified"])

    def test_explicit_bound_may_narrow_but_not_expand_the_workspace(self):
        with patch.dict(os.environ,SCIAUTO_SLURM_WORKSPACE="/data/team"):
            self.assertEqual(self.call(remote_workdir="/data/team2")["blockedByGate"],"unauthorized_remote_path")
            self.assertEqual(self.call(remote_workdir="/data/team",allowed_prefix="/data/team/x")["blockedByGate"],"unauthorized_remote_path")
            self.assertEqual(self.call(checkpoint_path="/other/state")["blockedByGate"],"unauthorized_checkpoint_path")
            self.assertTrue(self.call(remote_workdir="/data/team/sub")["pathAuthorized"])
        broader = self.call(remote_workdir="/work/sub", allowed_prefix="/work", checkpoint_path="/work/other")
        self.assertEqual(broader["blockedByGate"], "unauthorized_checkpoint_path")
        self.assertFalse(self.call("submit-sbatch",remote_workdir="/work")["ok"])
        self.assertFalse((self.root/"slurm").exists())

    def test_disallowed_or_incomplete_inputs_leave_no_draft(self):
        for args, gate in [
            (dict(target_node="node01,login[01-02]"),"headnode_compute_forbidden"),
            (dict(action="direct-ssh",target_node="node01"),"direct_ssh_compute_forbidden"),
        ]:
            self.assertEqual(self.call(**args)["blockedByGate"],gate)
        for cmd in ("one\ntwo","one; two","  ","","#SBATCH job"):
            result = self.call("submit-sbatch",target_node="node01",remote_workdir="/work",command=cmd)
            self.assertFalse(result["ok"],cmd)
        with self.assertRaises(ValueError):
            self.call("something-else")
        self.assertFalse((self.root/"slurm").exists())
        self.ctx.project_path = None
        with self.assertRaisesRegex(ValueError,"工作目录"):
            self.call("submit-sbatch",target_node="node01",remote_workdir="/work")

    def test_cancel_requires_owned_route_ticket_and_handler(self):
        guard = self.ctx.guard = Mock()
        self.assertFalse(self.call("cancel",job_id="10")["ok"])
        with sqlite3.connect(self.db) as db:
            profile = dict(user="user",hostName="server.invalid",port=22,alias="fixture",version="abc")
            observations.remember_job(db, "session", self.ctx.lease, profile, "10")
        db.close()
        self.assertFalse(self.call("cancel",job_id="10")["ok"])
        handler = self.ctx.slurm_cancel = Mock(return_value={"state":"cancel-requested"})
        self.assertFalse(self.call("cancel",job_id="10")["ok"])
        handler.assert_not_called()
        guard.assert_not_called()
        self.ctx._last_has_approved_ticket = True
        self.assertFalse(self.call("cancel",job_id="11")["ok"])
        self.assertTrue(self.call("cancel",job_id="10")["ok"])
        guard.assert_called_once()
        handler.assert_called_once_with(dict(alias="fixture",version="abc",job="10"))
