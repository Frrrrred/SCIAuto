"""Real WebView2 with a rotating, test-only loopback launcher identity."""
import hashlib
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
import os
from pathlib import Path
import shutil
import subprocess
import threading
import unittest

from release.desktop.windows_package import desktop_dependencies
from release.tests.test_local_setup_installer import _InstallerTempDir


@unittest.skipUnless(os.name == "nt", "Native Windows WebView2")
class WindowReconnect(unittest.TestCase):
    def test_draft_survives_background_rotation_and_expired_read(self):
        repo = Path(__file__).resolve().parents[2]
        with _InstallerTempDir() as folder:
            root = Path(folder)
            exe = root / "Reconnect.exe"
            for dll in (repo / "third_party/webview2").glob("*.dll"):
                shutil.copyfile(dll, root / dll.name)
            subprocess.run([
                Path(os.environ["WINDIR"]) / "Microsoft.NET/Framework64/v4.0.30319/csc.exe",
                "/nologo", "/platform:x64", "/codepage:65001", "/main:ReconnectTest",
                "/r:System.Drawing.dll", "/r:System.Windows.Forms.dll", "/r:System.Web.Extensions.dll",
                *["/r:" + str(dll) for dll in root.glob("Microsoft.*.dll")],
                "/out:" + str(exe), *desktop_dependencies(), repo / "release/desktop/Desktop.cs",
                Path(__file__).with_name("WindowReconnect.cs"),
            ], check=True, timeout=30)
            reads = []

            class Handler(BaseHTTPRequestHandler):
                def log_message(self, *args):
                    pass

                def respond(self, body, mime="application/json", status=200):
                    self.send_response(status)
                    self.send_header("Content-Type", mime)
                    self.send_header("Content-Length", str(len(body)))
                    self.end_headers()
                    self.wfile.write(body)

                def key(self):
                    return (root / "state-py/browser-url").read_text().split("#")[-1]

                def do_GET(self):
                    if self.path == "/hosts?draft=1":
                        self.respond(b"""<input><script type="module">
                            import {bootstrapWindowAuth,rpcRequest} from '/rpc.js';
                            bootstrapWindowAuth();window.readHosts=()=>rpcRequest('ssh-hosts');
                            </script>""", "text/html")
                    elif self.path == "/rpc.js":
                        self.respond((repo / "frontend/open_shell/api/rpc-client.js").read_bytes(), "text/javascript")
                    elif self.path == "/local/instance" and not self.headers.get("Authorization"):
                        digest = hashlib.sha256(self.key().encode()).hexdigest()
                        self.respond(json.dumps({"instance": digest}).encode())
                    else:
                        self.respond(b"", status=404)

                def do_POST(self):
                    self.rfile.read(int(self.headers["Content-Length"]))
                    ok = self.headers.get("Authorization") == "Bearer " + self.key()
                    reads.append((self.path, ok))
                    if ok:
                        self.respond(b'{"ok":true}')
                    else:
                        self.respond(b'{"code":"window_session_expired"}', status=403)

            with ThreadingHTTPServer(("127.0.0.1", 0), Handler) as server:
                thread = threading.Thread(target=server.serve_forever)
                thread.start()
                try:
                    result = subprocess.run([exe, f"http://127.0.0.1:{server.server_port}/"], capture_output=True, timeout=32)
                finally:
                    server.shutdown()
                    thread.join()
            self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
            self.assertIn(b"PASS heartbeat", result.stdout)
            self.assertEqual(reads, [("/local/ssh-hosts", False), ("/local/ssh-hosts", True)])
