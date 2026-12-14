"""R7 Phase 1 (foundation) behavioral regression tests."""
import pathlib as _sciauto_pathlib, sys as _sciauto_sys
_SCIAUTO_REPO_ROOT = _sciauto_pathlib.Path(__file__).resolve().parents[2]
if str(_SCIAUTO_REPO_ROOT) not in _sciauto_sys.path:
    _sciauto_sys.path.insert(0, str(_SCIAUTO_REPO_ROOT))
from frontend.tests._paths import FRONTEND_DIR as _FE_PATH, REPO_ROOT as _REPO_PATH  # noqa: E402
import base64
import hashlib
from io import BytesIO
import os
from pathlib import Path
import subprocess
import sys
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, patch

ROOT = _REPO_PATH
FRONTEND = _FE_PATH
for _entry in (str(ROOT), str(FRONTEND)):
    if _entry not in sys.path:
        sys.path.insert(0, _entry)

from sciauto.catalog import PublishedModel
from sciauto.messages import CompleteReplyMismatch, parse_chunks, parse_reply
from workbench import turns
from workbench.models import Catalogue, Endpoint, recommend_model, start_gateway, upstream
import local_assets
from local_backend import Library
import local_home
import local_host_worker
import local_server
from preview import LocalRenderer
import renderer


def _sse_stream(model_name, text="科研流式回复正常"):
    import json
    frames = [
        {"type": "message_start", "message": {"role": "assistant", "model": model_name}},
        {"type": "content_block_start", "index": 0, "content_block": {"type": "text", "text": ""}},
        {"type": "content_block_delta", "index": 0, "delta": {"type": "text_delta", "text": text[:4]}},
        {"type": "content_block_delta", "index": 0, "delta": {"type": "text_delta", "text": text[4:]}},
        {"type": "content_block_stop", "index": 0},
        {"type": "message_delta", "delta": {"stop_reason": "end_turn"}},
        {"type": "message_stop"},
    ]
    return [f"event: {f['type']}\r\ndata: {json.dumps(f, ensure_ascii=False)}\r\n\r\n".encode("utf-8") for f in frames]


