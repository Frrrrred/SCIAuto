"""Stage 6 (`accept`) cross-module end-to-end integration regression suite covering all 5 chains in `06-accept.md`."""
from __future__ import annotations
import pathlib as _sciauto_pathlib, sys as _sciauto_sys
_SCIAUTO_REPO_ROOT = _sciauto_pathlib.Path(__file__).resolve().parents[2]
if str(_SCIAUTO_REPO_ROOT) not in _sciauto_sys.path:
    _sciauto_sys.path.insert(0, str(_SCIAUTO_REPO_ROOT))
from frontend.tests._paths import FRONTEND_DIR as _FE_PATH, REPO_ROOT as _REPO_PATH  # noqa: E402

import base64
from contextlib import closing
import functools
import hashlib
import io
import json
import os
from pathlib import Path
import sqlite3
import sys
import tempfile
from threading import Thread
import time
from types import SimpleNamespace
import unittest
from unittest.mock import patch
from urllib import request as urlrequest

ROOT = _REPO_PATH
for _p in (str(ROOT), str(ROOT / "frontend")):
    if _p not in sys.path:
        sys.path.insert(0, _p)

from local_backend import Library
import local_goal_store
import local_goals
import local_scan_index
import local_server
from sciauto.catalog import parse_catalog
from workbench import host_pair, model_catalog, models, parallel_subagents, research_engine, research_turn, scan_driver, telemetry, turns
from workbench.jobs import Jobs


def _endpoint():
    return SimpleNamespace(image="sciauto-test", digest="sha256:" + ("0" * 64), port=0)


def _catalogue(*model_ids: str):
    return models.Catalogue(
        _endpoint(),
        (1, 1),
        tuple(models.PublishedModel(mid, mid.split("--")[-1]) for mid in model_ids),
    )


