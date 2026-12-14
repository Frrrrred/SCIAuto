"""Offline catalogue transport contracts. No test opens a network connection."""
from contextlib import contextmanager
from email.message import Message
from io import BytesIO
import socket
import ssl
from unittest import TestCase
from unittest.mock import Mock, patch

import local_bibliography as catalog
from sciauto import public_http as public


class Reply(BytesIO):
    def __init__(self, data=b"catalog", status=200, location=None):
        super().__init__(data)
        self.status = status
        self.headers = Message()
        if location:
            self.headers["Location"] = location
        if status == 429:
            self.headers["Retry-After"] = "29"


class TransportTests(TestCase):
    def resolve(self, *addresses):
        return [(socket.AF_INET, socket.SOCK_STREAM, 6, "", (ip,443)) for ip in addresses]

    def test_all_addresses_are_checked_before_opening_a_connection(self):
        for answers in (self.resolve("127.0.0.1"), self.resolve("8.8.8.8", "10.1.0.1"), []):
            with patch.object(public.socket, "getaddrinfo", return_value=answers), patch.object(public, "connection") as dial:
                meta, raw = catalog.fetch("https://paper.example/paper", 64)
                self.assertEqual((meta["status"], raw), (0, b""))
                dial.assert_not_called()

    def test_each_relative_or_external_redirect_gets_its_own_decision(self):
        calls = []
        responses = iter((Reply(status=302, location="/second"),
                          Reply(status=307, location="https://storage.example/result")))
        @contextmanager
        def connection(host, address, port, proxy):
            calls.append((host, address[0]))
            conn = Mock()
            conn.getresponse.return_value = next(responses)
            yield conn
        answers = [self.resolve("8.8.8.8"), self.resolve("1.1.1.1"), self.resolve("127.0.0.1")]
        with patch.object(public.socket, "getaddrinfo", side_effect=answers), patch.object(public, "connection", connection), patch.object(public, "configured_proxy", return_value=None):
            meta, raw = catalog.fetch("https://paper.example/start", 64)
        self.assertEqual(calls, [("paper.example","8.8.8.8"), ("paper.example","1.1.1.1")])
        self.assertEqual((meta["status"], raw), (0, b""))

    def test_http_status_and_body_limit_survive(self):
        conn = Mock()
        @contextmanager
        def connect(*args):
            yield conn
        with patch.object(public, "public_addresses", return_value=("8.8.8.8",)), patch.object(public, "connection", connect), patch.object(public, "configured_proxy", return_value=None):
            conn.getresponse.return_value = Reply(status=429)
            meta, _ = catalog.fetch("https://paper.example/limit", 64)
            self.assertEqual((meta["status"],meta["retryAfter"]), (429,"29"))
            conn.getresponse.return_value = Reply(b"12345")
            with self.assertRaises(ValueError):
                catalog.fetch("https://paper.example/large",4)

    def test_approved_address_and_original_tls_name_for_direct_and_connect(self):
        for proxy in (None, "http://proxy.example:8080"):
            target = Mock()
            target.getresponse.return_value = Reply()
            tunnel = Mock()
            context = Mock()
            context.wrap_socket.return_value = Mock()
            with (patch.object(public, "public_addresses", return_value=("8.8.8.8",)),
                  patch.object(public, "configured_proxy", return_value=proxy),
                  patch.object(public, "dial_ip") as dial,
                  patch.object(public.http.client, "HTTPConnection", side_effect=[target, tunnel]),
                  patch.object(public.ssl, "create_default_context", return_value=context)):
                meta, data = catalog.fetch("https://paper.example/data",64)
                self.assertEqual((meta["status"],data),(200,b"catalog"))
                if proxy:
                    dial.assert_not_called()
                    self.assertEqual(tunnel.set_tunnel.call_args.args, ("8.8.8.8",443))
                else:
                    self.assertEqual(dial.call_args.args, ("8.8.8.8",443))
                self.assertEqual(context.wrap_socket.call_args.kwargs["server_hostname"],"paper.example")
                self.assertEqual(target.request.call_args.kwargs["headers"]["Host"], "paper.example")

    def test_tls_and_unsupported_proxy_fail_without_direct_retry(self):
        with patch.object(public, "public_addresses", return_value=("8.8.8.8",)), patch.object(public, "configured_proxy", return_value="socks5://proxy.example:1080"), patch.object(public,"dial_ip") as direct:
            self.assertEqual(catalog.fetch("https://paper.example/page",64)[0]["status"],0)
            direct.assert_not_called()
        context = Mock()
        context.wrap_socket.side_effect = ssl.SSLCertVerificationError("fixture name mismatch")
        with patch.object(public, "public_addresses", return_value=("8.8.8.8",)), patch.object(public, "configured_proxy", return_value=None), patch.object(public,"dial_ip") as direct, patch.object(public.ssl,"create_default_context",return_value=context):
            meta, body = catalog.fetch("https://paper.example/page",64)
            self.assertEqual((meta["status"],body),(0,b""))
            direct.assert_called_once()

    def test_approved_dual_stack_and_invalid_proxy_configuration(self):
        addresses = ("2001:4860:4860::8888", "8.8.8.8")
        with (patch.object(public, "dial_ip", side_effect=[OSError("fixture"), Mock()]) as dial,
              patch.object(public.ssl, "create_default_context") as tls):
            with public.connection("paper.example", addresses, 443, None):
                pass
            self.assertEqual([call.args for call in dial.call_args_list], [(ip,443) for ip in addresses])
            tls.return_value.wrap_socket.assert_called_once()
        for proxy in ("http://proxy.example:0", "http://proxy.example:invalid", "http://["):
            with (patch.object(public, "public_addresses", return_value=addresses),
                  patch.object(public, "configured_proxy", return_value=proxy), patch.object(public,"dial_ip") as direct):
                self.assertEqual(catalog.fetch("https://paper.example/item", 64)[0]["status"], 0)
                direct.assert_not_called()
