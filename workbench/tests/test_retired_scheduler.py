"""Retired scheduler requests must not regain authority through old session data."""
import os
import json
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
from unittest import TestCase
from unittest.mock import patch

from workbench import agent_tools, process_monitor, research_turn, skill_sources
from workbench import tool_capabilities, tool_permissions, turn_permission


class RetiredScheduler(TestCase):
    def test_old_dispatch_never_redirects_and_browser_still_stops_at_login(self):
        with TemporaryDirectory() as root:
            ctx = agent_tools.ToolContext(Path(root), "chat", "job")
            with patch.object(agent_tools,"_http_get_text",return_value="<title>Sign in</title>") as fetch:
                with self.assertRaisesRegex(ValueError, "未知"):
                    agent_tools.execute_tool(ctx, "sciauto_slurm_job", {"action":"status"})
                fetch.assert_not_called()
                response=agent_tools.execute_tool(ctx, "sciauto_browser_research", {"url":"https://papers.example.org/"})
                self.assertTrue(json.loads(response)["needsHumanTakeover"])
                fetch.assert_called_once()

    def test_managed_host_fails_closed_if_isolation_is_unavailable(self):
        with TemporaryDirectory() as root:
            ctx = agent_tools.ToolContext(Path(root), "chat", "job")
            with patch.object(agent_tools, "_host_has_real_scancel", return_value=True), \
                    patch("workbench.runtime_paths.find_tool", return_value=None), \
                    patch("workbench.container_rpc.can_use_project_sandbox", return_value=False), \
                    patch.object(agent_tools,"_run_guarded_process") as launch:
                result=json.loads(agent_tools.execute_tool(ctx, "sciauto_run_python", {"code":"print(1)"}))
                self.assertFalse(result["ok"])
                self.assertIn("受调度主机",result["error"])
                self.assertNotIn("sciauto_slurm_job",result["error"])
                launch.assert_not_called()

    def test_only_browser_tool_is_offered_for_browser_requests(self):
        browser = skill_sources.skill_projection("fixture", "", "浏览器")
        self.assertIn("browser", browser["packIds"])
        self.assertIn("sciauto_browser_research", browser["schemaNames"])
        self.assertNotIn("sciauto_slurm_job", tool_capabilities.KNOWN)
        for packs in ("all", ["cluster_browser"], ["browser"]):
            menu = research_turn.offered([], options={"cacheStable":True, "toolpacks":packs})
            self.assertNotIn("sciauto_slurm_job", [row["name"] for row in menu])
        self.assertNotIn("browser", skill_sources.skill_projection("fixture", "", "slurm sbatch")["packIds"])

    def test_stale_consent_and_task_ids_cannot_authorize_scheduler_access(self):
        task = SimpleNamespace(allowed_slurm_job_ids=("99",), host_consent_source="human_named",
                               host_named_targets=("sciauto_slurm_job",))
        self.assertEqual(turn_permission._trusted_host_consent(task), ("human_named",task.host_named_targets))
        with TemporaryDirectory() as root:
            for action in ("cancel", "status", "submit-sbatch", "direct-ssh", "preflight"):
                result=tool_permissions.evaluate_permission_cascade(
                    workspace_path=Path(root), tool_name="sciauto_slurm_job",
                    args={"action":action, "job_id":"99"}, consent_source="human_named",
                    named_targets=task.host_named_targets, static_mode="allow")
                self.assertEqual(result["tier"],"HARD_DENY")

    def test_direct_scheduler_commands_and_wrappers_remain_blocked(self):
        with TemporaryDirectory() as root:
            for command in ("scancel 99", "squeue", "scontrol show job 99", "sbatch run.sh",
                            "sacct -j 99", "env LANG=C srun -N 1 sample", "bash -c 'sinfo -N'"):
                with self.subTest(command=command):
                    result = tool_permissions.evaluate_permission_cascade(
                        workspace_path=Path(root), tool_name="terminal", args={"command":command},
                        static_mode="allow", consent_source="human_named", named_targets=("terminal",))
                    self.assertEqual(result["tier"],"HARD_DENY")

    def test_scheduler_privileges_are_not_forwarded_to_local_processes(self):
        with patch.dict(os.environ,SCIAUTO_ALLOWED_SLURM_JOBS="99",SLURM_JOB_ID="99",SLURM_JWT="key"):
            env = agent_tools._scrubbed_env()
            self.assertFalse(any("SLURM" in key for key in env))

    def test_custom_scheduler_client_and_stale_environment_force_isolation(self):
        with TemporaryDirectory() as folder:
            (Path(folder)/"squeue.exe").touch()
            with patch.dict(os.environ,PATH=folder):
                self.assertTrue(agent_tools._host_has_real_scancel(folder))
                self.assertNotIn(folder,agent_tools._scrubbed_env()["PATH"].split(os.pathsep))
                self.assertIn("sbatch",agent_tools._SHIM_EXPECTED)
                self.assertNotIn(b"SCIAUTO_ALLOWED_SLURM_JOBS",agent_tools._SITECUSTOMIZE_BYTES)

    def test_old_scheduler_tables_are_absent_from_the_live_monitor(self):
        data=process_monitor.snapshot_all_pools(SimpleNamespace(directories=lambda:[]))
        self.assertIn("turnsAndDags",data["pools"])
        self.assertNotIn("slurmJobs",data["pools"])
