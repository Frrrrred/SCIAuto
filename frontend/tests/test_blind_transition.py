"""Offline lifecycle regressions with synthetic bytes and benign computations."""
from concurrent.futures import ThreadPoolExecutor
from contextlib import ExitStack, closing
from hashlib import sha256
import json
from pathlib import Path
import subprocess
import sys
from tempfile import TemporaryDirectory
import time
import threading
import unittest
from unittest.mock import Mock, patch
from uuid import uuid4

from local_backend import Library
from workbench import agent_tools, execution_policy, interactive_kernel, provenance, science_precision
from workbench.column_notebook import BASE


def docker_state(identity):
    result = subprocess.check_output(BASE + ["inspect", "--format",
        "{{json .HostConfig}}", identity], timeout=15)
    cfg = json.loads(result)
    return {"network": cfg["NetworkMode"], "readOnly": cfg["ReadonlyRootfs"],
            "binds": cfg.get("Binds") or [], "tmpfs": cfg["Tmpfs"]}


def gone(identity):
    return not subprocess.check_output(BASE + ["ps", "-aq", "--no-trunc",
        "--filter", "id=" + identity], timeout=15).strip()


class CountFrames:
    def __init__(self, stream):
        self.stream = stream
        self.attempts, self.writes, self.flushes = [], [], []

    def write(self, data):
        self.attempts.append(time.monotonic())
        written = self.stream.write(data)
        if written != len(data):
            raise OSError("short input frame")
        self.writes.append(time.monotonic())
        return written

    def flush(self):
        self.stream.flush()
        self.flushes.append(time.monotonic())

    def __getattr__(self, name):
        return getattr(self.stream, name)


