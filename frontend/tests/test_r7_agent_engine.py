"""R7 Phase 2 (agent-engine) behavioral regression tests."""
import pathlib as _sciauto_pathlib, sys as _sciauto_sys
_SCIAUTO_REPO_ROOT = _sciauto_pathlib.Path(__file__).resolve().parents[2]
if str(_SCIAUTO_REPO_ROOT) not in _sciauto_sys.path:
    _sciauto_sys.path.insert(0, str(_SCIAUTO_REPO_ROOT))
from frontend.tests._paths import FRONTEND_DIR as _FE_PATH, REPO_ROOT as _REPO_PATH  # noqa: E402
from base64 import b64encode
import json
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import Mock, patch

ROOT = _REPO_PATH
FRONTEND = _FE_PATH
for _entry in (str(ROOT), str(FRONTEND)):
    if _entry not in sys.path:
        sys.path.insert(0, _entry)

from sciauto.catalog import PublishedModel
from workbench import agent_tools, goal_plan, joint_plan, research_turn, tool_permissions, turns
from workbench.jobs import Jobs
from workbench.models import Catalogue, Endpoint
from local_backend import Library
import local_goals
import local_goal_store
import local_research_terminal

SYNTHETIC_PDF = b"%PDF-1.7\nSynthetic compilation\n%%EOF\n"


