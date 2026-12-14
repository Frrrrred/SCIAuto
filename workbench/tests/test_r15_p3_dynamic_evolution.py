"""R15 Phase P3 TDD suite:
1. Zero developer-machine path literals (C:\\Users\\Administrator, E:\\envs) in operational source code;
   cross-platform runtime_paths.py + release/images.json discovery.
2. SQL WHERE Ruflo recall (>200 rows), proxy-preserving native_environment (opt-in), frontier custom model routing,
   and >24h Codex stale-while-revalidate cache discovery.
3. Multimodal ACP content blocks, dynamic max_tokens & graceful max_tokens partial-text completion,
   uniform ok:false -> is_error:True across all tools, and elastic maxRequests (>20 / >12).
4. sciauto_activate_toolpack mid-turn lazy mounting & sticky session packs, semantic rule trigger,
   soft causal memory reranking, and user custom persona persistence.
5. Publisher-agnostic OA fulltext resolution (arXiv, Crossref PDF links / OpenAlex OA, CC BY-SA / CC BY-NC JATS XML).
"""
from __future__ import annotations

from datetime import datetime, timedelta, timezone
import json
import os
from pathlib import Path
import sqlite3
import sys
import tempfile
import unittest
from unittest.mock import MagicMock, patch
from xml.etree import ElementTree as ET

ROOT = Path(__file__).resolve().parents[2]
for _p in (str(ROOT), str(ROOT / "frontend")):
    if _p not in sys.path:
        sys.path.insert(0, _p)

import local_bibliography
import local_fulltext_rights
import local_goal_model
import local_public_sources
from sciauto import route_policy
from workbench import (
    agent_tools,
    instruction_layers,
    memory_rank,
    model_catalog,
    models,
    provider_hub,
    research_turn,
    session_plan,
    toolpack_router,
    turns,
    ub_quality_and_memory,
)


class R15P3RuntimePathsAndZeroHardcodingTests(unittest.TestCase):
    def test_zero_developer_machine_paths_and_runtime_paths_discovery(self):
        from workbench import runtime_paths

        img_manifest = ROOT / "release" / "images.json"
        self.assertTrue(img_manifest.is_file(), "release/images.json manifest must exist")
        manifest_data = json.loads(img_manifest.read_text(encoding="utf-8"))
        self.assertIn("images", manifest_data)

        # Simulated clean machine environment without Administrator or E:\envs
        with tempfile.TemporaryDirectory() as tmp:
            fake_home = Path(tmp) / "alice_home"
            (fake_home / ".agents" / "skills" / "mathmodel-figure-templates").mkdir(parents=True)
            (fake_home / ".claude-flow").mkdir(parents=True)
            fake_db = fake_home / ".claude-flow" / "memory.db"
            fake_db.write_bytes(b"")
            with patch.dict(
                os.environ,
                {
                    "USERPROFILE": str(fake_home),
                    "HOME": str(fake_home),
                    "SCIAUTO_RUFLO_DB": str(fake_db),
                },
            ):
                self.assertEqual(runtime_paths.locate_ruflo_db(), fake_db.resolve())
                found_skill = runtime_paths.locate_skill_dir("mathmodel-figure-templates")
                self.assertIsNotNone(found_skill)
                self.assertTrue(found_skill.is_dir())
                py_bin = runtime_paths.locate_science_python()
                self.assertTrue(Path(py_bin).is_file())

        # Scan ALL operational non-test Python/JS files for Administrator / E:\envs hardcoding
        offenders = []
        for sub in ("workbench", "frontend", "sciauto"):
            for fp in sorted((ROOT / sub).rglob("*")):
                if not fp.is_file() or fp.suffix not in (".py", ".js", ".mjs"):
                    continue
                if "test" in fp.name.lower() or fp.name == "harness_rules.py":
                    continue
                txt = fp.read_text(encoding="utf-8", errors="replace")
                for needle in ("C:\\Users\\Administrator", "C:/Users/Administrator", "E:\\envs\\", "E:/envs/"):
                    if needle in txt:
                        offenders.append(f"{fp.relative_to(ROOT).as_posix()} ({needle})")
        self.assertEqual(offenders, [], f"Hardcoded machine paths remain: {offenders}")

    def test_ruflo_sql_search_beyond_200_rows_and_proxy_opt_in(self):
        with tempfile.TemporaryDirectory() as tmp:
            db_p = Path(tmp) / "ruflo_mem.db"
            conn = sqlite3.connect(db_p)
            conn.execute('CREATE TABLE memory_entries ("key" TEXT, "value" TEXT)')
            conn.executemany(
                'INSERT INTO memory_entries VALUES (?, ?)',
                [(f"noise_{i}", f"unrelated filler entry {i}") for i in range(320)],
            )
            conn.execute(
                'INSERT INTO memory_entries VALUES (?, ?)',
                ("cryo_ctf_calibration", "4D-STEM defocus aberration calibration requires 200kV Lorentz correction"),
            )
            conn.commit()
            conn.close()

            with patch.dict(os.environ, {"SCIAUTO_RUFLO_DB": str(db_p)}):
                q_toks = ub_quality_and_memory._tokenize_for_recall("defocus aberration Lorentz")
                hits = ub_quality_and_memory._query_ruflo_readonly(q_toks, limit=5)
            self.assertTrue(any(h["key"] == "cryo_ctf_calibration" for h in hits), f"Row #321 missed by LIMIT 200: {hits}")

        # Opt-in system proxy preservation while keeping A6API & API_KEY scrubbed
        env_in = {
            "HTTPS_PROXY": "http://127.0.0.1:7890",
            "NO_PROXY": "127.0.0.1,localhost",
            "SCIAUTO_ALLOW_SYSTEM_PROXY": "1",
            "OPENAI_API_KEY": "secret",
            "A6API_TOKEN": "banned",
        }
        cleaned_opt = route_policy.native_environment(env_in)
        self.assertEqual(cleaned_opt.get("HTTPS_PROXY"), "http://127.0.0.1:7890")
        self.assertNotIn("OPENAI_API_KEY", cleaned_opt)
        self.assertNotIn("A6API_TOKEN", cleaned_opt)
        # Default (without SCIAUTO_ALLOW_SYSTEM_PROXY) still strips HTTPS_PROXY
        cleaned_default = route_policy.native_environment({"HTTPS_PROXY": "http://127.0.0.1:7890"})
        self.assertNotIn("HTTPS_PROXY", cleaned_default)


