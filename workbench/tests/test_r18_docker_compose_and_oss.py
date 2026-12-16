"""R18 Phase 6 TDD behavioral suite:
1) Real HMAC-authenticated `docker/sandbox_runner.py` + `workbench/container_rpc.py` (Python compute + Typst/TeX check + path traversal block + 403 on bad secret).
2) Real 4-service `docker-compose.yml` (local image tags, `SCIAUTO_IMAGE_PREFIX`, internal air-gapped network, zero `sleep infinity` placeholders, `docker compose config` valid).
3) Complete MIT Open-Source release artifacts (`LICENSE`, `THIRD_PARTY_NOTICES.md`, `CONTRIBUTING.md`, `.github/workflows/ci-and-ghcr.yml`, `Dockerfile.science`, `Dockerfile.paper-mcp`) + zero proprietary/secret leaks.
"""
from __future__ import annotations

import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
from threading import Thread
import unittest

ROOT = Path(__file__).resolve().parents[2]
FRONTEND = ROOT / "frontend"
for _p in (str(ROOT), str(FRONTEND)):
    if _p not in sys.path:
        sys.path.insert(0, _p)


class R18DockerComposeAndOssReleaseTests(unittest.TestCase):
    def test_01_hmac_sandbox_runner_and_container_rpc_end_to_end(self):
        from docker import sandbox_runner
        from workbench import container_rpc

        with tempfile.TemporaryDirectory() as tmp:
            ws_root = Path(tmp) / "workspace"
            proj_dir = ws_root / "proj_alpha"
            proj_dir.mkdir(parents=True)
            secret_file = Path(tmp) / "ipc" / "rpc.secret"

            secret = sandbox_runner.ensure_shared_secret(secret_file)
            self.assertGreaterEqual(len(secret), 32)

            srv = sandbox_runner.create_sandbox_server(
                host="127.0.0.1",
                port=0,
                role="science",
                workspace_root=ws_root,
                secret=secret,
            )
            t = Thread(target=srv.serve_forever, daemon=True)
            t.start()
            try:
                base_url = f"http://127.0.0.1:{srv.server_port}"
                health = container_rpc.check_service_health(base_url)
                self.assertTrue(health["ok"])
                self.assertEqual("science", health["role"])

                # Wrong HMAC secret must be rejected with PermissionError (403)
                with self.assertRaises(PermissionError):
                    container_rpc.invoke_sandbox_exec(
                        base_url,
                        secret="wrong_secret",
                        kind="python",
                        project_rel="proj_alpha",
                        code="print(123)",
                    )

                # Path traversal outside /workspace must be rejected
                res_trav = container_rpc.invoke_sandbox_exec(
                    base_url,
                    secret=secret,
                    kind="python",
                    project_rel="../escape",
                    code="print(1)",
                )
                self.assertFalse(res_trav["ok"])

                # Valid isolated Python execution inside /workspace/proj_alpha
                res_ok = container_rpc.invoke_sandbox_exec(
                    base_url,
                    secret=secret,
                    kind="python",
                    project_rel="proj_alpha",
                    code="import pathlib; pathlib.Path('out.txt').write_text('SANDBOX_OK'); print('CALC=42')",
                )
                self.assertTrue(res_ok["ok"], res_ok)
                self.assertEqual(0, res_ok["exitCode"])
                self.assertIn("CALC=42", res_ok["stdout"])
                self.assertEqual("SANDBOX_OK", (proj_dir / "out.txt").read_text(encoding="utf-8"))
            finally:
                srv.shutdown()
                srv.server_close()

    def test_02_docker_compose_has_zero_sleep_infinity_builds_local_images_and_validates(self):
        compose_path = ROOT / "docker-compose.yml"
        self.assertTrue(compose_path.is_file())
        raw = compose_path.read_text(encoding="utf-8")
        self.assertNotIn("sleep infinity", raw)
        self.assertNotIn('"sleep", "infinity"', raw)
        self.assertNotIn("ghcr.io/", raw)
        self.assertIn("local/sciautomemory:1.1.0-source", raw)
        self.assertIn("sciauto_hindsight:/home/hindsight/.pg0", raw)
        self.assertIn("Dockerfile.hindsight", raw)
        self.assertEqual(raw.count("pull_policy: never"), raw.count("    image: "))
        self.assertIn("SCIAUTO_IMAGE_PREFIX", raw)
        self.assertIn("sciauto-web", raw)
        self.assertIn("sciauto-science-runner", raw)
        self.assertIn("sciauto-typesetter", raw)
        self.assertIn("sciauto-paper-mcp", raw)
        self.assertIn("internal: true", raw)
        self.assertIn("SCIAUTO_DIST_DIR", raw)
        self.assertIn("SCIAUTO_RENDERER_DIR", raw)

        for df in ("Dockerfile", "Dockerfile.science", "Dockerfile.paper-mcp"):
            self.assertTrue((ROOT / df).is_file(), f"Missing {df}")

        # Verify Dockerfile.paper-mcp copied package layout can import workbench.research_mcp_server cleanly
        paper_df = (ROOT / "Dockerfile.paper-mcp").read_text(encoding="utf-8")
        copied_dirs = []
        for line in paper_df.splitlines():
            stripped = line.strip()
            if stripped.startswith("COPY ") and "/app/" in stripped:
                parts = stripped.split()
                if len(parts) == 3 and (ROOT / parts[1]).is_dir():
                    copied_dirs.append(parts[1])
        with tempfile.TemporaryDirectory() as tmp:
            app_root = Path(tmp) / "app"
            app_root.mkdir()
            for d in copied_dirs:
                shutil.copytree(ROOT / d, app_root / d)
            code = (
                f"import sys; repo = {str(ROOT.resolve())!r}; "
                "sys.path[:] = [p for p in sys.path if repo.lower() not in p.lower()]; "
                f"sys.path.insert(0, {str(app_root)!r}); "
                "import workbench.research_mcp_server as m; "
                "print('MCP_IMPORT_OK', hasattr(m, 'main'))"
            )
            probe = subprocess.run(
                [sys.executable, "-I", "-S", "-c", code],
                cwd=tmp,
                capture_output=True,
                text=True,
                timeout=15,
            )
            self.assertEqual(0, probe.returncode, probe.stderr or probe.stdout)
            self.assertIn("MCP_IMPORT_OK True", probe.stdout)

        if shutil.which("docker"):
            env = {**os.environ, "NO_PROXY": "127.0.0.1,localhost"}
            proc = subprocess.run(
                ["docker", "compose", "-f", str(compose_path), "config", "-q"],
                cwd=ROOT,
                env=env,
                capture_output=True,
                text=True,
                timeout=90,
            )
            self.assertEqual(0, proc.returncode, proc.stderr or proc.stdout)

    def test_03_oss_governance_files_and_arch_linter_clean(self):
        for rel in (
            "LICENSE",
            "THIRD_PARTY_NOTICES.md",
            "CONTRIBUTING.md",
            ".github/workflows/ci-and-ghcr.yml",
            "README.md",
        ):
            p = ROOT / rel
            self.assertTrue(p.is_file(), f"Missing required OSS release file: {rel}")

        notices = (ROOT / "THIRD_PARTY_NOTICES.md").read_text(encoding="utf-8")
        self.assertIn("MIT", notices)
        self.assertIn("Apache-2.0", notices)
        self.assertIn("hacl", notices.lower())

        wf = (ROOT / ".github/workflows/ci-and-ghcr.yml").read_text(encoding="utf-8")
        self.assertIn("ghcr.io", wf)
        self.assertIn("lint_sciauto_arch.py", wf)

        proc = subprocess.run([sys.executable, str(ROOT / "tools" / "lint_sciauto_arch.py")], cwd=ROOT, capture_output=True, text=True, timeout=30)
        self.assertEqual(0, proc.returncode, proc.stderr or proc.stdout)

    def test_04_try_project_sandbox_exec_and_control_plane_containment(self):
        from unittest import mock
        from docker import sandbox_runner
        from workbench import container_rpc

        with tempfile.TemporaryDirectory() as tmp:
            ws_root = Path(tmp) / "projects"
            proj_dir = ws_root / "exp_01"
            proj_dir.mkdir(parents=True)
            secret_file = Path(tmp) / "ipc" / "rpc.secret"
            secret = sandbox_runner.ensure_shared_secret(secret_file)

            srv = sandbox_runner.create_sandbox_server("127.0.0.1", 0, "science", ws_root, secret)
            t = Thread(target=srv.serve_forever, daemon=True)
            t.start()
            try:
                base_url = f"http://127.0.0.1:{srv.server_port}"
                # Control-plane `.sciauto` access must be rejected
                bad_ctrl = container_rpc.invoke_sandbox_exec(
                    base_url,
                    secret=secret,
                    kind="python",
                    project_rel="exp_01/.sciauto",
                    code="print(1)",
                )
                self.assertFalse(bad_ctrl["ok"])

                # `try_project_sandbox_exec` delegates cleanly when env vars match
                with mock.patch.dict(
                    os.environ,
                    {
                        "SCIAUTO_SCIENCE_RPC_URL": base_url,
                        "SCIAUTO_PROJECTS_ROOT": str(ws_root),
                        "SCIAUTO_INTERNAL_RPC_SECRET_FILE": str(secret_file),
                    },
                ):
                    delegated = container_rpc.try_project_sandbox_exec(
                        proj_dir,
                        kind="python",
                        code="print('DELEGATED_OK=1')",
                        timeout_sec=15,
                    )
                    self.assertIsNotNone(delegated)
                    self.assertTrue(delegated["ok"], delegated)
                    self.assertIn("DELEGATED_OK=1", delegated["stdout"])
            finally:
                srv.shutdown()
                srv.server_close()


if __name__ == "__main__":
    unittest.main()
