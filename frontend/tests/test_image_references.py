import base64
import io
import unittest
from email.parser import BytesParser
from email.policy import default
from unittest.mock import patch
import test_project_images as old
from local_backend import Library
import local_images
import local_image_references as refs


def sample(color="blue", fmt="PNG", size=(9, 5)):
    blob=io.BytesIO()
    local_images.decoder().new("RGB",size,color).save(blob,fmt)
    return blob.getvalue()


def upload(raw, mime="image/png"):
    return {"encoded":base64.b64encode(raw).decode(), "mime":mime}


class ReferenceTests(unittest.TestCase):
    setUp=old.ProjectImageTests.setUp

    def test_delivery_and_isolation(self):
        from json import dumps
        first,other=sample(),sample("red")
        reply=dumps({"data":[{"b64_json":base64.b64encode(self.png).decode()}]}).encode()
        def receive(owner,body,dispatch,**kwargs):
            path,mime,packet=refs.packet(body)
            parsed=BytesParser(policy=default).parsebytes(("Content-Type: "+mime+"\r\n\r\n").encode()+packet)
            images=[p.get_payload(decode=True) for p in parsed.iter_parts() if p.get_filename()]
            self.assertEqual([first,other],images)
            self.assertEqual("/v1/images/edits",path)
            self.assertEqual(owner,"isolated-test-key")
            self.assertTrue(kwargs["authority"]("https://api.openai.com","gpt-image-2"))
            dispatch(lambda:None)
            return reply
        values=[upload(first),upload(other)]
        with patch.object(local_images.local_openai_images,"generate",side_effect=receive) as provider:
            run=self.lib.generate_image_edit(self.project,self.intent,"compare",values)
            self.assertEqual("ready",run["state"])
            self.assertEqual(run,self.lib.generate_image_edit(self.project,self.intent,"compare",values))
            for fn in (lambda:self.lib.generate_image_edit(self.project,self.intent,"compare",values[::-1]),
                       lambda:self.lib.generate_image(self.project,self.intent,"compare")):
                with self.assertRaises(ValueError):fn()
            self.assertEqual(1,provider.call_count)
        reopened=Library(self.lib.root,[])
        result=reopened.image_references(self.project,self.intent)
        self.assertEqual([(9,5)]*2,[(r["width"],r["height"]) for r in result])
        self.assertEqual(upload(first)["encoded"],reopened.image_reference_data(self.project,self.intent,0)["encoded"])
        with self.assertRaises(KeyError):reopened.image_reference_data(self.other,self.intent,0)
        for index in (-1,2,True):
            with self.assertRaises((KeyError,ValueError)):reopened.image_reference_data(self.project,self.intent,index)

    def test_corrupt_attachment_rejected(self):
        with self.lib.selected(self.project) as (proj,lease,_):
            gallery=local_images.Gallery(proj,lease)
            gallery.reserve(self.intent,"demo",refs.decode([upload(sample())]))
            with gallery.access(write=True) as db:db.execute("UPDATE image_references SET content=X'00'")
        with self.assertRaises(ValueError):self.lib.image_reference_data(self.project,self.intent,0)

    def test_file_contract(self):
        for fmt,mime in (("PNG","image/png"),("JPEG","image/jpeg"),("WEBP","image/webp")):
            raw=sample(fmt=fmt);items=refs.decode([upload(raw,mime)]*4)
            self.assertEqual(4,len(items));self.assertEqual((9,5),(items[0].width,items[0].height))
        for bad in ([],{},[upload(sample())]*5,[upload(b"bad")],[upload(sample(),"image/jpeg")],
                    [{"encoded":"***","mime":"image/png"}],[upload(sample()[:-15])]):
            with self.subTest(count=len(bad)),self.assertRaises(ValueError):refs.decode(bad)

    def test_only_reference_supplies_provider_instruction(self):
        parsed=refs.decode([upload(sample())])
        path,mime,packet=refs.packet({"prompt":"","references":parsed})
        self.assertIn("/edits",path);self.assertIn(refs.IMAGE_ONLY_PROMPT.encode(),packet)

    def test_file_size_and_decoded_pixel_boundaries(self):
        with patch.object(refs,"MAX_FILE",3):
            self.assertEqual(b"abc",refs.binary("YWJj"))
            self.assertEqual(b"a",refs.binary("YQ=="))
            for wrong in ("","YWJjZA==",None):
                with self.assertRaises(ValueError):refs.binary(wrong)
        with patch.object(refs,"MAX_FILE",2):
            self.assertEqual(b"ab",refs.binary("YWI="))
            with self.assertRaises(ValueError):refs.binary("YWJj")
        with patch.object(local_images.decoder(),"MAX_IMAGE_PIXELS",45):
            self.assertEqual(9,refs.reference(upload(sample())).width)
            with self.assertWarns(Warning),self.assertRaisesRegex(ValueError,"像素过大"):
                refs.reference(upload(sample(size=(9,6))))

    def test_file_only_and_old_text_paths(self):
        with self.lib.selected(self.project) as (proj,lease,_):
            g=local_images.Gallery(proj,lease)
            rows=refs.decode([upload(sample())])
            self.assertTrue(g.reserve(self.intent,"",rows)[0])
            self.assertFalse(g.reserve(self.intent,"",rows)[0])
            with self.assertRaises(ValueError):g.reserve("b"*32,"")
            with self.assertRaises(ValueError):g.reserve("b"*32,["input"],rows)

    def test_route_body_limits(self):
        from local_server import request_limit
        for fields,expected in (("project intent prompt references",refs.HTTP_LIMIT),("project chat text intent",56*1024),
            ("project encoded",4*((16*1024*1024+2)//3)+8192),("project input",65536),("project url",16384),
            ("project prompt",400000),("project content",400000),("project item",8192),("project intent",2048)):
            self.assertEqual(expected,request_limit(fields.split()))