class Transition(unittest.TestCase):
    def setUp(self):
        self.stack = self.enterContext(ExitStack())
        home = Path(self.stack.enter_context(TemporaryDirectory(ignore_cleanup_errors=True)))
        self.stack.enter_context(patch.dict("os.environ", {"SCIAUTO_BLIND_VAULT_DIR":str(home/"vault")}))
        self.lib = Library(home/"library", [])
        self.stack.callback(self.lib.notebooks.close_all)
        self.key = self.lib.create("study")["id"]
        self.p, self.lease, _ = self.stack.enter_context(self.lib.selected(self.key))
        self.slot = self.lib.notebooks.slot((self.p.id,self.p.key,self.lease.sid,self.lease.generation))
        self.ledger = provenance.ProvenanceLedger(self.p.path)
        self.inputs = {}
        for i, name in enumerate(("raw/input.bin", "data/raw/reference.bin", "holdout.bin"), 1):
            path = self.p.path/name
            path.parent.mkdir(parents=True, exist_ok=True)
            data = bytes(range(256)) * (257+i) + bytes([0,13,10,i])
            path.write_bytes(data)
            self.inputs[name] = data
        self.measures = []

    def bytes_at(self, stage, locked=False):
        files = {}
        for name, original in self.inputs.items():
            expected = provenance.BLIND_PLACEHOLDER_BYTES if locked and name=="holdout.bin" else original
            actual = (self.p.path/name).read_bytes()
            self.assertTrue(actual == expected, (stage,name))
            files[name] = {"bytes":len(actual),"sha256":sha256(actual).hexdigest(),"byteEqual":True}
        self.measures.append({"stage":stage,"files":files})

    def test_rule_approval_selects_one_stored_identity(self):
        names = ("Trial", "trial")
        files = [self.p.path / name for name in names]
        files[0].write_bytes(b"first specimen")
        distinct_files = not files[1].exists()
        if distinct_files:
            files[1].write_bytes(b"second specimen")
        else:
            files[0].unlink()
        for name in names:
            self.ledger.set_blind_lock(name, reason="synthetic rule selection")
        self.assertEqual(set(names), set(self.ledger.list_blind_locks()))
        with self.assertLogs("workbench.provenance", level="WARNING"), self.assertRaises(PermissionError):
            self.ledger.unblind("TRIAL", approved_by="reviewer", rationale="verify ambiguity")
        self.assertEqual(set(names), set(self.ledger.list_blind_locks()))
        first = self.ledger.unblind("Trial", approved_by="reviewer", rationale="first rule")
        self.assertEqual("Trial", first["path"])
        self.assertEqual(["trial"], list(self.ledger.list_blind_locks()))
        if distinct_files:
            self.assertEqual(b"first specimen", files[0].read_bytes())
            self.assertEqual(provenance.BLIND_PLACEHOLDER_BYTES, files[1].read_bytes())
        second = self.ledger.unblind("TRIAL", approved_by="reviewer", rationale="unique alias")
        self.assertEqual("trial", second["path"])
        if distinct_files:
            self.assertEqual(b"second specimen", files[1].read_bytes())
        with closing(self.ledger._connect()) as db:
            rows = db.execute("SELECT path,rationale FROM unblind_audit ORDER BY audit_id").fetchall()
        self.assertEqual([("Trial", "first rule"), ("trial", "unique alias")], list(map(tuple, rows)))

    @unittest.skipUnless(sys.platform.startswith("linux"), "POSIX intent lifetime")
    def test_abandoned_transition_recovers_but_live_and_unknown_stay_closed(self):
        code = ("import os, sys; from workbench.execution_policy import transition\n"
                "with transition(sys.argv[1]):\n print('ready', flush=True); sys.stdin.readline(); os._exit(77)")
        with subprocess.Popen([sys.executable, "-B", "-c", code, str(self.p.path)],
                              stdin=subprocess.PIPE, stdout=subprocess.PIPE, text=True) as proc:
            try:
                self.assertEqual("ready", proc.stdout.readline().strip())
                with self.assertRaises(PermissionError):
                    execution_policy.generation(execution_policy.directory(self.p.path))
            finally:
                proc.communicate("\n", timeout=15)
            self.assertEqual(77, proc.returncode)
        control = execution_policy.directory(self.p.path)
        current = execution_policy.generation(control)
        self.assertEqual(current, execution_policy.generation(execution_policy.directory(self.p.path)))
        (control / ("pending-" + "0"*32)).touch()
        with self.assertRaises(PermissionError):
            execution_policy.generation(execution_policy.directory(self.p.path))

    def test_unblind_restores_private_provenance_after_last_covering_rule(self):
        folder = self.p.path / "study"
        folder.mkdir()
        rel = "study/sample"
        path = self.p.path / rel
        path.write_bytes(b"specimen")
        self.ledger.record_session_creation(rel,run_id="creator",sha256=sha256(path.read_bytes()).hexdigest())
        self.ledger.record_session_creation(rel,run_id="writer",existed_before_write=True)
        prior = self.ledger.classify_path(rel)
        self.ledger.set_blind_lock(rel,reason="individual")
        self.ledger.set_blind_lock("study",reason="group")
        ledger = provenance.ProvenanceLedger(self.p.path)
        ledger.unblind(rel,approved_by="reviewer",rationale="individual")
        self.assertEqual(provenance.BLIND_PLACEHOLDER_BYTES,path.read_bytes())
        self.assertIsNone(ledger.classify_path(rel)["created_by_run"])
        ledger.unblind("study",approved_by="reviewer",rationale="group")
        self.assertEqual(b"specimen",path.read_bytes())
        self.assertEqual(prior,ledger.classify_path(rel))
        self.assertTrue(ledger.is_session_owned(rel,{"creator"}))
        self.assertFalse(ledger.is_session_owned(rel,{"writer"}))
        ledger.set_blind_lock(rel,reason="legacy fixture")
        journal = ledger._load_manifest()
        journal.pop("ownership")
        ledger._save_manifest(journal)
        ledger.unblind(rel,approved_by="reviewer",rationale="legacy")
        self.assertEqual("historical-unknown",ledger.classify_path(rel)["historyStatus"])
        self.assertFalse(ledger.is_session_owned(rel,{"creator"}))

    def test_damaged_source_record_refuses_before_restoring_any_file(self):
        name = "holdout.bin"
        self.ledger.set_blind_lock(name,reason="study")
        journal = self.ledger._load_manifest()
        original = list(journal["ownership"][name])
        journal["ownership"][name][1] = "00"
        self.ledger._save_manifest(journal)
        with self.assertRaises(PermissionError):
            self.ledger.unblind(name,approved_by="reviewer",rationale="fixture")
        self.assertEqual(provenance.BLIND_PLACEHOLDER_BYTES,(self.p.path/name).read_bytes())
        self.assertIn(name,self.ledger.list_blind_locks())
        journal["ownership"][name] = original
        self.ledger._save_manifest(journal)
        self.ledger.unblind(name,approved_by="reviewer",rationale="fixture")
        self.assertEqual(self.inputs[name],(self.p.path/name).read_bytes())

    def agent(self, code):
        return self.lib.agent_notebook(self.p,self.lease,code=code,reset=False)

    def add(self, code):
        view = self.lib.notebook(self.key,"open",{})
        state = self.lib.notebook(self.key,"add",dict(revision=view["revision"],code=code))
        return dict(revision=state["revision"],cell=state["cells"][-1]["id"],intent=uuid4().hex)

    def test_remote_lock_retires_idle_panel_and_standalone_only_in_selected_project(self):
        self.bytes_at("before")
        args = self.add("import os\nwarm_marker=41\nprint(os.getpid())")
        state = self.lib.notebook(self.key,"run",args)
        pid = int(state["cells"][-1]["outputs"][0]["text"])
        self.assertGreater(pid,0)
        old = self.slot.kernel
        old_id = old.identity
        cfg = docker_state(old_id)
        meter = CountFrames(old.process.stdin)
        old.process.stdin = meter
        self.assertEqual(self.agent("print(warm_marker+1)")["outputs"][0]["text"].strip(),"42")
        self.assertEqual(len(meter.writes),1)
        ctx = agent_tools.ToolContext(self.p.path,"unit","fixture")
        self.stack.callback(science_precision.shutdown_persistent_kernels)
        other_slot = science_precision._agent_cell(ctx,self.p.path,{"code":"print(23)"})
        self.assertEqual(other_slot["stdout"].strip(),"23")
        standalone_id = science_precision._KERNELS[str(self.p.path.resolve()).casefold()].identity
        standalone = science_precision._KERNELS[str(self.p.path.resolve()).casefold()]
        standalone_meter = CountFrames(standalone.process.stdin)
        standalone.process.stdin = standalone_meter
        self.assertEqual(science_precision._agent_cell(ctx,self.p.path,{"code":"print(6*7)"})["stdout"].strip(),"42")
        with self.assertRaisesRegex(PermissionError,"未处于盲法"):
            self.ledger.unblind("absent.bin",approved_by="fixture",rationale="typo")
        self.assertFalse(gone(old_id))
        self.assertFalse(gone(standalone_id))
        other = self.lib.create("control")["id"]
        with self.lib.selected(other) as (project, lease, _):
            self.lib.agent_notebook(project,lease,code="control=13")
            slot = self.lib.notebooks.slot((project.id,project.key,lease.sid,lease.generation))
            other_id = slot.kernel.identity
            self.bytes_at("warm")
            start = time.monotonic()
            # Separate application process; no shared Python callbacks or kernel pool.
            subprocess.run([sys.executable,"-B","-c",
                "from workbench.provenance import ProvenanceLedger; import sys; "
                "ProvenanceLedger(sys.argv[1]).set_blind_lock('holdout.bin',reason='synthetic study')",
                str(self.p.path)], check=True, timeout=50)
            ack = time.monotonic()
            elapsed = ack-start
            self.assertTrue(gone(old_id))
            self.assertTrue(gone(standalone_id))
            self.assertFalse(gone(other_id))
            self.bytes_at("lock_ack_before_next_cell",True)
            self.assertEqual(self.lib.agent_notebook(project,lease,code="print(control)")["outputs"][0]["text"].strip(),"13")
            self.assertEqual(slot.kernel.identity,other_id)
        reopened = self.lib.notebook(self.key,"open",{})
        self.assertNotEqual(reopened["epoch"],old.epoch)
        self.assertFalse(reopened["executing"])
        fresh = self.agent("import os\nprint(os.getpid(), 'warm_marker' in globals())")
        new_pid, visible = fresh["outputs"][0]["text"].split()
        self.assertGreater(int(new_pid),0)
        self.assertEqual(visible,"False")
        self.assertEqual(reopened["epoch"],self.slot.kernel.epoch)
        new_id = self.slot.kernel.identity
        self.assertNotIn(new_id,(old_id,standalone_id))
        cfg_new = docker_state(new_id)
        for observed in (cfg,cfg_new):
            self.assertEqual((observed["network"],observed["readOnly"],observed["binds"]),("none",True,[]))
            self.assertEqual(set(observed["tmpfs"]),{"/tmp"})
        frames = {}
        for identity, probe in ((old_id,meter),(standalone_id,standalone_meter)):
            frames[identity] = {}
            for phase, lo, hi in (("before",0,start),("transition",start,ack),("after",ack,float("inf"))):
                counts = [sum(lo<=t<hi for t in seq) for seq in (probe.attempts,probe.writes,probe.flushes)]
                self.assertEqual(counts,[1,1,1] if phase=="before" else [0,0,0])
                frames[identity][phase] = dict(zip(("attempt","fullWrite","flush"),counts))
        self.bytes_at("fresh_cell",True)
        self.ledger.unblind("holdout.bin",approved_by="fixture-owner",rationale="synthetic finished")
        self.assertTrue(gone(new_id))
        self.bytes_at("unblind")
        print("P002_EVIDENCE",json.dumps(dict(case="idle",old=old_id,standalone=standalone_id,
            other=other_id,fresh=new_id,oldPid=pid,newPid=int(new_pid),oldConfig=cfg,newConfig=cfg_new,
            lockSeconds=elapsed,frames=frames,
            oldGoneBeforeNextCell=True,otherValue=13,privateMarkerVisible=False,bytes=self.measures)))

    def test_lock_interrupts_inflight_panel_and_discards_outputs(self):
        self.bytes_at("before")
        (self.p.path/"history.bin").write_bytes(b"earlier synthetic rule")
        self.ledger.set_blind_lock("history.bin",reason="fixture history")
        self.agent("warm=41")
        old = self.slot.kernel
        old_id = old.identity
        args = self.add("import time\ntime.sleep(30)\nprint(42)")
        with ThreadPoolExecutor(max_workers=1) as pool:
            run = pool.submit(self.lib.notebook,self.key,"run",args)
            self.assertTrue(old.executing.wait(8))
            start = time.monotonic()
            subprocess.run([sys.executable,"-B","-c",
                "from workbench.provenance import ProvenanceLedger; import sys; "
                "ProvenanceLedger(sys.argv[1]).set_blind_lock('holdout.bin',reason='second rule')",
                str(self.p.path)], check=True, timeout=45)
            ack = time.monotonic()
            elapsed = ack-start
            self.assertTrue(gone(old_id))
            result = run.result(timeout=8)
        record = next(e for e in result["events"] if e["id"]==args["intent"])["result"]
        self.assertEqual(record["status"],"unconfirmed")
        self.assertIn("盲法",record["message"])
        self.assertEqual(result["cells"][-1]["outputs"],[])
        self.assertLess(elapsed,30)
        self.bytes_at("interrupted",True)
        observer = provenance.ProvenanceLedger(self.p.path)
        self.assertEqual(set(observer.list_blind_locks()),{"history.bin","holdout.bin"})
        subprocess.run([sys.executable,"-B","-c",
            "from workbench.provenance import ProvenanceLedger; import sys; "
            "p=ProvenanceLedger(sys.argv[1]); "
            "p.unblind('holdout.bin',approved_by='fixture-owner',rationale='finish'); "
            "p.unblind('history.bin',approved_by='fixture-owner',rationale='finish')",
            str(self.p.path)],check=True,timeout=30)
        self.assertEqual(observer.list_blind_locks(),[])
        self.assertFalse(agent_tools._blind_locks_require_docker(self.p.path))
        self.bytes_at("unblind")
        print("P002_EVIDENCE",json.dumps(dict(case="inflight",old=old_id,oldGoneBeforeNextCell=True,
            cellSleepSeconds=30,lockSeconds=elapsed,status=record["status"],outputs=[],priorManifest=True,
            crossProcessLock=True,crossProcessUnblindReflected=True,bytes=self.measures)))

    def test_transition_retries_unconfirmed_retirement_and_refuses_admission(self):
        from workbench.plot_data import DataError
        self.agent("print(7)")
        control = execution_policy.directory(self.p.path)
        old = self.slot.kernel.identity
        with patch.object(interactive_kernel,"remove_container",side_effect=DataError("fixture cleanup unconfirmed")):
            with self.assertRaisesRegex(PermissionError,"unconfirmed"):
                self.ledger.set_blind_lock("holdout.bin",reason="fixture")
        self.assertTrue(execution_policy.registration(control,old).exists())
        with self.assertRaisesRegex(PermissionError,"盲法"):
            self.agent("print(3+4)")
        self.bytes_at("before_retry")
        self.ledger.set_blind_lock("holdout.bin",reason="retry")
        self.assertTrue(gone(old))
        self.bytes_at("retry_locked",True)
        self.ledger.unblind("holdout.bin",approved_by="fixture",rationale="end")
        self.bytes_at("unblind")

    def test_executor_matrix_and_unavailable_isolation(self):
        from workbench import tool_capabilities
        ctx = agent_tools.ToolContext(self.p.path,"fixture","matrix")
        ctx.panel_notebook = lambda **args: self.lib.agent_notebook(self.p,self.lease,**args)
        run = agent_tools._run_guarded_process
        cases = {
            "sciauto_run_python":{"code":"print(6*7)"},
            "sciauto_run_r":{"code":"cat(6*7)"},
            "sciauto_run_command":{"argv":["python3","--version"]},
            "sciauto_notebook_cell":{"code":"print(6*7)","notebook_path":"ordinary.ipynb"},
            "sciauto_persistent_notebook_cell":{"code":"print(6*7)","notebook_path":"bound.ipynb"},
        }
        self.assertEqual(set(cases),tool_capabilities.ISOLATED)
        rows = []
        real_popen = subprocess.Popen
        self.bytes_at("matrix_initial")

        for locked in (False,True):
            if locked:
                self.ledger.set_blind_lock("holdout.bin",reason="fixture study")
            for name,args in cases.items():
                launches = []
                def observe_launch(command,*pos,**opts):
                    proc = real_popen(command,*pos,**opts)
                    if executing and executing[-1] is not None and list(command)==executing[-1]:
                        launches[-1]["clientPid"] = proc.pid
                    return proc
                executing = []
                def observe(command,*pos,**opts):
                    staged = opts.get("staged_container",False)
                    row = {"executor":"docker" if staged else "host","executable":Path(command[0]).name}
                    if staged:
                        row.update(network=command[command.index("--network")+1],rootReadOnly="--read-only" in command,
                            pull=command[command.index("--pull")+1],
                            tmpfs=command[command.index("--tmpfs")+1])
                        mounts = {}
                        for i, value in enumerate(command):
                            if value=="-v":
                                src, dest = command[i+1].split(":/workspace",1)
                                path, _, mode = dest.partition(":")
                                self.assertFalse(Path(src).resolve().is_relative_to(self.p.path.resolve()))
                                self.assertTrue(Path(src).resolve().is_relative_to(Path(__import__("tempfile").gettempdir()).resolve()))
                                mounts["/workspace"+path] = mode or "rw"
                        self.assertEqual(mounts,{"/workspace":"rw","/workspace/raw":"ro","/workspace/data/raw":"ro"})
                        row["stagedMounts"] = mounts
                        self.assertTrue(row["tmpfs"].startswith("/tmp:rw,"))
                        self.assertEqual((row["network"],row["rootReadOnly"],row["pull"]),("none",True,"never"))
                    if locked:
                        self.assertTrue(staged,"host admitted during blind lock")
                    launches.append(row)
                    executing.append(list(command))
                    try:
                        return run(command,*pos,**opts)
                    finally:
                        executing.pop()
                with patch.object(agent_tools,"_run_guarded_process",side_effect=observe), patch.object(subprocess,"Popen",side_effect=observe_launch):
                    result = json.loads(agent_tools.execute_tool(ctx,name,args))
                row = {"locked":locked,"tool":name,"ok":result["ok"],"launches":launches}
                if result["ok"]:
                    if name in ("sciauto_notebook_cell","sciauto_persistent_notebook_cell"):
                        nb = json.loads((self.p.path/args["notebook_path"]).read_text("utf8"))
                        outputs = nb["cells"][-1]["outputs"]
                        self.assertEqual(len(outputs),1)
                        self.assertEqual((outputs[0]["output_type"],outputs[0]["name"]),("stream","stdout"))
                        self.assertEqual("".join(outputs[0]["text"]).strip(),"42")
                    elif name=="sciauto_run_command":
                        self.assertIn("Python",result["stdout"])
                    else:
                        self.assertEqual(result["stdout"].strip(),"42")
                    if name=="sciauto_persistent_notebook_cell":
                        cfg = docker_state(self.slot.kernel.identity)
                        self.assertEqual((cfg["network"],cfg["readOnly"],cfg["binds"]),("none",True,[]))
                        row.update(kernel=self.slot.kernel.identity,kernelConfig=cfg)
                    else:
                        self.assertEqual(len(launches),1)
                        self.assertGreater(launches[0]["clientPid"],0)
                else:
                    self.assertTrue(locked and name=="sciauto_run_r",result)
                    self.assertEqual(result.get("blockedByHook"),"blind_data_locked")
                    self.assertFalse(launches)
                    row["blockedBy"] = result["blockedByHook"]
                rows.append(row)
                self.bytes_at(("locked:" if locked else "clear:")+name,locked)
        unknown = "sciauto_new_compute_backend"
        with self.assertRaisesRegex(PermissionError,"登记"):
            tool_capabilities.check(unknown,self.p.path)
        unclassified = Mock()
        with patch.dict(agent_tools._HANDLERS,{unknown:unclassified}):
            refused = json.loads(agent_tools.execute_tool(ctx,unknown,{}))
            self.assertFalse(refused["ok"])
            self.assertIn("登记",refused["error"])
            unclassified.assert_not_called()
        with patch("workbench.runtime_paths.find_tool",return_value=None), patch.object(subprocess,"Popen") as launch:
            for name in ("sciauto_run_python","sciauto_run_command","sciauto_notebook_cell"):
                with self.assertRaises(PermissionError):
                    getattr(agent_tools,"_tool_"+name.removeprefix("sciauto_"))(ctx,cases[name])
            with self.assertRaises(PermissionError):
                run([sys.executable,"-V"],self.p.path,lambda:None,5)
            launch.assert_not_called()
        with patch.object(interactive_kernel,"create_container",side_effect=OSError("fixture engine unavailable")), patch.object(agent_tools,"_run_guarded_process") as host:
            with self.assertRaisesRegex(OSError,"engine unavailable"):
                self.lib.agent_notebook(self.p,self.lease,code="print(42)",reset=True)
            host.assert_not_called()
        with patch.object(agent_tools,"_run_guarded_process") as host:
            result=json.loads(agent_tools.execute_tool(ctx,"sciauto_run_r",cases["sciauto_run_r"]))
            self.assertEqual((result["ok"],result["blockedByHook"]),(False,"blind_data_locked"))
            host.assert_not_called()
        self.ledger.unblind("holdout.bin",approved_by="fixture",rationale="complete")
        self.bytes_at("matrix_restored")
        print("P002_EVIDENCE",json.dumps(dict(case="matrix",routes=rows,bytes=self.measures)))

    def test_raw_postcheck_restores_bytes_and_consent_cannot_override(self):
        from workbench import hooks, tool_permissions
        self.bytes_at("before")
        snapshot = hooks.capture_raw_guard_snapshot(self.p.path)
        # Use a fixture-only change by the harness to exercise the recovery operation itself.
        (self.p.path/"raw/input.bin").write_bytes(b"synthetic recovery exercise")
        (self.p.path/"data/raw/reference.bin").write_bytes(b"second synthetic exercise")
        message = hooks.enforce_raw_guard_post_check(self.p.path,snapshot)
        self.assertTrue(message)
        self.bytes_at("after_postcheck")
        for source in ("none","human_named","teammate_message"):
            decision = tool_permissions.evaluate_permission_cascade(workspace_path=self.p.path,
                tool_name="sciauto_write_file",args={"path":"raw/input.bin","content":"fixture"},
                active_run_ids=(),static_mode="allow",consent_source=source,named_targets=("raw/input.bin",))
            self.assertEqual(decision["tier"],"HARD_DENY")
        print("P002_EVIDENCE",json.dumps(dict(case="postcheck",restored=True,
            denySources=["static_allow","human_named","teammate_message"],bytes=self.measures)))

    def test_failure_after_lock_commit_retires_old_kernel(self):
        self.agent("print(3+4)")
        old_id = self.slot.kernel.identity
        save = self.ledger._save_manifest
        def fail_final(manifest):
            if manifest.get("rule_states",{}).get("holdout.bin")=="committed":
                raise OSError("fixture final save unavailable")
            save(manifest)
        with patch.object(self.ledger,"_save_manifest",side_effect=fail_final):
            with self.assertRaisesRegex(OSError,"final save"):
                self.ledger.set_blind_lock("holdout.bin",reason="fixture")
        self.assertTrue(gone(old_id))
        recovered = provenance.ProvenanceLedger(self.p.path)
        self.assertTrue(recovered.is_blind_locked("holdout.bin"))
        self.bytes_at("recovered_after_commit",True)
        recovered.unblind("holdout.bin",approved_by="fixture",rationale="end")
        self.bytes_at("unblind")

    def test_retry_attempts_all_resources_and_confirms_short_lived_container(self):
        control = execution_policy.directory(self.p.path)
        ids = ["a"*64,"b"*64]
        for identity in ids:
            execution_policy.registration(control,identity).touch()
        name = "sciauto-nb-0123456789abcdef"
        marker = execution_policy.staged_registration(control,name,"unconfirmed-")
        marker.touch()
        def remove(identity):
            if identity == ids[0]:
                raise OSError("fixture unconfirmed")
        with patch.object(interactive_kernel,"remove_container",side_effect=remove) as rm, \
             patch.object(agent_tools,"_kill_docker_container"), \
             patch.object(agent_tools,"_assert_docker_container_gone",side_effect=PermissionError("fixture daemon lost")) as confirm:
            with self.assertRaisesRegex(PermissionError,"未确认"):
                self.ledger.set_blind_lock("holdout.bin",reason="fixture")
            self.assertCountEqual([c.args[0] for c in rm.call_args_list],ids)
            confirm.assert_called_once_with(name)
        self.assertFalse(execution_policy.registration(control,ids[1]).exists())
        self.assertTrue(marker.exists())
        with self.assertRaises(PermissionError):
            execution_policy.generation(control)
        with patch.object(interactive_kernel,"remove_container") as rm, patch.object(agent_tools,"_kill_docker_container"), \
             patch.object(agent_tools,"_assert_docker_container_gone") as confirm:
            self.ledger.set_blind_lock("holdout.bin",reason="retry")
            rm.assert_called_once_with(ids[0])
            confirm.assert_called_once_with(name)
        self.assertFalse(marker.exists())
        self.bytes_at("retry_locked",True)
        self.ledger.unblind("holdout.bin",approved_by="fixture",rationale="end")
        self.bytes_at("unblind")

    def test_running_trusted_hook_observes_actual_project_lock(self):
        from workbench import hooks
        script=self.p.path/".sciauto"/"hooks"/"fixture.py"
        script.parent.mkdir(exist_ok=True)
        script.write_text("import time\ntime.sleep(30)\n",encoding="utf8")
        rel=script.relative_to(self.p.path).as_posix()
        digest=hooks.trust_hook_script(self.p.path,rel,approved_by="fixture-owner")
        (self.p.path/".sciauto"/"hooks.json").write_text(json.dumps({"hooks":[
            dict(event="Stop",script=rel,trustSha256=digest,timeoutSec=45)]}),encoding="utf8")
        launched = threading.Event()
        resume = agent_tools._resume_suspended_process
        def observe(proc):
            resume(proc)
            launched.set()
        with patch.object(agent_tools,"_resume_suspended_process",side_effect=observe), ThreadPoolExecutor(max_workers=1) as pool:
            job=pool.submit(hooks.run_lifecycle_hooks,self.p.path,event="Stop")
            self.assertTrue(launched.wait(10))
            start = time.monotonic()
            self.ledger.set_blind_lock("holdout.bin",reason="hook fixture")
            with self.assertRaisesRegex(PermissionError,"盲法"):
                job.result(timeout=8)
            secs=time.monotonic()-start
            self.assertLess(secs,30)
        denied=hooks.run_lifecycle_hooks(self.p.path,event="Stop")
        self.assertEqual((denied["allowed"],denied["executed"]),(False,0))
        self.bytes_at("hook_locked",True)
        self.ledger.unblind("holdout.bin",approved_by="fixture",rationale="end")
        self.bytes_at("unblind")
        print("P002_EVIDENCE",json.dumps(dict(case="hook",sleepSeconds=30,lockSeconds=secs,
            blindHookExecutions=denied["executed"],bytes=self.measures)))

    def test_sequestered_cas_identity_and_bytes_recover_after_release(self):
        from workbench.cas import CASStore
        store = CASStore(self.p.path)
        payload = self.inputs["holdout.bin"]
        digest = store.put_file(self.p.path/"holdout.bin")
        store.set_ref("file:holdout.bin",digest)
        self.assertEqual(store.get_bytes(digest),payload)
        self.ledger.set_blind_lock("holdout.bin",reason="synthetic history")
        self.assertTrue(provenance.is_cas_digest_blind_sequestered(self.p.path,digest))
        self.assertFalse(store._object_path(digest).exists())
        self.bytes_at("locked_cas",True)
        self.ledger.unblind("holdout.bin",approved_by="fixture",rationale="end")
        self.assertFalse(provenance.is_cas_digest_blind_sequestered(self.p.path,digest))
        self.assertEqual(store.get_bytes(digest),payload)
        self.bytes_at("restored_cas")
