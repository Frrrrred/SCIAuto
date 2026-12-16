"""Transport regressions use loopback peers and disposable credentials only."""
import os
import shutil
import socket
import ssl
import subprocess
import sys
import tempfile
import threading
import time
import unittest
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from unittest.mock import patch

import local_mcp
import local_mcp_sse
import local_mcp_stream as wire
import local_ssh_transport as ssh


class TransportBoundaries(unittest.TestCase):
    def test_registered_https_default_port(self):
        self.assertEqual(local_mcp_sse.endpoint_path("https://service.invalid/sse",
                         "https://service.invalid:443/events"), "/events")

    @unittest.skipUnless(shutil.which("openssl"), "requires openssl")
    def test_https_sse_verifies_peer_before_get_and_post(self):
        seen = []
        class Peer(BaseHTTPRequestHandler):
            def do_GET(self):
                seen.append(("GET", self.headers.get("Authorization")))
                self.send_response(200)
                self.send_header("Content-Type", "text/event-stream")
                self.end_headers()
                self.wfile.write(b'event: endpoint\ndata: /post\n\nevent: message\ndata: {"jsonrpc":"2.0","id":1,"result":{}}\n\n')
            def do_POST(self):
                seen.append(("POST", self.headers.get("Authorization")))
                self.rfile.read(int(self.headers["Content-Length"]))
                self.send_response(202)
                self.end_headers()
            def log_message(self, *args):
                pass

        with tempfile.TemporaryDirectory() as tmp:
            cert, key = (Path(tmp) / k for k in ("cert.pem", "key.pem"))
            config = Path(tmp) / "openssl.cnf"
            config.write_text("[req]\ndistinguished_name=dn\n[dn]\n", encoding="ascii")
            subprocess.run(["openssl","req","-config",str(config),"-x509","-newkey","rsa:2048","-nodes","-days","1","-subj","/CN=localhost",
                            "-addext","subjectAltName=DNS:localhost","-keyout",str(key),"-out",str(cert)],
                           check=True, capture_output=True)
            with ThreadingHTTPServer(("127.0.0.1",0), Peer) as server:
                ctx = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
                ctx.load_cert_chain(cert, key)
                server.socket = ctx.wrap_socket(server.socket, server_side=True)
                thread = threading.Thread(target=server.serve_forever, daemon=True)
                thread.start()
                def exchange(host):
                    cfg = {"url":f"https://{host}:{server.server_port}/sse","type":"sse"}
                    session = local_mcp_sse.Legacy(cfg,lambda:None,{"Authorization":"synthetic"},local_mcp.address(cfg))
                    try:
                        return session.exchange("initialize")
                    finally:
                        session.close()
                try:
                    with self.assertRaises((ValueError,OSError)):
                        exchange("localhost")
                    self.assertEqual(seen, [])
                    with patch.dict(os.environ, SSL_CERT_FILE=str(cert)):
                        with self.assertRaises((ValueError,OSError)):
                            exchange("127.0.0.1")
                        self.assertEqual(seen, [])
                        self.assertEqual(exchange("localhost"), {})
                    self.assertEqual(seen, [("GET","synthetic"),("POST","synthetic")])
                finally:
                    server.shutdown()
                    thread.join()

    def test_slow_normal_responses_share_one_deadline(self):
        class SlowPeer(BaseHTTPRequestHandler):
            def handle_reply(self, media, data):
                self.send_response(200)
                self.send_header("Content-Type", media)
                self.end_headers()
                try:
                    for char in data:
                        self.wfile.write(bytes([char]))
                        time.sleep(0.02)
                except OSError:
                    pass
            def do_GET(self):
                self.handle_reply("text/event-stream", b"event: endpoint\ndata: /post\n\n")
            def do_POST(self):
                self.rfile.read(int(self.headers["Content-Length"]))
                self.handle_reply("application/json", b'{"jsonrpc":"2.0","id":1,"result":{}}')
            def log_message(self, *args):
                pass

        with ThreadingHTTPServer(("127.0.0.1", 0), SlowPeer) as server:
            thread = threading.Thread(target=server.serve_forever, daemon=True)
            thread.start()
            try:
                for kind in ("sse", "http"):
                    cfg = {"type":kind, "url":f"http://127.0.0.1:{server.server_port}/mcp"}
                    session = (local_mcp.Session(cfg, lambda: None) if kind == "http" else
                               local_mcp_sse.Legacy(cfg, lambda: None, {}, local_mcp.address(cfg)))
                    with self.subTest(kind=kind), patch.object(wire, "TIMEOUT", 0.15):
                        start = time.monotonic()
                        try:
                            with self.assertRaisesRegex(wire.McpFailure, "超时"):
                                session.exchange("initialize")
                            self.assertLess(time.monotonic() - start, 0.55)
                        finally:
                            session.close()
            finally:
                server.shutdown()
                thread.join()

    def test_deadline_interrupts_blocked_read(self):
        left, right = socket.socketpair()
        with left, right, left.makefile("rb") as stream:
            deadline = wire.Deadline(0.08)
            # Windows shutdown() may leave an outstanding recv asleep.
            guard = threading.Timer(1.5,right.close)
            started = time.monotonic()
            guard.start()
            try:
                with self.assertRaises(TimeoutError):
                    with deadline.interrupt(left):
                        stream.readline()
            finally:
                guard.cancel()
                guard.join()
            self.assertLess(time.monotonic()-started,1.25)
            self.assertIsNone(left.gettimeout())
            self.assertFalse(left._closed)

    def test_ssh_stream_limits_and_reap(self):
        def run(code, limit, timeout=5):
            with patch.object(ssh, "arguments", return_value=([sys.executable,"-I","-c"], dict(os.environ))):
                return ssh.exchange({}, "", code, b"", timeout, stdout_limit=limit)
        self.assertEqual(run("print('ok')", 16).strip(), b"ok")
        self.assertEqual(len(run("import sys;sys.stdout.buffer.write(b'a'*65536)", 65536)), 65536)
        with self.assertRaises(ssh.InvalidProfile):
            run("import sys;sys.exit(7)", 16)
        with self.assertRaisesRegex(ssh.InvalidProfile, "上限"):
            run("import sys;sys.stderr.write('diagnostic');sys.stdout.buffer.write(b'a'*33)", 32)
        for channel,cap in [("stdout",32),("stderr",ssh.STDERR_LIMIT)]:
            with self.subTest(channel=channel), self.assertRaisesRegex(ssh.InvalidProfile,"上限"):
                run("import sys; sys."+channel+".buffer.write(b'x'*"+str(cap+1)+")",32)
        with self.assertRaisesRegex(ssh.InvalidProfile,"超时"):
            run("import time;time.sleep(2)",16,0.1)
