"""R16 Phase 1 TDD & behavioral verification suite:
Covers storage unification (subagents, instructions, MemoryFabric), project migration/clone/delete,
generalized SSH/Slurm/VNC/MCP/Images backends, and live Notebook + ResearchDesk synchronization.
"""
from __future__ import annotations

import base64
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
import os
from pathlib import Path
import sqlite3
import sys
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, patch

ROOT = Path(__file__).resolve().parents[2]
FRONTEND = ROOT / "frontend"
for _p in (str(ROOT), str(FRONTEND)):
    if _p not in sys.path:
        sys.path.insert(0, _p)

from sciauto import route_policy
from workbench import (
    instruction_layers,
    interactive_book,
    memory_fabric,
    memory_policy,
    research_engine,
    subagent_profiles,
)
from workbench.project import Busy, Project
import desktop_peer
import gpu_slurm
from local_backend import Library
import local_images
import local_mcp
import local_memory
import local_notebook
import local_project_migration
import local_remote_project
import local_research
import local_subagents
import remote_project_runtime


class R16Phase1StorageAndStubsTests(unittest.TestCase):
    def test_01_subagent_sqlite_and_markdown_bidirectional_sync(self):
        with tempfile.TemporaryDirectory() as tmp:
            lib = Library(Path(tmp) / "lib", [])
            proj_info = lib.create("SubagentSync")
            pid = proj_info["id"]
            ws = Path(proj_info["workdir"])

            # 1. Saving via UI/local_subagents exports `.sciauto/agents/*.md` and is visible to `load_profiles`
            saved = lib.save_subagent(
                pid,
                None,
                None,
                {
                    "name": "cryo-reviewer",
                    "description": "冷冻电镜三维重构审稿专家",
                    "prompt": "严格核查 FSC 0.143 阈值与半图独立性。",
                    "skills": ["cryo-em"],
                    "mcpServers": [],
                },
            )
            loaded = subagent_profiles.load_profiles(ws)
            self.assertIn("cryo-reviewer", loaded)
            self.assertIn("FSC 0.143", loaded["cryo-reviewer"].system_prompt)

            # 2. Writing a `.sciauto/agents/custom-chemist.md` on disk is visible to `local_subagents.listing`
            md_dir = ws / ".sciauto" / "agents"
            md_dir.mkdir(parents=True, exist_ok=True)
            (md_dir / "custom-chemist.md").write_text(
                "---\nname: custom-chemist\ndescription: 有机合成路线核查\n---\n请核验反应立体选择性与产率边界。\n",
                encoding="utf-8",
            )
            listed = lib.subagents(pid)["items"]
            names = {item["name"] for item in listed}
            self.assertIn("cryo-reviewer", names)
            self.assertIn("custom-chemist", names)

            # 3. Deleting the UI subagent cleans up both SQLite and its synced markdown file
            lib.delete_subagent(pid, saved["filename"], saved["version"])
            loaded_after = subagent_profiles.load_profiles(ws)
            self.assertNotIn("cryo-reviewer", loaded_after)
            self.assertIn("custom-chemist", loaded_after)

    def test_02_root_agents_md_and_sciauto_md_unified_resolution(self):
        with tempfile.TemporaryDirectory() as tmp:
            ws = Path(tmp) / "ws"
            ws.mkdir()
            (ws / ".sciauto").mkdir()
            instruction_layers.write_project_instructions(ws, "始终使用 SI 国际单位制并报告 95% CI。")
            self.assertTrue((ws / "AGENTS.md").is_file())
            self.assertTrue((ws / ".sciauto" / "AGENTS.md").is_file())

            res = instruction_layers.resolve_hierarchical_instructions(workspace_path=ws)
            self.assertIn("SI 国际单位制", res["rendered"])
            # Must deduplicate identical content between AGENTS.md and .sciauto/AGENTS.md
            self.assertEqual(1, res["rendered"].count("始终使用 SI 国际单位制并报告 95% CI。"))
            snap = instruction_layers.read_project_instructions(ws)
            self.assertTrue(snap["exists"])
            self.assertIn("95% CI", snap["content"])

    def test_03_memory_fabric_claim_type_preservation_legacy_bridge_and_archive(self):
        with tempfile.TemporaryDirectory() as tmp:
            lib = Library(Path(tmp) / "lib", [])
            proj_info = lib.create("MemoryUnify")
            pid = proj_info["id"]
            ws = Path(proj_info["workdir"])

            # Save legacy note and JSONL note, then migrate into MemoryFabric idempotently
            lib.save_memory(
                pid,
                None,
                None,
                {"title": "色谱柱温约定", "description": "方法参数", "type": "preference" if False else "user", "body": "柱温固定 35 °C"},
            )
            jsonl_path = ws / ".sciauto" / "on_demand_memory.jsonl"
            jsonl_path.write_text(
                json.dumps({"title": "缓冲液 pH 禁忌", "body": "pH > 8.2 会导致硅胶溶解", "tags": ["pitfall"]}, ensure_ascii=False) + "\n",
                encoding="utf-8",
            )
            fab = memory_fabric.MemoryFabric(ws)
            mig1 = fab.migrate_legacy_memories(ws / ".sciauto" / "project.sqlite3")
            mig2 = fab.migrate_legacy_memories(ws / ".sciauto" / "project.sqlite3")
            self.assertEqual(2, mig1["imported"])
            self.assertEqual(0, mig2["imported"])

            # Direct user preference in MemoryFabric preserves claimType='preference' and maps legacy type='user'
            (ws / "notes.md").write_text("配色参考规范\n", encoding="utf-8")
            pref = fab.propose_memory(
                title="图表配色规范",
                body="统一采用 Okabe-Ito 色盲安全调色板",
                claim_type="preference",
                provenance={"file_line": "notes.md:L1"},
                created_by="user",
                auto_approve=True,
            )
            row_dict = json.loads(memory_policy.fabric_row(pref)["fields"])
            self.assertEqual("preference", row_dict["claimType"])
            self.assertEqual("user", row_dict["type"])

            # Archive an approved item cleanly
            archived = fab.archive_entry(pref["id"], actor="user", expected_revision=pref["revision"])
            self.assertEqual("rejected", archived["review_state"])
            # Legacy listing must not duplicate migrated items
            all_entries = lib.memories(pid)["entries"]
            titles = [e["title"] for e in all_entries]
            self.assertEqual(1, titles.count("色谱柱温约定"))

    def test_04_project_migration_with_fabric_dbs_plus_clone_and_permanent_delete(self):
        with tempfile.TemporaryDirectory() as tmp:
            src_lib = Library(Path(tmp) / "src", [])
            dst_lib = Library(Path(tmp) / "dst", [])
            with patch.dict(os.environ, {"SCIAUTO_HOST_LIBRARIES": json.dumps({"dst": str(dst_lib.root)})}):
                entry = src_lib.create("ActiveSciProject")
                pid = entry["id"]
                ws = Path(entry["workdir"])
                (ws / "experiment.py").write_text("print(42)\n", encoding="utf-8")
                # Initialize MemoryFabric and agents dir (which previously broke migration!)
                fab = memory_fabric.MemoryFabric(ws)
                fab.propose_memory(
                    title="初始标定",
                    body="零点漂移 0.02 mV",
                    claim_type="calibration_constant",
                    provenance={"file_line": "experiment.py:L1"},
                    created_by="user",
                    auto_approve=True,
                )
                (ws / ".sciauto" / "agents").mkdir(exist_ok=True)
                (ws / ".sciauto" / "agents" / "helper.md").write_text("---\nname: helper\n---\nAssist.\n", encoding="utf-8")

                target = src_lib.migration_targets()[0]
                mig_res = src_lib.migrate_project(pid, target["id"], target["stamp"], "MigratedCopy", True, "a" * 32)
                self.assertEqual(1, mig_res["files"])
                self.assertTrue((dst_lib.root / "MigratedCopy" / ".sciauto" / "memory_fabric.sqlite3").is_file())

                # Clone inside the same library
                cloned = local_project_migration.clone_project(src_lib, pid, "ClonedLocal", include_history=True)
                self.assertNotEqual(pid, cloned["id"])
                self.assertTrue((Path(cloned["workdir"]) / "experiment.py").is_file())

                # Permanent delete requires exact name confirmation
                with self.assertRaises(ValueError):
                    local_project_migration.delete_project_permanently(src_lib, cloned["id"], confirm_name="WrongName")
                del_res = local_project_migration.delete_project_permanently(src_lib, cloned["id"], confirm_name="ClonedLocal")
                self.assertTrue(del_res["deleted"])
                self.assertFalse(Path(cloned["workdir"]).exists())

    def test_05_remote_command_artifact_download_multigpu_and_general_vnc(self):
        with tempfile.TemporaryDirectory() as tmp:
            home = Path(tmp)
            intent = "b" * 32
            cred = "c" * 64
            mig = remote_project_runtime.dispatch(
                home,
                {
                    "op": "migrate",
                    "intent": intent,
                    "credential": cred,
                    "files": {"sim.py": base64.b64encode(b"open('out.txt','w').write('ok-123')\n").decode("ascii")},
                    "manifest": {"source": "a" * 32, "title": "Sim", "directories": []},
                },
            )
            proj_dir = Path(mig["directory"])

            # General command execution without counts.csv
            cmd_res = remote_project_runtime.dispatch(
                home,
                {
                    "op": "run-command",
                    "intent": intent,
                    "credential": cred,
                    "command": [sys.executable, "sim.py"],
                },
            )
            self.assertEqual(0, cmd_res["exitCode"])
            self.assertIn("out.txt", cmd_res["artifacts"])

            # General artifact download
            dl = remote_project_runtime.dispatch(
                home,
                {
                    "op": "download-artifact",
                    "intent": intent,
                    "credential": cred,
                    "artifact": "files/out.txt",
                },
            )
            self.assertEqual(b"ok-123", base64.b64decode(dl["data"]))

            # Multi-GPU / custom Slurm job output download without counts.csv
            area = proj_dir / ".sciauto-gpu"
            area.mkdir(exist_ok=True)
            (area / "submission.json").write_text(
                json.dumps({"jobId": "8801", "customJob": True, "idleCheck": {"node": "gpu-node-02", "partition": "gpu"}}),
                encoding="utf-8",
            )
            (proj_dir / "gpu-result.json").write_text(
                json.dumps(
                    {
                        "task": "custom-pytorch-ddp",
                        "host": "gpu-node-02",
                        "metrics": {"loss": 0.041},
                        "execution": {"node": "gpu-node-02", "slurmJobId": "8801", "backend": "CUDA", "visibleDeviceCount": 4},
                    }
                ),
                encoding="utf-8",
            )
            gpu_dl = remote_project_runtime.dispatch(home, {"op": "gpu-read", "intent": intent, "credential": cred})
            self.assertEqual(0.041, json.loads(base64.b64decode(gpu_dl["data"]))["metrics"]["loss"])

            # General desktop_peer target creation without result.json
            ws_target = desktop_peer.workspace_target(proj_dir, allow_general=True)
            self.assertTrue(ws_target.is_file())

    def test_06_https_mcp_and_ssrf_guard(self):
        # Controlled HTTPS MCP endpoint is permitted, while cloud metadata IP is blocked
        host, port, path = local_mcp.address({"type": "http", "url": "https://mcp.university.edu/mcp"})
        self.assertEqual(("mcp.university.edu", 443, "/mcp"), (host, port, path))
        with self.assertRaises(ValueError):
            local_mcp.address({"type": "http", "url": "https://169.254.169.254/mcp"})
        with self.assertRaises(ValueError):
            local_mcp.address({"type": "http", "url": "https://a6api.example.com/mcp"})

    def test_07_images_custom_compatible_endpoint_and_set_quality(self):
        with tempfile.TemporaryDirectory() as tmp:
            lib = Library(Path(tmp) / "lib", [])
            from image_slot_test_support import isolated_slots
            with isolated_slots(tmp), patch.dict(os.environ, {"SCIAUTO_IMAGES_API_KEY": ""}), patch("sciauto.image_credentials.revision", return_value=None):
                # Rejects A6API relay unconditionally
                with self.assertRaises(PermissionError):
                    local_images.configure_provider(
                        lib,
                        "save",
                        {"baseUrl": "https://relay.a6api.com/v1", "model": "gpt-image-1", "apiKey": "sk-test1234"},
                    )
                # Admits user-saved non-A6API custom OpenAI-compatible HTTPS endpoint and set-quality
                saved = local_images.configure_provider(
                    lib,
                    "save",
                    {
                        "baseUrl": "https://images.university-lab.org",
                        "model": "gpt-image-1",
                        "apiKey": "sk-lab-12345678",
                        "admitRoute": True,
                    },
                )
                self.assertTrue(saved["configured"])
                self.assertEqual("admitted", saved["dispatchStatus"])
                q_status = local_images.configure_provider(lib, "set-quality", {"quality": "high"})
                self.assertEqual("high", q_status["quality"])

    def test_08_notebook_agent_cell_sync_and_research_desk_workspace_sync(self):
        with tempfile.TemporaryDirectory() as tmp:
            lib = Library(Path(tmp) / "lib", [])
            proj_info = lib.create("LiveSyncLab")
            pid = proj_info["id"]
            ws = Path(proj_info["workdir"])

            # 1. Mock kernel execute in local_notebook.agent_cell and verify cell is synced to notebook_book
            with lib.selected(pid) as (project, lease, jobs):
                slot = lib.notebooks.slot((project.id, project.key, lease.sid, lease.generation))
                with patch.object(slot, "synchronize"), patch.object(
                    slot.kernel,
                    "execute",
                    return_value={"status": "ok", "count": 1, "truncated": False, "outputs": [{"output_type": "stream", "name": "stdout", "text": "sync_ok\n"}]},
                ):
                    res = local_notebook.agent_cell(lib, project, lease, code="print('sync_ok')")
                self.assertEqual(1, res["execution_count"])
                nb_view = local_notebook.Notebook(project, lease, slot).command("open", {})
                self.assertEqual(1, len(nb_view["cells"]))
                self.assertEqual("print('sync_ok')", nb_view["cells"][0]["source"])

                # 2. Workspace main.tex & references.bib auto-sync into ResearchDesk state
                (ws / "main.tex").write_text("\\documentclass{article}\n\\begin{document}\nWorkspace TeX Sync\\end{document}\n", encoding="utf-8")
                (ws / "references.bib").write_text("@article{k2026, title={Quantum Sync}, author={Lin}, year={2026}}\n", encoding="utf-8")
                with project.transaction(write=True) as db:
                    chat_id = "d" * 32
                    db.execute("INSERT INTO chats(id, actor) VALUES(?, ?)", (chat_id, lease.sid))
                desk = local_research.Desk((project, lease, jobs), lib.member_key, chat_id)
                st = desk.state("tex")
                self.assertIn("Workspace TeX Sync", st["source"])
                self.assertIn("k2026", st["bibtex"]["source"])

                # 3. Host fallback in research_engine when Docker image is absent (opted in via allow_host_fallback)
                out = research_engine.run_with_host_fallback(
                    "typst_check",
                    {"text": "hello"},
                    runner=lambda _m, _a: {"ok": True, "mode": "host"},
                )
                self.assertTrue(out["ok"])


if __name__ == "__main__":
    unittest.main()