class DynamicCrossModuleIntegrationTests(unittest.TestCase):
    def test_chain_1_attachment_replacement_to_compaction_output(self):
        """附件换版 → 压缩输出：更换同路径附件使旧数值标记复核并退出 verifiedKeyNumbers，无关附件不影响。"""
        tmp = Path(self.enterContext(tempfile.TemporaryDirectory(ignore_cleanup_errors=True)))
        lib = Library(tmp / "home", [], endpoint=_endpoint())
        cat = _catalogue("codex-oauth--gpt-5.4")
        with patch.object(lib.manager, "catalogue", return_value=cat):
            proj = lib.create("附件换版与压缩")
            pid = proj["id"]
            cid = lib.new_chat(pid)["id"]
            ver = lib.models(pid, cid)["version"]
            lib.choose(pid, cid, ver, "codex-oauth--gpt-5.4")
            opts = {"effort": "low", "mode": "research"}
            lib.set_options(pid, cid, ver, "codex-oauth--gpt-5.4", opts)
            init_ver = lib.conversation(pid, cid)["toolPermissions"]["policyVersion"]
            lib.lab_resources(
                pid,
                "r16-permission-preset",
                {"chat": cid, "preset": "sandbox_auto", "expected": init_ver},
            )

            csv_v1 = "sample,signal\r\ns1,2\r\ns2,4\r\ns3,6\r\n"
            staged_v1 = lib.stage_attachment(pid, "alpha.csv", base64.b64encode(csv_v1.encode("utf-8")).decode("ascii"))["attachment"]
            def _provider_v1(body):
                last = body["messages"][-1]["content"]
                if isinstance(last, str):
                    return (
                        "tool_use",
                        [
                            {
                                "type": "tool_use",
                                "id": "act1",
                                "name": "sciauto_activate_toolpack",
                                "input": {"pack": "compute"},
                            }
                        ],
                    )
                if last[0]["tool_use_id"] == "act1":
                    return (
                        "tool_use",
                        [
                            {
                                "type": "tool_use",
                                "id": "py1",
                                "name": "sciauto_run_python",
                                "input": {"code": "print('mean=4')"},
                            }
                        ],
                    )
                return ("end_turn", [{"type": "text", "text": "mean=4"}])

            def _run_req_v1(task, _stack):
                body = turns.configure(
                    {"messages": [{"role": "user", "content": task.prompt}]},
                    opts,
                    [staged_v1],
                )
                return research_turn.run(task, body, _provider_v1, lambda: None)

            with patch.object(Jobs, "_request", autospec=True, side_effect=lambda _jobs, task, stack: _run_req_v1(task, stack)):
                res_turn1 = lib.send_turn(
                    pid,
                    cid,
                    ver,
                    "codex-oauth--gpt-5.4",
                    "1" * 32,
                    "统计第一版",
                    opts,
                    [staged_v1],
                )
                self.assertEqual(res_turn1["status"], "done", res_turn1)

            # Add unrelated attachment + padding turns so compaction saves space
            filler = "实验过程记录：" + ("稳定基线复核无异常。" * 180)
            staged_other = lib.stage_attachment(pid, "notes.dcm", base64.b64encode(b"UNRELATED_V1").decode("ascii"))["attachment"]
            with patch.object(Jobs, "_request", return_value=("end_turn", [{"type": "text", "text": filler}])):
                lib.send_turn(
                    pid,
                    cid,
                    ver,
                    "codex-oauth--gpt-5.4",
                    "2" * 32,
                    "补充无关材料",
                    opts,
                    [staged_other],
                )
                lib.send_turn(pid, cid, ver, "codex-oauth--gpt-5.4", "3" * 32, "整理阶段记录", opts, [])

            comp1 = lib.compact_chat(pid, cid)
            kn1 = [k for k in comp1["scientificState"]["keyNumbers"] if k.get("metric") == "mean"]
            self.assertTrue(kn1, "Expected mean metric in compacted scientificState")
            self.assertFalse(kn1[0].get("needsSourceReview", False))
            self.assertTrue(any("4" in v for v in comp1["diffReport"]["kept"]["verifiedKeyNumbers"]))

            # Now replace alpha.csv with v2 in a subsequent turn and re-compact
            csv_v2 = "sample,signal\r\ns1,20\r\ns2,40\r\ns3,60\r\n"
            staged_v2 = lib.stage_attachment(pid, "alpha.csv", base64.b64encode(csv_v2.encode("utf-8")).decode("ascii"))["attachment"]
            with patch.object(Jobs, "_request", return_value=("end_turn", [{"type": "text", "text": filler}])):
                lib.send_turn(
                    pid,
                    cid,
                    ver,
                    "codex-oauth--gpt-5.4",
                    "4" * 32,
                    "上传换版数据但尚未重算",
                    opts,
                    [staged_v2],
                )
            comp2 = Library(tmp / "home", [], endpoint=_endpoint()).compact_chat(pid, cid)
            kn2 = [k for k in comp2["scientificState"]["keyNumbers"] if k.get("metric") == "mean"]
            self.assertTrue(kn2[0].get("needsSourceReview", False), "Old mean=4 must require source review after alpha.csv changed")
            self.assertFalse(any("mean=4" in v for v in comp2["diffReport"]["kept"]["verifiedKeyNumbers"]))

    def test_chain_2_sidebar_to_saved_policy_to_dispatch_decision(self):
        """科研侧栏 → 策略保存 → 派单决定：显式模型、继承、显式关闭与显式自动完整闭环。"""
        tmp = Path(self.enterContext(tempfile.TemporaryDirectory(ignore_cleanup_errors=True)))
        lib = Library(tmp / "home", [], endpoint=_endpoint())
        cat = _catalogue("codex-oauth--gpt-5.4", "agy-claude--claude-opus-4-6")
        with patch.object(lib.manager, "catalogue", return_value=cat):
            proj = lib.create("侧栏派单闭环")
            pid = proj["id"]
            cid = lib.new_chat(pid)["id"]
            ver = lib.models(pid, cid)["version"]
            lib.choose(pid, cid, ver, "codex-oauth--gpt-5.4")
            (Path(proj["workdir"]) / "study.md").write_text("# Hypothesis\n", encoding="utf-8")

            def _submit_sidebar_goal(intent_seed: str, reviewer):
                ident, _ = local_goals.local_models.submission(cid, intent_seed * 32, "codex-oauth--gpt-5.4", "侧栏研究")
                with lib.selected(pid) as scope:
                    local_goals.create(
                        lib,
                        scope,
                        cid,
                        ident,
                        "侧栏研究",
                        [{"researchPath": "study.md"}, {"researchAction": "review"}],
                        "codex-oauth--gpt-5.4",
                        ver,
                        reviewer=reviewer,
                    )
                    project, lease, _ = scope
                    with project.transaction(write=True) as db:
                        row = next(r for r in local_goal_store.rows(db, cid, lease) if r["id"] == ident)
                        row["status"] = "complete"
                        local_goal_store.save(db, row)
                        return row

            g1 = _submit_sidebar_goal("a", {"mode": "model", "model": "agy-claude--claude-opus-4-6"})
            # Fresh readback session confirms saved session reviewerPolicy
            fresh_conv = Library(tmp / "home", [], endpoint=_endpoint()).conversation(pid, cid)
            self.assertEqual(fresh_conv["reviewerPolicy"], {"mode": "model", "model": "agy-claude--claude-opus-4-6"})

            # Inherited sidebar submission picks up saved policy and dispatches to claude-opus-4-6
            g2 = _submit_sidebar_goal("b", None)
            self.assertEqual(g2["reviewerPolicy"], g1["reviewerPolicy"])
            seen: list[str] = []
            ctx = local_goals.agent_tools.ToolContext(
                project_path=Path(proj["workdir"]),
                chat_id=cid,
                job_id=g2["id"],
                model_id="codex-oauth--gpt-5.4",
                catalogue=cat,
                reviewer_policy=g2["reviewerPolicy"],
                request_fn=lambda body: (seen.append(body["model"]) or "end_turn", [{"type": "text", "text": "review ok"}]),
            )
            _, res = parallel_subagents.run_single_subagent(
                ctx,
                {"role": "research-methods", "objective": "Check design", "admission_reason": "independent_review"},
            )
            self.assertTrue(res["ok"])
            self.assertEqual(seen, ["agy-claude--claude-opus-4-6"])

            # Switching sidebar to explicit off overrides saved model and skips optional reviewer dispatch
            g3 = _submit_sidebar_goal("c", {"mode": "off"})
            self.assertEqual(g3["reviewerPolicy"], {"mode": "off"})
            ctx_off = local_goals.agent_tools.ToolContext(
                project_path=Path(proj["workdir"]),
                chat_id=cid,
                job_id=g3["id"],
                model_id="codex-oauth--gpt-5.4",
                catalogue=cat,
                reviewer_policy=g3["reviewerPolicy"],
                request_fn=lambda _b: ("end_turn", [{"type": "text", "text": "unused"}]),
            )
            _, res_off = parallel_subagents.run_single_subagent(
                ctx_off,
                {"role": "research-methods", "objective": "Check design", "admission_reason": "independent_review"},
            )
            self.assertEqual(res_off["status"], "skipped")

    def test_chain_3_catalog_to_pairing_to_send_to_usage_display(self):
        """目录 → 配对 → 发送 → 用量显示：BOM 路由、千万级窗口、配对去重记账与实验室配额面板读回。"""
        telemetry.reset_all()
        self.addCleanup(telemetry.reset_all)
        tmp = Path(self.enterContext(tempfile.TemporaryDirectory(ignore_cleanup_errors=True)))
        lib = Library(tmp / "home", [], endpoint=_endpoint())
        proj = lib.create("配对与用量读回")
        pid = proj["id"]
        p_root = Path(proj["workdir"])
        (p_root / ".sciauto" / "routing.json").write_bytes(
            json.dumps({"phases": {"analysis": {"prefer": ["agy-claude--claude-opus-4-6"]}}}).encode("utf-8-sig")
        )
        self.assertEqual(
            model_catalog.load_project_routing_policy(p_root)["analysis"]["prefer"],
            ("agy-claude--claude-opus-4-6",),
        )

        raw_cat = parse_catalog(
            json.dumps(
                {
                    "data": [
                        {
                            "type": "model",
                            "id": "claude-opus-4-6",
                            "display_name": "Claude Opus 4.6",
                            "description": "10,000,000 tokens",
                        }
                    ]
                }
            ).encode("utf-8")
        )
        paired_rows = host_pair._rows(raw_cat, {"claude-opus-4-6"})
        reparsed = parse_catalog(json.dumps({"data": paired_rows}).encode("utf-8"))
        self.assertEqual(reparsed[0].window_label, "10000000")

        pair = object.__new__(host_pair.HostPair)
        pair.pin = "c" * 64
        pair.expires = int(time.time()) + 120
        pair.catalog = lambda: [{"id": "agy-claude--claude-opus-4-6"}]
        frames = models.build_agy_sse_frames("claude-opus-4-6", "paired-ok", input_tokens=50000, output_tokens=120)

        for round_id in ("9" * 32, "9" * 32):  # replay of identical round must deduplicate
            reply = io.BytesIO(b"".join(frames))
            reply.headers = {"X-SCIAuto-Round": round_id}
            with patch.object(pair, "_response", return_value=reply):
                pair.messages({"model": "agy-claude--claude-opus-4-6"}, SimpleNamespace(sendall=lambda _b: None))

        quota_catalog = lib.lab_resources(pid, "r15-bootstrap", {})["quotaCatalog"]
        pools = (quota_catalog.get("quotaLedger") or quota_catalog)["pools"]
        self.assertEqual((pools["agy_claude"]["rounds"], pools["agy_claude"]["usedTokens"]), (1, 50120))

    def test_chain_4_config_to_execution_to_scan_cache_hit_and_invalidation(self):
        """配置 → 实际执行 → 索引命中：OCR 索引跨会话命中缓存，tessdata 摘要变化触发失效与归档重建。"""
        tmp = Path(self.enterContext(tempfile.TemporaryDirectory(ignore_cleanup_errors=True)))
        lib = Library(tmp / "home", [], endpoint=_endpoint())
        proj = lib.create("配置与扫描索引")
        pid = proj["id"]
        cid = lib.new_chat(pid)["id"]
        pdf_path = Path(proj["workdir"]) / "scan.pdf"
        pdf_bytes = b"%PDF-1.4\n1 0 obj<<>>endobj\ntrailer<<>>\n%%EOF\n"
        pdf_path.write_bytes(pdf_bytes)

        tools_v1 = {
            "tesseract": "tesseract 5.4.0",
            "pdftoppm": "pdftoppm 24.08.0",
            "pillow": "11.0.0",
            "tessdata": {"eng": "1" * 64, "chi_sim": "2" * 64},
        }

        def _make_ocr_payload(tools_dict: dict) -> dict:
            base = {
                "engine": tools_dict["tesseract"],
                "poppler": tools_dict["pdftoppm"],
                "pillow": tools_dict["pillow"],
                "language": scan_driver.LANGUAGE,
                "languageModels": dict(tools_dict["tessdata"]),
                "psm": scan_driver.PSM,
                "threshold": scan_driver.REVIEW_BELOW,
                "rasterLimit": scan_driver.MAX_EDGE,
                "runtime": {
                    "backend": "host",
                    "python": sys.executable,
                    "driverSha256": research_engine.driver_digest("scan_driver.py"),
                },
                "pages": [
                    {
                        "page": 1,
                        "text": "Lattice constant a = 5.431 A",
                        "width": 100,
                        "height": 100,
                        "preview": "89504e470d0a1a0a",
                        "review": False,
                        "words": [{"text": "5.431", "start": 21, "end": 26, "box": [0.1, 0.1, 0.3, 0.2], "confidence": 96.0}],
                    }
                ],
            }
            base["recipe"] = research_engine.compute_scan_recipe(base)
            return base

        def _active_for(tools_dict: dict) -> dict:
            sample = _make_ocr_payload(tools_dict)
            return {"backend": "host", "expectedRecipe": sample["recipe"]}

        ocr_calls_v1 = 0

        @functools.wraps(research_engine.run)
        def _fake_run_v1(method: str, args: dict):
            nonlocal ocr_calls_v1
            if method == "pages":
                return {"pages": [""], "title": "Scan", "author": ""}
            if method == "ocr":
                ocr_calls_v1 += 1
                return _make_ocr_payload(tools_v1)
            raise AssertionError(f"Unexpected method {method}")

        with (
            patch.object(research_engine, "probe_active_ocr_identity", return_value=_active_for(tools_v1)),
            patch("local_research.engine", _fake_run_v1),
        ):
            item1 = lib.members(pid, "")["items"][0]
            res1 = lib.index_paper(pid, cid, item1)
            self.assertEqual(res1["pages"], 1)
            self.assertEqual(ocr_calls_v1, 1)

            # Fresh Library readback hits cached scan index without needing rebuild
            lib_fresh = Library(tmp / "home", [], endpoint=_endpoint())
            desk = lib_fresh.research_desk(pid, cid, "tex")
            scan_row = desk["scans"][0]
            self.assertFalse(scan_row.get("needsRebuild", False))
            item_fresh = lib_fresh.members(pid, "")["items"][0]
            lib_fresh.index_paper(pid, cid, item_fresh)
            self.assertEqual(ocr_calls_v1, 1, "Unchanged OCR environment must hit cache without re-running OCR")

        # Upgrade chi_sim traineddata digest -> must invalidate cache (`needsRebuild=True`) and archive old index on rebuild
        tools_v2 = {**tools_v1, "tessdata": {"eng": "1" * 64, "chi_sim": "b" * 64}}
        ocr_calls_v2 = 0

        @functools.wraps(research_engine.run)
        def _fake_run_v2(method: str, args: dict):
            nonlocal ocr_calls_v2
            if method == "pages":
                return {"pages": [""], "title": "Scan", "author": ""}
            if method == "ocr":
                ocr_calls_v2 += 1
                return _make_ocr_payload(tools_v2)
            raise AssertionError(f"Unexpected method {method}")

        with (
            patch.object(research_engine, "probe_active_ocr_identity", return_value=_active_for(tools_v2)),
            patch("local_research.engine", _fake_run_v2),
        ):
            lib_stale = Library(tmp / "home", [], endpoint=_endpoint())
            desk_stale = lib_stale.research_desk(pid, cid, "tex")
            self.assertTrue(desk_stale["scans"][0]["needsRebuild"])
            lib_rebuild = Library(tmp / "home", [], endpoint=_endpoint())
            item_rebuild = lib_rebuild.members(pid, "")["items"][0]
            rebuilt = lib_rebuild.index_paper(pid, cid, item_rebuild)
            self.assertEqual(rebuilt["pages"], 1)
            self.assertEqual(ocr_calls_v2, 1)

            db_file = Path(proj["workdir"]) / ".sciauto" / "project.sqlite3"
            with closing(sqlite3.connect(db_file)) as db:
                archived = db.execute("SELECT COUNT(*) FROM research_scan_archive").fetchone()[0]
            self.assertGreaterEqual(archived, 1)

    def test_chain_5_two_sequential_instances_settings_and_permission_actions(self):
        """两次独立实例 → 设置与动作：重启后跨会话读回桌面设置与自定义权限策略。"""
        tmp = Path(self.enterContext(tempfile.TemporaryDirectory(ignore_cleanup_errors=True)))
        shared_root = tmp / "shared_home"
        static_dir = tmp / "static"
        static_dir.mkdir(parents=True, exist_ok=True)
        (static_dir / "index.html").write_text("<!doctype html><title>SCIAuto</title>", encoding="utf-8")
        cat = _catalogue("codex-oauth--gpt-5.4")

        def _post(port: int, auth: str, route: str, payload: dict) -> dict:
            req = urlrequest.Request(
                f"http://127.0.0.1:{port}/local/{route}",
                data=json.dumps(payload).encode("utf-8"),
                method="POST",
                headers={
                    "Host": f"127.0.0.1:{port}",
                    "Origin": f"http://127.0.0.1:{port}",
                    "Authorization": auth,
                    "Content-Type": "application/json",
                },
            )
            opener = urlrequest.build_opener(urlrequest.ProxyHandler({}))
            with opener.open(req, timeout=8) as resp:
                return json.loads(resp.read().decode("utf-8"))

        # Instance 1
        lib1 = Library(shared_root, [], endpoint=_endpoint())
        with patch.object(lib1.manager, "catalogue", return_value=cat):
            srv1, _ = local_server.server_for(static_dir, lib1, port=0)
            auth1 = srv1.authorization.decode("ascii")
            t1 = Thread(target=srv1.serve_forever, kwargs={"poll_interval": 0.02}, daemon=True)
            t1.start()
            try:
                proj = _post(srv1.server_port, auth1, "create", {"name": "跨实例综合验收"})
                pid = proj["id"]
                c1 = _post(srv1.server_port, auth1, "new-chat", {"project": pid})["id"]
                c2 = _post(srv1.server_port, auth1, "new-chat", {"project": pid})["id"]
                p0 = _post(srv1.server_port, auth1, "preferences", {})
                _post(srv1.server_port, auth1, "set-preference", {"name": "autoHandoff", "value": True, "version": p0["version"]})

                conv_init = _post(srv1.server_port, auth1, "conversation", {"project": pid, "chat": c1})
                self.assertEqual(conv_init["toolPermissions"]["preset"], "inherit")
                after_ask = _post(
                    srv1.server_port,
                    auth1,
                    "lab-resources",
                    {
                        "project": pid,
                        "op": "r16-permission-preset",
                        "args": {"chat": c1, "preset": "ask", "expected": conv_init["toolPermissions"]["policyVersion"]},
                    },
                )
                self.assertEqual(after_ask["preset"], "ask")
                rev = after_ask["policies"]["terminal"]["revision"]
                after_custom = _post(
                    srv1.server_port,
                    auth1,
                    "tool-policy",
                    {"project": pid, "chat": c1, "tool": "terminal", "mode": "allow", "revision": rev},
                )
                self.assertEqual(after_custom["preset"], "custom")
            finally:
                srv1.shutdown()
                srv1.server_close()
                t1.join(timeout=5)

        # Instance 2 (independent readback session after restart)
        lib2 = Library(shared_root, [], endpoint=_endpoint())
        with patch.object(lib2.manager, "catalogue", return_value=cat):
            srv2, _ = local_server.server_for(static_dir, lib2, port=0)
            auth2 = srv2.authorization.decode("ascii")
            t2 = Thread(target=srv2.serve_forever, kwargs={"poll_interval": 0.02}, daemon=True)
            t2.start()
            try:
                prefs2 = _post(srv2.server_port, auth2, "preferences", {})
                self.assertTrue(prefs2["autoHandoff"])
                conv2_c1 = _post(srv2.server_port, auth2, "conversation", {"project": pid, "chat": c1})
                conv2_c2 = _post(srv2.server_port, auth2, "conversation", {"project": pid, "chat": c2})
                self.assertTrue(conv2_c1["autoHandoffEnabled"])
                self.assertTrue(conv2_c2["autoHandoffEnabled"])
                self.assertEqual(conv2_c1["toolPermissions"]["preset"], "custom")
                self.assertEqual(conv2_c1["toolPermissions"]["policies"]["terminal"]["mode"], "allow")
                self.assertEqual(conv2_c2["toolPermissions"]["preset"], "inherit")
            finally:
                srv2.shutdown()
                srv2.server_close()
                t2.join(timeout=5)


if __name__ == "__main__":
    unittest.main()
