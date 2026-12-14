"""Exercise notebook isolation through the registered tool and real local UI bridge."""
from pathlib import Path
import json
import tempfile
import unittest
from uuid import uuid4
from unittest.mock import patch
from workbench import agent_tools
from local_backend import Library


class SharedNotebook(unittest.TestCase):
    def test_agent_consumes_the_same_scoped_panel_state(self):
        home = Path(self.enterContext(tempfile.TemporaryDirectory(ignore_cleanup_errors=True)))
        lib = Library(home, [])
        self.addCleanup(lib.notebooks.close_all)
        item = lib.create("shared")
        project_id = item["id"]
        call = lambda op, **args: lib.notebook(project_id, op, args)
        view = call("open")
        view = call("add", revision=view["revision"], code="panel_marker=37")
        call("run", revision=view["revision"], cell=view["cells"][-1]["id"], intent=uuid4().hex)
        with lib.selected(project_id) as (project, lease, jobs):
            ctx = agent_tools.ToolContext(project.path, "sample", "run")
            ctx.panel_notebook = lambda **args: lib.agent_notebook(project, lease, **args)
            raw = agent_tools.execute_tool(ctx, "sciauto_persistent_notebook_cell",
                        {"notebook_path":"shared.ipynb","code":"agent_marker=41\nprint(panel_marker)"})
            res = json.loads(raw)
            self.assertTrue(res["ok"], res)
            self.assertEqual(res["stdout"].strip(), "37")
        view = call("open")
        view = call("add", revision=view["revision"], code="print(agent_marker)")
        view = call("run", revision=view["revision"], cell=view["cells"][-1]["id"], intent=uuid4().hex)
        self.assertEqual(view["cells"][-1]["outputs"][0]["text"].strip(), "41")

    def test_blind_epoch_in_existing_offline_kernel(self):
        import subprocess
        from workbench import provenance
        from workbench.column_notebook import BASE
        from workbench.models import Catalogue, PublishedModel
        home = Path(self.enterContext(tempfile.TemporaryDirectory(ignore_cleanup_errors=True)))
        lib = Library(home, [])
        self.addCleanup(lib.notebooks.close_all)
        item = lib.create("blind-epoch")
        with lib.selected(item["id"]) as (project, lease, jobs):
            model = PublishedModel("agy-claude--claude-opus-5-5", "test")
            chat = jobs.new_chat(lease,model)
            task = jobs.enqueue(lease,chat,Catalogue(None,(1,1),(model,)),"fixture")
            ctx = agent_tools.context_for_task(task)
            self.assertTrue(callable(ctx.panel_notebook))
            # Invoke the bound execution adapter directly; model consent has separate tests.
            first = ctx.panel_notebook(code="epoch_marker=37",reset=False)
            self.assertEqual(first["execution_count"],1)
            ident = (project.id,project.key,lease.sid,lease.generation)
            slot = lib.notebooks.slot(ident)
            old_epoch = slot.kernel.epoch
            cfg = json.loads(subprocess.check_output(BASE+["inspect",slot.kernel.identity]))[0]
            self.assertEqual(cfg["HostConfig"]["NetworkMode"],"none")
            self.assertTrue(cfg["HostConfig"]["ReadonlyRootfs"])
            self.assertEqual(cfg["HostConfig"].get("Binds") or [],[])
            marker = project.path/"fixture.csv"
            marker.write_bytes(b"synthetic input")
            ledger = provenance.ProvenanceLedger(project.path)
            ledger.set_blind_lock("fixture.csv",reason="synthetic protocol")
            after = ctx.panel_notebook(code="print('epoch_marker' in globals())",reset=False)
            self.assertNotEqual(slot.kernel.epoch,old_epoch)
            self.assertEqual(after["outputs"][0]["text"].strip(),"False")
            jobs.stop(lease,task.id)

    def test_idle_survives_two_minutes(self):
        import time
        home = Path(self.enterContext(tempfile.TemporaryDirectory(ignore_cleanup_errors=True)))
        lib = Library(home, [])
        self.addCleanup(lib.notebooks.close_all)
        item = lib.create("long-idle")
        call = lambda op,**args:lib.notebook(item["id"],op,args)
        state=call("open")
        state=call("add",revision=state["revision"],code="panel_marker=37")
        state=call("run",revision=state["revision"],cell=state["cells"][-1]["id"],intent=uuid4().hex)
        with lib.selected(item["id"]) as (project,lease,jobs):
            first=lib.agent_notebook(project,lease,code="agent_marker=41\nprint(panel_marker)",reset=False)
            self.assertEqual(first["outputs"][0]["text"].strip(),"37")
            tick=time.monotonic()
            time.sleep(121)
            state=call("add",revision=state["revision"],code="print(agent_marker)")
            state=call("run",revision=state["revision"],cell=state["cells"][-1]["id"],intent=uuid4().hex)
            again=lib.agent_notebook(project,lease,code="print(panel_marker)",reset=False)
            self.assertEqual(again["outputs"][0]["text"].strip(),"37")
            self.assertEqual(state["cells"][-1]["outputs"][0]["text"].strip(),"41")
            self.assertGreater(time.monotonic()-tick,120)

    def test_running_agent_cancellation_discards_notebook_and_closes_container(self):
        from threading import Thread
        import subprocess
        from workbench import science_precision
        from workbench.column_notebook import BASE
        from workbench.models import Catalogue, PublishedModel
        home = Path(self.enterContext(tempfile.TemporaryDirectory(ignore_cleanup_errors=True)))
        lib = Library(home, [])
        self.addCleanup(lib.notebooks.close_all)
        item = lib.create("cancel-in-flight")
        with lib.selected(item["id"]) as (project, lease, jobs):
            model = PublishedModel("agy-claude--claude-opus-5-5","synthetic")
            chat = jobs.new_chat(lease,model)
            task = jobs.enqueue(lease,chat,Catalogue(None,(1,1),(model,)),"fixture")
            with project.transaction() as db:
                agent_tools.bind_task_db(db,task)
            ctx = agent_tools.context_for_task(task,guard=lambda:jobs._guard(task))
            ctx.panel_notebook(code="seed=1",reset=False)
            slot = lib.notebooks.slot((project.id,project.key,lease.sid,lease.generation))
            running = slot.kernel
            identity = running.identity
            protected = project.path/"fixture-input.bin"
            protected.write_bytes(bytes(range(256)))
            errors = []
            def call():
                try:
                    science_precision._tool_persistent_notebook_cell(ctx,{"notebook_path":"cancelled.ipynb",
                        "code":"import time; time.sleep(8); print(41)", "timeout_sec":30})
                except Exception as exc:
                    errors.append(exc)
            thread = Thread(target=call)
            thread.start()
            try:
                self.assertTrue(running.executing.wait(12),repr(errors))
            finally:
                self.assertTrue(lib.stop_turn(item["id"],chat,task.id)["requested"])
                thread.join(25)
            self.assertFalse(thread.is_alive())
            self.assertTrue(errors)
            self.assertFalse((project.path/"cancelled.ipynb").exists())
            self.assertEqual(protected.read_bytes(),bytes(range(256)))
            self.assertFalse(subprocess.check_output(BASE+["ps","-aq","--no-trunc","--filter","id="+identity]).strip())

    def test_cancelled_staged_run_requires_confirmed_removal(self):
        from contextlib import nullcontext
        from unittest.mock import Mock
        root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        publish = Mock()
        with patch.object(agent_tools,"_staged_docker_workspace",return_value=nullcontext(([],publish))), \
             patch.object(agent_tools,"_run_guarded_process",side_effect=InterruptedError("cancelled")), \
             patch.object(agent_tools,"_kill_docker_container") as kill, \
             patch.object(agent_tools,"_assert_docker_container_gone",side_effect=PermissionError("unconfirmed")) as confirm:
            with self.assertRaisesRegex(PermissionError,"unconfirmed"):
                agent_tools._run_staged_docker_exec(root,"sciauto-py-0123456789abcdef","fixture",["true"],lambda:None,1)
        kill.assert_called_once_with("sciauto-py-0123456789abcdef")
        confirm.assert_called_once_with("sciauto-py-0123456789abcdef")
        publish.assert_not_called()

    def test_blind_production_tools_refuse_unavailable_isolation(self):
        from unittest.mock import Mock
        from workbench import provenance, tool_capabilities
        root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        (root/"synthetic.bin").write_bytes(b"fixture")
        ledger = provenance.ProvenanceLedger(root)
        ledger.set_blind_lock("synthetic.bin",reason="fixture")
        sealed = (root/"synthetic.bin").read_bytes()
        ctx = agent_tools.ToolContext(root,"unit","unit")
        cases = [(agent_tools._tool_run_python,{"code":"print(1)"}),
                 (agent_tools._tool_notebook_cell,{"notebook_path":"one.ipynb","code":"print(1)"})]
        with patch("workbench.runtime_paths.find_tool",return_value=None),patch.object(agent_tools,"_run_guarded_process") as host:
            for handler,args in cases:
                with self.subTest(handler=handler.__name__), self.assertRaises(PermissionError):
                    handler(ctx,args)
            host.assert_not_called()
        for name in ("new_unclassified_tool","sciauto_compile_manuscript","sciauto_export_repro_bundle"):
            with self.subTest(name=name), self.assertRaises(PermissionError):
                tool_capabilities.check(name,root)
        self.assertEqual((root/"synthetic.bin").read_bytes(),sealed)
        ledger.unblind("synthetic.bin",approved_by="fixture-owner",rationale="completed synthetic test")
        self.assertEqual((root/"synthetic.bin").read_bytes(),b"fixture")

    def test_blind_script_and_stateless_notebook_use_offline_staging(self):
        from workbench import provenance
        root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        raw = root/"raw"/"study-input.bin"
        raw.parent.mkdir()
        raw.write_bytes(bytes(range(48)))
        (root/"sealed.bin").write_bytes(b"synthetic blind input")
        ledger = provenance.ProvenanceLedger(root)
        ledger.set_blind_lock("sealed.bin",reason="fixture")
        ctx=agent_tools.ToolContext(root,"unit","unit")
        exits=[]
        run=agent_tools._run_guarded_process
        def observe(command,*args,**kwargs):
            self.assertEqual(command[0:2],["docker","run"])
            self.assertEqual(command[command.index("--network")+1],"none")
            self.assertIn("--read-only",command)
            self.assertIn("--tmpfs",command)
            self.assertIn(agent_tools.research_engine.role_image("science_notebook"), command)
            self.assertTrue(any(part.endswith(":/workspace/raw:ro") for part in command))
            self.assertFalse(any(str(root.resolve()).casefold() in part.casefold() for part in command))
            exits.append(tuple(command))
            return run(command,*args,**kwargs)
        with patch.object(agent_tools,"_run_guarded_process",side_effect=observe):
            first=agent_tools._tool_run_python(ctx,{"code":"print(3+4)"})
            self.assertTrue(first["ok"],first)
            self.assertEqual(first["stdout"].strip(),"7")
            second=agent_tools._tool_notebook_cell(ctx,{"notebook_path":"positive.ipynb","code":"print(3+5)"})
            self.assertTrue(second["ok"],second)
        stored=json.loads((root/"positive.ipynb").read_text("utf8"))
        self.assertIn("8",str(stored["cells"][-1]["outputs"]))
        self.assertEqual(raw.read_bytes(),bytes(range(48)))
        self.assertEqual(len(exits),2)
