from __future__ import annotations

import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import MagicMock, Mock, patch

ROOT = Path(__file__).resolve().parents[2]
FRONTEND_DIR = ROOT / "frontend"
if str(FRONTEND_DIR) not in sys.path:
    sys.path.insert(0, str(FRONTEND_DIR))
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from local_backend import Library
from sciauto.messages import TARGET_MODEL
from workbench import academic_closures, turns
from workbench.jobs import Jobs
from workbench.models import Catalogue, ChoiceError, Endpoint, PublishedModel
from workbench.services import context_slots


class V10Stage1CtrlIMonacoAndStyleSlotsTests(unittest.TestCase):
    def test_01_authorized_model_ctrl_i_executes_semantic_refactor_and_explain_with_zero_a6api(self):
        captured_calls: list[tuple[list[dict], str]] = []

        def fake_requester(messages: list[dict], system: str) -> str:
            captured_calls.append((messages, system))
            user_msg = messages[-1]["content"]
            if "矩阵乘法" in user_msg:
                return "out = x @ w.T + bias"
            return "% 推导说明：带 L1 稀疏正则的最小二乘目标函数\n\\mathcal{L}(\\theta) = \\|Ax - b\\|_2^2 + \\lambda \\|x\\|_1"

        with tempfile.TemporaryDirectory() as tmp:
            ws = Path(tmp)
            res = academic_closures.transform_inline_selection(
                ws,
                selected_text="out = [sum(xi * wi for xi, wi in zip(row, w)) + bias for row in x]",
                action="custom",
                instruction="将该 Python 循环改写为 NumPy 向量化矩阵乘法",
                file_path="model/layers.py",
                prefix_context="import numpy as np\n",
                suffix_context="return out\n",
                model_requester=fake_requester,
            )
            self.assertTrue(res["ok"])
            self.assertEqual(res["executionMode"], "authorized_model")
            self.assertFalse(res.get("requiresModel", False))
            self.assertEqual(res["transformedText"], "out = x @ w.T + bias")
            self.assertTrue(res["changed"])
            self.assertEqual(len(captured_calls), 1)
            self.assertIn("import numpy as np", captured_calls[0][0][-1]["content"])

            exp = academic_closures.transform_inline_selection(
                ws,
                selected_text="\\mathcal{L}(\\theta) = \\|Ax - b\\|_2^2 + \\lambda \\|x\\|_1",
                action="explain",
                file_path="paper/main.tex",
                model_requester=fake_requester,
            )
            self.assertEqual(exp["executionMode"], "authorized_model")
            self.assertIn("最小二乘目标函数", exp["transformedText"])

    def test_02_paid_relay_a6api_models_are_strictly_excluded_from_ctrl_i_routing(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            ep = Endpoint(str(root / "test.exe"), "b" * 64, 15721)
            lib = Library(root, [], ep)
            lib.manager = Mock()
            proj = lib.create("A6API禁入校验")
            pid = proj["id"]
            a6_only_cat = Catalogue(
                ep,
                (45, 3),
                (PublishedModel("a6api--claude-sonnet", "A6 Paid Relay"),),
            )
            lib.manager.catalogue.return_value = a6_only_cat
            res = academic_closures.handle_inline_edit(
                lib,
                pid,
                {
                    "selectedText": "for i in range(n): total += arr[i]",
                    "action": "custom",
                    "instruction": "将其改写为并行归约算子",
                    "filePath": "compute.py",
                },
            )
            self.assertTrue(res["ok"])
            self.assertEqual(res["executionMode"], "offline_deterministic")
            self.assertTrue(res["requiresModel"])
            self.assertFalse(res["changed"])
            lib.manager.connect.assert_not_called()

    def test_03_invariant_guard_flags_drifted_numbers_and_hallucinated_citations(self):
        def drifting_requester(_messages: list[dict], _system: str) -> str:
            return "Our spectral solver achieves 97.8% accuracy \\cite{vaswani2017,hallucinated2099}."

        with tempfile.TemporaryDirectory() as tmp:
            ws = Path(tmp)
            (ws / "references.bib").write_text(
                "@article{vaswani2017,\n  title={Attention Is All You Need},\n  year={2017}\n}\n",
                encoding="utf-8",
            )
            src = "Furthermore, our spectral solver delves into achieving 94.2% accuracy \\cite{vaswani2017}."
            res = academic_closures.transform_inline_selection(
                ws,
                selected_text=src,
                action="custom",
                instruction="优化学术英语表达并去除冗余连接词",
                file_path="paper/main.tex",
                model_requester=drifting_requester,
            )
            self.assertFalse(res["invariantPassed"])
            joined = " | ".join(res["invariantWarnings"])
            self.assertIn("94.2%", joined)
            self.assertIn("hallucinated2099", joined)

            # Explicit numeric update instruction must NOT trigger false invariant warning
            explicit = academic_closures.transform_inline_selection(
                ws,
                selected_text="learning_rate = 1e-3",
                action="custom",
                instruction="将 1e-3 改为 5e-4",
                file_path="train.py",
            )
            self.assertTrue(explicit["invariantPassed"])
            self.assertEqual(explicit["invariantWarnings"], [])

    def test_04_offline_mode_refuses_fake_success_on_freeform_instruction(self):
        with tempfile.TemporaryDirectory() as tmp:
            ws = Path(tmp)
            code = "def step(x):\n    return x + 1\n"
            res = academic_closures.transform_inline_selection(
                ws,
                selected_text=code,
                action="custom",
                instruction="将此函数重构为带缓存装饰器与类型注解的异步协程",
                file_path="solver.py",
                model_requester=None,
            )
            self.assertTrue(res["ok"])
            self.assertEqual(res["executionMode"], "offline_deterministic")
            self.assertTrue(res["requiresModel"])
            self.assertFalse(res["changed"])
            self.assertEqual(res["transformedText"], code)
            self.assertNotIn("已完成本地确定性校验与表达精修", res["explanation"])

    def test_05_manuscript_workspace_auto_discovers_nested_paper_tex_and_bib(self):
        with tempfile.TemporaryDirectory() as tmp:
            lib = Library(Path(tmp), [])
            proj = lib.create("嵌套文稿发现")
            pid = proj["id"]
            cid = lib.new_chat(pid)["id"]
            ws = Path(proj["workdir"])
            (ws / "paper").mkdir(parents=True, exist_ok=True)
            (ws / "paper" / "main.tex").write_text(
                "\\documentclass{article}\n\\begin{document}\nNested Manuscript Body \\cite{kohn1965}\n\\end{document}\n",
                encoding="utf-8",
            )
            (ws / "paper" / "references.bib").write_text(
                "@article{kohn1965,\n  title={Self-Consistent Equations},\n  year={1965}\n}\n",
                encoding="utf-8",
            )
            desk = lib.research_desk(pid, cid, "tex")
            self.assertEqual(desk.get("workspaceFile"), "paper/main.tex")
            self.assertIn("Nested Manuscript Body", desk["source"])
            self.assertEqual(desk["bibtex"].get("workspaceFile"), "paper/references.bib")

            updated = desk["source"].replace("Nested Manuscript Body", "Synced Nested Manuscript Body")
            saved = lib.save_draft(pid, cid, "tex", desk["rev"], {"source": updated, "workspace": desk["workspace"]})
            self.assertEqual(saved["rev"], 1)
            self.assertIn("Synced Nested Manuscript Body", (ws / "paper" / "main.tex").read_text(encoding="utf-8"))

    def test_06_response_style_context_slot_preserves_clean_user_bubble_and_system_cache_prefix(self):
        validated = turns.validate(
            TARGET_MODEL,
            {"mode": "research", "effort": "high", "responseStyle": "reviewer"},
        )
        self.assertEqual(validated["responseStyle"], "reviewer")
        with self.assertRaises(ChoiceError):
            turns.validate(TARGET_MODEL, {"mode": "research", "effort": "high", "responseStyle": "pirate_slang"})
        with self.assertRaises(ChoiceError):
            turns.validate(TARGET_MODEL, {"mode": "research", "effort": "high", "unexpectedKey": True})

        out_msgs = context_slots.append_ephemeral_turn_tail(
            [{"role": "user", "content": "评估消融实验样本量 n=12 的统计检验力"}],
            response_style="reviewer",
        )
        self.assertIn("审稿人视角", out_msgs[-1]["content"])

        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            ep = Endpoint(str(root / "test.exe"), "b" * 64, 15721)
            lib = Library(root, [], ep)
            lib.manager = MagicMock()
            proj = lib.create("零污染风格槽位")
            pid = proj["id"]
            model = PublishedModel(TARGET_MODEL, "Claude Test")
            cat = Catalogue(ep, (45, 3), (model,))
            lib.manager.catalogue.return_value = cat
            ver = lib.draft_models(pid)["version"]
            captured_bodies: list[dict] = []

            def fake_streaming(_owner, body, _model, send_cb, *_args, **_kwargs):
                send_cb(lambda: None)
                captured_bodies.append(body)
                return ("end_turn", [{"type": "text", "text": "统计效力审稿评估结论。"}])

            with patch("workbench.jobs.process_key", return_value=(45, 3)), patch(
                "workbench.wire.published", return_value=(model,)
            ), patch("workbench.wire.streaming", fake_streaming):
                receipt = lib.start_home_turn(
                    pid,
                    ver,
                    TARGET_MODEL,
                    "a" * 32,
                    "评估消融实验样本量 n=12 的统计检验力",
                    None,
                    [],
                    {"mode": "research", "effort": "high", "responseStyle": "reviewer"},
                )
                cid = receipt["id"]
                lib.send_turn(
                    pid,
                    cid,
                    ver,
                    TARGET_MODEL,
                    "b" * 32,
                    "补充说明方差齐性检验前提",
                    {"mode": "research", "effort": "high", "responseStyle": "feynman"},
                    [],
                )

            conv = lib.conversation(pid, cid)
            user_msgs = [m["content"] for m in conv["messages"] if m["role"] == "user"]
            self.assertEqual(
                user_msgs,
                ["评估消融实验样本量 n=12 的统计检验力", "补充说明方差齐性检验前提"],
            )
            for msg_text in user_msgs:
                self.assertNotIn("【表达风格", msg_text)

            self.assertEqual(len(captured_bodies), 2)
            # `system` must NEVER be polluted by per-turn responseStyle toggling!
            self.assertNotIn("表达风格", captured_bodies[0]["system"])
            self.assertNotIn("表达风格", captured_bodies[1]["system"])
            self.assertIn("审稿人视角", str(captured_bodies[0]["messages"][-1]["content"]))
            self.assertIn("费曼启发", str(captured_bodies[1]["messages"][-1]["content"]))


if __name__ == "__main__":
    unittest.main()
