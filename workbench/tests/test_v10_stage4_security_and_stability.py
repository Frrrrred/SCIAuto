"""V10 Stage 4 TDD tests: Anti-CSRF /safe-mode & DNS Rebinding Host guard, CWE-22 + RBAC write lease enforcement, Desktop.cs post-build profile preservation, and SQLite WAL + non-reentrant automation lock."""
from __future__ import annotations

from contextlib import closing
import http.client
import json
import os
from pathlib import Path
import shutil
import sqlite3
import subprocess
import sys
import tempfile
import threading
import time
import unittest
from unittest.mock import patch

REPO_ROOT = Path(__file__).resolve().parents[2]
FRONTEND_DIR = REPO_ROOT / "frontend"
for _p in (str(REPO_ROOT), str(FRONTEND_DIR)):
    if _p not in sys.path:
        sys.path.insert(0, _p)

from local_backend import Library  # noqa: E402
import local_server  # noqa: E402
from release.desktop import windows_package  # noqa: E402
from workbench import automations, experience_evolver, memory_fabric, mission_control  # noqa: E402


class V10Stage4SecurityAndStabilityTests(unittest.TestCase):
    def test_01_safe_mode_rejects_get_mutation_enforces_post_bearer_origin_and_host_allowlist(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            site = root / "site"
            site.mkdir()
            (site / "index.html").write_text("<!doctype html><title>SCIAuto</title>", encoding="utf-8")
            lib = Library(root / "projects", [])
            srv, launch = local_server.server_for(site, lib)
            with srv:
                t = threading.Thread(target=srv.serve_forever, kwargs={"poll_interval": 0.01}, daemon=True)
                t.start()
                try:
                    origin, token = launch.split("/#")
                    host_port = f"{srv.server_address[0]}:{srv.server_address[1]}"

                    def raw_req(method: str, path: str, body: dict | None = None, headers: dict | None = None):
                        conn = http.client.HTTPConnection(*srv.server_address, timeout=5)
                        try:
                            hdrs = {"Host": host_port}
                            if body is not None:
                                hdrs["Content-Type"] = "application/json"
                            if headers:
                                hdrs.update(headers)
                            payload = None if body is None else json.dumps(body)
                            conn.request(method, path, payload, hdrs)
                            resp = conn.getresponse()
                            raw = resp.read()
                            ctype = resp.getheader("Content-Type", "")
                            parsed = json.loads(raw) if ctype.startswith("application/json") and raw else raw.decode("utf-8", errors="replace")
                            return resp.status, parsed
                        finally:
                            conn.close()

                    # 1. Read-only GET /safe-mode works without mutating state
                    st, html = raw_req("GET", "/safe-mode")
                    self.assertEqual(st, 200)
                    self.assertNotIn("<script", str(html).lower())
                    self.assertFalse(getattr(lib, "safe_mode", False))

                    # 2. GET /safe-mode?op=enable MUST return 405 and NEVER mutate safe_mode (even in SCIAUTO_CONTAINER_MODE=1)
                    with patch.dict(os.environ, {"SCIAUTO_CONTAINER_MODE": "1"}):
                        st_get_mut, _ = raw_req("GET", "/safe-mode?op=enable")
                        self.assertEqual(st_get_mut, 405)
                        self.assertFalse(getattr(lib, "safe_mode", False))

                        # 3. POST /safe-mode without Bearer token MUST return 401 (no SCIAUTO_CONTAINER_MODE bypass!)
                        st_no_auth, _ = raw_req("POST", "/safe-mode", {"op": "enable"}, {"Origin": origin})
                        self.assertEqual(st_no_auth, 401)
                        self.assertFalse(getattr(lib, "safe_mode", False))

                    # 4. POST /safe-mode with valid Bearer but cross-site Origin MUST return 403
                    st_csrf, _ = raw_req(
                        "POST",
                        "/safe-mode",
                        {"op": "enable"},
                        {"Authorization": f"Bearer {token}", "Origin": "https://evil-csrf.example"},
                    )
                    self.assertEqual(st_csrf, 403)
                    self.assertFalse(getattr(lib, "safe_mode", False))

                    # 5. DNS Rebinding forged Host header MUST return 403 on both GET and POST
                    st_rebind_get, _ = raw_req("GET", "/", None, {"Host": "evil-rebinding.attacker.invalid"})
                    self.assertEqual(st_rebind_get, 403)
                    st_rebind_post, _ = raw_req(
                        "POST",
                        "/safe-mode",
                        {"op": "enable"},
                        {"Host": "evil-rebinding.attacker.invalid", "Authorization": f"Bearer {token}"},
                    )
                    self.assertEqual(st_rebind_post, 403)

                    # 6. Authenticated same-origin POST /safe-mode succeeds cleanly for enable and disable
                    st_ok, data_ok = raw_req(
                        "POST",
                        "/safe-mode",
                        {"op": "enable"},
                        {"Authorization": f"Bearer {token}", "Origin": origin},
                    )
                    self.assertEqual(st_ok, 200)
                    self.assertTrue(data_ok["safeMode"])
                    self.assertTrue(lib.safe_mode)

                    st_off, data_off = raw_req(
                        "POST",
                        "/safe-mode",
                        {"op": "disable"},
                        {"Authorization": f"Bearer {token}", "Origin": origin},
                    )
                    self.assertEqual(st_off, 200)
                    self.assertFalse(data_off["safeMode"])
                    self.assertFalse(lib.safe_mode)
                finally:
                    srv.shutdown()

    def test_02_cwe22_traversal_and_junction_block_plus_reader_lease_rbac_rejection(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            outside = root / "outside_secrets"
            outside.mkdir()
            secret_tex = outside / "secret.tex"
            secret_tex.write_text("\\cite{TopSecretKey2026}", encoding="utf-8")

            lib = Library(root / "projects", [])
            proj = lib.create("安全边界核验工程")
            pid = proj["id"]
            ws = Path(proj["workdir"])
            (ws / "main.tex").write_text("\\documentclass{article}\\begin{document}OK\\end{document}\n", encoding="utf-8")

            # 1. CWE-22 relative ../ traversal rejected at automation create/update and path resolver
            with self.assertRaises(PermissionError):
                lib.automations_rpc(
                    pid,
                    "create",
                    {
                        "title": "越界读取尝试",
                        "template": "manuscript_citation_check",
                        "params": {"manuscriptPath": "../outside_secrets/secret.tex"},
                    },
                )
            with self.assertRaises(PermissionError):
                lib.automations_rpc(
                    pid,
                    "create",
                    {
                        "title": "越界通配符尝试",
                        "template": "custom_research_patrol",
                        "params": {"targetGlob": "../outside_secrets/*.tex"},
                    },
                )

            # 2. Windows Directory Junction / Symlink inside workspace pointing outside workspace MUST be blocked
            junction_dir = ws / "linked_outside"
            created_link = False
            if os.name == "nt":
                res = subprocess.run(
                    ["cmd", "/c", "mklink", "/J", str(junction_dir), str(outside)],
                    capture_output=True,
                    text=True,
                )
                created_link = res.returncode == 0
            else:
                os.symlink(outside, junction_dir, target_is_directory=True)
                created_link = True

            try:
                self.assertTrue(created_link, "Failed to create directory junction/symlink fixture")
                self.assertIsNone(automations._resolve_safe_workspace_path(ws, "linked_outside/secret.tex"))
                with self.assertRaises(PermissionError):
                    lib.automations_rpc(
                        pid,
                        "create",
                        {
                            "title": "软链重解析点逃逸尝试",
                            "template": "manuscript_citation_check",
                            "params": {"manuscriptPath": "linked_outside/secret.tex"},
                        },
                    )
                # Automatic scan (manuscriptPath="") must also skip junction/reparse directories completely
                safe_rule = lib.automations_rpc(
                    pid,
                    "create",
                    {
                        "title": "全工作区安全扫描",
                        "template": "manuscript_citation_check",
                        "params": {"onlineVerify": False},
                    },
                )["automation"]
                scan_res = lib.automations_rpc(pid, "run-now", {"id": safe_rule["id"]})
                self.assertNotIn("TopSecretKey2026", scan_res["run"]["metrics"].get("missingCitations", []))
            finally:
                if junction_dir.exists() or junction_dir.is_symlink():
                    if os.name == "nt":
                        subprocess.run(["cmd", "/c", "rmdir", str(junction_dir)], capture_output=True)
                    else:
                        junction_dir.unlink()

            # 3. Seed memory proposal and micro-skill candidate, then downgrade caller grant to 'reader'
            fab = memory_fabric.MemoryFabric(ws)
            prop = fab.propose_memory(
                title="只读越权拦截测试",
                body="实验温度 4.2 K",
                claim_type="verified_observation",
                scope="project",
                provenance={"file_line": "main.tex:1"},
            )
            evo = experience_evolver.RepoMicroSkillStore(ws)
            cand = evo.observe_turn_trajectory(
                job_id="job_rbac_01",
                exchanges=[
                    {"tool": "sciauto_run_python", "args": {"code": "1/0"}, "result": {"ok": False, "error": "ZeroDivisionError"}},
                    {"tool": "sciauto_run_python", "args": {"code": "1/1"}, "result": {"ok": True}},
                ],
            )
            self.assertIsNotNone(cand)

            # Force open_selected_project to yield a genuine 'reader' lease for pid
            orig_selected = lib.selected
            from contextlib import contextmanager
            from workbench.project import Lease

            @contextmanager
            def reader_selected(key):
                with orig_selected(key) as (project_obj, owner_lease, jobs_obj):
                    with closing(sqlite3.connect(project_obj.db)) as raw_db:
                        raw_db.execute("UPDATE grants SET role='reader' WHERE sid=?", (owner_lease.sid,))
                        raw_db.commit()
                    reader_lease = Lease(project_obj.id, owner_lease.sid, "reader", owner_lease.generation)
                    project_obj._leases.add(reader_lease)
                    try:
                        yield project_obj, reader_lease, jobs_obj
                    finally:
                        project_obj._leases.discard(reader_lease)
                        with closing(sqlite3.connect(project_obj.db)) as raw_db:
                            raw_db.execute("UPDATE grants SET role='owner' WHERE sid=?", (owner_lease.sid,))
                            raw_db.commit()

            with patch.object(lib, "selected", side_effect=reader_selected):
                with self.assertRaises(PermissionError):
                    lib.automations_rpc(pid, "create", {"title": "越权新建", "template": "environment_doctor"})
                with self.assertRaises(PermissionError):
                    lib.automations_rpc(pid, "toggle", {"id": safe_rule["id"], "enabled": False})
                with self.assertRaises(PermissionError):
                    lib.automations_rpc(pid, "run-now", {"id": safe_rule["id"]})
                with self.assertRaises(PermissionError):
                    lib.automations_rpc(pid, "delete", {"id": safe_rule["id"]})
                with self.assertRaises(PermissionError):
                    lib.mission_control_rpc(
                        pid,
                        "resolve-inbox",
                        {"itemId": f"inbox:mem_entry:{pid}:{prop['id']}", "projectId": pid, "memoryId": prop["id"], "decision": "approve"},
                    )
                with self.assertRaises(PermissionError):
                    lib.mission_control_rpc(
                        pid,
                        "resolve-inbox",
                        {"itemId": f"inbox:micro:{pid}:{cand['id']}", "projectId": pid, "skillId": cand["id"], "decision": "approve"},
                    )

    @unittest.skipUnless(os.name == "nt", "Windows Desktop.cs csc.exe compilation check")
    def test_03_desktop_cs_compiles_cleanly_and_preserves_post_build_setup_profile(self):
        csc = Path(os.environ["WINDIR"]) / "Microsoft.NET/Framework64/v4.0.30319/csc.exe"
        self.assertTrue(csc.is_file(), f"Missing csc.exe at {csc}")
        wv2_dir = REPO_ROOT / "third_party" / "webview2"
        self.assertTrue((wv2_dir / "Microsoft.Web.WebView2.Core.dll").is_file())

        with tempfile.TemporaryDirectory() as tmp:
            work = Path(tmp) / "runtime"
            work.mkdir(parents=True)
            for dll in ("Microsoft.Web.WebView2.Core.dll", "Microsoft.Web.WebView2.WinForms.dll", "WebView2Loader.dll"):
                shutil.copyfile(wv2_dir / dll, work / dll)
            shutil.copyfile(REPO_ROOT / "release" / "SCIAutoTray.ico", work / "SCIAutoTray.ico")
            shutil.copyfile(REPO_ROOT / "release" / "images.json", work / "images.json")

            exe_path = work / "SCIAuto.exe"
            windows_package.compile_exe(
                csc=csc,
                source=REPO_ROOT / "release" / "desktop" / "Desktop.cs",
                out=exe_path,
                version="1.0.0",
                icon=work / "SCIAutoTray.ico",
                extra_refs=[work / "Microsoft.Web.WebView2.Core.dll", work / "Microsoft.Web.WebView2.WinForms.dll"],
            )
            self.assertTrue(exe_path.is_file())

            fake_local_app = Path(tmp) / "localapp"
            state_dir = fake_local_app / "SCIAuto" / "state"
            state_dir.mkdir(parents=True)
            (work / "components.json").write_text(
                json.dumps(
                    {
                        "version": "1.0.0",
                        "platform": "linux/amd64",
                        "applicationCommit": "v10_clean_commit_sha_001",
                        "wheel": "sciauto-1.0.0-py3-none-any.whl",
                        "wheelSHA256": "a" * 64,
                    }
                ),
                encoding="utf-8",
            )
            (state_dir / "setup-profile.json").write_text(
                json.dumps(
                    {
                        "schemaVersion": 1,
                        "mode": "local-docker",
                        "version": "1.0.0",
                        "applicationCommit": "v10_clean_commit_sha_001",
                        "wheelSHA256": "a" * 64,
                        "roles": ["workbench", "paper", "science", "typesetter"],
                        "imagesBuilt": True,
                        "port": 57043,
                    }
                ),
                encoding="utf-8",
            )
            env = dict(os.environ, SCIAUTO_DESKTOP_STATE=str(state_dir))
            proc = subprocess.run([str(exe_path), "--tray-self-test"], capture_output=True, text=True, env=env, timeout=20)
            self.assertEqual(proc.returncode, 0, f"SCIAuto.exe --tray-self-test failed: {proc.stderr}\n{proc.stdout}")
            report = json.loads(proc.stdout.strip().splitlines()[-1])
            self.assertTrue(report["ok"])
            self.assertTrue(report.get("postBuildProfilePreserved"), "ReconcileProfileAfterDockerEnsure must preserve new commit/wheelSHA256")
            self.assertFalse(report["profileNeedsDockerRebuild"], "Matching setup-profile.json must have profileNeedsDockerRebuild == False")

    def test_04_sqlite_wal_busy_timeout_and_non_reentrant_single_flight_automation_lock(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            lib = Library(root / "projects", [])
            proj = lib.create("并发防重入与WAL测试")
            pid = proj["id"]

            rule = lib.automations_rpc(
                pid,
                "create",
                {"title": "并发文献追踪测试", "template": "literature_watch", "scheduleKind": "interval", "intervalMinutes": 5},
            )["automation"]
            rule_id = rule["id"]
            automations.force_next_run_at_for_test(lib, rule_id, time.time() - 10.0)

            db_path = automations._db_path_for(lib)
            with closing(automations._connect_db(db_path)) as conn:
                j_mode = str(conn.execute("PRAGMA journal_mode").fetchone()[0]).lower()
                b_timeout = int(conn.execute("PRAGMA busy_timeout").fetchone()[0])
                self.assertEqual(j_mode, "wal")
                self.assertGreaterEqual(b_timeout, 5000)

            exec_counter = 0
            counter_lock = threading.Lock()
            errors: list[Exception] = []
            results: list[dict] = []

            def slow_fetcher(_q: str):
                nonlocal exec_counter
                with counter_lock:
                    exec_counter += 1
                time.sleep(0.22)
                return [{"title": "Concurrent Paper", "year": 2026, "doi": "10.1000/test"}]

            barrier = threading.Barrier(5)

            def worker_run():
                try:
                    barrier.wait(timeout=3.0)
                    res = automations.run_automation_now(lib, rule_id, literature_fetcher=slow_fetcher)
                    with counter_lock:
                        results.append(res)
                except Exception as exc:
                    with counter_lock:
                        errors.append(exc)

            def worker_snapshot():
                try:
                    barrier.wait(timeout=3.0)
                    for _ in range(8):
                        snap = mission_control.snapshot_mission_control(lib, pid)
                        assert snap["ok"] is True
                        time.sleep(0.02)
                except Exception as exc:
                    with counter_lock:
                        errors.append(exc)

            threads = [threading.Thread(target=worker_run) for _ in range(4)] + [threading.Thread(target=worker_snapshot)]
            for t in threads:
                t.start()
            for t in threads:
                t.join(timeout=8.0)

            self.assertEqual(errors, [], f"Concurrent automation/snapshot raised errors: {errors}")
            self.assertEqual(exec_counter, 1, "Concurrent triggers of the same rule MUST execute exactly once (single-flight)")
            skipped = [r for r in results if r.get("skippedInFlight")]
            completed = [r for r in results if not r.get("skippedInFlight")]
            self.assertEqual(len(completed), 1)
            self.assertEqual(len(skipped), 3)


if __name__ == "__main__":
    unittest.main()
