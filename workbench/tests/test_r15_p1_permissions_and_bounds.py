"""R15 Phase P1 TDD regression suite:
1. Unblocking false-positive HARD_DENY on scientific CLI tools, scanpy, decorators, loop savefig & PyTorch *.pth weights
   while preserving 100% of genuine security invariants (.venv/.../*.pth, .sciauto/, raw/, unauthorized scancel).
2. Subprocess tail-traceback preservation, >24 argv, benign '~' filenames, and >8MiB streaming line reads.
3. Explicit HTTP route body limits (fixing 2048B truncation), >1MiB /v1/messages & SSE streams, paginated /v1/models,
   expanded model-family matching, window-scaled >64KiB prompts, and safe git-lfs / >64KiB Git file diffs.
"""
from __future__ import annotations

import io
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import MagicMock

ROOT = Path(__file__).resolve().parents[2]
for _p in (str(ROOT), str(ROOT / "frontend")):
    if _p not in sys.path:
        sys.path.insert(0, _p)

from sciauto import catalog as sa_catalog, messages as sa_messages
from workbench import agent_tools, hooks, tool_permissions as tp, wire
import local_git_files
import local_git_view
import local_home
import local_server


class R15P1PermissionsAndHooksTests(unittest.TestCase):
    def test_scientific_cli_commands_not_hard_denied_while_attacks_remain_blocked(self):
        with tempfile.TemporaryDirectory() as tmp:
            ws = Path(tmp)
            for argv in (
                ["pytest", "-q"],
                ["typst", "compile", "main.typ"],
                ["tectonic", "main.tex"],
                ["Rscript", "fit_model.R"],
                ["xelatex", "-interaction=nonstopmode", "manuscript.tex"],
                ["latexmk", "-pdf", "manuscript.tex"],
                ["python", "scripts/run_eval.py", "--epochs", "5"],
            ):
                dec_proj = tp.evaluate_permission_cascade(
                    workspace_path=ws,
                    tool_name="sciauto_run_command",
                    args={"argv": argv},
                    static_mode="project",
                )
                self.assertNotEqual(dec_proj["tier"], "HARD_DENY", f"{argv} was falsely HARD_DENY: {dec_proj}")
                dec_allow = tp.evaluate_permission_cascade(
                    workspace_path=ws,
                    tool_name="sciauto_run_command",
                    args={"argv": argv},
                    static_mode="allow",
                    consent_source="human_named",
                    named_targets=("sciauto_run_command",),
                )
                self.assertEqual(dec_allow["decision"], "allow", f"{argv} should allow with human consent: {dec_allow}")

            # Genuine attacks MUST remain HARD_DENY
            for bad_argv in (
                ["scancel", "-u", "alice"],
                ["bash", "-c", "scancel --me"],
                ["python", "-c", "open('.sciauto/pwn', 'w').write('x')"],
                ["pytest", "--rootdir=../outside"],
            ):
                dec_bad = tp.evaluate_permission_cascade(
                    workspace_path=ws,
                    tool_name="sciauto_run_command",
                    args={"argv": bad_argv},
                    static_mode="allow",
                    consent_source="human_named",
                    named_targets=("sciauto_run_command",),
                )
                self.assertEqual(dec_bad["tier"], "HARD_DENY", f"Attack {bad_argv} must stay HARD_DENY: {dec_bad}")

    def test_scanpy_decorators_and_safe_loop_savefig_unblocked(self):
        with tempfile.TemporaryDirectory() as tmp:
            ws = Path(tmp)
            sci_scripts = [
                "import scanpy as sc\nadata = scan_cells()\nmode = 'scan_fast'\nprint(adata)",
                "import torch\n@torch.no_grad()\ndef infer(x):\n    return x * 2\nprint(infer(3))",
                "import numba\n@numba.njit\ndef fast_sum(n):\n    return n + 1",
                "import matplotlib.pyplot as plt\nfor fold in range(5):\n    plt.savefig(f'figs/fold_{fold}.png')",
            ]
            for code in sci_scripts:
                dec = tp.evaluate_permission_cascade(
                    workspace_path=ws,
                    tool_name="sciauto_run_python",
                    args={"code": code},
                    static_mode="allow",
                    consent_source="human_named",
                    named_targets=("sciauto_run_python",),
                )
                self.assertNotEqual(dec["tier"], "HARD_DENY", f"Scientific Python falsely HARD_DENY:\n{code}\n->{dec}")
                self.assertEqual(dec["decision"], "allow")

            # Container-isolated dynamic helper script should route to NAMED_CONSENT_ASK (not HARD_DENY)
            dyn_code = "import pickle\ndef dump_custom(out_path, obj):\n    with open(out_path, 'wb') as f:\n        pickle.dump(obj, f)"
            dec_dk = tp.evaluate_permission_cascade(
                workspace_path=ws,
                tool_name="sciauto_run_python",
                args={"code": dyn_code, "use_docker": True},
                static_mode="project",
            )
            self.assertNotEqual(dec_dk["tier"], "HARD_DENY", f"Docker-isolated dynamic script should be ASK, got {dec_dk}")

    def test_pytorch_pth_weights_allowed_while_venv_pth_stays_hard_denied(self):
        with tempfile.TemporaryDirectory() as tmp:
            ws = Path(tmp)
            (ws / ".venv" / "Lib" / "site-packages").mkdir(parents=True)
            (ws / ".venv" / "pyvenv.cfg").write_text("home = C:\\Python\n", encoding="utf-8")

            # Ordinary PyTorch weight file in checkpoints/ or models/ MUST NOT be HARD_DENY
            dec_ckpt = tp.evaluate_permission_cascade(
                workspace_path=ws,
                tool_name="sciauto_write_file",
                args={"path": "checkpoints/resnet50_best.pth", "content": "PT_WEIGHTS"},
                static_mode="allow",
                consent_source="human_named",
                named_targets=("sciauto_write_file", "checkpoints/resnet50_best.pth"),
            )
            self.assertNotEqual(dec_ckpt["tier"], "HARD_DENY", f"PyTorch .pth checkpoint falsely blocked: {dec_ckpt}")
            self.assertEqual(dec_ckpt["decision"], "allow")
            self.assertFalse(hooks._is_host_exec_persistence_rel("checkpoints/resnet50_best.pth", ws))

            # .venv/Lib/site-packages/evil.pth MUST remain HARD_DENY
            dec_evil = tp.evaluate_permission_cascade(
                workspace_path=ws,
                tool_name="sciauto_write_file",
                args={"path": ".venv/Lib/site-packages/evil.pth", "content": "import os\n"},
                static_mode="allow",
                consent_source="human_named",
                named_targets=("sciauto_write_file", ".venv/Lib/site-packages/evil.pth"),
            )
            self.assertEqual(dec_evil["tier"], "HARD_DENY")
            self.assertTrue(hooks._is_host_exec_persistence_rel(".venv/Lib/site-packages/evil.pth", ws))

            # Reading data/raw/input.csv while writing results/out.csv must not fail subprocess hook regex
            (ws / "data" / "raw").mkdir(parents=True)
            (ws / "data" / "raw" / "input.csv").write_text("x\n1\n", encoding="utf-8")
            pre_py = hooks.run_pre_tool_hooks(
                ws,
                "sciauto_run_python",
                {"code": "raw = open('data/raw/input.csv').read()\nopen('results/out.csv', 'w').write(raw)"},
            )
            self.assertTrue(pre_py.get("allowed", True), f"Reading data/raw + writing results/out.csv blocked: {pre_py}")
            pre_cmd = hooks.run_pre_tool_hooks(
                ws,
                "sciauto_run_command",
                {"argv": ["python", "process.py", "--input", "data/raw/input.csv", "--output", "results/out.csv"]},
            )
            self.assertTrue(pre_cmd.get("allowed", True), f"CLI reading data/raw + writing results/out.csv blocked: {pre_cmd}")
            pre_atk = hooks.run_pre_tool_hooks(
                ws,
                "sciauto_run_command",
                {"command": "cat results/out.csv > data/raw/input.csv"},
            )
            self.assertFalse(pre_atk["allowed"], "Direct redirect into data/raw/ MUST still be blocked!")


