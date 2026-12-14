import json
import os
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch
import gpu_slurm as gpu

class SlurmSubmission(unittest.TestCase):
    def setUp(self):
        self.root=Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.req={"node":"node03","partition":"3080","worker":"# fixture\n","kernelSha256":"0"*64}
        self.fixed=self.root/"gpu-result.json"
    def command(self,*args):
        if args[0]=="scontrol":return "NodeName=node03 State=IDLE CPUAlloc=0 CPUTot=8 RealMemory=32768 Gres=gpu:3080:4 Partitions=3080 AllocTRES="
        if args[0]=="sinfo":return "node03|3080|idle|up"
        if args[0]=="squeue":return ""
        if args[0]=="sbatch":return "123;cluster"
        raise AssertionError(args)
    def test_submission_rechecks_idle_and_pins_one_node_one_gpu_one_minute(self):
        with patch.object(gpu,"command",side_effect=self.command) as slurm:
            first=gpu.submit(self.root,self.req)
            self.assertEqual(first,gpu.submit(self.root,self.req))
        calls=[c.args for c in slurm.call_args_list]
        self.assertEqual([c[0] for c in calls],["scontrol","sinfo","squeue","sbatch"])
        self.assertTrue({"--nodelist=node03","--partition=3080","--gres=gpu:1","--time=00:01:00","--nodes=1"}<=set(calls[-1]))
        self.assertEqual(first["jobId"],"123")
        self.assertFalse(self.fixed.exists())
    def test_scontrol_handles_composite_field_names(self):
        self.assertEqual(gpu.field("Partition=science AllocNode:Sid=login:133 ReqNodeList=n1","Partition"),"science")

    def test_cpu_submission_requires_an_explicit_script_and_requests_no_gpu(self):
        def cpu(*args):
            return self.command(*args).replace("Gres=gpu:3080:4", "Gres=(null)")
        with patch.object(gpu,"command",side_effect=cpu) as scheduler:
            with self.assertRaises(ValueError):
                gpu.submit(self.root,dict(self.req,gpus=0))
            first=gpu.submit(self.root,dict(self.req,gpus=0,script="cd files && Rscript ./mean.R"))
            self.assertEqual(first["resources"]["gpus"],0)
            self.assertIn("--export=NIL",scheduler.call_args.args)
            self.assertFalse(any(x.startswith("--gres") for x in scheduler.call_args.args))
            self.assertEqual(first["idleCheck"]["gpuCapacity"],0)

    def test_busy_draining_or_queued_node_cannot_submit(self):
        for src,dst in (("State=IDLE","State=MIXED"),("State=IDLE","State=IDLE+DRAIN"),("CPUAlloc=0","CPUAlloc=2"),("AllocTRES=","AllocTRES=gres/gpu=1"),("Gres=gpu:3080:4","Gres=(null)"),("node03|3080|idle|up","node03|3080|idle|down")):
            def run(*args):return self.command(*args).replace(src,dst)
            with self.subTest(src=src),patch.object(gpu,"command",side_effect=run) as slurm,self.assertRaises(ValueError):
                gpu.submit(self.root,self.req)
            self.assertNotIn("sbatch",[c.args[0] for c in slurm.call_args_list])
        with patch.object(gpu,"command",side_effect=lambda *a:"42" if a[0]=="squeue" else self.command(*a)),self.assertRaises(ValueError):
            gpu.submit(self.root,self.req)
    def test_status_uses_exact_job_and_reconciles_accounting_lag(self):
        self.assertEqual(gpu.status(self.root),{"state":"not-submitted","schedulerVerified":False})
        with patch.object(gpu,"command",side_effect=self.command):saved=gpu.submit(self.root,self.req)
        identity="|".join([saved["jobName"],gpu.getpass.getuser(),"3080",str(self.root)])
        with patch.object(gpu,"command",return_value="1|COMPLETED|0:0|node06|7|cpu=1\n123|COMPLETED|0:0|node03|5|gres/gpu=1|"+identity):
            done=gpu.status(self.root)
            self.assertEqual((done["state"],done["nodes"],done["elapsedSeconds"]),("COMPLETED","node03","5"))
        with patch.object(gpu,"command",side_effect=[ValueError("accounting disabled"),f"JobId=123 JobState=RUNNING NodeList=node03 ReqNodeList=node03 ExitCode=0:0 UserId={gpu.getpass.getuser()}(1) Partition=3080 WorkDir={self.root} JobName={saved['jobName']}"]):
            self.assertEqual(gpu.status(self.root)["state"],"RUNNING")
        with patch.object(gpu,"command",side_effect=[ValueError("unavailable"),ValueError("unavailable")]):
            self.assertEqual(gpu.status(self.root)["jobId"],"123")
        with self.assertRaises(ValueError):gpu.submit(self.root,dict(self.req,node="node06"))

    def test_unknown_submission_never_resubmits(self):
        def lost(*args):
            if args[0]=="sbatch":raise TimeoutError("unknown")
            return self.command(*args)
        with patch.object(gpu,"command",side_effect=lost),self.assertRaises(TimeoutError):gpu.submit(self.root,self.req)
        with patch.object(gpu,"command") as shell:
            self.assertEqual(gpu.submit(self.root,self.req)["state"],"submission-unknown")
            shell.assert_not_called()
    def test_unknown_job_can_be_reconciled_without_submitting_again(self):
        import getpass
        with patch.object(gpu,"command",side_effect=self.command):
            record=gpu.submit(self.root,self.req)
        record.pop("jobId");record["state"]="submission-unknown"
        gpu.save(gpu.directory(self.root),record)
        name=record["jobName"];user=getpass.getuser()
        def query(*args):
            if args == ("scontrol","-o","show","job","123"):
                raise ValueError("job already retired from controller")
            if "--name" in args:return "|".join(["123",name,user,"3080","node03",str(self.root)])
            return f"123|COMPLETED|0:0|node03|1|gres/gpu=1|{name}|{user}|3080|{self.root}"
        with patch.object(gpu,"command",side_effect=query) as commands:
            result=gpu.status(self.root)
        self.assertEqual((result["state"],result["jobId"]),("COMPLETED","123"))
        self.assertEqual(result["statusSource"],"sacct")
        self.assertEqual([c.args[0] for c in commands.call_args_list],["sacct","sacct","scontrol"])
        stored=json.loads((gpu.directory(self.root)/"submission.json").read_text())
        self.assertEqual(stored["jobId"],"123")

    def test_existing_unregistered_directory_is_left_intact(self):
        area=gpu.directory(self.root);area.mkdir()
        file=area/"worker.py";file.write_text("preserve")
        with patch.object(gpu,"command") as cmd,self.assertRaises(ValueError):gpu.submit(self.root,self.req)
        cmd.assert_not_called()
        self.assertEqual(file.read_text(),"preserve")

    def test_rejects_injected_target_and_existing_result(self):
        for node in ("", "-N4", "node03;whoami", "node[03-06]"):
            with self.subTest(node=node),self.assertRaises(ValueError):gpu.submit(self.root,dict(self.req,node=node))
        self.fixed.write_bytes(b"old")
        with patch.object(gpu,"command") as shell,self.assertRaises(ValueError):gpu.submit(self.root,self.req)
        shell.assert_not_called()
