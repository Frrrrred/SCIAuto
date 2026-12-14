from base64 import b64encode
from contextlib import nullcontext
import hashlib
import json
from pathlib import Path
import struct
import tempfile
import unittest
from unittest.mock import Mock, patch
import zlib

from local_backend import Library
import local_images


def sample_png():
    def chunk(kind,data):
        return struct.pack(">I",len(data))+kind+data+struct.pack(">I",zlib.crc32(kind+data))
    header=struct.pack(">IIBBBBB",1024,1024,8,0,0,0,0)
    return b"\x89PNG\r\n\x1a\n"+chunk(b"IHDR",header)+chunk(b"IDAT",zlib.compress(bytes(1025*1024)))+chunk(b"IEND",b"")


class ProjectImageTests(unittest.TestCase):
    def setUp(self):
        root=Path(self.enterContext(tempfile.TemporaryDirectory()))
        from workbench.models import Endpoint
        self.lib=Library(root,[],Endpoint(str(root/"fixture.exe"),"0"*64,15721))
        self.project=self.lib.create("甲")["id"]
        self.other=self.lib.create("乙")["id"]
        self.intent="a"*32
        self.png=sample_png()
        self.lib.manager=Mock()
        self.lib.manager.connect.side_effect=AssertionError("fixture must never contact a relay")
        self.enterContext(patch.dict("os.environ",{"SCIAUTO_IMAGES_API_KEY":"isolated-test-key"}))
        source=local_images._provider_source(self.lib)
        self.lib.manager.image_route_authority=lambda origin,model,kind,rev:(kind,origin,model,rev)==source
        self.enterContext(patch.object(local_images.local_openai_images,"connection",
                                      side_effect=AssertionError("unrecorded network request")))


    def test_revoked_source_between_preflight_and_transport_is_unsent(self):
        conn=Mock()
        def rotate():
            self.lib.manager.image_route_authority=lambda *_:False
            return conn
        with patch.object(local_images.local_openai_images,"connection",side_effect=rotate):
            row=self.lib.generate_image(self.project,self.intent,"offline")
        self.assertEqual("failed",row["state"])
        conn.request.assert_not_called()
        with self.lib.selected(self.project) as (project,_,_),project.transaction() as db:
            self.assertEqual(0,db.execute("SELECT sent FROM image_attempts WHERE job=?",(self.intent,)).fetchone()[0])

    def test_generate_once_reopen_and_read_only_own_project(self):
        raw=json.dumps({"data":[{"b64_json":b64encode(self.png).decode()}]}).encode()
        def service(key,body,send,*,authority):
            self.assertEqual(key,"isolated-test-key")
            self.assertTrue(authority("https://api.openai.com","gpt-image-2"))
            self.assertFalse(authority("https://api.openai.com","incorrect"))
            self.assertEqual(("gpt-image-2","low","1024x1024",1),(body["model"],body["quality"],body["size"],body["n"]))
            send(lambda:None)
            return raw
        with patch.object(local_images.local_openai_images,"generate",side_effect=service) as outgoing:
            row=self.lib.generate_image(self.project,self.intent,"a blue planet")
            self.assertEqual("ready",row["state"])
            self.assertEqual(row,self.lib.generate_image(self.project,self.intent,"a blue planet"))
            self.assertEqual(1,outgoing.call_count)
        reopened=Library(self.lib.root,[])
        self.assertEqual([row],reopened.image_gallery(self.project)["items"])
        self.assertEqual(hashlib.sha256(self.png).hexdigest(),row["sha256"])
        self.assertEqual(b64encode(self.png).decode(),reopened.image_data(self.project,self.intent)["png"])
        self.assertEqual([],reopened.image_gallery(self.other)["items"])
        with self.assertRaises(KeyError):reopened.image_data(self.other,self.intent)
        with self.assertRaises(ValueError):reopened.generate_image(self.project,self.intent,"different")

    def test_malformed_http_reply_is_uncertain_and_cannot_be_replayed(self):
        from http.client import IncompleteRead
        def truncated(owner,body,send,**kwargs):
            send(lambda:None)
            raise IncompleteRead(b"",100)
        with patch.object(local_images.local_openai_images,"generate",side_effect=truncated) as outgoing:
            first=self.lib.generate_image(self.project,self.intent,"uncertain response")
            self.assertEqual(first["state"],"unknown")
            self.assertEqual(first,self.lib.generate_image(self.project,self.intent,"uncertain response"))
            outgoing.assert_called_once()

    def test_uncertain_transport_never_replays_or_publishes(self):
        def disconnect(key,body,send,*,authority):
            self.assertEqual(key,"isolated-test-key")
            self.assertTrue(authority("https://api.openai.com","gpt-image-2"))
            self.assertFalse(authority("https://api.openai.com","incorrect"))
            send(lambda:None)
            raise TimeoutError("connection ended")
        with patch.object(local_images.local_openai_images,"generate",side_effect=disconnect) as outgoing:
            row=self.lib.generate_image(self.project,self.intent,"a telescope")
            self.assertEqual("unknown",row["state"])
            self.assertEqual(row,self.lib.generate_image(self.project,self.intent,"a telescope"))
            self.assertEqual(1,outgoing.call_count)
        with self.assertRaises(KeyError):self.lib.image_data(self.project,self.intent)

    def test_reader_and_revocation_cannot_publish(self):
        from workbench.project import Lease, AccessDenied
        with self.lib.selected(self.project) as (p,lease,_):
            reader=Lease(lease.project,lease.sid,"reader",lease.generation)
            with self.assertRaises(AccessDenied):
                local_images.Gallery(p,reader).reserve(self.intent,"test")
            gallery=local_images.Gallery(p,lease)
            gallery.reserve(self.intent,"test")
            p.leave(lease)
            with self.assertRaises(AccessDenied):gallery.publish(self.intent,self.png)
        self.assertNotEqual("ready",self.lib.image_gallery(self.project)["items"][0]["state"])

    def test_malformed_images_cannot_be_published(self):
        for invalid in (self.png[:-11],b"other",self.png[:20],b""):
            payload=json.dumps({"data":[{"b64_json":b64encode(invalid).decode()}]}).encode()
            with self.subTest(invalid=invalid[:8]),self.assertRaises((ValueError,OSError,SyntaxError)):
                local_images.decode_image(payload)

    def test_cancelling_inflight_discards_image(self):
        def cancel(key,body,send,*,authority):
            self.assertEqual(key,"isolated-test-key")
            self.assertTrue(authority("https://api.openai.com","gpt-image-2"))
            self.assertFalse(authority("https://api.openai.com","incorrect"))
            send(lambda:None)
            self.lib.cancel_image(self.project,self.intent)
            return json.dumps({"data":[{"b64_json":b64encode(self.png).decode()}]}).encode()
        with patch.object(local_images.local_openai_images,"generate",side_effect=cancel):
            self.assertEqual("cancelled",self.lib.generate_image(self.project,self.intent,"a star")["state"])
        self.assertEqual("cancelled",self.lib.image_gallery(self.project)["items"][0]["state"])
        with self.assertRaises(KeyError):self.lib.image_data(self.project,self.intent)
