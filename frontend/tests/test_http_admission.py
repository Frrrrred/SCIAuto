"""Deterministic admission, deadline and lifecycle tests on task-owned inputs."""
import base64
import http.client
import tempfile
from pathlib import Path
import threading
import unittest
from unittest.mock import Mock, patch

import local_downloads
import local_server as server
import test_local_http as http_tests


class DeadlineTests(unittest.TestCase):
    def test_rejected_post_drains_only_small_bodies_with_a_short_deadline(self):
        handler = object.__new__(server.WorkbenchHandler)
        handler.inbound = Mock()
        handler.rfile = Mock()
        handler.headers = {"Content-Length": "123"}
        handler._drain_ready_post_bytes()
        handler.rfile.read.assert_called_once_with(123)
        self.assertLessEqual(handler.inbound.arm.call_args.args[0], .05)
        handler.headers = {"Content-Length": "65537"}
        handler._drain_ready_post_bytes()
        handler.rfile.read.assert_called_once()

    def test_absolute_header_and_body_clocks(self):
        sock = Mock()
        sock.gettimeout.return_value = None
        now = [20.]
        raw = server.Inbound(sock)
        with patch.object(server.time, "monotonic", side_effect=lambda: now[0]):
            raw.arm(10)
            now[0] += 5
            sock.recv_into.return_value = 1
            self.assertEqual(raw.readinto(bytearray(1)), 1)
            self.assertEqual(sock.settimeout.call_args.args, (5.,))
            now[0] += 5
            with self.assertRaises(TimeoutError):
                raw.readinto(bytearray(1))
            raw.arm(server.body_seconds(262145))
            self.assertEqual(raw.remaining(), 32)
            now[0] += 31
            raw.finish_phase()
            now[0] += 200
            self.assertIsNone(raw.remaining())
        self.assertEqual((server.body_seconds(0),server.body_seconds(262144),server.body_seconds(10**9)), (30,31,900))

    def test_thread_quota_precedes_dispatch_and_failed_start_returns_slot(self):
        with patch.object(server, "MAX_HANDLERS", 1), server.DesktopServer(("127.0.0.1",0), server.WorkbenchHandler) as srv:
            a, b = Mock(), Mock()
            with patch.object(server.ThreadingHTTPServer, "process_request") as start:
                srv.process_request(a, ("fixture", 1))
                srv.process_request(b, ("fixture", 2))
                self.assertEqual(start.call_count, 1)
                self.assertEqual(len(srv.active_requests), 1)
                b.close.assert_called_once()
                srv._release_request(a)
                start.side_effect = RuntimeError("fixture")
                with self.assertRaises(RuntimeError):
                    srv.process_request(a, ("fixture", 1))
                self.assertEqual(len(srv.active_requests), 0)
                self.assertTrue(srv.handlers.acquire(False))
                srv.handlers.release()


