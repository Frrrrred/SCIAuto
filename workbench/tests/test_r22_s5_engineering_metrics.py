"""R22 Stage 5: executable tests for the 4 P2 software-engineering hard metrics.

1. Monolith decomposition: all 5 facades (`hooks.py`, `tool_permissions.py`, `agent_tools.py`,
   `local_lab_rpc.py`, `research_mcp_server.py`) and every subpackage module <= 800 lines.
2. Exception hygiene: 0 unannotated silent `except Exception: pass` across `sciauto/`, `workbench/`,
   `frontend/`, `docker/`; `lint_sciauto_arch` catches regressions and honors `# silent-ok: <reason>`.
3. Test layout: 0 `frontend/test_*.py` in source root, >= 210 suites under `frontend/tests/`.
4. Sandbox UID drop: `Dockerfile.science` defines `sandbox-exec` (uid 10001), `docker-compose.yml` sets
   `rpc.secret` to `0o600`, and `sandbox_runner` drops child processes to `(10001, 10001)` with `extra_groups=[]`.
"""
from __future__ import annotations

from pathlib import Path
import sys
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[2]
for _p in (str(ROOT), str(ROOT / "frontend")):
    if _p not in sys.path:
        sys.path.insert(0, _p)

from docker import sandbox_runner  # noqa: E402
from tools import lint_sciauto_arch  # noqa: E402


