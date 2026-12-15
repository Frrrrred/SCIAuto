"""Cooperative recovery runs through the actual Python and R tool handlers."""
import json
import os
from pathlib import Path
import random
import subprocess
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import patch

from workbench import agent_tools as tools, container_rpc, dag_executor as dag, runtime_paths


PYTHON_EXAMPLE = """from __future__ import annotations
import os, random
random.seed(47)
state = sci_load({"iteration": 0, "total": 0})
print("start", state["iteration"], flush=True)
for i in range(state["iteration"], 6):
    state.update(iteration=i+1, total=state["total"]+random.randrange(1000000))
    sci_save(state)
    if i == 1 and os.path.isfile("interrupt"):
        os._exit(73)
print(state["total"])
"""


class ProgramCheckpoint(TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(TemporaryDirectory()))
        self.ctx = tools.ToolContext(self.root, "chat", "job")
        self.args = dict(code=PYTHON_EXAMPLE, use_docker=False, checkpoint_id="chain-1",
                         checkpoint_inputs=["seed.txt"])
        (self.root / "seed.txt").write_text("47")
        self.enterContext(patch.object(container_rpc, "can_use_project_sandbox", return_value=False))
        self.enterContext(patch.object(tools, "_host_has_real_scancel", return_value=False))

    def run_python(self, **kwargs):
        return tools._HANDLERS["sciauto_run_python"](self.ctx, {**self.args, **kwargs})

    def test_process_exit_restores_loop_and_rng_and_never_restarts_finished_steps(self):
        flag = self.root / "interrupt"
        flag.touch()
        failed = self.run_python()
        self.assertEqual(failed["exitCode"], 73, failed)
        self.assertFalse(failed["ok"])
        self.assertEqual(failed["checkpoint"]["sequence"], 2)
        flag.unlink()
        resumed = self.run_python()
        self.assertTrue(resumed["ok"], resumed)
        self.assertTrue(resumed["checkpoint"]["resumed"])
        rng = random.Random(47)
        baseline = sum(rng.randrange(1000000) for _ in range(6))
        self.assertEqual(resumed["stdout"].splitlines(), ["start 2", str(baseline)])
        again = self.run_python()
        self.assertEqual(again["stdout"].splitlines(), ["start 6", str(baseline)])
        self.assertEqual(again["checkpoint"]["sequence"], 6)

    def test_numpy_first_import_after_load_and_missing_runtime(self):
        from workbench.capability_matrix import python_report
        if not python_report()["modules"]["numpy"]:
            self.skipTest("NumPy is optional in the selected scientific environment")
        code = """import os
s = sci_load({"iteration":0,"total":0})
import numpy as np
if not s["iteration"]:
    np.random.seed(7)
for i in range(s["iteration"],6):
    s.update(iteration=i+1, total=s["total"] + float(np.random.randn()))
    sci_save(s)
    if i == 2 and os.path.isfile("interrupt"):
        os._exit(73)
print(s["total"])
"""
        flag = self.root / "interrupt"
        flag.touch()
        self.assertEqual(self.run_python(code=code)["exitCode"], 73)
        flag.unlink()
        slot, = self.root.glob(".sciauto-progress/*.bin")
        saved = slot.read_bytes()
        from workbench.program_checkpoint import prepare
        program = prepare(self.root, "python", {**self.args, "code": code})
        missing = subprocess.run([runtime_paths.execution_python(), "-I", "-S", "-B", "-"], input=program.code.encode(),
                                 cwd=self.root, capture_output=True, timeout=15)
        self.assertNotEqual(missing.returncode, 0)
        self.assertIn(b"numpy", missing.stderr)
        self.assertEqual(slot.read_bytes(), saved)
        resumed = self.run_python(code=code)
        full = self.run_python(code=code, checkpoint_id="baseline")
        self.assertTrue(resumed["ok"] and full["ok"], [resumed, full])
        self.assertEqual(resumed["stdout"], full["stdout"])

    def test_upgrade_reuses_verified_root_slot_without_touching_the_original(self):
        flag = self.root / "interrupt"
        flag.touch()
        self.assertEqual(self.run_python()["exitCode"], 73)
        flag.unlink()
        slot, = self.root.glob(".sciauto-progress/*.bin")
        old = self.root / (".sciauto-progress-" + slot.name)
        slot.rename(old)
        saved = old.read_bytes()
        with self.assertRaisesRegex(ValueError, "代码"):
            self.run_python(code=PYTHON_EXAMPLE.replace("47", "48"))
        self.assertFalse(slot.exists())
        self.assertIn("start 2", self.run_python()["stdout"])
        self.assertIn("start 6", self.run_python()["stdout"])
        self.assertEqual(old.read_bytes(), saved)

    def test_incompatible_older_checkpoint_is_preserved_without_claiming_recovery(self):
        from workbench.program_checkpoint import MAX_STATE, prepare
        from workbench.program_runtime import _sci_encode
        program = prepare(self.root, "python", self.args)
        slot = self.root/program.relative
        slot.parent.mkdir(parents=True,exist_ok=True)
        # A valid checkpoint envelope with a different Python runtime identity.
        saved = _sci_encode(lambda state:dict(runtime=["cpython",3,0,0],state=state),
                            {"iteration":2,"total":15},MAX_STATE,program.identity,2,b"")
        slot.write_bytes(saved)
        failed = self.run_python()
        self.assertIn("Python runtime changed",failed["stderr"])
        self.assertFalse(failed["ok"])
        self.assertFalse(failed["checkpoint"]["resumed"])
        self.assertFalse(failed["checkpoint"]["saved"])
        self.assertIn("原运行环境",failed["error"])
        self.assertEqual(slot.read_bytes(),saved)

    def test_runtime_rejects_lost_updates_and_double_loads(self):
        from workbench.program_runtime import _sci_program

        path = self.root / "sample.bin"
        load, save = _sci_program(path, "abc", 32768)
        with self.assertRaises(RuntimeError):
            save(1)
        self.assertEqual(load(0), 0)
        with self.assertRaises(RuntimeError):
            load()
        save(1)
        other, store = _sci_program(path, "abc", 32768)
        self.assertEqual(other(), 1)
        store(2)
        with self.assertRaises(ValueError):
            save(3)
        self.assertEqual(_sci_program(path, "abc", 32768)[0](), 2)

    def test_incompatible_rng_version_cannot_change_live_random_stream(self):
        from workbench.program_runtime import _sci_rng

        original = random.getstate()
        capture, restore = _sci_rng()
        prior = capture(1)
        prior["runtime"] = ["incompatible"]
        with self.assertRaisesRegex(ValueError, "runtime"):
            restore(prior)
        self.assertEqual(random.getstate(), original)

    def test_input_code_corruption_and_user_files_never_get_replaced(self):
        original = self.run_python()
        self.assertTrue(original["ok"], original)
        slot, = self.root.glob(".sciauto-progress/*.bin")
        before = slot.read_bytes()
        with self.assertRaisesRegex(ValueError, "输入|代码"):
            self.run_python(code=PYTHON_EXAMPLE.replace("47", "48"))
        (self.root / "seed.txt").write_text("48")
        with self.assertRaisesRegex(ValueError, "输入"):
            self.run_python()
        self.assertEqual(slot.read_bytes(), before)
        (self.root / "seed.txt").write_text("47")
        for content in (b"my data", before[:-1]):
            slot.write_bytes(content)
            with self.assertRaises(ValueError):
                self.run_python()
            self.assertEqual(slot.read_bytes(), content)

    def test_json_state_cannot_change_type_or_drop_nonfinite_values(self):
        for value in ("(1,2)", "{1:2}", "float('nan')"):
            result = self.run_python(code=f"sci_load(None); sci_save({value})")
            self.assertFalse(result["ok"])
            self.assertFalse(list(self.root.glob(".sciauto-progress/*.bin")))

    def test_requires_a_valid_name_and_project_inputs(self):
        for opts in [{"checkpoint_id": "../a"}, {"checkpoint_inputs": ["../a"]},
                     {"checkpoint_inputs": "seed.txt"}, {"checkpoint_inputs": ["missing"]}]:
            with self.assertRaises((PermissionError, ValueError, FileNotFoundError)):
                self.run_python(**opts)

    def test_dag_and_program_inputs_share_the_same_invalidation_boundary(self):
        (self.root / "data.txt").write_text("common")
        node = dict(id="fit", tool="sciauto_run_python", args=self.args, inputs=["data.txt"])
        last = dict(id="check", after=["fit"], tool="sciauto_read_file", args={"path": "data.txt"})
        def run(action):
            return dag.execute_dag_workflow(self.ctx, dict(workflow_id="study", action=action, nodes=[node, last]))

        self.assertEqual(run("execute")["done"], ["fit", "check"])
        loaded = self.run_python(checkpoint_inputs=["data.txt", "seed.txt"])
        self.assertIn("start 6", loaded["stdout"])
        (self.root / "seed.txt").write_text("48")
        self.assertEqual(run("resume")["done"], [])
        (self.root / "seed.txt").write_text("47")
        (self.root / "data.txt").write_text("changed")
        with self.assertRaisesRegex(ValueError, "输入"):
            self.run_python(checkpoint_inputs=["seed.txt", "data.txt"])

    def test_failure_during_atomic_publication_leaves_previous_state_usable(self):
        code = """import os
v = sci_load(0)
print(v)
if v == 0:
    sci_save(1)
    def broken(*args):
        raise OSError("replace failed")
    os.replace = broken
    sci_save(2)
"""
        first = self.run_python(code=code)
        self.assertFalse(first["ok"])
        self.assertIn("replace failed", first["stderr"])
        self.assertEqual(first["checkpoint"]["sequence"], 1)
        self.assertEqual(self.run_python(code=code)["stdout"].strip(), "1")

    def test_script_may_not_publish_over_an_existing_user_result_in_docker(self):
        (self.root / "result.txt").write_text("reviewed")
        def change(argv, *_args, **options):
            stage_root = Path(argv[argv.index("-v")+1].removesuffix(":/workspace"))
            (stage_root/"result.txt").write_text("new")
            return 0, "", ""

        self.ctx.consent_source = "human_named"
        with patch.object(tools, "_run_guarded_process", side_effect=change), \
                patch.object(tools, "_kill_docker_container"), patch.object(tools, "_assert_docker_container_gone"):
            with self.assertRaisesRegex(PermissionError, "已有文件"):
                self.run_python(use_docker=True)
        self.assertEqual((self.root / "result.txt").read_text(), "reviewed")

    def test_documented_r_loop_reaches_sandbox_through_public_entry(self):
        guide = Path(__file__).resolve().parents[2] / "docs" / "program-checkpoints.md"
        fence = "```"
        code = guide.read_text(encoding="utf-8").split(fence + "r\n", 1)[1].split(fence, 1)[0]
        self.ctx.sandbox_only = True
        with patch.object(container_rpc, "can_use_project_sandbox", return_value=True), \
                patch.object(container_rpc, "try_project_sandbox_exec", return_value={"exitCode": 0}) as rpc:
            result = json.loads(tools.execute_tool(self.ctx, "sciauto_run_r",
                                dict(code=code, checkpoint_id="r-mc-47", checkpoint_inputs=[])))
        self.assertTrue(result["ok"], result)
        rpc.assert_called_once()
        self.assertEqual(rpc.call_args.kwargs["kind"], "r")
        self.assertIn(code.strip(), rpc.call_args.kwargs["code"])

    def test_public_tool_with_real_timeout_restores_saved_state(self):
        flag = self.root / "interrupt"
        flag.touch()
        args = dict(self.args, code=PYTHON_EXAMPLE.replace("os._exit(73)", "import time; time.sleep(30)"),
                    timeout_sec=2)
        try:
            first = json.loads(tools.execute_tool(self.ctx, "sciauto_run_python", args))
        except TimeoutError:
            pass
        else:
            self.assertFalse(first["ok"])
            self.assertIn("超时", first.get("error", ""), first)
        flag.unlink()
        later = json.loads(tools.execute_tool(self.ctx, "sciauto_run_python", args))
        self.assertTrue(later["ok"], later)
        self.assertIn("start 2", later["stdout"])

    def test_staged_timeout_keeps_only_the_checkpoint(self):
        def stage(argv, root, guard, timeout, *, stdin_bytes, **options):
            stage_root = Path(argv[argv.index("-v")+1].removesuffix(":/workspace"))
            (stage_root/"interrupt").touch()
            (stage_root/"partial.txt").write_text("unfinished")
            proc = subprocess.run([runtime_paths.execution_python(), "-I", "-B", "-"], cwd=stage_root,
                                  input=stdin_bytes, capture_output=True, timeout=15)
            self.assertEqual(proc.returncode, 73, proc.stderr)
            raise TimeoutError("脚本或命令执行超时")

        with patch.object(tools, "_run_guarded_process", side_effect=stage), \
                patch.object(tools, "_kill_docker_container"), patch.object(tools, "_assert_docker_container_gone"):
            with self.assertRaises(TimeoutError):
                self.run_python(use_docker=True)
        self.assertFalse((self.root/"partial.txt").exists())
        self.assertFalse((self.root/"interrupt").exists())
        self.assertIn("start 2", self.run_python()["stdout"])
