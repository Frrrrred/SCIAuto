"""R18 Phase 1 TDD behavioral tests: Clean-room MIT Open-Source Frontend Shell & Dual-Mode Asset Builder."""
from __future__ import annotations
import pathlib as _sciauto_pathlib, sys as _sciauto_sys
_SCIAUTO_REPO_ROOT = _sciauto_pathlib.Path(__file__).resolve().parents[2]
if str(_SCIAUTO_REPO_ROOT) not in _sciauto_sys.path:
    _sciauto_sys.path.insert(0, str(_SCIAUTO_REPO_ROOT))
from frontend.tests._paths import FRONTEND_DIR as _FE_PATH, REPO_ROOT as _REPO_PATH  # noqa: E402

import http.client
import json
import os
from pathlib import Path
import re
import subprocess
import sys
import tempfile
from threading import Thread
import unittest
from unittest import mock
from urllib.parse import urlsplit

FRONTEND_DIR = _FE_PATH
REPO_ROOT = FRONTEND_DIR.parent
for _p in (str(REPO_ROOT), str(FRONTEND_DIR)):
    if _p not in sys.path:
        sys.path.insert(0, _p)

import local_assets
import local_server
from local_backend import Library
import renderer


DECOUPLED_UI_MODULES = (
    "dynamic-mcp.js",
    "dag-workflow.js",
    "context-rail-ext.js",
    "side-chat.js",
    "process-monitor.js",
    "terminal-drawer.js",
)