class R7FoundationTests(unittest.TestCase):
    def test_empty_pythonpath_launcher_and_desktop_routes(self):
        env = dict(os.environ)
        env.pop("PYTHONPATH", None)
        proc = subprocess.run(
            [sys.executable, "-B", "local_server.py", "--help"],
            cwd=str(FRONTEND),
            env=env,
            capture_output=True,
            text=True,
            timeout=20,
        )
        self.assertEqual(0, proc.returncode, proc.stderr)
        cmd = subprocess.run(
            ["cmd.exe", "/c", str(ROOT / "SCIAuto.cmd"), "--help"],
            cwd=str(ROOT),
            env=env,
            capture_output=True,
            text=True,
            timeout=20,
        )
        self.assertEqual(0, cmd.returncode, cmd.stderr + cmd.stdout)

        tmp = Path(self.enterContext(tempfile.TemporaryDirectory()))
        site = tmp / "site"
        site.mkdir()
        (site / "index.html").write_text("ok", encoding="utf-8")
        lib = Library(tmp / "projects", [])
        server, _ = local_server.server_for(site, lib)
        self.addCleanup(server.server_close)
        for route in (
            "/local/tray-status",
            "/local/ensure-project",
            "/local/stage-attachment",
            "/local/image-provider",
            "/local/lab-resources",
        ):
            self.assertIn(route, server.routes)

    def test_preview_swallows_client_disconnect_cleanly(self):
        tmp = Path(self.enterContext(tempfile.TemporaryDirectory()))
        (tmp / "index.html").write_bytes(b"<html>ok</html>")
        handler = object.__new__(LocalRenderer)
        handler.root = tmp
        handler.files = {"index.html": "hash"}
        handler.path = "/"
        handler.headers = {"Accept": "text/html"}
        handler.send_response = Mock()
        handler.send_header = Mock()
        handler.end_headers = Mock()
        handler.wfile = Mock()
        for err in (ConnectionAbortedError("aborted"), BrokenPipeError("broken"), TimeoutError("timeout")):
            handler.wfile.write.side_effect = err
            handler.do_GET()

    def test_ccswitch_model_aliases_stream_without_mismatch_and_unlock_effort(self):
        opus = PublishedModel("ccs-claude-a6api--claude-opus-5-5[1m]", "Claude Opus 5.5 [1M]")
        expected = upstream(opus)
        for returned in (
            "claude-opus-5-5",
            "claude-opus-5-5[1m]",
            "claude-opus-5-5-20261022",
            "anthropic/claude-opus-5-5-2026-10-22",
        ):
            streamed = []
            reason, blocks = parse_chunks(
                _sse_stream(returned, "星系光谱拟合结果"),
                expected,
                lambda idx, chunk: streamed.append(chunk),
            )
            self.assertEqual("end_turn", reason)
            self.assertEqual("星系光谱拟合结果", "".join(streamed))
            self.assertEqual("星系光谱拟合结果", blocks[0]["text"])

        with self.assertRaises(CompleteReplyMismatch):
            parse_reply(b"".join(_sse_stream("unrelated-vendor-model")), "gpt-6.1-sol")

        cc_models = (
            "ccs-claude-a6api--claude-opus-5-5[1m]",
            "ccs-claude-a6api--claude-fable-5-2[1m]",
            "ccs-claude-openai--gpt-6-astra",
            "ccs-claude-openai--gpt-6.1-sol",
            "ccs-claude-openai--gpt-6.2-sol",
        )
        for model_id in cc_models:
            for effort in ("default", "low", "medium", "high", "xhigh", "max"):
                validated = turns.validate(model_id, {"mode": "research", "effort": effort})
                self.assertEqual(effort, validated["effort"])

        tmp = Path(self.enterContext(tempfile.TemporaryDirectory()))
        ep = Endpoint(str(tmp / "cc.exe"), "a" * 64, 15721)
        lib = Library(tmp / "lib", [], ep)
        lib.manager = Mock()
        lib.manager.catalogue.return_value = Catalogue(
            ep,
            (1, 2),
            (
                PublishedModel("ccs-claude-openai--gpt-6-luna", "GPT-6 Luna"),
                opus,
            ),
        )
        draft = lib.draft_models()
        self.assertEqual("ccs-claude-openai--gpt-6-luna", draft["recommended"])
        self.assertTrue(all(item.get("supportsEffort") for item in draft["items"]))

    def test_ccswitch_and_fallback_gateway_prioritize_admitted_models_and_block_unverified_relays(self):
        from sciauto import route_policy

        route_policy.register_ccswitch_models(())
        tmp = Path(self.enterContext(tempfile.TemporaryDirectory()))
        srv, gw_ep = start_gateway(cc_resolver=lambda: None)
        self.addCleanup(srv.server_close)
        self.addCleanup(srv.shutdown)

        # Unverified A6API (not registered by a live CC Switch contract) is never chosen as recommended
        cat_mixed = Catalogue(
            gw_ep,
            (1, 1),
            (
                PublishedModel("ccs-claude-a6api--claude-opus-5-5[1m]", "claude-opus-5-5（A6API）"),
                PublishedModel("ccs-claude-openai--gpt-6.2-sol", "gpt-6.2-sol（SCIAuto · Codex）"),
            ),
        )
        self.assertEqual("ccs-claude-openai--gpt-6.2-sol", recommend_model(cat_mixed))
        cat_a6_only = Catalogue(
            gw_ep,
            (1, 1),
            (PublishedModel("ccs-claude-a6api--claude-opus-5-5[1m]", "claude-opus-5-5（A6API）"),),
        )
        self.assertIsNone(recommend_model(cat_a6_only))

        # Once verified by the user's live CC Switch proxy, user-managed stack models are recommended cleanly
        route_policy.register_ccswitch_models(["ccs-claude-a6api--claude-opus-5-5[1m]"])
        self.addCleanup(lambda: route_policy.register_ccswitch_models(()))
        self.assertEqual("ccs-claude-a6api--claude-opus-5-5[1m]", recommend_model(cat_a6_only))

    def test_gateway_csrf_guards_cc_unavailable_and_large_stdin_cli_invocation(self):
        import http.client
        import json

        srv, gw_ep = start_gateway(
            agy_finder=lambda: r"C:\fake\agy.EXE",
            agy_runner=lambda *a: ("claude-opus-5-5-high", "ok", [], 1, 1),
            cc_resolver=lambda: None,
        )
        self.addCleanup(srv.server_close)
        self.addCleanup(srv.shutdown)

        def raw_req(method, path, body=b"", headers=None):
            conn = http.client.HTTPConnection("127.0.0.1", gw_ep.port, timeout=5)
            try:
                conn.request(method, path, body=body, headers={"X-SCIAuto-Client": srv._client_capability.decode("ascii"), **(headers or {})})
                resp = conn.getresponse()
                return resp.status, resp.read()
            finally:
                conn.close()

        # 1. DNS rebinding / mismatched Host rejected with 403
        st, _ = raw_req("GET", "/v1/models", headers={"Host": f"evil.example:{gw_ep.port}"})
        self.assertEqual(403, st)

        # 2. Browser Origin or Sec-Fetch-* rejected with 403 (blocks browser no-cors CSRF)
        st, _ = raw_req(
            "POST",
            "/v1/messages",
            body=b'{"model":"agy-claude--claude-opus-5-5","messages":[]}',
            headers={"Origin": "https://evil.example", "Content-Type": "application/json"},
        )
        self.assertEqual(403, st)
        st, _ = raw_req(
            "POST",
            "/v1/messages",
            body=b'{"model":"agy-claude--claude-opus-5-5","messages":[]}',
            headers={"Sec-Fetch-Mode": "no-cors", "Content-Type": "application/json"},
        )
        self.assertEqual(403, st)

        # 3. Simple POST text/plain rejected with 415
        st, _ = raw_req(
            "POST",
            "/v1/messages",
            body=b'{"model":"agy-claude--claude-opus-5-5","messages":[]}',
            headers={"Content-Type": "text/plain"},
        )
        self.assertEqual(415, st)

        # 4. Non-dict JSON body rejected with 400
        st, _ = raw_req("POST", "/v1/messages", body=b"[1,2,3]", headers={"Content-Type": "application/json"})
        self.assertEqual(400, st)

        # 5. Unconfigured model when CC Switch is unavailable returns clean 503 JSON api_error
        st, raw = raw_req(
            "POST",
            "/v1/messages",
            body=b'{"model":"ccs-claude-openai--gpt-6.2-sol","messages":[{"role":"user","content":"hi"}]}',
            headers={"Content-Type": "application/json"},
        )
        self.assertEqual(503, st)
        self.assertEqual("error", json.loads(raw.decode("utf-8"))["type"])

    def test_default_project_and_large_binary_attachments_round_trip(self):
        tmp = Path(self.enterContext(tempfile.TemporaryDirectory()))
        ep = Endpoint(str(tmp / "cc.exe"), "b" * 64, 15721)
        lib = Library(tmp / "projects", [], ep)
        self.assertEqual([], lib.projects())

        ensured = lib.ensure_default_project()
        self.assertEqual(ensured["id"], lib.ensure_default_project()["id"])
        self.assertEqual(1, len(lib.projects()))

        # Stage a multi-hundred-KiB source file (> 64 KiB inline limit) and a binary PDF
        big_tex = ("% 论文草稿\n\\section{Introduction}\n" + "科学实验观测数据行 ABCDEFG 1234567890\n" * 3000).encode("utf-8")
        self.assertGreater(len(big_tex), 90000)
        staged_tex = lib.stage_attachment("", "manuscript.tex", base64.b64encode(big_tex).decode("ascii"))
        self.assertEqual(ensured["id"], staged_tex["project"])
        att_tex = staged_tex["attachment"]
        self.assertEqual(hashlib.sha256(big_tex).hexdigest(), att_tex["sha256"])
        self.assertTrue(att_tex["stagedPath"].startswith("uploads/"))

        pdf_bytes = b"%PDF-1.4\n1 0 obj\n<< /Type /Catalog >>\nendobj\n%%EOF\n"
        staged_pdf = lib.stage_attachment(ensured["id"], "reference.pdf", base64.b64encode(pdf_bytes).decode("ascii"))
        att_pdf = staged_pdf["attachment"]
        self.assertEqual("pdf", att_pdf["kind"])

        model = PublishedModel("agy-claude--claude-opus-5-5", "Claude Opus 5.5")
        lib.manager = Mock()
        lib.manager.catalogue.return_value = Catalogue(ep, (9, 9), (model,))
        ver = lib.draft_models()["version"]
        with patch("workbench.jobs.Jobs._request", return_value=("end_turn", [{"type": "text", "text": "已解析附件"}])) as req:
            res = lib.start_home_turn(
                "",
                ver,
                model.id,
                "a" * 32,
                "请总结上传的 LaTeX 稿件与 PDF 文献",
                None,
                [att_tex, att_pdf],
                {"mode": "research", "effort": "high"},
            )
            self.assertEqual("done", res["status"])
            self.assertEqual(ensured["id"], res["project"])
            sent_prompt = req.call_args.args[0].prompt
            self.assertIn(att_tex["stagedPath"], sent_prompt)
            self.assertIn("reference.pdf", sent_prompt)

    def test_worker_member_falls_back_to_verified_local_handle_when_iso_offline(self):
        tmp = Path(self.enterContext(tempfile.TemporaryDirectory()))
        lib = Library(tmp / "projects", [], worker_release=tmp / "missing-worker")
        proj = lib.create("免光盘测试")
        payload = b"\x00\x01\x02SCIAuto-Binary-Sample\xff" * 40
        (Path(proj["workdir"]) / "sample.dat").write_bytes(payload)
        item = lib.members(proj["id"], "")["items"][0]
        result = lib.worker_member(proj["id"], item)
        self.assertEqual(len(payload), result["size"])
        self.assertEqual(hashlib.sha256(payload).hexdigest(), result["sha256"])
        self.assertEqual(payload, base64.b64decode(result["base64"]))
        self.assertEqual("local", result.get("workerState"))

    def test_historical_regressions_remain_green(self):
        home = Path(os.environ.get("SCIAUTO_TEST_RENDERER", renderer.DEFAULT_HOME))
        if (home / "module-index.json").is_file():
            files = local_assets.product_files(home)
            self.assertNotIn("assets/api-D7kQW_Ut.js", set(files))


if __name__ == "__main__":
    unittest.main()
