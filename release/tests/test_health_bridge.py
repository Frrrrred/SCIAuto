"""Exercise the actual Windows bridge emitted by a versioned assembly in isolated windows."""
import os
import json
from pathlib import Path
import subprocess
from threading import Thread
import unittest

from release.desktop.windows_package import desktop_dependencies
from release.tests.test_local_setup_installer import _InstallerTempDir
from release.tests.webview_probe import compile_probe


def serve_fixture(root, *, update=False):
    from frontend.tests._paths import ensure_test_paths
    ensure_test_paths()
    from local_assets import open_shell_files
    from local_backend import Library
    from local_server import server_for

    lib = Library(root / "projects", [])
    project = lib.create("本机只读测试")
    project["chats"] = [lib.new_chat(project["id"])]
    files = open_shell_files()
    # The production RPC client performs a real authenticated request for health only.
    # No model providers, workers, private projects or third-party endpoints are needed.
    page = files["index.html"].decode().split("<body>")[0]
    script = """
    import {createRoot,n} from "/assets/sciauto-jsx-runtime.js";
    import {OpenWorkbenchApp} from "/assets/sciauto-open-app.js";
    import {rpcRequest,bootstrapWindowAuth} from "/assets/sciauto-open-api-rpc-client.js";
    bootstrapWindowAuth();
    const project = PROJECT_JSON;
    async function request(op,p,signal) {
      if (op === "health") return rpcRequest(op,p,signal);
      if (op === "projects") return [project];
      if (op === "open") return project;
      if (op === "conversation") return {project:p.project,id:p.chat,messages:[]};
      return {ok:true,items:[],sessions:[],canWrite:true,version:"1",content:""};
    }
    createRoot(document.getElementById("fixture")).render(n().createElement(OpenWorkbenchApp,{customRequest:request}));
    """.replace("PROJECT_JSON", json.dumps(project).replace("<", "\\u003c"))
    if update:
        script = script.replace('    async function request(op,p,signal) {', """
        window.phases=[];
        window.addEventListener('sciauto-update-progress',e=>window.phases.push(e.detail));
        async function request(op,p,signal) {
          if (op==="release-info") {
            if (p.op!=="snapshot") throw Error("disabled");
            return {ok:true,releases:[{tag:"v1.0.0-r19"}],update:{status:"unchecked",currentTag:""}};
          }
        """).replace('    createRoot(document', """
        import {preloadReleaseInfo} from "/assets/sciauto-release-center.js";
        await preloadReleaseInfo(request);
        createRoot(document""")
    page += '<body><div id="fixture"></div><script type="module">' + script + '</script></body></html>'
    files["index.html"] = page.encode()
    site = root / "site"
    for key, content in files.items():
        path = site / key
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(content)
    server, url = server_for(site, lib)
    server.routes = {"/local/health": server.routes["/local/health"]}
    return server, url


VERIFY = r"""
const vm = require('node:vm');
const assert = require('node:assert/strict');
const script = require('node:fs').readFileSync(0, 'utf8');
for (const url of ['https://example.invalid/', 'http://127.0.0.1:4567/']) {
  const handlers = {}, events = [];
  const window = {location:new URL(url), addEventListener(k,f){handlers[k]=f},
    dispatchEvent(e){events.push(e)}};
  window.top=window;
  class CustomEvent {constructor(type,{detail}) {this.type=type;this.detail=detail}}
  vm.runInNewContext(script,{window,CustomEvent});
  const api = window.sciautoDesktop;
  if (!url.startsWith('http:')) {
    assert.equal(api, undefined);
    continue;
  }
  assert.ok(Object.isFrozen(api));
  assert.equal(api.supportsHostReleaseCheck, true);
  assert.equal(api.version,'2.10.5');
  assert.equal(api.build,'0123456789abcdef'.repeat(4));
  assert.equal(typeof api.configureEnvironment,'function');
  handlers.keydown({ctrlKey:true,shiftKey:true,key:'H',preventDefault(){}});
  handlers.keydown({ctrlKey:true,key:'k',preventDefault(){}});
  assert.deepEqual(events.map(e=>[e.type,e.detail.action]),
    [['sciauto-desktop-shortcut','health'],['sciauto-desktop-shortcut','command-palette']]);
}
"""


@unittest.skipUnless(os.name == "nt", "Windows desktop")
class HealthBridge(unittest.TestCase):
    def setUp(self):
        repo = Path(__file__).resolve().parents[2]
        self.root = Path(self.enterContext(_InstallerTempDir()))
        self.exe = compile_probe(self.root, "HealthBridge", *desktop_dependencies(),
                                 repo / "release/desktop/Desktop.cs", entry="HealthBridgeTest")

    def test_version_and_shortcut_are_scoped_to_the_desktop_bridge(self):
        script = subprocess.check_output([self.exe], cwd=self.root, timeout=20,
                                         creationflags=subprocess.CREATE_NO_WINDOW)
        subprocess.run(["node", "-e", VERIFY], input=script, cwd=self.root, timeout=10, check=True)

    def test_live_health_reuses_an_existing_window_without_navigation(self):
        server, url = serve_fixture(self.root)
        self.enterContext(server)
        Thread(target=server.serve_forever, kwargs={"poll_interval":.02}, daemon=True).start()
        self.addCleanup(server.shutdown)
        result = subprocess.run([self.exe, "--live"], input=(url+"\n").encode(), cwd=self.root,
                                capture_output=True, timeout=65, creationflags=subprocess.CREATE_NO_WINDOW)
        self.assertEqual(result.returncode, 0, result.stderr.replace(url.encode(), b"<session>"))
        self.assertIn(b"PASS live health", result.stdout)
