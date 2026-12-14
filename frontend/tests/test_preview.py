from http.client import HTTPConnection
from http.server import ThreadingHTTPServer
from pathlib import Path
from tempfile import TemporaryDirectory
from threading import Thread
import unittest
from unittest.mock import patch

import preview


class PreviewTests(unittest.TestCase):
    def serve(self, root):
        server = self.enterContext(ThreadingHTTPServer(("127.0.0.1", 0), preview.handler(root)))
        thread = Thread(target=server.serve_forever, kwargs={"poll_interval":0.01})
        thread.start()
        self.addCleanup(thread.join)
        self.addCleanup(server.shutdown)
        conn = HTTPConnection(*server.server_address, timeout=4)
        self.addCleanup(conn.close)
        return conn

    def test_static_site_never_serves_unverified_replacements_or_missing_files(self):
        root = Path(self.enterContext(TemporaryDirectory()))
        script = root / "app.js"
        script.write_bytes(b"let app=1")
        conn = self.serve(root)
        script.write_bytes(b"let app=2")
        conn.request("GET", "/app.js")
        response = conn.getresponse()
        self.assertEqual(response.status, 404)
        self.assertNotIn(b"let app=2", response.read())
        script.unlink()
        conn.request("GET", "/app.js")
        self.assertEqual(conn.getresponse().status, 404)

    def test_conditional_get_needs_no_file_read_or_compression(self):
        import hashlib
        root = Path(self.enterContext(TemporaryDirectory()))
        payload = b"const sample=1;\n" * 1024
        (root / "chunk.js").write_bytes(payload)
        conn = self.serve(root)
        etag = '"' + hashlib.sha256(payload).hexdigest() + '"'
        with patch.object(Path, "read_bytes", autospec=True, return_value=payload) as read:
            conn.request("GET", "/chunk.js", headers={"If-None-Match":etag,"Accept-Encoding":"gzip"})
            response = conn.getresponse()
            self.assertEqual(response.status, 304)
            self.assertEqual(response.read(), b"")
            read.assert_not_called()

    def test_concurrent_request_burst_reuses_verified_bytes_within_budget(self):
        from concurrent.futures import ThreadPoolExecutor
        from collections import OrderedDict
        import gzip
        root = Path(self.enterContext(TemporaryDirectory()))
        data = b"export const stable = 1234;\n" * 500
        target = root / "stable.js"
        target.write_bytes(data)
        digest = preview.renderer.sha(data)
        with (patch.object(preview, "_ASSET_MEM_CACHE", OrderedDict()),
              patch.object(preview, "_cache_size", 0),
              patch.object(preview, "_CACHE_MAX_BYTES", len(data)),
              patch.object(preview.gzip, "compress", wraps=gzip.compress) as compress,
              ThreadPoolExecutor(max_workers=8) as pool):
            results = list(pool.map(lambda _: preview._load_asset_entry(target, digest, True), range(32)))
            self.assertEqual(compress.call_count, 1)
            self.assertEqual({gzip.decompress(payload) for payload, packed in results if packed}, {data})
            self.assertEqual(preview._load_asset_entry(target, digest, False), (data, False))
            self.assertEqual(preview._cache_size, len(data))
            self.assertEqual(len(preview._ASSET_MEM_CACHE), 1)

    def test_page_route_assets_and_network_isolation(self):
        root = Path(self.enterContext(TemporaryDirectory()))
        (root / "index.html").write_bytes(b"<title>fixture</title>")
        (root / "chunk.js").write_bytes(b"export default 42;")
        conn = self.serve(root)
        for path, accept, status, body in [
            ("/project/demo", "text/html", 200, b"<title>fixture</title>"),
            ("/chunk.js", "*/*", 200, b"export default 42;"),
            ("/missing.js", "*/*", 404, None),
            ("/..%2Foutside", "text/html", 404, None),
            ("/bad%5Cname", "text/html", 404, None),
            ("/D:bad", "text/html", 404, None),
            ("/absent", "*/*", 404, None),
            ("/missing.css", "text/html", 404, None),
        ]:
            conn.request("GET", path, headers={"Accept": accept})
            reply = conn.getresponse()
            self.assertEqual(status, reply.status)
            actual = reply.read()
            if body is not None:
                self.assertEqual(body, actual)
                self.assertIn("connect-src 'self'", reply.getheader("Content-Security-Policy"))
                if path.endswith(".js"):
                    self.assertIn("javascript", reply.getheader("Content-Type"))

    def test_etag_304_gzip_and_immutable_cache_headers(self):
        import gzip

        root = Path(self.enterContext(TemporaryDirectory()))
        (root / "index.html").write_bytes(b"<title>fixture</title>")
        big_js = b"export const payload = '" + (b"scientific-token-" * 120) + b"';\n"
        (root / "assets").mkdir()
        (root / "assets" / "vendor-Ab12Cd34.js").write_bytes(big_js)
        (root / "assets" / "sciauto-app.js").write_bytes(big_js)
        conn = self.serve(root)

        conn.request("GET", "/assets/vendor-Ab12Cd34.js", headers={"Accept-Encoding": "gzip"})
        rep = conn.getresponse()
        body = rep.read()
        self.assertEqual(rep.status, 200)
        self.assertEqual(rep.getheader("Content-Encoding"), "gzip")
        self.assertIn("immutable", rep.getheader("Cache-Control"))
        self.assertEqual(gzip.decompress(body), big_js)
        etag = rep.getheader("ETag")
        self.assertTrue(etag and etag.startswith('"'))

        conn.request("GET", "/assets/vendor-Ab12Cd34.js", headers={"If-None-Match": etag})
        rep304 = conn.getresponse()
        self.assertEqual(rep304.status, 304)
        self.assertEqual(rep304.read(), b"")

        conn.request("GET", "/assets/sciauto-app.js")
        rep_app = conn.getresponse()
        rep_app.read()
        self.assertEqual(rep_app.status, 200)
        self.assertEqual(rep_app.getheader("Cache-Control"), "no-cache")