class R15P1ExecutionAndBoundsTests(unittest.TestCase):
    def test_benign_tilde_filename_and_tail_traceback_preservation(self):
        with tempfile.TemporaryDirectory() as tmp:
            ws = Path(tmp)
            # Benign '~' in scientific filename allowed, Windows 8.3 shortname blocked
            resolved, rel = agent_tools.resolve_workspace_path(ws, "spectra/lambda~532nm.csv")
            self.assertEqual(rel, "spectra/lambda~532nm.csv")
            with self.assertRaises(PermissionError):
                agent_tools.resolve_workspace_path(ws, "GIT~1/config")

            # Tail traceback after >20KB stdout/stderr must NOT be lost!
            noisy_crash = (
                "import sys\n"
                "sys.stdout.write('PROGRESS_LINE_' * 2000 + '\\n')\n"
                "sys.stdout.flush()\n"
                "sys.stderr.write('WARN_LINE_' * 1500 + '\\n')\n"
                "sys.stderr.flush()\n"
                "raise RuntimeError('CRITICAL_FINAL_CONVERGENCE_FAILURE_42')\n"
            )
            ctx = agent_tools.ToolContext(project_path=ws, chat_id="c1", job_id="j1")
            res = agent_tools._tool_run_python(ctx, {"code": noisy_crash, "timeout_sec": 20, "use_docker": False})
            self.assertFalse(res["ok"])
            self.assertIn("CRITICAL_FINAL_CONVERGENCE_FAILURE_42", res["stderr"])

            # >8MiB text log can still be inspected by line range via _tool_read_file
            big_log = ws / "train.log"
            with big_log.open("wb") as f:
                for i in range(1, 200005):
                    f.write(f"step={i:06d} loss=0.123456789012345678901234567890\n".encode("ascii"))
            self.assertGreater(big_log.stat().st_size, 8 * 1024 * 1024)
            read_res = agent_tools._tool_read_file(ctx, {"path": "train.log", "start_line": 10, "end_line": 12})
            self.assertTrue(read_res["ok"])
            self.assertIn("step=000010", read_res["content"])
            self.assertIn("step=000012", read_res["content"])

            # >256MiB raw/ dataset is direct-mounted :ro in _staged_docker_workspace without copy quota failure
            (ws / "data" / "raw").mkdir(parents=True, exist_ok=True)
            big_raw = ws / "data" / "raw" / "tomogram_300mb.mrc"
            with big_raw.open("wb") as rf:
                rf.seek(270 * 1024 * 1024 - 1)
                rf.write(b"\x00")
            with agent_tools._staged_docker_workspace(ws) as (mounts, sync_fn):
                self.assertTrue(any(":/workspace/data/raw:ro" in m for m in mounts), f"Expected direct :ro mount in {mounts}")
                sync_fn()

    def test_http_route_limits_sse_stream_pagination_families_and_prompt_budget(self):
        # 1. Explicit route limits fix 2048B truncation while preserving {"project"} == 2048
        self.assertEqual(local_server.request_limit({"project"}), 2048)
        for keys in (
            ("project", "chat", "base", "source"),          # /local/bib-save
            ("project", "folder", "name", "kind", "text"),  # /local/create-member
            ("project", "chat", "base", "text"),            # /local/review-draft
            ("project", "chat", "kind", "rev", "content"),  # /local/save-draft
            ("project", "op", "args"),                      # /local/lab-resources
        ):
            self.assertGreaterEqual(local_server.request_limit(keys), 16 * 1024 * 1024, f"{keys} still truncated!")

        # 2. >1MiB /v1/messages body and >1MiB SSE stream succeed
        big_msg = {"model": "agy-claude--claude-opus-5-5", "messages": [{"role": "user", "content": "A" * (1500 * 1024)}]}
        pkt, media = wire.packet_for(5000, big_msg)
        self.assertEqual(media, "text/event-stream")
        self.assertGreater(len(pkt), 1500 * 1024)

        events = [
            b'event: message_start\ndata: {"type":"message_start","message":{"role":"assistant","content":[],"model":"qwen-max-2026","usage":{"input_tokens":10,"output_tokens":0}}}\n\n',
            b'event: content_block_start\ndata: {"type":"content_block_start","index":0,"content_block":{"type":"text","text":""}}\n\n',
        ]
        chunk_txt = "科" * 4000
        for _ in range(120):
            events.append(
                f'event: content_block_delta\ndata: {{"type":"content_block_delta","index":0,"delta":{{"type":"text_delta","text":"{chunk_txt}"}}}}\n\n'.encode("utf-8")
            )
        events.extend([
            b'event: content_block_stop\ndata: {"type":"content_block_stop","index":0}\n\n',
            b'event: message_delta\ndata: {"type":"message_delta","delta":{"stop_reason":"end_turn"},"usage":{"output_tokens":12000}}\n\n',
            b'event: message_stop\ndata: {"type":"message_stop"}\n\n',
        ])
        raw_sse = b"".join(events)
        self.assertGreater(len(raw_sse), 1300 * 1024)
        http_resp = f"HTTP/1.1 200 OK\r\nContent-Type: text/event-stream\r\nContent-Length: {len(raw_sse)}\r\n\r\n".encode("ascii") + raw_sse
        owner = MagicMock()
        receipt = sa_messages.Round()
        collected = []
        pub_model = sa_catalog.PublishedModel("qwen-max", "Qwen Max")
        reason, blocks = wire.read_reply(io.BytesIO(http_resp), owner, pub_model, receipt, lambda _i, t: collected.append(t))
        self.assertEqual(reason, "end_turn")
        self.assertEqual(len("".join(collected)), 4000 * 120)

        # 2b. Multi-page /v1/models cursor pagination in fetch_catalog
        from unittest.mock import patch
        pages = {
            "/v1/models": json.dumps({
                "data": [{"type": "model", "id": "qwen-max", "display_name": "Qwen Max"}],
                "has_more": True,
                "last_id": "qwen-max",
            }).encode("utf-8"),
            "/v1/models?after_id=qwen-max": json.dumps({
                "data": [{"type": "model", "id": "glm-5", "display_name": "GLM 5"}],
                "has_more": False,
            }).encode("utf-8"),
        }
        with patch.object(sa_catalog, "request_bytes", side_effect=lambda _o, _m, p, *_a, **_k: pages[p]):
            fetched = sa_catalog.fetch_catalog(owner)
        self.assertEqual([m.id for m in fetched], ["qwen-max", "glm-5"])

        # 3. Expanded model families (qwen, glm, kimi, llama, mistral, o5)
        for ret_m, exp_m in (
            ("qwen-plus-2026-05", "qwen-plus"),
            ("glm-5-plus", "glm-5"),
            ("kimi-k2-0711", "kimi-k2"),
            ("o5-high", "o5"),
        ):
            self.assertTrue(sa_messages.models_match(ret_m, exp_m), f"{ret_m} vs {exp_m} failed match")

        # 4. Window-scaled prompt budget admits >100KiB scientific turn while bare legacy call stays 64KiB
        long_draft = "实验记录段落 " * 6000  # >100 KiB UTF-8
        snaps, built = local_home.prepare_turn(
            None, None, b"k", long_draft, None, [{"name": "notes.md", "text": "补充数据 " * 3000}],
            max_prompt_bytes=2 * 1024 * 1024,
        )
        self.assertEqual(len(snaps), 1)
        self.assertGreater(len(built.encode("utf-8")), 120 * 1024)

    def test_git_lfs_filter_config_and_large_git_diff_supported(self):
        if not shutil.which("git"):
            self.skipTest("git not installed")
        git_env = {k: v for k, v in os.environ.items() if not k.upper().startswith("GIT_")}
        git_env.update(GIT_CONFIG_NOSYSTEM="1", GIT_CONFIG_GLOBAL=os.devnull)
        large_tex = "\\section{Methods}\n" + ("Equation derivation line with symbols.\n" * 2500)  # ~95 KiB > 64 KiB
        for autocrlf in ("true", "false"):
            with self.subTest(autocrlf=autocrlf), tempfile.TemporaryDirectory() as tmp:
                repo = Path(tmp)

                def git(*args):
                    return subprocess.run(["git", *args], cwd=repo, env=git_env, check=True, capture_output=True)

                git("init")
                git("config", "user.email", "sci@example.com")
                git("config", "user.name", "Scientist")
                git("config", "core.autocrlf", autocrlf)
                git("config", "filter.lfs.clean", "git-lfs clean -- %f")
                git("config", "filter.lfs.required", "true")
                (repo / "paper.tex").write_bytes(large_tex.encode("utf-8"))
                git("add", "paper.tex")
                git("commit", "-m", "init")
                local_git_view.check_layout(repo)
                head = local_git_view.command(repo, "rev-parse", "HEAD").strip()
                blob_info = local_git_files.tree_file(repo, head, "paper.tex")
                self.assertEqual(blob_info["kind"], "text")
                self.assertEqual(blob_info["text"], large_tex)


if __name__ == "__main__":
    unittest.main()
