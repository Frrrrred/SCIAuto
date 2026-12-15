"""Behavior of the Agent preview and the chat-scoped Slurm bridge with an offline scheduler."""
from uuid import uuid4
import getpass
import json
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import patch

import gpu_slurm
import gpu_worker
import local_ssh_transport
import remote_project_runtime
from local_backend import Library
from workbench import agent_tools, tool_permissions as permits


class Recorder:
    def __init__(self):
        self.node = "compute17"
        self.state = "IDLE"
        self.partition = "science"
        self.job = {}
        self.readable = True
        self.effects = []

    def command(self, tool, *args):
        if not self.readable:
            raise ValueError("offline scheduler unavailable")
        if tool == "sinfo":
            return f"{self.node}|{self.partition}|idle|up"
        if tool == "squeue":
            return ""
        if tool == "scontrol" and "node" in args:
            return f"NodeName={self.node} State={self.state} CPUAlloc=0 AllocTRES= Gres=gpu:a:1 CfgTRES=cpu=4,mem=16G,gres/gpu=1"
        if tool == "scontrol" and "job" in args:
            return " ".join(f"{key}={value}" for key, value in self.job.items())
        if tool == "sbatch":
            opts = dict(arg[2:].split("=", 1) for arg in args if arg.startswith("--") and "=" in arg)
            self.job = dict(JobId="721", JobName=opts["job-name"], WorkDir=opts["chdir"], Partition=opts["partition"],
                            ReqNodeList=opts["nodelist"], NodeList=opts["nodelist"], JobState="RUNNING",
                            UserId=getpass.getuser()+"(123)", ExitCode="0:0")
            self.effects.append(["submit", opts["nodelist"], opts["chdir"]])
            return "721"
        if tool == "sacct":
            return ""
        if tool == "scancel":
            self.effects.append(["cancel", args[-1]])
            self.job["JobState"] = "CANCELLED"
            return ""
        raise AssertionError((tool, args))


