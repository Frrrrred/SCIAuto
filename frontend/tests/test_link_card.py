from unittest import TestCase
from unittest.mock import patch

import local_link_card as card


class LinkCardTests(TestCase):
    def test_page_metadata_and_relative_thumbnail(self):
        bodies=[("text/html",b'<title>Fallback</title><meta property="og:title" content="Paper 5"><meta name="description" content="A &amp; B"><meta property="og:image" content="/thumb.png">',"https://example.org/paper"),("image/png",b'\x89PNG\r\n\x1a\nfixture',"https://example.org/thumb.png")]
        with patch.object(card,"resource",side_effect=bodies) as fetch:
            data=card.preview("https://example.org/paper")
        self.assertEqual(("Paper 5","A & B"),(data["title"],data["description"]))
        self.assertTrue(data["image"].startswith("data:image/png;base64,"))
        self.assertEqual("https://example.org/thumb.png",fetch.call_args.args[0])

    def test_http_redirect_and_html_through_the_actual_client(self):
        from http.server import BaseHTTPRequestHandler,HTTPServer
        import socket
        from threading import Thread
        class Page(BaseHTTPRequestHandler):
            def log_message(self,*args):
                pass
            def do_GET(self):
                if self.path=="/":
                    self.send_response(302)
                    self.send_header("Location","/paper")
                else:
                    self.send_response(200)
                    self.send_header("Content-Type","text/html")
                self.end_headers()
                self.wfile.write(b"<title>Offline page</title>")
        with HTTPServer(("127.0.0.1",0),Page) as server:
            thread=Thread(target=server.serve_forever,daemon=True)
            thread.start()
            connect=socket.create_connection
            try:
                with patch.object(card,"public_ip",return_value="127.0.0.1"),patch.object(socket,"create_connection",side_effect=lambda addr,timeout:connect(server.server_address,timeout)):
                    self.assertEqual("Offline page",card.preview("http://fixture.invalid/")["title"])
            finally:
                server.shutdown()
                thread.join(3)

    def test_invalid_webpage_addresses_are_rejected(self):
        for url in ("data:hi","http://a:1234/","https://a:b@host/","\nfoo",None):
            with self.subTest(url=url),self.assertRaises(ValueError):
                card.endpoint(url)

    def test_private_url_shows_host_without_connecting(self):
        with patch("socket.create_connection") as connect:
            data=card.preview("http://127.0.0.1/paper")
        self.assertEqual({"host":"127.0.0.1"},data)
        connect.assert_not_called()
