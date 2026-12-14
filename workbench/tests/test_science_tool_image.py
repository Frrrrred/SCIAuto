"""Check the registered tools' final Docker arguments without contacting Docker."""
import json
import os
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from workbench import agent_tools as tools, container_rpc


class ScienceImageSelection(unittest.TestCase):
    def setUp(self):
        home = Path(self.enterContext(tempfile.TemporaryDirectory()))
        root = home / "project"
        root.mkdir()
        self.ctx = tools.ToolContext(root, "chat", "job")
        self.ctx.sandbox_only = True
        self.ctx.allowed_slurm_job_ids = ("sample",)
        self.manifest = home / "images.json"
        self.image = "sha256:" + "a" * 64
        self.manifest.write_text(json.dumps({"images": {"science_notebook": self.image}}), "utf8")
        self.enterContext(patch.dict(os.environ, SCIAUTO_IMAGE_SCIENCE_NOTEBOOK="", SCIAUTO_IMAGES_MANIFEST=""))
        self.enterContext(patch.object(container_rpc, "can_use_project_sandbox", return_value=False))
        self.enterContext(patch.object(tools, "_ensure_capability_shim_dir", return_value=str(home)))
        self.enterContext(patch.object(tools, "_host_has_real_scancel", return_value=False))
        self.enterContext(patch.object(tools.shutil, "which", return_value="docker"))
        self.enterContext(patch.object(tools, "_kill_docker_container"))
        self.enterContext(patch.object(tools, "_assert_docker_container_gone"))
        self.process = self.enterContext(patch.object(tools, "_run_guarded_process", return_value=(0, "ok", "")))

    def run_tool(self, name, args, expected):
        result = tools._HANDLERS[name](self.ctx, args)
        self.assertTrue(result["ok"], result)
        command = self.process.call_args.args[0]
        params = self.process.call_args.kwargs
        self.assertEqual(command[:2], ["docker", "run"])
        self.assertEqual(command[command.index("--network") + 1], "none")
        self.assertEqual(command[command.index("--pull") + 1], "never")
        self.assertEqual(command[command.index("-w") + 2:], [expected, *args.get("argv", ["python3", "-I", "-B", "-"])])
        self.assertEqual(params["stdin_bytes"], args["code"].encode() if "code" in args else None)
        self.assertEqual(params["allowed_slurm_job_ids"], self.ctx.allowed_slurm_job_ids)

    def test_science_tools_resolve_each_invocation_with_explicit_precedence(self):
        self.run_tool("sciauto_run_python", {"code": "print(1)"}, tools.DOCKER_PY_IMAGE)
        os.environ["SCIAUTO_IMAGES_MANIFEST"] = str(self.manifest)
        self.run_tool("sciauto_run_python", {"code": "print(1)"}, self.image)
        pinned = "sha256:" + "b" * 64
        os.environ["SCIAUTO_IMAGE_SCIENCE_NOTEBOOK"] = pinned
        for name, args in [
            ("sciauto_run_python", {"code": "print(1)", "use_docker": False}),
            ("sciauto_run_command", {"argv": ["python3", "--version"]}),
            ("sciauto_notebook_cell", {"notebook_path": "notes.ipynb", "code": "print(2)"}),
        ]:
            with self.subTest(name=name):
                self.run_tool(name, args, pinned)

    def test_missing_local_module_retries_in_the_configured_image(self):
        self.ctx.sandbox_only = False
        os.environ["SCIAUTO_IMAGES_MANIFEST"] = str(self.manifest)
        self.process.side_effect = [(1, "", "ModuleNotFoundError"), (0, "ok", "")]
        self.run_tool("sciauto_run_python", {"code": "import unavailable"}, self.image)
        self.assertEqual(self.process.call_count, 2)

    def test_invalid_override_fails_closed_even_with_a_valid_manifest(self):
        os.environ["SCIAUTO_IMAGE_SCIENCE_NOTEBOOK"] = "sha256:bad"
        os.environ["SCIAUTO_IMAGES_MANIFEST"] = str(self.manifest)
        with self.assertRaisesRegex(ValueError, "SHA-256"):
            tools._HANDLERS["sciauto_run_python"](self.ctx, {"code": "print(3)"})
        self.process.assert_not_called()

    def test_explicit_manifest_without_science_role_does_not_revert_to_builtin(self):
        os.environ["SCIAUTO_IMAGES_MANIFEST"] = str(self.manifest)
        self.manifest.write_text('{"images": {}}', "utf8")
        with self.assertRaisesRegex(ValueError, "science_notebook"):
            tools._HANDLERS["sciauto_run_command"](self.ctx, {"argv": ["python3", "--version"]})
        self.process.assert_not_called()

    def test_configured_sidecar_needs_no_local_image(self):
        os.environ["SCIAUTO_IMAGE_SCIENCE_NOTEBOOK"] = "sha256:bad"
        with patch.object(container_rpc, "can_use_project_sandbox", return_value=True), \
             patch.object(container_rpc, "try_project_sandbox_exec", return_value={"exitCode": 0, "stdout": "rpc"}):
            result = tools._HANDLERS["sciauto_run_python"](self.ctx, {"code": "print(4)"})
        self.assertEqual(result["stdout"], "rpc")
        self.process.assert_not_called()
