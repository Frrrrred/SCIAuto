"""Isolated loopback process used as the workbench by test_windows_reconnect."""
import hashlib
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
import os
from pathlib import Path
import sys
import time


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
        return self.server.url.read_text().split("#")[-1]

    def do_GET(self):
        if self.path == "/hosts?draft=1":
            self.respond(b"""<input><script type="module">
                import {bootstrapWindowAuth,rpcRequest} from '/rpc.js';
                bootstrapWindowAuth();window.readHosts=()=>rpcRequest('ssh-hosts');
                </script>""", "text/html")
        elif self.path == "/rpc.js":
            self.respond(Path("rpc.js").read_bytes(), "text/javascript")
        elif self.path == "/local/instance" and not self.headers.get("Authorization"):
            digest = hashlib.sha256(self.key().encode()).hexdigest()
            self.respond(json.dumps({"instance": digest}).encode())
        else:
            self.respond(b"", status=404)

    def do_POST(self):
        self.rfile.read(int(self.headers["Content-Length"]))
        ok = self.headers.get("Authorization") == "Bearer " + self.key()
        with Path("reads").open("a") as log:
            print(self.path, ok, file=log)
        if ok:
            self.respond(b'{"ok":true}')
        else:
            self.respond(b'{"code":"window_session_expired"}', status=403)


if __name__ == "__main__":
    port = int(sys.argv[sys.argv.index("--port") + 1])
    with ThreadingHTTPServer(("127.0.0.1", port), Handler) as server:
        server.timeout = 0.1
        server.url = Path(os.environ["SCIAUTO_BROWSER_URL_FILE"])
        crash = server.url.with_name("crash-once")
        first = not crash.exists()
        with Path("launches").open("a") as log:
            print(os.getpid(), file=log)
        server.url.write_text(f"http://127.0.0.1:{port}/#" + ("a" if first else "b") * 43)
        deadline = time.monotonic() + 45
        while time.monotonic() < deadline:
            server.handle_request()
            if first and crash.exists():
                os._exit(17)  # Leave the original record and bootstrap file intact.
