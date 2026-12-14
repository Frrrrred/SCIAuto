from unittest import TestCase
from unittest.mock import Mock, patch
import json

from local_backend import Library  # Loads the same module paths as the desktop entry point.
import local_images


class OfficialImagesTests(TestCase):
    def test_restricted_project_key_uses_only_the_official_generation_endpoint(self):
        import local_openai_images as api
        conn=Mock()
        response=conn.getresponse.return_value
        response.status=200
        response.headers.get_content_type.return_value="application/json"
        response.read.return_value=b'{"data":[]}'
        dispatched=[]
        def send(write):
            self.assertTrue(conn.connect.called)
            dispatched.append(True)
            write()
        with patch.object(api,"connection",return_value=conn):
            raw=api.generate("scoped",dict(local_images.PARAMETERS,prompt="test"),send,
                             authority=lambda origin,model:origin=="https://api.openai.com" and model=="gpt-image-2")
        self.assertEqual(raw,b'{"data":[]}')
        self.assertEqual(dispatched,[True])
        args=conn.request.call_args.args
        self.assertEqual(args[:2],("POST","/v1/images/generations"))
        self.assertEqual(json.loads(args[2]),dict(local_images.PARAMETERS,prompt="test"))
        self.assertEqual(args[3]["Authorization"],"Bearer scoped")
        conn.close.assert_called_once()

    def test_system_proxy_tunnels_to_fixed_api_host(self):
        import local_openai_images as api
        with patch.object(api,"getproxies",return_value={"https":"http://127.0.0.1:8123"}), \
             patch.object(api,"proxy_bypass",return_value=False), patch.object(api,"HTTPSConnection") as connect:
            api.connection()
            connect.assert_called_once_with("127.0.0.1",8123,timeout=300)
            connect.return_value.set_tunnel.assert_called_once_with("api.openai.com",443)

    def test_invalid_response_and_redirect_are_not_followed(self):
        import local_openai_images as api
        from sciauto.catalog import ServiceResponseError
        resp=Mock()
        resp.headers.get_content_type.return_value="application/json"
        resp.read.return_value=b'{"error":{"type":"invalid_request_error"}}'
        for code,terminal in [(307,False),(401,True),(403,True),(429,True),(500,False),(408,False)]:
            resp.status=code
            with self.assertRaises(ServiceResponseError) as err:
                api.result(resp)
            self.assertEqual((err.exception.status,err.exception.terminal),(code,terminal))
        resp.status=200
        resp.headers.get_content_type.return_value="text/html"
        with self.assertRaises(ValueError):
            api.result(resp)

    def test_cloud_error_never_replays_to_the_proxy(self):
        import local_openai_images as api
        from sciauto.catalog import ServiceResponseError
        manager=Mock()
        manager.image_route_authority=lambda origin,model,kind,rev:(origin,model,kind,rev)==("https://api.openai.com","gpt-image-2","vault","fixture-rev")
        with patch.dict("os.environ",{"SCIAUTO_IMAGES_API_KEY":""}), patch("sciauto.image_credentials.revision",return_value="fixture-rev"), patch.object(api,"read",return_value="only-this-project"),patch.object(api,"generate",side_effect=ServiceResponseError(429,True)) as upload:
            with self.assertRaises(ServiceResponseError):
                local_images.request_image(manager,None,{"n":1},lambda fn:fn())
        upload.assert_called_once()
        manager.connect.assert_not_called()