class R22Stage5EngineeringMetricsTests(unittest.TestCase):
    def test_01_all_decomposed_facades_and_subpackages_under_800_lines(self):
        targets = [
            ROOT / "workbench" / "hooks.py",
            ROOT / "workbench" / "tool_permissions.py",
            ROOT / "workbench" / "agent_tools.py",
            ROOT / "frontend" / "local_lab_rpc.py",
            ROOT / "workbench" / "research_mcp_server.py",
        ]
        for sub in ("workbench/hooks_pkg", "workbench/permissions_pkg", "workbench/tools_pkg", "frontend/rpc", "workbench/mcp_providers"):
            targets.extend(sorted((ROOT / sub).glob("*.py")))
        self.assertGreaterEqual(len(targets), 35)
        for p in targets:
            lc = len(p.read_text(encoding="utf-8").splitlines())
            self.assertLessEqual(lc, 800, f"{p.relative_to(ROOT).as_posix()} has {lc} lines (> 800)")

    def test_02_silent_except_ratchet_clean_and_blocks_regressions(self):
        live = lint_sciauto_arch.run_lint(ROOT, strict=True)
        self.assertTrue(live["ok"], live["violations"])

        with tempfile.TemporaryDirectory() as tmp:
            fake = Path(tmp)
            (fake / "LICENSE").write_text("MIT License\n", encoding="utf-8")
            (fake / "workbench").mkdir()
            bad_py = fake / "workbench" / "bad.py"
            bad_py.write_text("def f():\n    try:\n        1 / 0\n    except Exception:\n        pass\n", encoding="utf-8")
            rep_bad = lint_sciauto_arch.run_lint(fake, strict=True)
            self.assertIn("no_unannotated_silent_except_pass", [v["rule"] for v in rep_bad["violations"]])

            bad_py.write_text(
                "def f():\n    try:\n        1 / 0\n    except Exception:  # silent-ok: intentional unit test probe\n        pass\n",
                encoding="utf-8",
            )
            rep_ok = lint_sciauto_arch.run_lint(fake, strict=True)
            self.assertEqual([], rep_ok["violations"])

    def test_03_frontend_python_tests_migrated_into_tests_package(self):
        stray = list((ROOT / "frontend").glob("test_*.py"))
        self.assertEqual([], stray)
        migrated = list((ROOT / "frontend" / "tests").glob("test_*.py"))
        self.assertGreaterEqual(len(migrated), 210)

    def test_04_sandbox_uid_10001_drop_and_0600_secret_contract(self):
        df_sci = (ROOT / "Dockerfile.science").read_text(encoding="utf-8")
        self.assertIn("10001", df_sci)
        self.assertIn("sandbox-exec", df_sci)

        compose_raw = (ROOT / "docker-compose.yml").read_text(encoding="utf-8")
        self.assertIn("0o600", compose_raw)
        self.assertNotIn("0o644", compose_raw)
        self.assertIn("SETUID", compose_raw)
        self.assertIn("SETGID", compose_raw)

        fake_pwd = SimpleNamespace(getpwnam=lambda name: SimpleNamespace(pw_uid=10001, pw_gid=10001) if name == "sandbox-exec" else None)
        with (
            patch.object(sandbox_runner.os, "name", "posix"),
            patch.object(sandbox_runner.os, "geteuid", create=True, return_value=0),
            patch.dict(sys.modules, {"pwd": fake_pwd}),
        ):
            self.assertEqual((10001, 10001), sandbox_runner._resolve_sandbox_exec_identity())
            self.assertEqual({"user": 10001, "group": 10001, "extra_groups": []}, sandbox_runner._child_subprocess_ugid_kwargs())

    def test_05_airgapped_typeset_prefers_or_falls_back_to_xelatex_with_writable_xdg_cache(self):
        self.assertEqual("/tmp/.cache", sandbox_runner._scrubbed_env().get("XDG_CACHE_HOME"))
        with tempfile.TemporaryDirectory() as tmp:
            proj = Path(tmp).resolve() / "proj"
            proj.mkdir()
            (proj / "sample.tex").write_text("\\documentclass{article}\\begin{document}Hi\\end{document}\n", encoding="utf-8")

            calls: list[str] = []

            def fake_run(cmd, *, cwd, env, timeout_sec, input_bytes=None):
                calls.append(Path(cmd[0]).stem.lower())
                if "tectonic" in Path(cmd[0]).stem.lower():
                    return SimpleNamespace(returncode=101, stdout=b"", stderr=b"offline bundle panic")
                out = Path(cmd[cmd.index("-output-directory")+1])
                job = next(a.split("=",1)[1] for a in cmd if a.startswith("-jobname="))
                (out / (job+".pdf")).write_bytes(b"%PDF-1.5 xelatex ok\n%%EOF\n")
                return SimpleNamespace(returncode=0, stdout=b"Output written on sample.pdf", stderr=b"")

            which_map = {"tectonic": "/usr/local/bin/tectonic", "xelatex": "/usr/bin/xelatex"}
            with (
                patch.object(sandbox_runner.shutil, "which", side_effect=lambda k: which_map.get(k)),
                patch.object(sandbox_runner, "_run_child_subprocess", side_effect=fake_run),
            ):
                with patch.dict(sandbox_runner.os.environ, {"NO_PROXY": "*"}, clear=False):
                    r_airgap = sandbox_runner._run_typeset(proj, "sample.tex", "typeset_tex", 60, "typesetter")
                self.assertTrue(r_airgap["ok"])
                self.assertEqual(["xelatex"], calls)

                calls.clear()
                self.assertFalse((proj / "sample.pdf").exists())
                with patch.dict(sandbox_runner.os.environ, {"NO_PROXY": ""}, clear=False):
                    r_fallback = sandbox_runner._run_typeset(proj, "sample.tex", "typeset_tex", 60, "typesetter")
                self.assertTrue(r_fallback["ok"])
                self.assertEqual(["tectonic", "xelatex"], calls)

    def test_06_container_volume_remount_stdev_drift_heals_same_inode_but_blocks_copy(self):
        from contextlib import closing
        import sqlite3
        from workbench import project as proj_mod
        from workbench.identity import directory_key
        from workbench.project import AccessDenied, Project

        with tempfile.TemporaryDirectory() as tmp:
            pdir = Path(tmp).resolve() / "默认科研工程"
            with Project.create(pdir) as created:
                live_key = directory_key(pdir)
                _dev_hex, ino_hex = live_key.split("-", 1)
                pid = created.id

            # Simulate Docker volume remount changing block device minor `st_dev` while keeping `st_ino`
            drifted_key = f"deadbeef-{ino_hex}"
            with closing(sqlite3.connect(pdir / ".sciauto" / "project.sqlite3")) as db, db:
                db.execute("UPDATE project SET object_key=?", (drifted_key,))

            # Outside container mode, st_dev mismatch is still rejected
            with patch.dict(proj_mod.os.environ, {"SCIAUTO_CONTAINER_MODE": "0"}, clear=False):
                with self.assertRaises(AccessDenied):
                    Project.open(pdir)

            # Inside POSIX container mode, identical st_ino + verified owner opens and heals object_key
            with patch.object(proj_mod, "_is_posix_container_mode", return_value=True):
                with Project.open(pdir) as reopened:
                    self.assertEqual(pid, reopened.id)
                with closing(sqlite3.connect(pdir / ".sciauto" / "project.sqlite3")) as db:
                    healed = db.execute("SELECT object_key FROM project").fetchone()[0]
                self.assertEqual(live_key, healed)

                # Different inode (e.g. copied directory) is still strictly rejected even in container mode
                with closing(sqlite3.connect(pdir / ".sciauto" / "project.sqlite3")) as db, db:
                    db.execute("UPDATE project SET object_key=?", ("deadbeef-0",))
                with self.assertRaises(AccessDenied):
                    Project.open(pdir)


if __name__ == "__main__":
    unittest.main()
