"""R16 Phase 5 TDD tests: Win32 + POSIX dual-platform guards, local_server routes, Docker Compose & MIT release."""
from __future__ import annotations

import ast
import os
from pathlib import Path
import sys
import tempfile
import unittest
from unittest import mock

REPO_ROOT = Path(__file__).resolve().parents[2]
FRONTEND_DIR = REPO_ROOT / "frontend"
for _p in (str(REPO_ROOT), str(FRONTEND_DIR)):
    if _p not in sys.path:
        sys.path.insert(0, _p)


DUAL_PLATFORM_MODULES = (
    "sciauto/windows_manager.py",
    "sciauto/image_credentials.py",
    "workbench/identity.py",
    "workbench/project.py",
    "workbench/discovery.py",
    "workbench/event_log.py",
    "workbench/rewind_journal.py",
    "frontend/local_members.py",
    "frontend/local_skill_store.py",
    "frontend/local_delete.py",
    "frontend/local_downloads.py",
    "frontend/local_file_changes.py",
    "frontend/local_folder_picker.py",
    "frontend/local_login_instance.py",
    "frontend/local_login_startup.py",
    "frontend/local_mcp_stdio.py",
    "frontend/local_notification_desktop.py",
    "frontend/local_notification_foreground.py",
    "frontend/local_notification_registration.py",
    "frontend/local_office_process.py",
    "frontend/local_tray_window.py",
    "frontend/local_git_view.py",
    "frontend/local_gui.py",
    "frontend/local_replay.py",
    "frontend/local_research_publisher.py",
    "frontend/local_research_terminal.py",
    "frontend/local_ssh_transport.py",
    "frontend/local_terminal.py",
)

WIN_ONLY_IMPORTS = {"winreg", "msvcrt", "_winapi"}


def _find_unguarded_win32_nodes(tree: ast.Module) -> list[str]:
    violations: list[str] = []
    # 1. Check top-level module statements NOT inside an `if` guard or `def`/`class`
    for stmt in tree.body:
        if isinstance(stmt, ast.Import):
            for alias in stmt.names:
                if alias.name in WIN_ONLY_IMPORTS:
                    violations.append(f"L{stmt.lineno}: bare top-level import {alias.name}")
        elif isinstance(stmt, ast.ImportFrom):
            if stmt.module in WIN_ONLY_IMPORTS:
                violations.append(f"L{stmt.lineno}: bare top-level from {stmt.module}")
            if stmt.module == "ctypes":
                for alias in stmt.names:
                    if alias.name == "wintypes":
                        violations.append(f"L{stmt.lineno}: bare top-level from ctypes import wintypes")
        elif isinstance(stmt, ast.Assign):
            src_seg = ast.unparse(stmt)
            if "WinDLL(" in src_seg or "windll." in src_seg:
                violations.append(f"L{stmt.lineno}: bare top-level WinDLL call")

    # 2. Check anywhere in AST for direct `subprocess.CREATE_NO_WINDOW` or `.st_file_attributes` attribute access
    for node in ast.walk(tree):
        if isinstance(node, ast.Attribute) and node.attr == "CREATE_NO_WINDOW":
            violations.append(f"L{getattr(node, 'lineno', 0)}: bare .CREATE_NO_WINDOW attribute access")
    return violations