class R7AgentEngineTests(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.ep = Endpoint(str(self.tmp / "cc.exe"), "c" * 64, 15721)
        self.lib = Library(self.tmp / "projects", [], self.ep)
        self.proj = self.lib.create("智能体科研工程")
        self.key = self.proj["id"]
        self.workdir = Path(self.proj["workdir"])
        self.model = PublishedModel("agy-gemini--gemini-4-carbon-high", "Gemini 4 Carbon High")
        self.lib.manager = Mock()
        self.lib.manager.catalogue.return_value = Catalogue(self.ep, (10, 20), (self.model,))
        self.chat = self.lib.new_chat(self.key)["id"]
        self.ver = self.lib.models(self.key, self.chat)["version"]
        self.lib.choose(self.key, self.chat, self.ver, self.model.id)

    def test_workspace_path_confinement_blocks_traversal_and_control_dir(self):
        for bad in (
            "../outside.txt",
            "sub/../../outside.txt",
            "/etc/passwd",
            "C:/Windows/win.ini",
            ".sciauto/project.sqlite3",
            "nested/.sciauto/secret",
        ):
            with self.subTest(bad=bad), self.assertRaises((PermissionError, ValueError)):
                agent_tools.resolve_workspace_path(self.workdir, bad)

        ctx = agent_tools.ToolContext(project_path=self.workdir, chat_id=self.chat, job_id="0" * 32)
        with self.assertRaises(PermissionError):
            agent_tools._tool_run_command(ctx, {"argv": ["../evil/git.exe", "status"]})
        disallowed = json.loads(agent_tools.execute_tool(ctx, "sciauto_run_command", {"argv": ["mkdir", "-p", "figures"]}))
        self.assertFalse(disallowed["ok"])
        self.assertIn("白名单", disallowed["error"])
        for ssrf_url in ("http://127.0.0.1:8080/admin", "http://169.254.169.254/latest/meta-data", "file:///C:/Windows/win.ini"):
            with self.subTest(ssrf_url=ssrf_url), self.assertRaises((PermissionError, ValueError)):
                agent_tools._http_get_text(ssrf_url)

    def test_research_turn_parallel_tools_file_diffs_python_notebook_and_subagent(self):
        mode = {"mode": "research", "effort": "high"}
        self.lib.set_options(self.key, self.chat, self.ver, self.model.id, mode)
        self.lib.tool_policy(self.key, self.chat, "sciauto_run_python", "allow", 0)
        self.lib.tool_policy(self.key, self.chat, "sciauto_notebook_cell", "allow", 0)

        responses = [
            (
                "tool_use",
                [
                    {"type": "text", "text": "先创建实验数据脚本并检查工作区。"},
                    {
                        "type": "tool_use",
                        "id": "call_write_1",
                        "name": "sciauto_write_file",
                        "input": {
                            "path": "src/fit.py",
                            "content": "values = [2, 4, 8]\nprint('MEAN=', sum(values)/len(values))\n",
                        },
                    },
                    {
                        "type": "tool_use",
                        "id": "call_list_1",
                        "name": "sciauto_list_files",
                        "input": {"path": "", "recursive": True},
                    },
                ],
            ),
            (
                "tool_use",
                [
                    {
                        "type": "tool_use",
                        "id": "call_edit_1",
                        "name": "sciauto_edit_file",
                        "input": {
                            "path": "src/fit.py",
                            "target": "values = [2, 4, 8]",
                            "replacement": "values = [3, 6, 9]",
                        },
                    },
                    {
                        "type": "tool_use",
                        "id": "call_py_1",
                        "name": "sciauto_run_python",
                        "input": {
                            "code": (
                                "from pathlib import Path\n"
                                "exec(Path('src/fit.py').read_text(encoding='utf-8'))\n"
                                "Path('trend.svg').write_text("
                                "'<svg xmlns=\"http://www.w3.org/2000/svg\" width=\"120\" height=\"80\">"
                                "<circle cx=\"40\" cy=\"40\" r=\"10\" fill=\"#2563eb\"/></svg>', encoding='utf-8')\n"
                            )
                        },
                    },
                    {
                        "type": "tool_use",
                        "id": "call_nb_1",
                        "name": "sciauto_notebook_cell",
                        "input": {
                            "notebook_path": "analysis.ipynb",
                            "markdown": "## 实验统计核验",
                            "code": "print('NB_SUM=', 3 + 6 + 9)",
                        },
                    },
                ],
            ),
            (
                "tool_use",
                [
                    {
                        "type": "tool_use",
                        "id": "call_sub_1",
                        "name": "sciauto_delegate_subagent",
                        "input": {
                            "role": "统计复核员",
                            "objective": "独立核对 src/fit.py 的均值计算是否正确",
                        },
                    }
                ],
            ),
            ("end_turn", [{"type": "text", "text": "已完成脚本修订、Python 绘图、Notebook 记录与子智能体复核，均值为 6.0。"}]),
        ]

        def fake_stream(jobs_self, task, owner, body):
            if any("统计复核员" in str(m.get("content", "")) for m in body.get("messages", [])):
                return ("end_turn", [{"type": "text", "text": "复核通过：[3, 6, 9] 均值为 6.0。"}])
            return responses.pop(0)

        with patch.object(Jobs, "_stream", autospec=True, side_effect=fake_stream), patch.object(
            self.lib.manager, "connect"
        ) as conn:
            owner_mock = conn.return_value.__enter__.return_value
            owner_mock.pid = 10
            with patch("workbench.jobs.process_key", return_value=(10, 20)), patch(
                "workbench.wire.published", return_value=(self.model,)
            ):
                out = self.lib.send_turn(
                    self.key, self.chat, self.ver, self.model.id, "1" * 32, "执行完整实验分析并复核", mode, []
                )
        self.assertEqual("done", out["status"])
        conv = self.lib.conversation(self.key, self.chat)
        self.assertIn("均值为 6.0", conv["messages"][-1]["content"])
        tool_names = [t["name"] for t in conv["messages"][-1]["tools"]]
        for expected_tool in (
            "sciauto_write_file",
            "sciauto_list_files",
            "sciauto_edit_file",
            "sciauto_run_python",
            "sciauto_notebook_cell",
            "sciauto_delegate_subagent",
        ):
            self.assertIn(expected_tool, tool_names)
        self.assertGreaterEqual(len(conv["fileChanges"]), 1)
        self.assertEqual([r["path"] for r in conv["fileChanges"]][0], "src/fit.py")
        self.assertEqual(1, len(self.lib.vectors(self.key)["items"]))
        self.assertTrue((self.workdir / "analysis.ipynb").is_file())
        self.assertGreaterEqual(len(conv["delegates"]), 1)

    def test_tool_permission_deny_blocks_agent_write_without_side_effects(self):
        mode = {"mode": "research", "effort": "high"}
        self.lib.set_options(self.key, self.chat, self.ver, self.model.id, mode)
        self.lib.tool_policy(self.key, self.chat, "sciauto_write_file", "deny", 0)

        call = {
            "type": "tool_use",
            "id": "call_blocked",
            "name": "sciauto_write_file",
            "input": {"path": "forbidden.txt", "content": "should not exist"},
        }
        with patch.object(Jobs, "_stream", return_value=("tool_use", [call])), patch.object(
            self.lib.manager, "connect"
        ) as conn:
            conn.return_value.__enter__.return_value.pid = 10
            with patch("workbench.jobs.process_key", return_value=(10, 20)), patch(
                "workbench.wire.published", return_value=(self.model,)
            ):
                res = self.lib.send_turn(
                    self.key, self.chat, self.ver, self.model.id, "2" * 32, "尝试写入", mode, []
                )
        self.assertIn(res["status"], ("stopped", "failed"))
        self.assertFalse((self.workdir / "forbidden.txt").exists())

    def test_multi_source_literature_and_non_plos_doi_and_manuscript_compile(self):
        self.assertIsNotNone(joint_plan.DOI.fullmatch("10.1038/s41586-026-01234-5"))
        ctx = agent_tools.ToolContext(project_path=self.workdir, chat_id=self.chat, job_id="3" * 32)

        def fake_http_json(url, timeout=15):
            if "crossref.org" in url:
                return {
                    "message": {
                        "items": [
                            {
                                "DOI": "10.1038/s41586-026-01234-5",
                                "title": ["Perovskite Tandem Efficiency"],
                                "author": [{"given": "Lin", "family": "Chen"}],
                                "published": {"date-parts": [[2026]]},
                            }
                        ]
                    }
                }
            if "openalex.org" in url:
                return {"results": []}
            if "ebi.ac.uk/europepmc" in url and "resultType=core" in url:
                return {
                    "resultList": {
                        "result": [
                            {
                                "title": "Cryo-EM Reconstruction Advances",
                                "authorString": "Wang H, Li Y",
                                "pubYear": "2025",
                                "doi": "10.1126/science.adx9999",
                                "pmcid": "PMC1234567",
                                "abstractText": "Resolution improved by 34% across heterogeneous complexes.",
                            }
                        ]
                    }
                }
            return {}

        arxiv_xml = (
            '<?xml version="1.0" encoding="UTF-8"?>'
            '<feed xmlns="http://www.w3.org/2005/Atom">'
            '<entry><id>http://arxiv.org/abs/2605.01234v1</id>'
            '<title>Neural PDE Solvers</title>'
            '<summary>Spectral error drops below 0.8% on 3D Navier-Stokes.</summary>'
            '<published>2026-05-02T00:00:00Z</published>'
            '<author><name>A. Turing</name></author></entry></feed>'
        )
        with patch.object(agent_tools, "_http_get_json", side_effect=fake_http_json), patch.object(
            agent_tools, "_http_get_text", return_value=arxiv_xml
        ):
            lit = json.loads(
                agent_tools.execute_tool(ctx, "sciauto_literature_search", {"query": "perovskite tandem", "max_results": 6})
            )
        sources_seen = {item["source"] for item in lit["papers"]}
        self.assertIn("Crossref", sources_seen)
        self.assertIn("EuropePMC", sources_seen)
        self.assertIn("arXiv", sources_seen)

        jats_xml = (
            "<article><body><sec><title>Results</title>"
            "<p>Power conversion efficiency reached 33.7% under AM1.5G illumination.</p>"
            "</sec></body></article>"
        )
        with patch.object(agent_tools, "_http_get_text", return_value=jats_xml):
            passage = json.loads(
                agent_tools.execute_tool(
                    ctx, "sciauto_literature_read", {"identifier": "PMC1234567", "query": "33.7%"}
                )
            )
        self.assertTrue(passage["ok"])
        self.assertIn("33.7%", json.dumps(passage, ensure_ascii=False))

        with patch("workbench.container_rpc.can_use_project_sandbox", return_value=False), patch(
            "workbench.research_engine.run",
            return_value={"ok": True, "pdf": b64encode(SYNTHETIC_PDF).decode(), "synctex": ""},
        ):
            compiled = json.loads(
                agent_tools.execute_tool(
                    ctx,
                    "sciauto_compile_manuscript",
                    {"kind": "typ", "path": "paper.typ", "source": "= Main Findings\nEfficiency is 33.7%.\n"},
                )
            )
        self.assertTrue(compiled["ok"])
        self.assertEqual((self.workdir / "paper.pdf").read_bytes(), SYNTHETIC_PDF)
        self.assertEqual(1, len(ctx.manuscripts))

    def test_general_goal_runs_open_ended_dag_without_csv_or_secret_prefix(self):
        decisions = [
            {
                "tasks": [
                    {"id": "write_data", "title": "生成模拟实验数据与分析脚本", "after": []},
                    {"id": "run_py", "title": "执行 Python 回归计算并生成 SVG 图", "after": ["write_data"]},
                ],
                "run": [
                    {
                        "id": "write_data",
                        "tool": "sciauto_write_file",
                        "args": {"path": "sim.py", "content": "print('R2=0.984')\n"},
                    }
                ],
            },
            {
                "tasks": [],
                "run": [
                    {
                        "id": "run_py",
                        "tool": "sciauto_run_python",
                        "args": {"code": "exec(open('sim.py', encoding='utf-8').read())"},
                    }
                ],
            },
            {
                "complete": True,
                "summary": "已完成模拟数据生成与回归拟合验证（R2=0.984）。",
                "evidence": ["write_data", "run_py"],
            },
        ]

        def fake_infer(library, run, body, receipt):
            import local_goal_model as gm
            gm.dispatch(run, lambda: None)
            item = decisions.pop(0)
            return ("end_turn", [{"type": "text", "text": json.dumps(item, ensure_ascii=False)}])

        goal_id = "e" * 32
        self.lib.tool_policy(self.key, self.chat, "sciauto_run_python", "allow", 0)
        with self.lib.selected(self.key) as scope:
            local_goals.create(
                self.lib,
                scope,
                self.chat,
                goal_id,
                "构建光谱回归分析脚本并验证拟合优度",
                [],
                self.model.id,
                self.ver,
            )
            project, lease, _ = scope
            run = local_goal_store.Run(project, lease, self.chat, goal_id)
            self.assertTrue(run.claim())
            with patch("local_goal_model.infer", side_effect=fake_infer):
                local_goals.execute(self.lib, run)

        conv = self.lib.conversation(self.key, self.chat)
        goal_view = next(g for g in conv["goals"] if g["id"] == goal_id)
        self.assertEqual("complete", goal_view["status"])
        report = self.lib.goal_report(self.key, self.chat, goal_id)
        self.assertIn("R2=0.984", report["text"])

    def test_rework_svg_doctype_manuscript_package_fakeip_ssrf_and_goal_inflight(self):
        ctx = agent_tools.ToolContext(project_path=self.workdir, chat_id=self.chat, job_id="7" * 32)
        # 1) Matplotlib-style <!DOCTYPE svg ...> and >64 KiB SVG registration
        big_comment = "<!-- " + ("x" * 70000) + " -->"
        svg_doc = (
            '<?xml version="1.0" encoding="utf-8"?>\n'
            '<!DOCTYPE svg PUBLIC "-//W3C//DTD SVG 1.1//EN" "http://www.w3.org/Graphics/SVG/1.1/DTD/svg11.dtd">\n'
            f'<svg xmlns="http://www.w3.org/2000/svg" width="200" height="120">{big_comment}<rect width="20" height="20"/></svg>'
        )
        py_res = json.loads(
            agent_tools.execute_tool(
                ctx,
                "sciauto_run_python",
                {"code": f"from pathlib import Path; Path('mpl_plot.svg').write_text({svg_doc!r}, encoding='utf-8')", "use_docker": False},
            )
        )
        self.assertTrue(py_res["ok"])
        self.assertEqual(1, len(py_res["figures"]))
        self.assertEqual("mpl_plot.svg", py_res["figures"][0]["path"])

        # 2) Manuscript package must match manuscript_driver.py {"entry": ..., "files": {...}} with UTF-8 .bib/.tex and base64 binaries
        (self.workdir / "refs.bib").write_text("@article{k2026, title={Catalyst}}\n", encoding="utf-8")
        (self.workdir / "fig1.png").write_bytes(b"\x89PNG\r\n\x1a\n")
        captured_pkg = {}

        def fake_engine_run(method, args):
            captured_pkg.update(args.get("package") or {})
            return {"ok": True, "pdf": b64encode(SYNTHETIC_PDF).decode(), "sync": ""}

        with patch("workbench.container_rpc.can_use_project_sandbox", return_value=False), patch(
            "workbench.research_engine.run", side_effect=fake_engine_run
        ):
            comp = json.loads(
                agent_tools.execute_tool(
                    ctx,
                    "sciauto_compile_manuscript",
                    {"kind": "tex", "path": "manuscript/main.tex", "source": "\\documentclass{article}\\begin{document}Hi\\end{document}\n"},
                )
            )
        self.assertTrue(comp["ok"])
        self.assertEqual("manuscript/main.tex", captured_pkg.get("entry"))
        self.assertIn("@article{k2026", captured_pkg["files"]["refs.bib"])
        self.assertEqual("iVBORw0KGgo=", captured_pkg["files"]["fig1.png"])

        # 3) Fake-IP (198.18.1.20) allowed for multi-label public domain, blocked for literal IP and localhost
        with patch("socket.getaddrinfo", return_value=[(2, 1, 0, "", ("198.18.1.20", 443))]):
            agent_tools._assert_public_http_url("https://api.crossref.org/works")
            with self.assertRaises(PermissionError):
                agent_tools._assert_public_http_url("http://198.18.1.20/works")
            with self.assertRaises(PermissionError):
                agent_tools._assert_public_http_url("http://localhost/works")

        # 4) /goal sub_request clears state["inflight"] = False after model_runner.infer
        def fake_infer_delegate(library, run, body, receipt, *, child=None):
            import local_goal_model as gm
            gm.dispatch(run, lambda: None, child)
            receipt.message_complete = True
            if child:
                return ("end_turn", [{"type": "text", "text": "子智能体核验完成。"}])
            if not getattr(fake_infer_delegate, "planned", False):
                fake_infer_delegate.planned = True
                plan = {
                    "tasks": [
                        {"id": "list_1", "title": "列出目录", "after": []},
                        {"id": "del_1", "title": "委派复核", "after": ["list_1"]},
                    ],
                    "run": [
                        {"id": "list_1", "tool": "sciauto_list_files", "args": {"path": ""}},
                        {"id": "del_1", "tool": "sciauto_delegate_subagent", "args": {"role": "复核员", "objective": "核验结果"}},
                    ],
                }
                return ("end_turn", [{"type": "text", "text": json.dumps(plan, ensure_ascii=False)}])
            done = {"complete": True, "summary": "主从目标完成", "evidence": ["list_1", "del_1"]}
            return ("end_turn", [{"type": "text", "text": json.dumps(done, ensure_ascii=False)}])

        goal_id2 = "f" * 32
        with self.lib.selected(self.key) as scope:
            local_goals.create(self.lib, scope, self.chat, goal_id2, "委派复核目标测试", [], self.model.id, self.ver)
            project, lease, _ = scope
            run2 = local_goal_store.Run(project, lease, self.chat, goal_id2)
            self.assertTrue(run2.claim())
            with patch("local_goal_model.infer", side_effect=fake_infer_delegate):
                local_goals.execute(self.lib, run2)
            with run2.edit(owned=False) as st:
                self.assertFalse(st.get("inflight"))
                self.assertFalse(st.get("subInflight"))
                self.assertEqual("complete", st["status"])


if __name__ == "__main__":
    unittest.main()
