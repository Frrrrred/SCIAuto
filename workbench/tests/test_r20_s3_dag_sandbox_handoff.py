"""R20 Stage 3 TDD Suite: Human-Breakpoint Interactive DAG, Default Container Sandbox Routing, Blind Vault & Clean-Window Relay."""
from __future__ import annotations

import os
from pathlib import Path
import socket
import sys
import tempfile
import threading
import unittest
from unittest import mock

REPO_ROOT = Path(__file__).resolve().parents[2]
for _p in (str(REPO_ROOT), str(REPO_ROOT / "frontend")):
    if _p not in sys.path:
        sys.path.insert(0, _p)

from docker import sandbox_runner
from frontend import local_backend
from workbench import agent_tools, dag_executor, process_handoff, provenance


class R20Stage3DagSandboxHandoffTests(unittest.TestCase):
    def test_01_dag_human_approval_breakpoint_steering_note_node_crud_and_real_rpc_execution(self):
        with tempfile.TemporaryDirectory() as tmp:
            lib = local_backend.Library(Path(tmp) / "lib", [])
            proj_id = lib.create("DAG Breakpoint Lab")["id"]
            ws = Path(lib.project_path(proj_id))
            proj,lease,jobs=self.enterContext(lib.selected(proj_id))
            with proj.transaction(write=True) as db:
                db.execute("INSERT INTO chats VALUES(?,?,?,?)",("chat_dag",lease.sid,"","DAG fixture"))
            ctx = agent_tools.ToolContext(project_path=ws,chat_id="chat_dag",job_id="0"*32,lease=lease,
                                          guard=lambda:proj.check(lease,"write"))

            # 1. Execute 3-node DAG where n2 requires human approval -> pauses at n2!
            res = dag_executor.execute_dag_workflow(
                ctx,
                {
                    "action": "execute",
                    "workflow_id": "wf_gate_demo",
                    "objective": "Verify MVE before scaling",
                    "nodes": [
                        {
                            "id": "n1",
                            "title": "Prepare MVE slice",
                            "tool": "sciauto_write_file",
                            "args": {"path": "step1.txt", "content": "mve_ready"},
                            "writeScope": ["step1.txt"],
                        },
                        {
                            "id": "n2",
                            "title": "Run main benchmark",
                            "after": ["n1"],
                            "requiresHumanApproval": True,
                            "tool": "sciauto_write_file",
                            "args": {"path": "step2.txt", "content": "v1"},
                            "writeScope": ["step2.txt"],
                        },
                        {
                            "id": "n3",
                            "title": "Summarize results",
                            "after": ["n2"],
                            "tool": "sciauto_write_file",
                            "args": {"path": "step3.txt", "content": "summary"},
                            "writeScope": ["step3.txt"],
                        },
                    ],
                },
            )
            self.assertEqual(res["status"], "awaiting_human_gate", res)
            self.assertIn("n1", res["done"])
            self.assertNotIn("n2", res["done"])
            self.assertEqual(res["nodeStates"].get("n2"), "awaiting_human_gate")
            self.assertFalse((ws / "step2.txt").exists())

            # 2. Add a 4th node `n4` and edit `n2` parameters via `r18-front` `workflow-node` RPC!
            add_res = lib.lab_resources(
                proj_id,
                "r18-front",
                {
                    "action": "workflow-node",
                    "workflowId": "wf_gate_demo",
                    "nodeOp": "add_node",
                    "nodeSpec": {
                        "id": "n4",
                        "title": "Archive final table",
                        "after": ["n3"],
                        "tool": "sciauto_write_file",
                        "args": {"path": "step4.txt", "content": "archived"},
                        "writeScope": ["step4.txt"],
                    },
                },
            )
            self.assertTrue(add_res["ok"], add_res)

            # 3. Human approves `n2` gate with parameter override & steering note -> actually runs n2, n3, n4 to completion!
            app_res = lib.lab_resources(
                proj_id,
                "r18-front",
                {
                    "action": "workflow-node",
                    "workflowId": "wf_gate_demo",
                    "node": "n2",
                    "nodeOp": "approve_gate",
                    "steeringNote": "Variance verified < 2%, proceed with v2.",
                    "overrideArgs": {"path": "step2.txt", "content": "v2_approved"},
                    "executeNow": True,
                },
            )
            self.assertTrue(app_res["ok"], app_res)
            self.assertEqual(app_res["topology"]["status"], "complete", app_res)
            self.assertEqual((ws / "step2.txt").read_text(encoding="utf-8"), "v2_approved")
            self.assertEqual((ws / "step4.txt").read_text(encoding="utf-8"), "archived")

    def test_02_container_sandbox_default_routing_blind_lock_compatibility_and_command_exec(self):
        df_sci = (REPO_ROOT / "Dockerfile.science").read_text(encoding="utf-8")
        self.assertIn("r-base-core", df_sci)

        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            lib = local_backend.Library(root / "projects", [])
            proj_id = lib.create("Blind Sandbox Study")["id"]
            ws = Path(lib.project_path(proj_id))
            (ws / "data").mkdir(parents=True, exist_ok=True)
            secret_csv = "patient_id,outcome\nP01,0.98765\n"
            (ws / "data" / "holdout.csv").write_text(secret_csv, encoding="utf-8")

            # Seal holdout via `r18-front` `blind-vault` RPC
            seal = lib.lab_resources(
                proj_id,
                "r18-front",
                {"action": "blind-vault", "vaultOp": "seal", "path": "data/holdout.csv", "reason": "SAP v1 locked"},
            )
            self.assertTrue(seal["ok"], seal)
            self.assertIn("data/holdout.csv", seal["lockedPaths"])
            self.assertNotIn("0.98765", (ws / "data" / "holdout.csv").read_text(encoding="utf-8"))

            # Start in-process sandbox_runner simulating `sciauto-science-runner`
            sec_file = root / "rpc.secret"
            sec_val = "r20-sandbox-secret-0123456789"
            sec_file.write_text(sec_val, encoding="utf-8")
            with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
                s.bind(("127.0.0.1", 0))
                port = s.getsockname()[1]
            srv = sandbox_runner.create_sandbox_server("127.0.0.1", port, "science", root / "projects", sec_val)
            th = threading.Thread(target=srv.serve_forever, daemon=True)
            th.start()

            env_patch = {
                "SCIAUTO_INTERNAL_RPC_SECRET_FILE": str(sec_file),
                "SCIAUTO_SCIENCE_RPC_URL": f"http://127.0.0.1:{port}",
                "SCIAUTO_PROJECTS_ROOT": str(root / "projects"),
            }
            try:
                ctx = agent_tools.ToolContext(project_path=ws, chat_id="c_sb", job_id="0" * 32)
                # Simulate Compose `sciauto-web` where `docker` CLI does NOT exist (`shutil.which("docker") -> None`)!
                with mock.patch.dict(os.environ, env_patch, clear=False), mock.patch("shutil.which", side_effect=lambda cmd: None if cmd == "docker" else os.environ.get("_NEVER")):
                    py_out = agent_tools._tool_run_python(
                        ctx,
                        {"code": "import pathlib; txt = pathlib.Path('data/holdout.csv').read_text(); print('SAND_PY_OK', '0.98765' not in txt)"},
                    )
                    self.assertTrue(py_out["ok"], py_out)
                    self.assertIn("SAND_PY_OK True", py_out["stdout"])

                    cmd_out = agent_tools._tool_run_command(
                        ctx,
                        {"argv": ["python3", "-c", "print('SAND_CMD_OK')"]},
                    )
                    self.assertTrue(cmd_out["ok"], cmd_out)
                    self.assertIn("SAND_CMD_OK", cmd_out["stdout"])
            finally:
                srv.shutdown()
                srv.server_close()

            # Unseal holdout via `r18-front` `blind-vault` RPC -> restores exact original bytes!
            unseal = lib.lab_resources(
                proj_id,
                "r18-front",
                {
                    "action": "blind-vault",
                    "vaultOp": "unseal",
                    "path": "data/holdout.csv",
                    "approvedBy": "PI_User",
                    "rationale": "All primary and ablation models frozen",
                },
            )
            self.assertTrue(unseal["ok"], unseal)
            self.assertEqual((ws / "data" / "holdout.csv").read_text(encoding="utf-8"), secret_csv)

    def test_03_process_md_online_edit_and_anytime_clean_window_relay_with_seeded_context(self):
        with tempfile.TemporaryDirectory() as tmp:
            lib = local_backend.Library(Path(tmp) / "lib", [])
            proj_id = lib.create("Handoff Relay Study")["id"]
            ws = Path(lib.project_path(proj_id))

            # Set custom watermarks 70% / 84% and verify `build_rail_snapshot_fast` honors them (no Library-vs-dict bug!)
            lib.lab_resources(proj_id, "r18-front", {"action": "set-watermarks", "softWatermarkPct": 70, "hardWatermarkPct": 84, "autoHandoff": True})
            rail = lib.lab_resources(proj_id, "r14-context-rail", {"fast": True})
            self.assertEqual(rail["evolution"]["softWatermarkPct"], 70)
            self.assertEqual(rail["evolution"]["hardWatermarkPct"], 84)

            # Create an initial chat directly and trigger anytime clean-window handoff BEFORE any 82% watermark publication!
            with lib.selected(proj_id) as (project, lease, _jobs), project.transaction(write=True) as db:
                db.execute("INSERT INTO chats VALUES(?,?,?,?)", ("chat_src_01", lease.sid, "", "Initial Thread"))

            edit_res = lib.lab_resources(
                proj_id,
                "r18-front",
                {
                    "action": "save-process-md",
                    "content": "# Process.md\n\n## 已完成\n- 完成 MVE 基线验证\n\n## 关键决策\n- 采用 Poisson 似然模型\n\n## 待办\n- [ ] 运行 3 组种子消融\n",
                },
            )
            self.assertTrue(edit_res["ok"], edit_res)
            self.assertIn("Poisson", (ws / "Process.md").read_text(encoding="utf-8"))

            relay1 = lib.lab_resources(
                proj_id,
                "r18-front",
                {
                    "action": "clean-window-handoff",
                    "chat": "chat_src_01",
                    "customNote": "请直接从 3 组种子消融继续",
                },
            )
            self.assertTrue(relay1["ok"], relay1)
            self.assertTrue(relay1["targetChatId"])
            self.assertIn("Poisson", relay1["bootstrapPrompt"])

            # Verify newly created chat has stored `handoffBootstrap` retrievable via `r18-front` `chat-bootstrap`
            boot = lib.lab_resources(
                proj_id,
                "r18-front",
                {"action": "chat-bootstrap", "chat": relay1["targetChatId"]},
            )
            self.assertTrue(boot["ok"], boot)
            self.assertIn("Poisson", boot["bootstrapPrompt"])


if __name__ == "__main__":
    unittest.main()