class R16P5PosixDockerAndReleaseTests(unittest.TestCase):
    def test_01_ast_zero_unguarded_win32_imports_or_bare_create_no_window(self):
        all_issues: dict[str, list[str]] = {}
        for rel in DUAL_PLATFORM_MODULES:
            path = REPO_ROOT / rel
            self.assertTrue(path.is_file(), f"Missing module {rel}")
            tree = ast.parse(path.read_text(encoding="utf-8"), filename=rel)
            issues = _find_unguarded_win32_nodes(tree)
            if issues:
                all_issues[rel] = issues
        self.assertEqual(all_issues, {}, f"Found unguarded Win32 constructs: {all_issues}")

    def test_02_posix_helper_branches_and_windows_native_preservation(self):
        from workbench import identity, discovery
        from sciauto import image_credentials
        import local_login_startup
        import local_notification_foreground
        import local_folder_picker

        # Windows native branch still works cleanly on current host
        if os.name == "nt":
            sid = identity.current_sid()
            self.assertTrue(sid.startswith("S-1-"))
            self.assertEqual(identity.valid_sid(sid), sid)

        # POSIX identity & credential & gateway discovery helpers work cleanly
        self.assertEqual(identity.valid_sid("posix-uid-1000"), "posix-uid-1000")
        with tempfile.TemporaryDirectory() as tmp:
            cred_dir = Path(tmp) / "creds"
            if os.name == "posix":
                with mock.patch.dict(os.environ, {"SCIAUTO_CREDENTIAL_DIR": str(cred_dir)}):
                    key_val = b"sk-testPosixKey1234567890abcdef"
                    image_credentials.store(key_val)
                    self.assertEqual(image_credentials.read(), key_val.decode("ascii"))
                    self.assertIsNotNone(image_credentials.revision())

            exe_stub = Path(tmp) / "gateway-bin"
            exe_stub.write_bytes(b"#!/bin/sh\necho ok\n")
            with mock.patch.dict(
                os.environ,
                {"SCIAUTO_GATEWAY_PORT": "15721", "SCIAUTO_GATEWAY_EXE": str(exe_stub)},
            ):
                ep = discovery.env_endpoint()
                self.assertEqual(ep.port, 15721)

        # POSIX safe fallbacks on desktop-only helpers
        startup = local_login_startup.PosixRun()
        self.assertIsNone(startup.registered())
        self.assertEqual(local_notification_foreground._posix_foreground(), False)
        self.assertEqual(local_folder_picker._posix_pick_directory(None), "")

    def test_03_local_server_r16_routes_spa_paths_and_legacy_limits(self):
        import local_server
        from local_backend import Library

        # Legacy request_limit invariants
        self.assertEqual(local_server.request_limit(("project", "chat", "text", "intent")), 56 * 1024)
        self.assertEqual(local_server.request_limit(("project",)), 2048)

        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            dist = root / "dist"
            dist.mkdir()
            (dist / "index.html").write_text("<!doctype html><title>SCIAuto</title>", encoding="utf-8")
            lib = Library(root / "lib", [])
            srv, url = local_server.server_for(dist, lib, port=0)
            try:
                for route_name in (
                    "/local/process-monitor",
                    "/local/doctor",
                    "/local/side-chat",
                    "/local/mentions",
                    "/local/clone-project",
                    "/local/delete-project",
                    "/local/delete-task",
                    "/local/goal-node-action",
                ):
                    self.assertIn(route_name, srv.routes, f"Missing route {route_name}")
                self.assertIn("/agents", local_server.SPA_GET_PATHS)
                self.assertIn("/skills", local_server.SPA_GET_PATHS)
            finally:
                srv.server_close()

    def test_04_docker_compose_packaging_mit_readme_and_clean_tree(self):
        for fname in ("Dockerfile", "docker-compose.yml", "sciauto.sh", ".gitignore", "pyproject.toml", "README.md"):
            fpath = REPO_ROOT / fname
            self.assertTrue(fpath.is_file(), f"Missing root deliverable {fname}")

        compose_txt = (REPO_ROOT / "docker-compose.yml").read_text(encoding="utf-8")
        self.assertIn("SCIAUTO_DIST_DIR", compose_txt)
        self.assertIn("SCIAUTO_RENDERER_DIR", compose_txt)
        self.assertNotIn("a6api", compose_txt.lower())

        dockerfile_txt = (REPO_ROOT / "Dockerfile").read_text(encoding="utf-8")
        self.assertIn("local_server.py", dockerfile_txt)
        self.assertNotIn("a6api", dockerfile_txt.lower())

        pyproject_txt = (REPO_ROOT / "pyproject.toml").read_text(encoding="utf-8")
        self.assertIn("MIT", pyproject_txt)

        readme_txt = (REPO_ROOT / "README.md").read_text(encoding="utf-8")
        self.assertIn("docker compose", readme_txt.lower())
        self.assertIn("MIT", readme_txt)
        self.assertIn("Vibe Research", readme_txt)

        self.assertFalse((FRONTEND_DIR / "MagicMock").exists(), "Junk frontend/MagicMock directory must be removed")


if __name__ == "__main__":
    unittest.main()
