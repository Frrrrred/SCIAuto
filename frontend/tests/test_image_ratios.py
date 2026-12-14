"""Image request geometry, atomic receipt validation, and legacy project semantics."""
import unittest
from unittest.mock import patch
import local_images
from test_image_counts import QuantityTests as Cases
from test_image_references import sample,upload

class RatioTests(unittest.TestCase):
    setUp=Cases.setUp
    fixture=Cases.fixture

    def submit(self,ratio,count=1,refs=None):
        return self.lib.generate_image_batch(self.project,self.intent,"geometry",count,refs or [],ratio)

    def test_formats_and_replay(self):
        for i,(ratio,dims,wire) in enumerate([("auto",(800,640),"auto"),("1:1",(1024,1024),"1024x1024"),("16:9",(1536,864),"1536x864"),("9:16",(864,1536),"864x1536")]):
            self.intent=str(i+1)*32
            refs=[upload(sample())] if i==3 else []
            with self.fixture([sample(size=dims)]) as upstream:
                row=self.submit(ratio,refs=refs)
                self.assertEqual(("ready",ratio),(row["state"],row["aspectRatio"]))
                self.assertEqual(wire,upstream.call_args.args[1]["size"])
                self.assertEqual(row,self.submit(ratio,refs=refs))
                with self.assertRaises(ValueError):self.submit("1:1" if ratio!="1:1" else "auto",refs=refs)
                upstream.assert_called_once()
            self.assertEqual(ratio,self.lib.image_gallery(self.project)["items"][0]["aspectRatio"])

    def test_unsupported_never_creates_job(self):
        with self.fixture([]) as upstream:
            for invalid in ["4:3","",None,3,[]]:
                with self.assertRaisesRegex(ValueError,"不支持"):self.submit(invalid)
            self.assertEqual([],self.lib.image_gallery(self.project)["items"])
            upstream.assert_not_called()

    def test_mixed_geometry_batch_keeps_no_partial_png(self):
        with self.fixture([sample(size=(1536,864)),sample(size=(864,1536))]) as upstream:
            row=self.submit("16:9",2)
            self.assertEqual("unknown",row["state"])
            self.assertIn("864",row["detail"])
            with self.assertRaises(KeyError):self.lib.image_data(self.project,self.intent)
            self.assertEqual(row,self.submit("16:9",2))
            upstream.assert_called_once()

    def test_auto_resource_limits_and_exact_pixels(self):
        from local_image_geometry import check_pixels
        for value in [(4096,2048),(2048,4096),(17,19)]:check_pixels(value,"auto")
        for value in [(4097,16),(16,4097),(4096,2049)]:
            with self.assertRaises(ValueError):check_pixels(value,"auto")
        with self.assertRaises(ValueError):check_pixels((1280,720),"16:9")

    def test_old_database_before_and_after_first_write(self):
        with self.lib.selected(self.project) as (p,l,_):
            g=local_images.Gallery(p,l)
            with g.access(write=True) as db:
                db.execute("""CREATE TABLE image_jobs(actor TEXT,id TEXT,generation INTEGER,prompt TEXT,model TEXT,state TEXT,detail TEXT DEFAULT '',sha256 TEXT,png BLOB, PRIMARY KEY(actor,id))""")
                db.execute("INSERT INTO image_jobs(actor,id,generation,prompt,model,state) VALUES(?,?,?,?,?,?)",(l.sid,self.intent,l.generation,"geometry",local_images.MODEL,"pending"))
            self.assertEqual("1:1",g.list()[0]["aspectRatio"])
            with self.assertRaises(ValueError):self.submit("auto")
            self.assertFalse(g.reserve(self.intent,"geometry")[0])

    def test_http_fields_and_legacy_client(self):
        from io import BytesIO
        from types import SimpleNamespace
        from email.message import Message
        import json
        from local_server import WorkbenchHandler
        fields=("project","intent","prompt","count","references","aspectRatio")
        body=dict(zip(fields,["p",self.intent,"sample",1,[],"9:16"]))
        def parse(data, path="/local/generate-image-batch",keys=fields,mime="application/json",length=None):
            payload=json.dumps(data).encode()
            headers=Message()
            headers["Content-Length"]=str(len(payload) if length is None else length)
            headers["Content-Type"]=mime
            message=SimpleNamespace(path=path,headers=headers,rfile=BytesIO(payload))
            return WorkbenchHandler.arguments(message,keys)
        self.assertEqual("9:16",parse(body)[-1])
        del body["aspectRatio"]
        self.assertEqual("1:1",parse(body)[-1])
        self.assertEqual(list(body.values()),parse(body,"/local/other",fields[:-1]))
        for data in ([],dict(body,extra=1)):
            with self.assertRaises(ValueError):parse(data)
        for kwargs in ({"length":1},{"mime":"text/plain"}):
            with self.assertRaises(ValueError):parse(body,**kwargs)

del Cases
