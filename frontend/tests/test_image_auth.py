from unittest import TestCase
from unittest.mock import patch
from local_backend import Library
import local_images

class ImageAuth(TestCase):
    def setUp(self):
        import os
        from http.server import ThreadingHTTPServer, BaseHTTPRequestHandler
        from sciauto.route_policy import register_gateway, unregister_gateway
        from types import SimpleNamespace
        server=ThreadingHTTPServer(("127.0.0.1",0),BaseHTTPRequestHandler)
        self.addCleanup(server.server_close)
        register_gateway(server)
        self.addCleanup(unregister_gateway,server)
        self.owner=SimpleNamespace(port=server.server_port,pid=os.getpid())

    def test_images_authorization_on_one_wire_request(self):
        from types import SimpleNamespace
        with patch.dict("os.environ",{"SCIAUTO_IMAGES_API_KEY":"image-test"}),patch.object(local_images,"exchange_packet") as wire:
            local_images.generate_bytes(self.owner,{"n":1},lambda send:send())
        header,body=wire.call_args.args[1].split(b"\r\n\r\n",1)
        self.assertIn(b"\r\nAuthorization: Bearer image-test\r\n",header)
        self.assertNotIn(b"image-test",body)
        self.assertEqual(1,wire.call_count)

    def test_fixture_endpoint_never_receives_host_proxy_key(self):
        from types import SimpleNamespace
        with patch.dict("os.environ",{"SCIAUTO_IMAGES_API_KEY":"host-fixture-test"}), patch.object(local_images,"exchange_packet") as wire:
            local_images.generate_bytes(self.owner,{"n":1},lambda send:send(),use_proxy_key=False)
        self.assertNotIn(b"Authorization:",wire.call_args.args[1])

    def test_only_explicit_scoped_key_is_used(self):
        with patch.dict("os.environ",{"OPENAI_API_KEY":"unrelated","SCIAUTO_IMAGES_API_KEY":""}):
            self.assertEqual("",local_images.image_authorization())
        from secrets import token_hex
        scoped_key = token_hex(16)
        with patch.dict("os.environ",{"SCIAUTO_IMAGES_API_KEY":scoped_key}):
            self.assertEqual('Authorization: Bearer ' + scoped_key + '\r\n',local_images.image_authorization())
        for bad in ["a\nb","a b","密钥"]:
            with patch.dict("os.environ",{"SCIAUTO_IMAGES_API_KEY":bad}),self.assertRaises(ValueError):
                local_images.image_authorization()