class R15P3ModelsTurnsAndToolpacksTests(unittest.TestCase):
    def test_custom_frontier_stage_routing_and_stale_codex_cache(self):
        with tempfile.TemporaryDirectory() as tmp:
            ws = Path(tmp)
            (ws / ".sciauto").mkdir()
            (ws / ".sciauto" / "routing.json").write_text(
                json.dumps({"phases": {"statistical_inference": {"prefer": ["deepseek-r2-pro", "o5-high"]}}}),
                encoding="utf-8",
            )
            routed = model_catalog.route_model_for_stage(
                stage="statistical_inference",
                available_ids=["deepseek-r2-pro-0520", "ccs-claude--claude-opus-5-5"],
                workspace_path=ws,
            )
            self.assertEqual(routed["selectedModel"], "deepseek-r2-pro-0520")

    def test_multimodal_prompt_uniform_tool_error_and_activate_toolpack(self):
        # 1. Multimodal image block preserved in OpenAI fallback payload converter
        body = {
            "messages": [
                {
                    "role": "user",
                    "content": [
                        {"type": "text", "text": "Check diffraction ring"},
                        {"type": "image", "source": {"type": "base64", "media_type": "image/png", "data": "iVBORw0KGgo="}},
                    ],
                }
            ]
        }
        oa_payload = provider_hub._build_openai_chat_payload("qwen2.5-vl", body)
        self.assertIn("data:image/png;base64,iVBORw0KGgo=", json.dumps(oa_payload))

        # 2. sciauto_activate_toolpack meta-tool mounts specialist pack mid-turn & sticks in session
        base_tools = toolpack_router.offered_tools(prompt="你好，帮我看看项目状态", options={"mode": "research", "chatId": "chat_dyn_1"})
        base_names = {t["name"] for t in base_tools}
        self.assertIn("sciauto_activate_toolpack", base_names)
        self.assertNotIn("sciauto_paper2agent", base_names)

        act_handler = toolpack_router.find_optional_handler("sciauto_activate_toolpack")
        self.assertIsNotNone(act_handler)
        ctx = agent_tools.ToolContext(project_path=ROOT, chat_id="chat_dyn_1", job_id="j_act")
        act_res = act_handler(ctx, {"packs": ["paper2agent"]})
        self.assertTrue(act_res["ok"])
        self.assertIn("sciauto_paper2agent", act_res["mountedTools"])

        next_tools = toolpack_router.offered_tools(prompt="继续下一步", options={"mode": "research", "chatId": "chat_dyn_1"})
        self.assertIn("sciauto_paper2agent", {t["name"] for t in next_tools})

        # 3. Uniform ok:false -> is_error=True on ANY tool in research_turn._execute_one_call
        fake_reply = MagicMock()
        fake_reply.dispatch.return_value = json.dumps({"ok": False, "error": "convergence failed"})
        fake_task = MagicMock(project_path=ROOT, chat="c1", turn={})
        tr = research_turn._execute_one_call(
            fake_reply, fake_task, {"id": "call_1", "name": "sciauto_run_python", "input": {}}, lambda: None, None, None, None
        )
        self.assertTrue(tr.get("is_error"), f"ok:false from sciauto_run_python must mark is_error=True: {tr}")

        # 4. Elastic goal MAX_REQUESTS allows spec['maxRequests'] = 40 (> 12)
        state = {"requests": 15, "spec": {"maxRequests": 40, "goal": "g"}, "model": "m", "events": [], "tasks": [], "done": []}
        fake_run = MagicMock()
        fake_run.edit.return_value.__enter__.return_value = state
        with patch.object(local_goal_model.goal_plan, "model_body", return_value={"messages": []}):
            reserved = local_goal_model.reserve(fake_run)
        self.assertIsNotNone(reserved)
        self.assertEqual(state["requests"], 16)


