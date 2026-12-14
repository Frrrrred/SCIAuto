"""Stage 2 TDD Suite (`test_r21_s2_registries_and_subpackages.py`):
Verifies decomposed subpackages (`workbench/hooks_pkg`, `workbench/tools_pkg`,
`workbench/infra/sqlite_migrations`, `frontend/rpc`), ReadBeforeWriteGuard,
QualityConfigTamperGuard, DiffSurgicalAnalyzer, Magpie fast_tools, parallel DAG hooks,
and optimistic SHA conflict guard on Process.md.
"""
from __future__ import annotations

import hashlib
import json
from pathlib import Path
import sqlite3
import sys
import tempfile
import time
import unittest

REPO_ROOT = Path(__file__).resolve().parents[1]
for _p in (str(REPO_ROOT), str(REPO_ROOT / "frontend")):
    if _p not in sys.path:
        sys.path.insert(0, _p)


class TestR21Stage2RegistriesAndSubpackages(unittest.TestCase):
    def test_01_tool_registry_and_atomic_fast_tools(self):
        from workbench import agent_tools
        from workbench.tools_pkg import fast_tools, registry

        self.assertIsInstance(registry.GLOBAL_TOOL_REGISTRY, registry.ToolRegistry)
        self.assertIsNotNone(registry.GLOBAL_TOOL_REGISTRY.get("sciauto_read_file"))
        self.assertIsNotNone(registry.GLOBAL_TOOL_REGISTRY.get("sciauto_batch_read_slices"))
        self.assertIsNotNone(registry.GLOBAL_TOOL_REGISTRY.get("sciauto_batch_search"))
        self.assertIsNotNone(registry.GLOBAL_TOOL_REGISTRY.get("sciauto_atomic_apply_edits"))

        with tempfile.TemporaryDirectory() as tmp:
            ws = Path(tmp)
            # Create a >260 line Python file to verify automatic AST symbol outline
            long_py = ["def alpha_step(x):\n    return x + 1\n", "class BetaModel:\n    def fit(self, X):\n        return self\n"]
            long_py.extend([f"# filler line {i}\n" for i in range(260)])
            (ws / "pipeline.py").write_text("".join(long_py), encoding="utf-8")
            (ws / "notes.md").write_text("# Intro\nKey metric: 0.941\n", encoding="utf-8")

            ctx = agent_tools.ToolContext(project_path=ws, chat_id="c1", job_id="j1")
            res_read = fast_tools.batch_read_slices(
                ctx,
                {
                    "slices": [
                        {"path": "pipeline.py", "start_line": 1, "end_line": 6},
                        {"path": "notes.md", "start_line": 1, "end_line": 5},
                    ]
                },
            )
            self.assertTrue(res_read["ok"])
            self.assertEqual(len(res_read["items"]), 2)
            outline_joined = "\n".join(res_read["items"][0]["outline"])
            self.assertIn("alpha_step", outline_joined)
            self.assertIn("BetaModel", outline_joined)

            # Batch search
            res_search = fast_tools.batch_search(ctx, {"queries": ["0.941", "BetaModel"]})
            self.assertTrue(res_search["ok"])
            self.assertEqual(len(res_search["results"]), 2)
            self.assertTrue(any(h["path"] == "notes.md" for h in res_search["results"][0]["hits"]))

            # All-or-nothing atomic apply_edits: if second edit fails, first file must remain untouched!
            res_fail = fast_tools.atomic_apply_edits(
                ctx,
                {
                    "edits": [
                        {"path": "notes.md", "target": "0.941", "replacement": "0.955"},
                        {"path": "notes.md", "target": "Key metrik: typo", "replacement": "fixed"},
                    ]
                },
            )
            self.assertFalse(res_fail["ok"])
            self.assertIn("nearestMatch", res_fail["failures"][0])
            self.assertIn("0.941", (ws / "notes.md").read_text(encoding="utf-8"))

            # Dry-run preview does not mutate disk
            res_dry = fast_tools.atomic_apply_edits(
                ctx,
                {
                    "dry_run": True,
                    "edits": [{"path": "notes.md", "target": "0.941", "replacement": "0.955"}],
                },
            )
            self.assertTrue(res_dry["ok"])
            self.assertTrue(res_dry["dryRun"])
            self.assertIn("0.941", (ws / "notes.md").read_text(encoding="utf-8"))

            # Real atomic commit mutates disk cleanly
            res_commit = fast_tools.atomic_apply_edits(
                ctx,
                {"edits": [{"path": "notes.md", "target": "0.941", "replacement": "0.955"}]},
            )
            self.assertTrue(res_commit["ok"])
            self.assertIn("0.955", (ws / "notes.md").read_text(encoding="utf-8"))

    def test_02_read_before_write_config_tamper_and_surgical_diff_guards(self):
        from workbench import agent_tools
        from workbench.hooks_pkg import guards, parallel_policy

        with tempfile.TemporaryDirectory() as tmp:
            ws = Path(tmp)
            (ws / "existing.py").write_text("def compute():\n    return 42\n" * 4, encoding="utf-8")
            (ws / "pyproject.toml").write_text("[project]\nname = 'demo'\n", encoding="utf-8")

            ctx = agent_tools.ToolContext(
                project_path=ws,
                chat_id="chat_guard",
                job_id="job_g1",
                static_mode="allow",
                consent_source="human_named",
                named_targets=("existing.py",),
            )
            ctx.from_model_turn = True
            ctx.enforce_read_before_write = True

            # 1. Blind overwrite of unread existing file is blocked
            blocked = json.loads(
                agent_tools.execute_tool(ctx, "sciauto_write_file", {"path": "existing.py", "content": "def compute():\n    return 0\n"})
            )
            self.assertFalse(blocked["ok"])
            self.assertEqual(blocked.get("blockedByHook"), "read_before_write_required")
            self.assertIn("return 42", (ws / "existing.py").read_text(encoding="utf-8"))

            # 2. Reading the file unlocks surgical overwrite, and DiffSurgicalAnalyzer flags unused new imports!
            read_ok = json.loads(agent_tools.execute_tool(ctx, "sciauto_read_file", {"path": "existing.py"}))
            self.assertTrue(read_ok.get("ok", True))

            wrote = json.loads(
                agent_tools.execute_tool(
                    ctx,
                    "sciauto_write_file",
                    {"path": "existing.py", "content": "import os\nimport math\n\ndef compute():\n    return 99\n"},
                )
            )
            self.assertTrue(wrote["ok"])
            adv_guards = [a.get("guard") for a in (wrote.get("hookAdvisories") or [])]
            self.assertIn("surgical_unused_imports", adv_guards)

            # 3. QualityConfigTamperGuard blocks unapproved agent edits to pyproject.toml
            tamper = json.loads(
                agent_tools.execute_tool(ctx, "sciauto_write_file", {"path": "pyproject.toml", "content": "[tool.pytest]\n"})
            )
            self.assertFalse(tamper["ok"])
            self.assertEqual(tamper.get("blockedByHook"), "quality_config_protected")

            # 4. Parallel DAG hook policy keeps full concurrency when hooks are readOnly
            ctrl = ws / ".sciauto"
            ctrl.mkdir(exist_ok=True)
            (ctrl / "hooks.json").write_text(
                json.dumps({"hooks": [{"event": "PostToolUse", "script": "scripts/check.py", "readOnly": True}]}),
                encoding="utf-8",
            )
            self.assertEqual(parallel_policy.effective_wave_workers(ws, max_concurrency=4, wave_size=3, disjoint_scope=True), 3)

    def test_03_centralized_sqlite_migrations_and_declarative_rpc_registry(self):
        from frontend.rpc import registry as rpc_reg
        from sciauto.contracts import DomainError
        from workbench import process_handoff
        from workbench.infra import sqlite_migrations

        with sqlite3.connect(":memory:") as db:
            ver = sqlite_migrations.ensure_project_schema(db)
            self.assertGreaterEqual(ver, 1)
            tables = {r[0] for r in db.execute("SELECT name FROM sqlite_master WHERE type='table'")}
        db.close()
        for required_tbl in (
            "research_notebooks",
            "session_file_changes",
            "manuscripts",
            "manuscript_builds",
            "attention_items",
            "context_timeline",
            "side_threads",
        ):
            self.assertIn(required_tbl, tables)

        # Verify declarative R18 RPC registry covers all actions without giant if/elif
        registered = rpc_reg.R18_RPC_REGISTRY.list_actions()
        for expected_act in (
            "watermarks",
            "set-watermarks",
            "builtin-skills",
            "process-md",
            "save-process-md",
            "workflows-list",
            "workflow-create",
            "workflow-node",
            "blind-vault",
            "evolution-state",
            "attention-queue",
        ):
            self.assertIn(expected_act, registered)

        # Optimistic SHA conflict check on save_process_md
        with tempfile.TemporaryDirectory() as tmp:
            ws = Path(tmp)
            first = process_handoff.save_process_md(ws, "# Process\n- Step 1 done\n")
            self.assertTrue(first["ok"])
            stale_sha = hashlib.sha256(b"different").hexdigest()
            with self.assertRaises(DomainError) as ctx_err:
                process_handoff.save_process_md(ws, "# Process\n- Overwrite\n", expected_sha256=stale_sha)
            self.assertEqual(ctx_err.exception.code, "process_md_conflict")


if __name__ == "__main__":
    unittest.main()
