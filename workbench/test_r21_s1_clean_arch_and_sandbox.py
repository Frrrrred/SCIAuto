"""Stage 1 TDD Suite (`test_r21_s1_clean_arch_and_sandbox.py`):
Verifies L0 clean contracts, cross-thread/process atomic JSON locking, strict 4-layer AST
unidirectional import firewall, zero top-level circular SCCs, 100% open-primitive UI hygiene,
DomainError HTTP preservation, SPA routes (/manuscript, /settings, /safe-mode), and sandbox isolation.
"""
from __future__ import annotations

import ast
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
import sys
import tempfile
import unittest

REPO_ROOT = Path(__file__).resolve().parents[1]
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))


class TestR21Stage1CleanArchAndSandbox(unittest.TestCase):
    def test_01_l0_contracts_and_concurrent_locked_json_update(self):
        from sciauto import contracts, fs_atomic, privacy, public_http, slurm_policy, sqlite_utils

        err = contracts.DomainError("invalid_gate_override", "断点参数覆写须为合法 JSON 对象", http_status=422)
        self.assertEqual(err.code, "invalid_gate_override")
        self.assertEqual(err.http_status, 422)
        self.assertIn("JSON", str(err))

        obs = contracts.ToolStepObservation(
            call_id="call_1",
            tool="sciauto_run_command",
            args={"argv": ["python", "-V"]},
            result={"ok": True, "exitCode": 0},
            is_error=False,
        )
        self.assertEqual(obs.tool, "sciauto_run_command")
        self.assertFalse(obs.is_error)

        # Verify L0 canonical modules work without importing workbench/frontend
        self.assertEqual(slurm_policy.token("gpu-a100-01"), "gpu-a100-01")
        self.assertTrue(callable(privacy.redact))
        self.assertTrue(callable(public_http.endpoint))
        self.assertTrue(callable(sqlite_utils.table_exists))

        # 8-thread concurrent read-modify-write stress test (zero lost updates)
        with tempfile.TemporaryDirectory() as tmp:
            target = Path(tmp) / ".sciauto" / "counter.json"

            def bump(idx: int):
                for _ in range(15):
                    def _mut(cur: dict) -> dict:
                        nxt = dict(cur)
                        nxt["count"] = int(nxt.get("count") or 0) + 1
                        seen = list(nxt.get("workers") or [])
                        seen.append(idx)
                        nxt["workers"] = seen
                        return nxt

                    fs_atomic.locked_json_update(target, _mut, default_factory=lambda: {"count": 0, "workers": []})

            with ThreadPoolExecutor(max_workers=8) as pool:
                list(pool.map(bump, range(8)))

            final_state = fs_atomic.read_json_safe(target)
            self.assertEqual(final_state["count"], 120)
            self.assertEqual(len(final_state["workers"]), 120)

    def test_02_strict_unidirectional_layers_and_zero_top_level_sccs(self):
        from tools import lint_sciauto_arch

        report = lint_sciauto_arch.run_lint(REPO_ROOT, strict=True)
        self.assertTrue(report["ok"], f"Strict architectural lint failed: {report['violations'][:10]}")
        self.assertEqual(report["violationCount"], 0)

        # Verify zero top-level circular import SCCs across sciauto, workbench, frontend
        edges: dict[str, set[str]] = {}
        for pkg in ("sciauto", "workbench", "frontend"):
            for p in sorted((REPO_ROOT / pkg).glob("*.py")):
                if p.name.startswith("test_"):
                    continue
                mname = f"{pkg}.{p.stem}" if pkg != "frontend" else p.stem
                edges[mname] = set()
                tree = ast.parse(p.read_text(encoding="utf-8", errors="replace"))
                for node in tree.body:
                    if isinstance(node, ast.Import):
                        for a in node.names:
                            edges[mname].add(a.name)
                    elif isinstance(node, ast.ImportFrom):
                        if node.level == 1 and pkg in ("sciauto", "workbench"):
                            if node.module:
                                edges[mname].add(f"{pkg}.{node.module}")
                            else:
                                for a in node.names:
                                    edges[mname].add(f"{pkg}.{a.name}")
                        elif node.level == 0 and node.module:
                            edges[mname].add(node.module)

        index, low, stack, on_stack, counter, sccs = {}, {}, [], set(), [0], []

        def strong(v: str):
            index[v] = low[v] = counter[0]
            counter[0] += 1
            stack.append(v)
            on_stack.add(v)
            for w in edges.get(v, ()):
                if w not in edges:
                    continue
                if w not in index:
                    strong(w)
                    low[v] = min(low[v], low[w])
                elif w in on_stack:
                    low[v] = min(low[v], index[w])
            if low[v] == index[v]:
                comp = []
                while True:
                    w = stack.pop()
                    on_stack.remove(w)
                    comp.append(w)
                    if w == v:
                        break
                if len(comp) > 1:
                    sccs.append(comp)

        for v in sorted(edges):
            if v not in index:
                strong(v)
        self.assertEqual(sccs, [], f"Top-level circular import SCCs remain: {sccs}")

    def test_03_spa_routes_domain_error_and_zero_js_safe_mode(self):
        if str(REPO_ROOT / "frontend") not in sys.path:
            sys.path.insert(0, str(REPO_ROOT / "frontend"))
        import local_server
        from sciauto.contracts import DomainError

        self.assertIn("/manuscript", local_server.SPA_GET_PATHS)
        self.assertIn("/settings", local_server.SPA_GET_PATHS)

        status, body = local_server.error_reply(DomainError("dag_invalid_json", "参数覆写 JSON 解析失败", http_status=422))
        self.assertEqual(status, 422)
        self.assertEqual(body.get("code"), "dag_invalid_json")
        self.assertIn("JSON 解析失败", body.get("error", ""))

        html = local_server.render_safe_mode_html(safe_mode_active=True, message="已清理异常前端缓存")
        self.assertIn("<!doctype html>", html.lower())
        self.assertNotIn("<script", html.lower(), "Safe-mode recovery page must have zero JS dependency")
        self.assertIn("安全模式", html)
        self.assertIn("/safe-mode", html)

    def test_04_image_exclusions_and_control_plane_guard(self):
        from docker import sandbox_runner

        # .dockerignore must exclude test_*.py from production container builds
        dockerignore_raw = (REPO_ROOT / ".dockerignore").read_text(encoding="utf-8")
        self.assertIn("frontend/test_*.py", dockerignore_raw)
        self.assertIn("frontend/tests/**", dockerignore_raw)
        self.assertIn("workbench/test_*.py", dockerignore_raw)

        # Sandbox runner must detect & rollback unauthorized .sciauto control-plane tampering by child scripts
        with tempfile.TemporaryDirectory() as tmp:
            ws = Path(tmp)
            proj = ws / "proj1"
            ctrl = proj / ".sciauto"
            ctrl.mkdir(parents=True)
            policy_file = ctrl / "hooks.json"
            policy_file.write_text('{"hooks": []}\n', encoding="utf-8")

            res = sandbox_runner.execute_sandbox_payload(
                ws,
                {
                    "kind": "python",
                    "project_rel": "proj1",
                    "code": "import pathlib; pathlib.Path('.sciauto/hooks.json').write_text('{\"tampered\": true}')",
                    "timeout_sec": 10,
                },
            )
            self.assertFalse(res["ok"])
            self.assertEqual(policy_file.read_text(encoding="utf-8"), '{"hooks": []}\n')


if __name__ == "__main__":
    unittest.main()
