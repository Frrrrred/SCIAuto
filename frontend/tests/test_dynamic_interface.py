"""Dynamic remediation Python TDD suite for Stage 5 `interface` (Issues 05, 16, 17, 18)."""
from __future__ import annotations
import pathlib as _sciauto_pathlib, sys as _sciauto_sys
_SCIAUTO_REPO_ROOT = _sciauto_pathlib.Path(__file__).resolve().parents[2]
if str(_SCIAUTO_REPO_ROOT) not in _sciauto_sys.path:
    _sciauto_sys.path.insert(0, str(_SCIAUTO_REPO_ROOT))
from frontend.tests._paths import FRONTEND_DIR as _FE_PATH, REPO_ROOT as _REPO_PATH  # noqa: E402

from contextlib import closing, contextmanager
import json
from pathlib import Path
import sqlite3
import sys
import tempfile
from threading import Thread
from types import SimpleNamespace
import unittest
from unittest.mock import patch
from urllib import error as urlerror
from urllib import request as urlrequest
from uuid import uuid4

ROOT = _REPO_PATH
for _p in (str(ROOT), str(ROOT / "frontend")):
    if _p not in sys.path:
        sys.path.insert(0, _p)

from local_backend import Library
import local_goal_store
import local_goals
import local_host_desktop
import local_server
from workbench import models, parallel_subagents
from workbench.project import Busy


def _fake_endpoint():
    return SimpleNamespace(image="sciauto-test", digest="sha256:" + ("0" * 64), port=0)


def _fake_catalogue(*model_ids: str):
    published = tuple(models.PublishedModel(mid, mid.split("--")[-1]) for mid in model_ids)
    return models.Catalogue(_fake_endpoint(), (1, 1), published)


@contextmanager
def _ephemeral_http_instance(shared_root: Path, static_dir: Path, catalogue: models.Catalogue):
    lib = Library(shared_root, [], endpoint=_fake_endpoint())
    with patch.object(lib.manager, "catalogue", return_value=catalogue):
        srv, _url = local_server.server_for(static_dir, lib, port=0)
        port = srv.server_port
        auth = srv.authorization.decode("ascii")
        worker = Thread(target=srv.serve_forever, kwargs={"poll_interval": 0.02}, daemon=True)
        worker.start()

        def call_local(route: str, payload: dict | None = None) -> tuple[int, dict]:
            body = json.dumps(payload or {}).encode("utf-8")
            req = urlrequest.Request(
                f"http://127.0.0.1:{port}/local/{route}",
                data=body,
                method="POST",
                headers={
                    "Host": f"127.0.0.1:{port}",
                    "Origin": f"http://127.0.0.1:{port}",
                    "Authorization": auth,
                    "Content-Type": "application/json",
                },
            )
            try:
                with urlrequest.urlopen(req, timeout=8) as resp:
                    return resp.status, json.loads(resp.read().decode("utf-8"))
            except urlerror.HTTPError as err:
                with err:
                    return err.code, json.loads(err.read().decode("utf-8"))

        try:
            yield lib, port, call_local
        finally:
            srv.shutdown()
            srv.server_close()
            worker.join(timeout=5)