class RealLocalRequests(unittest.TestCase):
    setUp = http_tests.DesktopHTTPTests.setUp
    request = http_tests.DesktopHTTPTests.request

    def test_rejection_does_not_wait_for_missing_body(self):
        for path, expected in [("/local/projects", 403), ("/safe-mode", 401)]:
            client = http.client.HTTPConnection(*self.server.server_address, timeout=2)
            self.addCleanup(client.close)
            client.request("POST", path, b"{", headers=self.headers | {
                "Authorization": "Bearer expired", "Content-Length": "512"})
            reply = client.getresponse()
            self.assertEqual(reply.status, expected)
            self.assertTrue(reply.will_close)
            reply.read()
            client.close()

    def test_stream_quota_normal_request_and_shutdown(self):
        srv = self.server
        srv.streams = threading.BoundedSemaphore(1)
        conn = http.client.HTTPConnection(*srv.server_address, timeout=3)
        self.addCleanup(conn.close)
        conn.request("GET", "/local/events?timeout=12", headers=self.headers)
        stream = conn.getresponse()
        self.addCleanup(stream.close)
        self.assertEqual(stream.status,200)
        self.assertTrue(stream.readline().startswith(b": connected"))
        self.assertEqual(self.request("GET", "/local/events?once=1", None)[0],503)
        status, project = self.request("POST", "/local/create", {"name":"quota"})
        self.assertEqual(status,200)
        data = b"a" * (512 * 1024)
        status, response = self.request("POST", "/local/stage-attachment",
                                        {"project":project["id"],"name":"data.bin","encoded":base64.b64encode(data).decode()})
        self.assertEqual((status,response["attachment"]["size"]), (200,len(data)))
        self.assertEqual(self.request("POST", "/local/quit", {})[0],200)
        stream.read()
        srv.server_close()
        self.assertEqual(len(srv.active_requests), 0)
        self.assertTrue(srv.streams.acquire(False))
        srv.streams.release()

    def test_static_output_has_bounded_write_and_sse_input_clock_is_clear(self):
        observed = []
        original = server.LocalRenderer.do_GET
        def static(handler):
            observed.append(handler.connection.gettimeout())
            return original(handler)
        with patch.object(server.LocalRenderer, "do_GET", static):
            self.assertEqual(self.request("GET", "/")[0], 200)
        self.assertEqual(observed, [server.WRITE_TIMEOUT])
        original_stream = self.server.library.stream_events
        def subscribe(handler):
            with patch.object(server.time, "monotonic", return_value=10**12):
                self.assertIsNone(handler.inbound.remaining())
            return original_stream(handler)
        with patch.object(self.server.library, "stream_events", subscribe):
            self.assertEqual(self.request("GET", "/local/events?once=1")[0], 200)

    def test_binary_deadline_prevents_publication(self):
        with tempfile.TemporaryDirectory() as folder:
            previous = Path(folder) / "data.txt"
            previous.write_bytes(b"previous")
            lib = self.server.library
            with patch.object(local_downloads, "pick_directory", return_value=folder):
                chosen = local_downloads.settings(lib, "choose", local_downloads.settings(lib, "read", None)["version"])
            client = http.client.HTTPConnection(*self.server.server_address, timeout=3)
            self.addCleanup(client.close)
            with patch.object(server.WorkbenchHandler, "body_finished", side_effect=TimeoutError("fixture deadline")):
                client.request("POST", "/local/save-download", b"new", headers=self.headers | {
                    "Content-Type": "application/octet-stream", "X-SCIAuto-Name": "data.txt",
                    "X-SCIAuto-Folder": chosen["version"]})
                reply = client.getresponse()
                self.assertEqual(reply.status, 408)
                reply.read()
            self.assertEqual(list(Path(folder).iterdir()), [previous])
            self.assertEqual(previous.read_bytes(), b"previous")

    def test_long_business_no_longer_has_an_input_deadline(self):
        observed = []
        original = server.WorkbenchHandler.body_finished
        def completed(handler):
            original(handler)
            observed.append(handler.inbound)
        def slow_business():
            with patch.object(server.time, "monotonic", return_value=10**12):
                self.assertIsNone(observed[-1].remaining())
            return {"done": True}
        self.server.routes["/local/business-fixture"] = (slow_business, ())
        with patch.object(server.WorkbenchHandler, "body_finished", completed):
            self.assertEqual(self.request("POST", "/local/business-fixture", {}), (200, {"done":True}))

    def test_legal_body_and_complete_read_before_business(self):
        observed = []
        def receive(args):
            observed.append(len(args))
            return {"length": len(args)}
        self.server.routes["/local/fixture"] = (receive, ("content",))
        content = "w" * 270000
        self.assertEqual(self.request("POST", "/local/fixture", {"content":content}), (200,{"length":len(content)}))
        with patch.object(server.WorkbenchHandler,"body_finished", side_effect=TimeoutError("fixture deadline")):
            status, _ = self.request("POST","/local/fixture",{"content":"x"})
        self.assertGreaterEqual(status,400)
        self.assertEqual(observed, [len(content)])
