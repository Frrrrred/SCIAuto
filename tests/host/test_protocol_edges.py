from ctypes import wintypes
import ctypes
import hashlib
from io import BytesIO
import os
from pathlib import Path
import unittest

from sciauto.catalog import CatalogError, _body, _headers, _line, fetch_catalog, is_terminal_error, parse_catalog
from sciauto.messages import MessageError, parse_reply, qualify_echo
from test_messages import EchoService, stream
from test_transport import local_service


class CatalogueBoundaries(unittest.TestCase):
    def test_body_limit_is_inclusive_under_every_supported_framing(self):
        for data, headers in ((b"xy", {}), (b"xy", {b"content-length": [b"2"]}),
                              (b"1\r\nx\r\n1\r\ny\r\n0\r\n\r\n", {b"transfer-encoding": [b"chunked"]})):
            self.assertEqual(b"xy", _body(BytesIO(data), headers, 2))
            with self.assertRaises(CatalogError):
                _body(BytesIO(data), headers, 1)
        for headers in ({b"content-length": [b"1", b"1"]},
                        {b"transfer-encoding": [b"chunked"], b"content-length": [b"1"]},
                        {b"content-length": [b"bad"]}):
            with self.assertRaises(CatalogError):
                _body(BytesIO(b"x"), headers, 1)
        for key in (b"Content-Length:1", b"Transfer-Encoding:chunked"):
            with self.assertRaises(CatalogError):
                _body(BytesIO(b"0\r\n" + key + b"\r\n\r\n"), {b"transfer-encoding": [b"chunked"]}, 4)

    def test_header_line_and_total_byte_boundaries(self):
        line = b"x:" + b"a" * 8188 + b"\r\n"
        self.assertEqual(line[:-2], _line(BytesIO(line)))
        self.assertEqual(8, len(_headers(BytesIO(line * 8 + b"\r\n"))[b"x"]))
        for data in (line[:-2] + b"!\r\n", b"bad name:v\r\n\r\n",
                     b"invalid\r\n\r\n", line * 8 + b"x:x\r\n\r\n"):
            with self.assertRaises(CatalogError):
                _headers(BytesIO(data))

    def test_catalogue_shape_and_exact_entity_limit(self):
        limit = 1 << 20
        exact = b'{"data":[]}'.ljust(limit, b" ")
        self.assertEqual((), parse_catalog(exact))
        for data in (exact + b" ", b'{"data":[1]}', b'{"data":{}}', b'{"data":[{"type":"wrong","id":"a"}]}',
                     b'{"data":[{"type":"model","id":""}]}', b"[]"):
            with self.assertRaises(CatalogError):
                parse_catalog(data)
        for bad in ([], {"type": "result", "error": {"type": "api_error"}},
                    {"type": "error", "error": {"type": "stream_truncated"}}):
            self.assertFalse(is_terminal_error(bad))


class MessageBoundaries(unittest.TestCase):
    def test_first_round_requires_exactly_the_approved_tool(self):
        good = {"type": "tool_use", "id": "id", "name": "sciauto_echo", "input": {}}
        for block, reason in ((good, "max_tokens"), ({**good, "name": "other"}, "tool_use"),
                              ({**good, "input": {"x": 1}}, "tool_use"), ({"type": "text"}, "tool_use")):
            service = EchoService()
            def first(body, receipt):
                receipt.write_attempted = receipt.http_complete = True
                return stream(block, [], reason)
            service.post = first
            receipts = []
            with self.assertRaises(MessageError):
                qualify_echo(service, receipts)
            self.assertEqual(1, len(receipts))
            self.assertTrue(receipts[0].message_complete)

    def test_second_round_requires_closed_http_and_exact_text(self):
        for fault in ("wrong-text", "wrong-stop", "extra-call", "no-write", "no-http", "success"):
            service = EchoService()
            original = service.post
            def post(body, receipt):
                data = original(body, receipt)
                if service.sent == 1:
                    return data
                if fault == "wrong-text":
                    return stream({"type": "text", "text": "wrong"}, [], "end_turn")
                if fault == "wrong-stop":
                    return data.replace(b"end_turn", b"max_tokens")
                if fault == "extra-call":
                    return stream({"type": "tool_use", "id": "id", "name": "sciauto_echo", "input": {}}, [], "end_turn")
                receipt.write_attempted = fault != "no-write"
                receipt.http_complete = fault != "no-http"
                return data
            service.post = post
            if fault == "success":
                self.assertEqual({"messages_sent": 2, "tool_calls": 1, "round_tool_counts": [1, 0],
                                  "answer_matched": True}, qualify_echo(service, []))
            else:
                with self.subTest(fault=fault), self.assertRaises(MessageError):
                    qualify_echo(service, [])
            self.assertEqual(2, service.sent)

    def test_response_indexes_names_and_roles(self):
        data = stream({"type": "text"}, [], "end_turn")
        last = str((1 << 20) - 1).encode()
        self.assertEqual("end_turn", parse_reply(data.replace(b'"index": 0', b'"index": ' + last), "gpt-6.1-sol")[0])
        for before, after in ((b'"index": 0', b'"index": 1048576'), (b'"index": 0', b'"index": false'),
                              (b'"assistant"', b'"user"'), (b'"role":', b'"content":[{}],"role":'),
                              (b"event: message_start", b"event: ping"), (b'"type": "message_start"', b'"type": 10')):
            with self.subTest(after=after), self.assertRaises(MessageError):
                parse_reply(data.replace(before, after), "gpt-6.1-sol")


@unittest.skipUnless(os.name == "nt", "requires Windows TCP process ownership")
class WindowsOwnerBoundary(unittest.TestCase):
    def test_pinned_process_owns_real_synthetic_loopback_peer(self):
        from sciauto.windows_manager import WindowsManager, ManagerIdentityError
        image = ctypes.create_unicode_buffer(32768)
        kernel = ctypes.WinDLL("kernel32", winmode=0x800)
        kernel.GetModuleFileNameW.argtypes = [wintypes.HMODULE, wintypes.LPWSTR, wintypes.DWORD]
        self.assertGreater(kernel.GetModuleFileNameW(None, image, len(image)), 0)
        path = Path(image.value)
        with path.open("rb") as handle:
            digest = hashlib.file_digest(handle, "sha256").hexdigest()
        with local_service() as (fixture, paths):
            with self.assertRaises(ManagerIdentityError), WindowsManager(path, "0" * 64, fixture.port):
                self.fail("untrusted image accepted")
            with WindowsManager(path, digest, fixture.port) as manager:
                self.assertEqual(os.getpid(), manager.pid)
                self.assertEqual((EchoService.selection,), fetch_catalog(manager))
            self.assertIsNone(manager.handle)
            self.assertEqual([("GET", "/v1/models")], paths)