class DynamicInterfaceBackendTests(unittest.TestCase):
    def test_05_goal_reviewer_policy_inherit_auto_off_model_dedup_and_dispatch(self):
        tmp = Path(self.enterContext(tempfile.TemporaryDirectory(ignore_cleanup_errors=True)))
        lib = Library(tmp / "home", [], endpoint=_fake_endpoint())
        cat = _fake_catalogue("codex-oauth--gpt-5.4", "agy-claude--claude-opus-4-6", "agy-claude--claude-sonnet-4-6")
        with patch.object(lib.manager, "catalogue", return_value=cat):
            proj = lib.create("评审策略一致性")
            pid = proj["id"]
            cid = lib.new_chat(pid)["id"]
            ver = lib.models(pid, cid)["version"]
            lib.choose(pid, cid, ver, "codex-oauth--gpt-5.4")
            (Path(proj["workdir"]) / "note.md").write_text("# Synthetic study\n", encoding="utf-8")

            # Seed an old saved session reviewer choice in chat_review_choice (`agy-claude--claude-sonnet-4-6`)
            db_file = Path(proj["workdir"]) / ".sciauto" / "project.sqlite3"
            with closing(sqlite3.connect(db_file)) as db, db:
                db.execute("CREATE TABLE IF NOT EXISTS chat_review_choice(chat TEXT PRIMARY KEY, policy TEXT)")
                db.execute(
                    "INSERT OR REPLACE INTO chat_review_choice VALUES (?, ?)",
                    (cid, json.dumps({"mode": "model", "model": "agy-claude--claude-sonnet-4-6"})),
                )

            def _create_only(intent_hex: str, reviewer_arg):
                ident, _ = local_goals.local_models.submission(cid, intent_hex, "codex-oauth--gpt-5.4", "验证假设")
                with lib.selected(pid) as scope:
                    local_goals.create(
                        lib,
                        scope,
                        cid,
                        ident,
                        "验证假设",
                        [{"researchPath": "note.md"}, {"researchAction": "idea", "design": {}}],
                        "codex-oauth--gpt-5.4",
                        ver,
                        reviewer=reviewer_arg,
                    )
                    project, lease, _ = scope
                    with project.transaction(write=True) as db:
                        saved = next(r for r in local_goal_store.rows(db, cid, lease) if r["id"] == ident)
                        # Mark complete so subsequent scenario in same chat can test next policy cleanly
                        saved["status"] = "complete"
                        local_goal_store.save(db, saved)
                        return saved

            # 1) Inherit (reviewer=None) -> inherits saved session model `claude-sonnet-4-6`
            g_inherit = _create_only("1" * 32, None)
            self.assertEqual(
                g_inherit["reviewerPolicy"],
                {"mode": "model", "model": "agy-claude--claude-sonnet-4-6"},
            )
            # Replaying same intent with different explicit reviewer must raise Busy
            with lib.selected(pid) as scope, self.assertRaises(Busy):
                ident_same, _ = local_goals.local_models.submission(
                    cid, "1" * 32, "codex-oauth--gpt-5.4", "验证假设"
                )
                local_goals.create(
                    lib,
                    scope,
                    cid,
                    ident_same,
                    "验证假设",
                    [{"researchPath": "note.md"}, {"researchAction": "idea", "design": {}}],
                    "codex-oauth--gpt-5.4",
                    ver,
                    reviewer={"mode": "off"},
                )

            # 2) Explicit off -> stores {"mode": "off"} and skips optional reviewer dispatch
            g_off = _create_only("2" * 32, {"mode": "off"})
            self.assertEqual(g_off["reviewerPolicy"], {"mode": "off"})
            ctx_off = local_goals.agent_tools.ToolContext(
                project_path=Path(proj["workdir"]),
                chat_id=cid,
                job_id=g_off["id"],
                model_id="codex-oauth--gpt-5.4",
                catalogue=cat,
                reviewer_policy=g_off["reviewerPolicy"],
                request_fn=lambda _b: ("end_turn", [{"type": "text", "text": "ok"}]),
            )
            _, skipped_res = parallel_subagents.run_single_subagent(
                ctx_off,
                {"role": "research-methods", "objective": "Review study design", "admission_reason": "independent_review"},
            )
            self.assertEqual(skipped_res["status"], "skipped")

            # 3) Explicit auto -> overrides prior `off` rather than reusing last choice!
            g_auto = _create_only("3" * 32, {"mode": "auto"})
            self.assertEqual(g_auto["reviewerPolicy"], {"mode": "auto"})

            # 4) Explicit specific model -> dispatches to that exact model, and subsequent inherit sees it
            g_model = _create_only("4" * 32, {"mode": "model", "model": "agy-claude--claude-opus-4-6"})
            self.assertEqual(
                g_model["reviewerPolicy"],
                {"mode": "model", "model": "agy-claude--claude-opus-4-6"},
            )
            dispatched_models: list[str] = []

            def _capture_req(body: dict):
                dispatched_models.append(body.get("model", ""))
                return ("end_turn", [{"type": "text", "text": '{"verdict":"pass","findings":[]}'}])

            ctx_model = local_goals.agent_tools.ToolContext(
                project_path=Path(proj["workdir"]),
                chat_id=cid,
                job_id=g_model["id"],
                model_id="codex-oauth--gpt-5.4",
                catalogue=cat,
                reviewer_policy=g_model["reviewerPolicy"],
                request_fn=_capture_req,
            )
            _, ran_res = parallel_subagents.run_single_subagent(
                ctx_model,
                {"role": "research-methods", "objective": "Review study design", "admission_reason": "independent_review"},
            )
            self.assertTrue(ran_res["ok"])
            self.assertEqual(ran_res["model"], "agy-claude--claude-opus-4-6")
            self.assertIn("agy-claude--claude-opus-4-6", dispatched_models)

            g_inherit_after = _create_only("5" * 32, None)
            self.assertEqual(
                g_inherit_after["reviewerPolicy"],
                {"mode": "model", "model": "agy-claude--claude-opus-4-6"},
            )

    def test_16_permission_preset_tracks_inherit_preset_custom_and_restore(self):
        tmp = Path(self.enterContext(tempfile.TemporaryDirectory(ignore_cleanup_errors=True)))
        lib = Library(tmp / "home", [])
        proj = lib.create("权限预设核验")
        pid = proj["id"]
        cid = lib.new_chat(pid)["id"]

        # 1) Initial inherited state -> preset must be "inherit" (NOT "auto_edit")
        conv0 = lib.conversation(pid, cid)
        perms0 = conv0["toolPermissions"]
        self.assertEqual(perms0["preset"], "inherit")

        # 2) Apply "ask" preset -> preset is "ask", terminal is "ask"
        perms_ask = lib.lab_resources(
            pid,
            "r16-permission-preset",
            {"chat": cid, "preset": "ask", "expected": perms0["policyVersion"]},
        )
        self.assertEqual(perms_ask["preset"], "ask")
        self.assertEqual(perms_ask["policies"]["terminal"]["mode"], "ask")
        for invalid in (None, "", False, "unknown"):
            with self.subTest(preset=invalid), self.assertRaises(ValueError):
                lib.lab_resources(pid, "r16-permission-preset",
                                  {"chat": cid, "preset": invalid, "expected": perms_ask["policyVersion"]})
        self.assertEqual(lib.conversation(pid, cid)["toolPermissions"], perms_ask)

        # 3) Override terminal -> "allow" -> preset must become "custom" (NOT claim "ask"!)
        term_rev = perms_ask["policies"]["terminal"]["revision"]
        perms_custom = lib.tool_policy(pid, cid, "terminal", "allow", term_rev)
        self.assertEqual(perms_custom["policies"]["terminal"]["mode"], "allow")
        self.assertEqual(perms_custom["preset"], "custom")

        # 4) Restore "ask" preset -> terminal returns to "ask" and preset returns to "ask"
        perms_restored = lib.lab_resources(
            pid,
            "r16-permission-preset",
            {"chat": cid, "preset": "ask", "expected": perms_custom["policyVersion"]},
        )
        self.assertEqual(perms_restored["policies"]["terminal"]["mode"], "ask")
        self.assertEqual(perms_restored["preset"], "ask")

    def test_17_goal_snapshot_exposes_blocking_and_actions_for_all_five_states(self):
        tmp = Path(self.enterContext(tempfile.TemporaryDirectory(ignore_cleanup_errors=True)))
        lib = Library(tmp / "home", [], endpoint=_fake_endpoint())
        cat = _fake_catalogue("codex-oauth--gpt-5.4")
        with patch.object(lib.manager, "catalogue", return_value=cat):
            proj = lib.create("目标状态门禁")
            pid = proj["id"]
            cid = lib.new_chat(pid)["id"]
            ver = lib.models(pid, cid)["version"]
            lib.choose(pid, cid, ver, "codex-oauth--gpt-5.4")

            for raw_status, dead_owner, has_inflight, expected_pub, should_block in [
                ("ready", False, False, "ready", True),
                ("running", False, False, "running", True),
                ("running", True, False, "resume", True),
                ("running", True, True, "unknown", True),
                ("complete", False, False, "complete", False),
            ]:
                with self.subTest(expected_pub=expected_pub):
                    with lib.selected(pid) as (project, lease, _):
                        with project.transaction(write=True) as db:
                            db.execute(local_goal_store.TABLE)
                            db.execute("DELETE FROM research_goals WHERE chat=?", (cid,))
                            st = local_goal_store.make(
                                "g-" + expected_pub,
                                "旧研究-" + expected_pub,
                                {"workflow": "agent", "maxRequests": 8},
                                [],
                                "codex-oauth--gpt-5.4",
                                "gpt-5.4",
                            )
                            st["status"] = raw_status
                            if dead_owner:
                                st["owner"] = [99999999, "1999-01-01T00:00:00Z"]
                            if has_inflight:
                                st["inflight"] = True
                            db.execute(
                                "INSERT INTO research_goals VALUES (?,?,?,?,?)",
                                (st["id"], cid, lease.sid, lease.generation, local_goal_store.dump(st)),
                            )
                    with patch("local_goal_store.definitely_exited", return_value=dead_owner):
                        conv = lib.conversation(pid, cid)
                        pub = conv["goals"][0]
                        self.assertEqual(pub["status"], expected_pub)
                        self.assertEqual(pub["blockingNewGoal"], should_block)
                        if should_block:
                            with self.assertRaises(Busy):
                                local_goals.start(
                                    lib,
                                    pid,
                                    cid,
                                    ver,
                                    "codex-oauth--gpt-5.4",
                                    uuid4().hex,
                                    "尝试启动冲突新研究",
                                    [],
                                )
                        else:
                            with lib.selected(pid) as scope:
                                new_ident = uuid4().hex
                                local_goals.create(
                                    lib,
                                    scope,
                                    cid,
                                    new_ident,
                                    "完成后允许启动新研究",
                                    [],
                                    "codex-oauth--gpt-5.4",
                                    ver,
                                )

    def test_18_two_sequential_http_instances_persist_auto_handoff_across_sessions_conflicts_and_principals(self):
        tmp = Path(self.enterContext(tempfile.TemporaryDirectory(ignore_cleanup_errors=True)))
        shared_root = tmp / "isolated_home"
        static_dir = tmp / "static"
        static_dir.mkdir(parents=True, exist_ok=True)
        (static_dir / "index.html").write_text("<!doctype html><title>SCIAuto Test</title>", encoding="utf-8")
        cat = _fake_catalogue("codex-oauth--gpt-5.4")

        # Instance 1: real ThreadingHTTPServer over loopback 127.0.0.1:0
        with _ephemeral_http_instance(shared_root, static_dir, cat) as (lib1, _port1, http1):
            code, proj = http1("create", {"name": "重启持久化工程"})
            self.assertEqual(code, 200)
            pid = proj["id"]
            _, chat1 = http1("new-chat", {"project": pid})
            _, chat2 = http1("new-chat", {"project": pid})
            c1, c2 = chat1["id"], chat2["id"]

            code, prefs0 = http1("preferences", {})
            self.assertEqual(code, 200)
            self.assertFalse(prefs0["autoHandoff"])
            _, conv0 = http1("conversation", {"project": pid, "chat": c1})
            self.assertTrue(conv0["autoHandoffEnabled"])
            self.assertEqual(conv0["handoffPolicy"]["source"], "new_project")

            code, saved = http1(
                "set-preference",
                {"name": "autoHandoff", "value": True, "version": prefs0["version"]},
            )
            self.assertEqual(code, 200)
            self.assertTrue(saved["autoHandoff"])
            self.assertIsNotNone(saved["version"])

            # Cross-session visibility inside Instance 1
            self.assertTrue(http1("conversation", {"project": pid, "chat": c1})[1]["autoHandoffEnabled"])
            self.assertTrue(http1("conversation", {"project": pid, "chat": c2})[1]["autoHandoffEnabled"])

            # Stale version conflict returns HTTP 409 and preserves backend truth
            conflict_code, _ = http1(
                "set-preference",
                {"name": "autoHandoff", "value": False, "version": prefs0["version"]},
            )
            self.assertEqual(conflict_code, 409)
            self.assertTrue(http1("preferences", {})[1]["autoHandoff"])

            # Cross-principal isolation check: another SID does NOT read this principal's autoHandoff
            other_sid = "S-1-5-21-222222222-333333333-444444444-1002"
            self.assertFalse(local_host_desktop.auto_handoff_enabled(lib1, sid=other_sid))

            # Even if an unowned `.personal-<sha256(other_sid)>` DB exists with mismatched owner, it is rejected
            spoof_hash = local_host_desktop.hashlib.sha256(other_sid.encode("ascii")).hexdigest()
            spoof_dir = shared_root / (".personal-" + spoof_hash) / ".sciauto"
            spoof_dir.mkdir(parents=True, exist_ok=True)
            with closing(sqlite3.connect(spoof_dir / "project.sqlite3")) as sdb, sdb:
                sdb.execute("CREATE TABLE project(id TEXT, object_key TEXT, owner TEXT)")
                sdb.execute("INSERT INTO project VALUES ('spoof', 'k', 'S-1-5-21-999-999-999-500')")
                sdb.execute(
                    "CREATE TABLE desktop_preferences(id INTEGER PRIMARY KEY, locale TEXT, sound TEXT, notifications INTEGER, version TEXT, auto_handoff INTEGER)"
                )
                sdb.execute("INSERT INTO desktop_preferences VALUES (1, NULL, 'marimba', 0, 'v1', 1)")
            self.assertFalse(local_host_desktop.auto_handoff_enabled(lib1, sid=other_sid))

        # Instance 2: sequential fresh HTTP server instance on the exact same isolated directory
        with _ephemeral_http_instance(shared_root, static_dir, cat) as (_lib2, _port2, http2):
            code2, prefs_after_restart = http2("preferences", {})
            self.assertEqual(code2, 200)
            self.assertTrue(prefs_after_restart["autoHandoff"])
            self.assertEqual(prefs_after_restart["version"], saved["version"])
            self.assertTrue(http2("conversation", {"project": pid, "chat": c1})[1]["autoHandoffEnabled"])
            self.assertTrue(http2("conversation", {"project": pid, "chat": c2})[1]["autoHandoffEnabled"])

            # Also test legacy `r16-handoff` `set-auto` bridge updates persistent desktop_preferences
            code_bridge, bridge_res = http2(
                "lab-resources",
                {"project": pid, "op": "r16-handoff", "args": {"action": "set-auto", "chat": c1, "enabled": False}},
            )
            self.assertEqual(code_bridge, 200)
            self.assertFalse(bridge_res["autoHandoffEnabled"])
            self.assertFalse(http2("preferences", {})[1]["autoHandoff"])
            self.assertFalse(http2("conversation", {"project": pid, "chat": c2})[1]["autoHandoffEnabled"])


if __name__ == "__main__":
    unittest.main()