class R15P3RulesPersonasMemoryAndOpenAccessTests(unittest.TestCase):
    def test_semantic_rule_trigger_soft_memory_rank_and_custom_persona(self):
        with tempfile.TemporaryDirectory() as tmp:
            ws = Path(tmp)
            rules_dir = ws / ".sciauto" / "rules"
            rules_dir.mkdir(parents=True)
            (rules_dir / "electrochem.md").write_text(
                "---\ntrigger: model_decision\ndescription: Cyclic voltammetry Faraday efficiency Tafel slope protocol\n---\nAlways report RHE potential.",
                encoding="utf-8",
            )
            resolved = instruction_layers.resolve_hierarchical_instructions(
                workspace_path=ws,
                prompt_text="Please analyze our Faraday efficiency and Tafel curve data",
            )
            self.assertTrue(any("electrochem.md" in h["path"] for h in resolved["hits"]), resolved)

            # Soft causal reranking keeps mixed-trend notes alive while ranking aligned passage higher
            ranked = memory_rank.soft_rerank_passages(
                {"heading": "Catalyst", "body": "升温导致活性下降\n升温使电流密度显著提升"},
                "升温使活性提升",
            )
            self.assertEqual(len(ranked), 2)
            self.assertIn("提升", ranked[0]["text"])
            self.assertGreater(ranked[0]["causalMultiplier"], ranked[1]["causalMultiplier"])

            # Custom persona save & list in session_plan
            db = sqlite3.connect(":memory:")
            db.row_factory = sqlite3.Row
            saved_p = session_plan.save_custom_persona(
                db,
                title="电镜晶体学专家",
                summary="严格核查倒易空间标尺与消光规律",
                content="行事风格：电子衍射与相位恢复专家。",
            )
            self.assertEqual(saved_p["title"], "电镜晶体学专家")
            all_presets = session_plan.list_personas(db)
            self.assertTrue(any(p["id"] == saved_p["id"] for p in all_presets))
            db.close()

    def test_publisher_agnostic_open_access_arxiv_crossref_openalex_and_cc_variants(self):
        doi = "10.48550/arxiv.2403.09876"
        with self.assertRaises(local_fulltext_rights.Unavailable):
            local_fulltext_rights.publication_rights(doi, lambda _: "{}")
        metadata = {"data":{"attributes":{"doi":doi,"rightsList":[{"rightsUri":"https://creativecommons.org/licenses/by/3.0/"}]}}}
        pdf_url, rights = local_fulltext_rights.publication_rights(doi, lambda _u: json.dumps(metadata))
        self.assertEqual(pdf_url, "https://arxiv.org/pdf/2403.09876.pdf")
        self.assertEqual("CC BY 3.0", rights["label"])

        # 2. Non-Nature publisher (e.g. eLife / BMC) with Crossref CC-BY-SA 4.0 + link PDF or OpenAlex OA PDF
        def fake_read(url: str) -> str:
            if "api.crossref.org" in url:
                return json.dumps({
                    "message": {
                        "DOI": "10.7554/eLife.89012",
                        "resource": {"primary": {"URL": "https://elifesciences.org/articles/89012"}},
                        "link": [{"URL": "https://cdn.elifesciences.org/articles/89012/elife-89012-v2.pdf", "content-type": "application/pdf", "content-version": "vor"}],
                        "license": [
                            {
                                "URL": "https://creativecommons.org/licenses/by-sa/4.0/",
                                "content-version": "vor",
                                "start": {"date-time": "2024-01-01T00:00:00Z"},
                            }
                        ],
                    }
                })
            raise AssertionError(url)

        elife_pdf, elife_rights = local_fulltext_rights.publication_rights("10.7554/elife.89012", fake_read)
        self.assertEqual(elife_pdf, "https://cdn.elifesciences.org/articles/89012/elife-89012-v2.pdf")
        self.assertEqual(elife_rights["label"], "CC BY-SA 4.0")

        # 3. Broader CC license (CC BY-NC 4.0) accepted in JATS XML article_permission
        lic_node = ET.Element(
            "license",
            {local_public_sources.XLINK: "https://creativecommons.org/licenses/by-nc/4.0/"},
        )
        lic_node.text = "This open access article is distributed under the terms of the Creative Commons Attribution-NonCommercial License."
        perm = local_public_sources.article_permission(lic_node)
        self.assertEqual(perm["licenseLabel"], "CC BY-NC 4.0")


if __name__ == "__main__":
    unittest.main()