class OpenShellBuildAndServerTests(unittest.TestCase):
    def test_01_shared_ui_modules_are_decoupled_from_proprietary_chunk_hashes(self):
        for name in DECOUPLED_UI_MODULES:
            code = (FRONTEND_DIR / "ui" / name).read_text(encoding="utf-8")
            self.assertNotIn("jsx-runtime-DE3RlOCf.js", code, f"{name} still hardcodes proprietary jsx chunk")
            self.assertNotIn("button-4oBJJClv.js", code, f"{name} still hardcodes proprietary button chunk")
            self.assertIn("./sciauto-jsx-runtime.js", code, f"{name} must import clean-room jsx-runtime shim")

    def test_02_build_succeeds_without_proprietary_renderer_or_dist_and_passes_entry_check(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            missing_renderer = root / "nonexistent-renderer-1.1.5"
            cache_dir = root / "build-cache"
            env = {
                "SCIAUTO_DIST_DIR": "",
                "SCIAUTO_RENDERER_DIR": "",
                "SCIAUTO_BUILD_CACHE": str(cache_dir),
            }
            with mock.patch.dict(os.environ, env, clear=False), mock.patch.object(renderer, "DEFAULT_HOME", missing_renderer):
                built = local_assets.build()
                self.assertTrue(built.is_dir())
                self.assertTrue((built / "index.html").is_file())
                # Second call reuses verified content-addressed build
                self.assertEqual(built, local_assets.build())

                inv = renderer.inventory(built)
                refs = renderer.check_entry(built, inv)
                self.assertGreaterEqual(refs, 4)

                required = {
                    "index.html",
                    "favicon.svg",
                    "favicon.ico",
                    "app-icon.png",
                    "assets/sciauto-jsx-runtime.js",
                    "assets/sciauto-button-primitive.js",
                    "assets/sciauto-open-app.js",
                    "assets/sciauto-open-shell.css",
                    "assets/sciauto-dag-workflow.js",
                    "assets/sciauto-experiment-history.js",
                    "assets/sciauto-experiment-lineage.js",
                    "assets/sciauto-experiment-reuse.js",
                    "assets/sciauto-experiment-variant.js",
                    "assets/sciauto-workflow-recompute.js",
                    "assets/sciauto-workflow-versions.js",
                    "assets/sciauto-workflow-publication.js",
                    "assets/sciauto-semantic-comparison.js",
                    "assets/sciauto-dynamic-mcp.js",
                    "assets/sciauto-context-rail-ext.js",
                    "assets/sciauto-side-chat.js",
                    "assets/sciauto-process-monitor.js",
                    "assets/sciauto-event-stream.js",
                    "assets/sciauto-chat-state.js",
                    "assets/sciauto-icons.js",
                    "assets/sciauto-theme.css",
                    "assets/geist-latin.woff2",
                    "assets/jetbrains-mono-latin.woff2",
                }
                self.assertTrue(required.issubset(inv.keys()), f"Missing open-shell assets: {required - inv.keys()}")

                # Verify every relative ES module import inside assets/*.js resolves within inv
                for asset_name in inv:
                    if not asset_name.endswith((".js", ".mjs", ".html", ".css")):
                        continue
                    text = (built / asset_name).read_text(encoding="utf-8")
                    self.assertNotIn("clawsgo", text.lower(), f"Brand leak in {asset_name}")
                    self.assertNotIn("jsx-runtime-DE3RlOCf", text, f"Proprietary chunk leak in {asset_name}")
                    self.assertNotIn("button-4oBJJClv", text, f"Proprietary chunk leak in {asset_name}")
                    if asset_name.startswith("assets/") and asset_name.endswith((".js", ".mjs")):
                        for rel in re.findall(r'(?:from\s+|import\s*\(\s*)["\']\./([^"\']+\.(?:js|mjs))["\']', text):
                            self.assertIn(f"assets/{rel}", inv, f"{asset_name} imports missing module ./{rel}")

    def test_default_ignores_a_previous_renderers_workspace(self):
        with tempfile.TemporaryDirectory() as tmp:
            home = Path(tmp) / "renderer-1.1.5"
            home.mkdir()
            marker = home / "module-index.json"
            marker.write_text("{}", "utf-8")
            env = dict(SCIAUTO_UI_MODE="", SCIAUTO_DIST_DIR="", SCIAUTO_RENDERER_DIR="",
                       SCIAUTO_BUILD_CACHE=str(Path(tmp) / "cache"))
            with mock.patch.dict(os.environ, env), mock.patch.object(renderer, "DEFAULT_HOME", home):
                built = local_assets.build()
                page = (built / "index.html").read_text("utf-8")
                self.assertIn('class="sciauto-boot"', page)
                self.assertRegex(page, r'id="sciauto-startup" role="status"><span class="sciauto-env-wave" aria-hidden="true">')
                self.assertIn('id="sciauto-reload"', page)
                self.assertIn('id="sciauto-safe-reset"', page)
                self.assertNotIn("setTimeout", page)
                self.assertIn("prefers-reduced-motion: no-preference", (built / "assets/sciauto-theme.css").read_text("utf-8"))
                self.assertIn("sciauto-open-app.js", page)
                self.assertIn("sciauto-open-shell.css", page)
                self.assertNotIn("sciauto-app.js", page)
                self.assertEqual(marker.read_text("utf-8"), "{}")

    def test_open_overrides_residual_paths_but_explicit_dist_still_works(self):
        with tempfile.TemporaryDirectory() as tmp:
            dist = Path(tmp) / "custom"
            dist.mkdir()
            (dist / "index.html").write_text("custom", "utf-8")
            env = dict(SCIAUTO_UI_MODE="", SCIAUTO_DIST_DIR=str(dist),
                       SCIAUTO_RENDERER_DIR=str(Path(tmp) / "missing"),
                       SCIAUTO_BUILD_CACHE=str(Path(tmp) / "cache"))
            with mock.patch.dict(os.environ, env):
                self.assertEqual(local_assets.build(), dist.resolve())
                os.environ["SCIAUTO_UI_MODE"] = " OPEN "
                for path in (str(dist), ""):
                    os.environ["SCIAUTO_DIST_DIR"] = path
                    page = local_assets.build() / "index.html"
                    self.assertIn("sciauto-open-app.js", page.read_text("utf-8"))

    def test_03_explicit_invalid_dist_or_renderer_dir_still_raises_clear_error(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            empty_dist = root / "empty-dist"
            empty_dist.mkdir()
            with mock.patch.dict(os.environ, {"SCIAUTO_UI_MODE": "", "SCIAUTO_DIST_DIR": str(empty_dist)}, clear=False):
                with self.assertRaisesRegex(ValueError, "SCIAUTO_DIST_DIR"):
                    local_assets.build()
            bad_renderer = root / "bad-renderer"
            bad_renderer.mkdir()
            with mock.patch.dict(os.environ, {"SCIAUTO_UI_MODE": "", "SCIAUTO_DIST_DIR": "", "SCIAUTO_RENDERER_DIR": str(bad_renderer)}, clear=False):
                with self.assertRaises(ValueError):
                    local_assets.build()

    def test_04_live_open_shell_server_serves_spa_routes_and_executes_real_project_rpc(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            missing_renderer = root / "missing-renderer"
            cache_dir = root / "cache"
            env = {
                "SCIAUTO_DIST_DIR": "",
                "SCIAUTO_RENDERER_DIR": "",
                "SCIAUTO_BUILD_CACHE": str(cache_dir),
            }
            with mock.patch.dict(os.environ, env, clear=False), mock.patch.object(renderer, "DEFAULT_HOME", missing_renderer):
                built = local_assets.build()

            lib = Library(root / "projects", [])
            srv, launch_url = local_server.server_for(built, lib, port=0)
            parsed = urlsplit(launch_url)
            token = parsed.fragment
            t = Thread(target=srv.serve_forever, daemon=True)
            t.start()
            try:
                for spa_path in ("/", "/lab", "/agents", "/hosts", "/images", "/mission-control", "/settings", "/skills", "/manuscript"):
                    conn = http.client.HTTPConnection("127.0.0.1", srv.server_port, timeout=5)
                    conn.request("GET", spa_path, headers={"Accept": "text/html"})
                    resp = conn.getresponse()
                    body = resp.read().decode("utf-8")
                    self.assertEqual(resp.status, 200)
                    self.assertIn("sciauto-open-app.js", body)
                    self.assertIn("Content-Security-Policy", resp.headers)
                    conn.close()

                for font_path in ("/assets/geist-latin.woff2", "/assets/jetbrains-mono-latin.woff2"):
                    conn = http.client.HTTPConnection("127.0.0.1", srv.server_port, timeout=5)
                    conn.request("GET", font_path)
                    resp = conn.getresponse()
                    raw_font = resp.read()
                    self.assertEqual(resp.status, 200)
                    self.assertEqual(resp.headers.get("Content-Type"), "font/woff2")
                    self.assertEqual(raw_font[:4], b"wOF2")
                    conn.close()

                # Verify real authenticated RPC flow used by open-workbench.js
                def rpc(action: str, payload: dict) -> dict:
                    raw = json.dumps(payload).encode("utf-8")
                    c = http.client.HTTPConnection("127.0.0.1", srv.server_port, timeout=5)
                    c.request(
                        "POST",
                        f"/local/{action}",
                        body=raw,
                        headers={
                            "Host": f"127.0.0.1:{srv.server_port}",
                            "Origin": f"http://127.0.0.1:{srv.server_port}",
                            "Authorization": f"Bearer {token}",
                            "Content-Type": "application/json",
                            "Content-Length": str(len(raw)),
                        },
                    )
                    r = c.getresponse()
                    data = json.loads(r.read().decode("utf-8"))
                    c.close()
                    self.assertEqual(r.status, 200, f"{action} failed: {data}")
                    return data

                ensured = rpc("ensure-project", {})
                pid = ensured["id"]
                chat = rpc("new-chat", {"project": pid})
                cid = chat["id"]
                conv = rpc("conversation", {"project": pid, "chat": cid})
                self.assertEqual(conv["id"], cid)
                rail = rpc("lab-resources", {"project": pid, "op": "r14-context-rail", "args": {"action": "snapshot", "chat": cid}})
                self.assertIn("memory", rail)
                self.assertIn("agents", rail)
            finally:
                srv.shutdown()
                srv.server_close()

    def test_05_open_shell_vdom_runtime_mounts_and_renders_workbench_in_node(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            env = {
                "SCIAUTO_DIST_DIR": "",
                "SCIAUTO_RENDERER_DIR": "",
                "SCIAUTO_BUILD_CACHE": str(root / "cache"),
                "SCIAUTO_UI_MODE": "open",
            }
            with mock.patch.dict(os.environ, env, clear=False):
                built = local_assets.build()

            node_probe = """
import assert from "node:assert/strict";
import { pathToFileURL } from "node:url";
import path from "node:path";

const builtDir = process.argv[1];
const rtMod = await import(pathToFileURL(path.join(builtDir, "assets/sciauto-jsx-runtime.js")).href);
const btnMod = await import(pathToFileURL(path.join(builtDir, "assets/sciauto-button-primitive.js")).href);
const appMod = await import(pathToFileURL(path.join(builtDir, "assets/sciauto-open-app.js")).href);

const React = rtMod.n();
assert.equal(typeof React.createElement, "function");
assert.equal(typeof React.useState, "function");
assert.equal(typeof btnMod.t, "function");
assert.equal(typeof appMod.OpenWorkbenchApp, "function");

const tree = appMod.renderOpenWorkbenchSnapshot({
  projects: [{ id: "p1", title: "量子光谱工程", workdir: "/data/projects/p1" }],
  activeProject: { id: "p1", title: "量子光谱工程", role: "owner", personal: false, chats: [{ id: "c1", title: "拉曼峰拟合", active: false, unread: false }] },
  session: {
    id: "c1",
    project: "p1",
    title: "拉曼峰拟合",
    model: "agy-gemini--gemini-4-hydrogen-high",
    label: "Gemini 4 Hydrogen High",
    options: { mode: "research", effort: "high" },
    messages: [
      { role: "user", content: "拟合 520 cm^-1 硅峰并汇报半高宽", turn: "t1" },
      { role: "assistant", content: "已完成洛伦兹拟合，FWHM = 3.42 cm^-1。", turn: "t2" }
    ],
    goals: [
      {
        id: "g1",
        objective: "多温度拉曼光谱批量拟合",
        status: "running",
        done: ["n1"],
        nodeStates: { n1: "done", n2: "running" },
        tasks: {
          n1: { title: "基线扣除", after: [], tool: "sciauto_run_python" },
          n2: { title: "并行峰拟合", after: ["n1"], tool: "sciauto_run_python" }
        }
      }
    ],
    contextPressure: { utilization: 0.78, totalTokens: 78000, windowTokens: 100000 }
  }
});
assert.match(tree, /量子光谱工程/);
assert.match(tree, /拉曼峰拟合/);
assert.match(tree, /并行峰拟合/);
assert.match(tree, /Process\\.md/);
const empty = appMod.renderOpenWorkbenchSnapshot({
  activeProject:{id:"p1",title:"Unknown pressure",role:"owner",chats:[]},
  session:{id:"c1",project:"p1",title:"Unknown pressure",messages:[],contextSample:{modelWindow:null,utilizationPct:null}},
  rail:{},catalog:{version:"fixture",items:[]}
});
assert.match(empty,/容量未知/);
assert.doesNotMatch(empty,/上下文 0%/);
const measured = appMod.renderOpenWorkbenchSnapshot({
  activeProject:{id:"p1",title:"Local",role:"owner",chats:[]},
  session:{id:"c1",project:"p1",messages:[{role:"assistant",content:"排版",tools:[
      {name:"sciauto_cli_factory",value:{ok:true,tool:"legacy",args:{}}},
      {name:"bound_scientific_cli",value:{status:"verified",actionId:"test",output:"releases/t.pdf",producer:{container:"test"}}}]}],handoffPolicy:{autoHandoff:false,relayDepth:2,maxRelayDepth:2,softWatermarkPct:60,hardWatermarkPct:80},
    contextSample:{modelWindow:10000,totalEstimatedTokens:6000,utilizationPct:60,source:"sent-request",segments:{history:{tokens:6000}}}},
  rail:{},catalog:{version:"fixture",items:[]}
});
for (const text of ["60%", "6,000", "已发送请求的估算值","自动接续已关闭","接续深度已达上限","包装器预览 · 尚无执行回执","下载本次 PDF"]) assert.ok(measured.includes(text), text);
console.log("OPEN_SHELL_VDOM_OK");
"""
            proc = subprocess.run(
                ["node", "--input-type=module", "-e", node_probe, str(built)],
                capture_output=True,
                text=True,
                timeout=15,
            )
            self.assertEqual(proc.returncode, 0, proc.stderr or proc.stdout)
            self.assertIn("OPEN_SHELL_VDOM_OK", proc.stdout)

    def test_06_live_http_csp_science_inspect_typst_cli_and_host_notebook_kernel(self):
        import struct
        from uuid import uuid4
        from workbench import interactive_kernel, manuscript_driver

        # 1) Windows backslash xelatex diagnostic line extraction
        diag = manuscript_driver.diagnostic(".\\main.tex:4: Undefined control sequence.\nl.4 \\badmacro\n", {"main.tex"})
        self.assertEqual(diag["line"], 4)

        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            env = {
                "SCIAUTO_DIST_DIR": "",
                "SCIAUTO_RENDERER_DIR": "",
                "SCIAUTO_BUILD_CACHE": str(root / "cache"),
                "SCIAUTO_UI_MODE": "open",
            }
            with mock.patch.dict(os.environ, env, clear=False):
                built = local_assets.build()

            lib = Library(root / "projects", [])
            srv, launch_url = local_server.server_for(built, lib, port=0)
            parsed = urlsplit(launch_url)
            token = parsed.fragment
            t = Thread(target=srv.serve_forever, daemon=True)
            t.start()
            try:
                # 2) CSP must allow inline PDF object/frame blob: and data:
                conn = http.client.HTTPConnection("127.0.0.1", srv.server_port, timeout=5)
                conn.request("GET", "/", headers={"Accept": "text/html"})
                resp = conn.getresponse()
                resp.read()
                csp = resp.headers.get("Content-Security-Policy") or ""
                conn.close()
                self.assertIn("object-src 'self' blob: data:", csp)
                self.assertIn("frame-src 'self' blob: data:", csp)

                def rpc(action: str, payload: dict) -> dict:
                    raw = json.dumps(payload).encode("utf-8")
                    c = http.client.HTTPConnection("127.0.0.1", srv.server_port, timeout=15)
                    c.request(
                        "POST",
                        f"/local/{action}",
                        body=raw,
                        headers={
                            "Host": f"127.0.0.1:{srv.server_port}",
                            "Origin": f"http://127.0.0.1:{srv.server_port}",
                            "Authorization": f"Bearer {token}",
                            "Content-Type": "application/json",
                            "Content-Length": str(len(raw)),
                        },
                    )
                    r = c.getresponse()
                    raw_resp = r.read().decode("utf-8", errors="replace")
                    c.close()
                    self.assertEqual(r.status, 200, f"{action} HTTP {r.status}: {raw_resp}")
                    return json.loads(raw_resp)

                ensured = rpc("ensure-project", {})
                pid = ensured["id"]
                pdir = Path(ensured["workdir"])

                # 3) Write minimal .mrc & .pdb and test /local/science-inspect HTTP endpoint directly
                header = bytearray(1024)
                struct.pack_into("<10i", header, 0, 4, 4, 4, 2, 0, 0, 0, 4, 4, 4)
                struct.pack_into("<6f", header, 40, 8.0, 8.0, 8.0, 90.0, 90.0, 90.0)
                struct.pack_into("<3i", header, 64, 1, 2, 3)
                header[208:212] = b"MAP "
                header[212:216] = bytes([68, 65, 0, 0])
                (pdir / "map.mrc").write_bytes(bytes(header) + struct.pack("<64f", *([1.25] * 64)))
                (pdir / "mol.pdb").write_text(
                    "ATOM      1  CA  ALA A   1      11.639   6.071  -5.147  1.00 17.85           C\nEND\n",
                    encoding="utf-8",
                )
                members_res = rpc("members", {"project": pid, "path": ""})
                mrc_item = next(it for it in members_res["items"] if it["name"] == "map.mrc")
                pdb_item = next(it for it in members_res["items"] if it["name"] == "mol.pdb")
                mrc_view = rpc("science-inspect", {"project": pid, "item": mrc_item, "options": {}})
                self.assertEqual(mrc_view["category"], "volume")
                pdb_view = rpc("science-inspect", {"project": pid, "item": pdb_item, "options": {}})
                self.assertEqual(pdb_view["category"], "molecule")

                # 4) Host notebook kernel fallback when Docker container creation is unavailable & zero blind locks
                with mock.patch.object(
                    interactive_kernel,
                    "create_container",
                    side_effect=ValueError("本机 Docker 未能创建固定镜像的科研容器：daemon offline"),
                ):
                    opened = rpc("notebook", {"project": pid, "op": "open", "args": {}})
                    added = rpc("notebook", {"project": pid, "op": "add", "args": {"revision": opened["revision"], "code": "x_val = 21 * 2\nprint('NB_HOST_OK', x_val)"}})
                    cell_id = added["cells"][0]["id"]
                    ran = rpc("notebook", {"project": pid, "op": "run", "args": {"revision": added["revision"], "cell": cell_id, "intent": uuid4().hex}})
                    out_txt = "".join(o.get("text", "") for o in ran["cells"][0]["outputs"])
                    self.assertIn("NB_HOST_OK 42", out_txt)
            finally:
                lib.notebooks.close_all()
                srv.shutdown()
                srv.server_close()


if __name__ == "__main__":
    unittest.main()