class SlurmFlow(TestCase):
    def setUp(self):
        area = Path(self.enterContext(TemporaryDirectory()))
        self.lib = Library(area / "local", [])
        self.project = self.lib.create("Slurm 测试")
        self.session = self.lib.new_chat(self.project["id"])["id"]
        self.other = self.lib.new_chat(self.project["id"])["id"]
        self.version = self.lib.put_ssh(None, dict(alias="fixture", hostName="fixture.invalid", user="local", port=22, note=""))["version"]
        self.scheduler = Recorder()
        self.remote = area / "remote"
        self.remote.mkdir()
        self.enterContext(patch.object(gpu_slurm, "command", self.scheduler.command))
        def transport(row, password, req):
            req = dict(req)
            if req["op"] == "gpu-submit":
                req.update(worker="# fixture\n", kernelSha256="a"*64)
            return dict(remote_project_runtime.dispatch(self.remote, req), intent=req["intent"])
        self.real_request = local_ssh_transport.project_request
        self.enterContext(patch.object(local_ssh_transport, "project_request", transport))
        self.copy = Path(self.lib.ssh_project("fixture", self.version, self.project["id"], "migrate", "")["directory"])

    def test_cpu_job_and_queries_use_selected_snapshot_without_changing_legacy_target(self):
        key="9"*32
        snapshot=self.lib.ssh_project("fixture",self.version,self.project["id"],"migrate","",{"snapshot":key})
        def call(op,job="",**extra):
            return self.lib.slurm_action("fixture",self.version,self.project["id"],self.session,
                op,self.scheduler.node,self.scheduler.partition,job,"",dict(extra,snapshot=key))
        self.assertEqual(call("preflight",gpus=0)["remoteId"],snapshot["remoteId"])
        for _ in range(2):
            receipt=call("submit",script="cd files && Rscript ./mean.R",gpus=0)
            self.assertEqual(receipt["remoteId"],snapshot["remoteId"])
        self.assertEqual(self.scheduler.effects,[["submit",self.scheduler.node,snapshot["directory"]]])
        output=Path(snapshot["directory"])/".sciauto-gpu"/"slurm-721.log"
        output.write_bytes(b"old-data"+b"x"*18000+b"final line")
        seen=call("status","721")
        self.assertTrue(seen["logTail"].endswith("final line"))
        self.assertNotIn("old-data",seen["logTail"])
        self.assertTrue(seen["logTruncated"])
        other=self.lib.slurm_action("fixture",self.version,self.project["id"],self.other,
            "status","","","721","",dict(snapshot=key))
        self.assertNotIn("logTail",other)
        self.assertTrue(call("status","721")["schedulerVerified"])
        self.assertEqual(self.action("status",job="721")["remoteId"],snapshot["remoteId"])
        self.assertEqual([str(job["jobId"]) for job in call("queue")["jobs"]],["721"])
        key="a"*32
        self.lib.ssh_project("fixture",self.version,self.project["id"],"migrate","",{"snapshot":key})
        self.assertEqual(call("queue")["jobs"],[])
        self.assertEqual([str(job["jobId"]) for job in self.action("queue")["jobs"]],["721"])
        self.assertEqual(self.action("status")["state"],"not-submitted")

    def action(self, op, chat=None, job=""):
        return self.lib.slurm_action("fixture", self.version, self.project["id"], chat or self.session,
                                     op, self.scheduler.node, self.scheduler.partition, job, "")

    def agent(self, chat=None, **args):
        path = Path(self.project["workdir"])
        with self.lib.selected(self.project["id"]) as (project, lease, _):
            chat = chat or self.session
            job, call = uuid4().hex, uuid4().hex
            name = "sciauto_slurm_job"
            who = permits.scope(chat, lease)
            with project.transaction(write=True) as db:
                pref = permits.policy(db, who, name)
                if pref["mode"] != "ask":
                    permits.set_policy(db, who, name, "ask", pref["revision"])
                ticket = permits.request(db, who, job, call, name, args)
                permits.answer(db, who, ticket["id"], "allow", ticket["revision"])
                permits.start(db, who, ticket["id"])
            ctx = agent_tools.ToolContext(path, chat, job, lease=lease, project_id=project.id, from_model_turn=True, call_id=call)
            return json.loads(agent_tools.execute_tool(ctx, name, args))

    def test_preview_requires_observation_and_does_not_write_on_preflight(self):
        data = self.agent(action="preflight", target_node="compute17", remote_workdir="/research/run")
        self.assertFalse(data.get("schedulerVerified", True), data)
        self.assertEqual(data["verification"], "unverified")
        self.assertFalse((Path(self.project["workdir"])/"slurm").exists())
        data = self.agent(action="submit-sbatch", target_node="compute17", remote_workdir="/research/run")
        self.assertTrue(data["ok"], data)
        self.assertTrue(data["sbatchScriptPath"])
        self.assertFalse(data["schedulerVerified"])
        self.assertNotIn("submitCommand", data)
        self.assertEqual(self.scheduler.effects, [])

    def test_marked_idle_becomes_unverified_before_submit(self):
        def report(state):
            return lambda tool,*args: f"compute17|science*|{state}|up" if tool=="sinfo" else self.scheduler.command(tool,*args)
        with patch.object(gpu_slurm,"command",report("idle")):
            self.assertTrue(self.action("preflight")["schedulerVerified"])
        for state in ("idle*","mix","unk"):
            with patch.object(gpu_slurm,"command",report(state)),self.assertRaises(ValueError):
                self.action("submit")
            self.assertFalse(self.agent(action="preflight",target_node="compute17",partition="science")["schedulerVerified"])
        self.assertEqual(self.scheduler.effects,[])

    def test_stale_copy_generation_cannot_submit_a_job(self):
        transport = local_ssh_transport.project_request
        def stale(row, password, request):
            return transport(row, password, dict(request, expected=request["expected"]+1))
        with patch.object(local_ssh_transport, "project_request", stale):
            with self.assertRaisesRegex(ValueError, "代次"):
                self.action("submit")
        self.assertFalse(self.scheduler.effects)

    def test_conflicting_accounting_rows_cannot_release_another_attempt(self):
        self.action("submit")
        job = self.scheduler.job
        def query(tool, *args):
            if tool == "sacct":
                return "\n".join("|".join(["721", state, "0:0", "compute17", "2", "cpu=1",
                                           job["JobName"], getpass.getuser(), "science", str(self.copy)])
                                 for state in ("PREEMPTED", "RUNNING"))
            raise ValueError("controller unavailable")
        with patch.object(gpu_slurm,"command",query):
            status = self.action("status")
        self.assertFalse(status["schedulerVerified"])
        self.assertEqual(status["state"], "unknown")

    def test_accounting_lag_uses_controller_then_labels_history(self):
        self.action("submit")
        self.scheduler.job.update(JobState="COMPLETED")
        recorded = ["RUNNING"]
        controller = [True]
        def query(tool,*args):
            if tool=="sacct":
                return "|".join(["721",recorded[0],"0:0","compute17","1","gres/gpu=1",
                                 self.scheduler.job["JobName"],getpass.getuser(),"science",str(self.copy)])
            if tool=="scontrol" and not controller[0]:
                raise ValueError("controller unavailable")
            return self.scheduler.command(tool,*args)
        with patch.object(gpu_slurm,"command",query):
            fresh=self.action("status")
            self.assertEqual((fresh["state"],fresh["schedulerVerified"],fresh["statusSource"]),("COMPLETED",True,"scontrol"))
            controller[0]=False
            old=self.action("status")
            self.assertFalse(old["schedulerVerified"])
            self.assertEqual(old["accountingState"],"RUNNING")
            for state in ("COMPLETED","BOOT_FAIL","DEADLINE"):
                recorded[0]=state
                terminal=self.action("status")
                self.assertEqual((terminal["state"],terminal["statusSource"],terminal["schedulerVerified"]),(state,"sacct",True))
        self.assertEqual([a[0] for a in self.scheduler.effects],["submit"])

    def test_live_changes_and_session_scoped_cancel(self):
        first = self.action("preflight")
        self.assertTrue(first["schedulerVerified"])
        self.assertTrue(self.agent(action="preflight", target_node="compute17", partition="science")["schedulerVerified"])
        self.assertFalse(self.agent(self.other, action="preflight")["schedulerVerified"])
        self.scheduler.state = "MIXED"
        with self.assertRaises(ValueError): self.action("submit")
        self.assertEqual(self.scheduler.effects, [])
        self.assertFalse(self.agent(action="preflight")["schedulerVerified"])
        self.scheduler.state = "IDLE"
        self.assertEqual(self.action("submit")["jobId"], "721")
        self.assertEqual(self.action("submit")["jobId"], "721")
        with self.assertRaises(ValueError): self.action("submit", self.other)
        for chat, job in [(self.other, "721"), (self.session, "*"), (self.session, "722")]:
            with self.subTest(chat=chat, job=job), self.assertRaises(ValueError):
                self.action("cancel", chat, job)
        saved = self.scheduler.job.copy()
        for key, value in (("UserId","different(998)"),("WorkDir",str(self.remote)),("JobName","different"),
                           ("Partition","other"),("ReqNodeList","compute99"),("JobId","722"),("JobState","COMPLETED")):
            self.scheduler.job = dict(saved, **{key: value})
            with self.subTest(key=key), self.assertRaises(ValueError): self.action("cancel", job="721")
        self.scheduler.job = saved
        self.assertEqual(self.scheduler.effects, [["submit", "compute17", str(self.copy)]])
        # Re-open the same local registration and credential with a new Library.
        self.lib = Library(self.lib.root, [])
        self.assertEqual(self.action("cancel", job="721")["state"], "cancel-requested")
        self.assertEqual(self.action("cancel", job="721")["state"], "cancel-requested")
        self.assertEqual(self.scheduler.effects[-1], ["cancel", "721"])
        self.assertEqual(len(self.scheduler.effects), 2)

    def test_unavailable_status_and_legacy_registration(self):
        self.action("submit")
        self.scheduler.readable = False
        r = self.action("status")
        self.assertFalse(r["schedulerVerified"])
        self.assertEqual(r["jobId"], "721")
        with self.assertRaises(ValueError): self.action("cancel", job="721")
        self.scheduler.readable = True
        area = gpu_slurm.directory(self.copy)
        record = json.loads((area/"submission.json").read_bytes())
        record.pop("sessionScope")
        gpu_slurm.save(area, record)
        self.assertEqual(self.action("status")["jobId"], "721")
        with self.assertRaises(ValueError): self.action("cancel", job="721")
        self.assertEqual(len(self.scheduler.effects), 1)

    def test_login_and_path_policy(self):
        self.scheduler.node = "login02"
        with self.assertRaises(ValueError): self.action("preflight")
        with self.assertRaises(ValueError): self.action("submit")
        with patch.dict("os.environ", {"SLURM_JOB_ID":"721","SLURMD_NODENAME":"login02"}), patch.object(gpu_worker.socket,"gethostname",return_value="login02"):
            with self.assertRaises(ValueError): gpu_worker.allocation("login02")
        with patch.dict("os.environ", {"SCIAUTO_SLURM_WORKSPACE":"/data/team"}):
            bad = self.agent(action="submit-sbatch", target_node="compute17", remote_workdir="/data/team2", allowed_prefix="/data/team2")
            self.assertFalse(bad["ok"])
        self.assertEqual(self.scheduler.effects, [])

    def test_host_prefix_and_scheduler_proof_expiry(self):
        from workbench import slurm_observations
        with patch.dict("os.environ", {"SCIAUTO_SLURM_WORKSPACE":str(self.remote/"other")}):
            for op in ("preflight","submit"):
                with self.subTest(op=op), self.assertRaisesRegex(ValueError,"授权前缀"):
                    self.action(op)
        with patch.dict("os.environ", {"SCIAUTO_SLURM_WORKSPACE":str(self.copy)}):
            self.action("preflight")
        with patch.object(slurm_observations.time,"time",return_value=slurm_observations.time.time()+slurm_observations.DISPLAY_SECONDS+1):
            observed = self.agent(action="preflight",target_node="compute17",partition="science")
        self.assertFalse(observed["schedulerVerified"], observed)
        self.assertEqual(self.scheduler.effects, [])

    def test_packed_policy_and_worker_import_on_isolated_python(self):
        import subprocess
        import sys
        captured = {}
        def capture(row,password,command,frame,timeout):
            size,body=frame.split(b"\n",1)
            captured["peer"]=body[:int(size)]
            req=json.loads(body[int(size):])
            captured["worker"]=req["worker"]
            return json.dumps({"ok":{"intent":req["intent"]}}).encode()
        # The actual SSH frame is built by the product. Only its transport is replaced.
        with patch.object(local_ssh_transport,"exchange",capture):
            self.real_request({},"",{"op":"gpu-submit","intent":"a"*32})
        for program,check in ((captured["peer"],"import gpu_slurm; assert gpu_slurm.slurm_policy.management('login02')"),
                              (captured["worker"],"import slurm_policy; assert slurm_policy.compute_node('compute17')=='compute17'")):
            source=program.decode() if isinstance(program,bytes) else program
            script="__name__='offline_import'\n"+source+"\n"+check
            run=subprocess.run([sys.executable,"-I","-B","-"],input=script.encode(),capture_output=True,timeout=10)
            self.assertEqual(run.returncode,0,run.stderr.decode(errors="replace"))

    def test_capacity_and_absent_remote_proof(self):
        self.action("preflight")
        for gpus,cpus,fits in [(1,4,True),(2,4,False),(1,5,False)]:
            result=self.agent(action="preflight",gpus=gpus,cpus_per_task=cpus)
            self.assertTrue(result["nodeIdleObserved"], result)
            self.assertEqual(result["schedulerVerified"],fits)
            self.assertEqual(result["ok"],fits)
        with patch.object(local_ssh_transport,"project_request",return_value={"schedulerVerified":False}):
            self.assertFalse(self.action("preflight")["schedulerVerified"])
        self.assertFalse(self.agent(action="preflight")["schedulerVerified"])
        hint=self.agent(action="preflight",target_node="compute17",partition="science",
                        mock_sinfo="science up infinite 1 alloc compute17")
        self.assertFalse(hint["ok"])
        self.assertFalse(hint["schedulerVerified"])
        self.assertEqual(self.scheduler.effects,[])

    def test_host_and_peer_independently_reject_management_aliases(self):
        with patch.dict("os.environ",{"SCIAUTO_SLURM_LOGIN_NODES":"compute17"}):
            with patch.object(local_ssh_transport,"project_request") as transport:
                with self.assertRaises(ValueError):self.action("submit")
                transport.assert_not_called()
        original=local_ssh_transport.project_request
        def remote_only(*args):
            with patch.dict("os.environ",{"SCIAUTO_SLURM_LOGIN_NODES":"compute17"}):
                return original(*args)
        with patch.object(local_ssh_transport,"project_request",remote_only),self.assertRaises(ValueError):
            self.action("submit")
        self.assertEqual(self.scheduler.effects,[])

    def test_agent_exact_job_needs_human_ticket_and_uses_registered_route(self):
        from workbench.models import Catalogue,Endpoint
        from sciauto.catalog import PublishedModel
        from workbench import turn_permission
        name="sciauto_slurm_job"
        self.action("submit")
        self.assertFalse(self.agent(self.other,action="cancel",job_id="721")["ok"])
        with self.lib.selected(self.project["id"]) as (project,lease,jobs):
            model=PublishedModel("codex-oauth--gpt-6.2-sol","Offline")
            endpoint=Endpoint(str(self.remote.parent / "offline.exe"),"a"*64,31007)
            catalogue=Catalogue(endpoint,(1,1),(model,))
            jobs.choose(lease,self.session,model,catalogue)
            task=jobs.enqueue(lease,self.session,catalogue,"取消原会话作业")
            with project.transaction() as db:agent_tools.bind_task_db(db,task)
            args={"action":"cancel","job_id":"721"}
            call={"id":uuid4().hex,"name":name,"input":args}
            who=permits.scope(self.session,lease)
            with project.transaction(write=True) as db:
                pref=permits.policy(db,who,name)
                permits.set_policy(db,who,name,"allow",pref["revision"])
            self.assertEqual(turn_permission.once(jobs,task,call),"pending")
            ctx=agent_tools.context_for_task(task,call_id=call["id"])
            self.assertFalse(json.loads(agent_tools.execute_tool(ctx,name,args))["ok"])
            self.assertEqual(len(self.scheduler.effects),1)
            with project.transaction(write=True) as db:
                row=permits.request(db,who,task.id,call["id"],name,args)
                permits.answer(db,who,row["id"],"allow",row["revision"])
            self.assertEqual(turn_permission.once(jobs,task,call),"allowed")
            result=json.loads(agent_tools.execute_tool(ctx,name,args))
            self.assertTrue(result["ok"], result)
            self.assertEqual(result["state"],"cancel-requested")
            self.assertFalse(json.loads(agent_tools.execute_tool(ctx,name,args))["ok"])
            self.assertEqual(self.scheduler.effects[-1],["cancel","721"])
            self.assertEqual(len(self.scheduler.effects),2)

    def test_legacy_desktop_receipt_opens_an_owned_chat(self):
        r=self.lib.submit_gpu("fixture",self.version,self.project["id"],"compute17","science","")
        self.assertEqual(r["jobId"],"721")
        self.assertTrue(r["sessionOwned"])
        self.assertNotIn(r["chatId"],[self.session,self.other])
        self.assertIn(r["chatId"],[c["id"] for c in self.lib.open(self.project["id"])["chats"]])
        self.assertEqual(self.lib.submit_gpu("fixture",self.version,self.project["id"],"compute17","science","")["chatId"],r["chatId"])
        self.assertEqual(self.action("cancel",r["chatId"],"721")["state"],"cancel-requested")

    def test_ambiguous_job_number_is_not_an_agent_route(self):
        self.action("submit")
        second=self.lib.put_ssh(None,dict(alias="second",hostName="second.invalid",user="local",port=22,note=""))
        self.lib.ssh_project("second",second["version"],self.project["id"],"migrate","")
        other_scheduler=Recorder()
        with patch.object(gpu_slurm,"command",other_scheduler.command):
            self.lib.slurm_action("second",second["version"],self.project["id"],self.session,"submit","compute17","science","","")
            result=self.agent(action="cancel",job_id="721")
            self.assertFalse(result["ok"], result)
        self.assertEqual([a[0] for a in self.scheduler.effects],["submit"])
        self.assertEqual([a[0] for a in other_scheduler.effects],["submit"])

    def test_pending_receipt_recovery_checks_requested_node_and_keeps_single_submission(self):
        self.action("submit")
        area=gpu_slurm.directory(self.copy)
        saved=json.loads((area/"submission.json").read_bytes())
        saved.pop("jobId")
        saved["state"]="submission-unknown"
        gpu_slurm.save(area,saved)
        self.scheduler.job.update(JobState="PENDING",NodeList="(null)")
        def query(tool,*args):
            if tool=="sacct" and "--name" in args:
                return "|".join(["721",saved["jobName"],getpass.getuser(),"science","(null)",str(self.copy)])
            return self.scheduler.command(tool,*args)
        with patch.object(gpu_slurm,"command",query):
            self.assertEqual(self.action("status")["state"],"PENDING")
            self.assertEqual(self.action("cancel",job="721")["state"],"cancel-requested")
        self.assertEqual([e[0] for e in self.scheduler.effects],["submit","cancel"])

    def test_accounting_node_conflict_and_cancellation_delivery_uncertainty(self):
        self.action("submit")
        self.scheduler.job["NodeList"]="compute404"
        def wrong(tool,*args):
            if tool=="sacct":
                job=self.scheduler.job
                return "|".join(["721","COMPLETED","0:0","compute404","1","gres/gpu=1",job["JobName"],getpass.getuser(),"science",str(self.copy)])
            return self.scheduler.command(tool,*args)
        with patch.object(gpu_slurm,"command",wrong):
            self.assertFalse(self.action("status")["schedulerVerified"])
            with self.assertRaises(ValueError):self.action("cancel",job="721")
        self.scheduler.job["NodeList"]="compute17"
        def not_started(tool,*args):
            if tool=="scancel":raise gpu_slurm.CommandNotStarted("not started")
            return self.scheduler.command(tool,*args)
        with patch.object(gpu_slurm,"command",not_started),self.assertRaises(gpu_slurm.CommandNotStarted):
            self.action("cancel",job="721")
        def lost(tool,*args):
            value=self.scheduler.command(tool,*args)
            if tool=="scancel":raise ValueError("reply lost")
            return value
        with patch.object(gpu_slurm,"command",lost),self.assertRaises(ValueError):self.action("cancel",job="721")
        self.assertEqual(self.action("cancel",job="721")["state"],"cancel-unknown")
        self.assertEqual([e[0] for e in self.scheduler.effects],["submit","cancel"])
