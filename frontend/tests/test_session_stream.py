import io
import json
import unittest
import local_backend
from sciauto import messages, catalog
from unittest.mock import Mock
from workbench import wire
from sciauto.catalog import PublishedModel

def sse(kind, **fields):
    return ("data: "+json.dumps({"type":kind,**fields},ensure_ascii=False)+"\r\n\r\n").encode()

def sequence():
    yield sse("message_start",message={"role":"assistant","model":"unit","content":[]})
    yield sse("content_block_start",index=0,content_block={"type":"text","text":""})
    yield sse("content_block_delta",index=0,delta={"type":"text_delta","text":"星图"})
    yield sse("content_block_stop",index=0)
    yield sse("message_delta",delta={"stop_reason":"end_turn"})
    yield sse("message_stop")

class StreamTests(unittest.TestCase):
    def test_partial_utf8_and_event_are_delivered_before_terminal_and_only_from_expected_model(self):
        received=[]
        def chunks():
            for i,part in enumerate(sequence()):
                if i==3:self.assertEqual([(0,"星图")],received)
                yield from (bytes([b]) for b in part)
        reason,blocks=messages.parse_chunks(chunks(),"unit",lambda i,t:received.append((i,t)))
        self.assertEqual(("end_turn","星图"),(reason,blocks[0]["text"]))
        with self.assertRaises(messages.CompleteReplyMismatch):
            messages.parse_chunks(sequence(),"other",lambda *args:self.fail("wrong model leaked"))
    def test_http_content_length_streams_before_eof_and_rejects_tail(self):
        body=b"x"*16000
        source=io.BytesIO(body+b"!")
        parts=catalog.body_parts(source,{b"content-length":[b"16000"]},20000)
        self.assertLess(len(next(parts)),len(body))
        with self.assertRaises(catalog.CatalogError):list(parts)

    def test_response_receipt_requires_valid_framing_provider_and_final_event(self):
        owner=Mock()
        def run(code,media,data,model_id="unit"):
            receipt=messages.Round()
            raw=f"HTTP/1.1 {code} Reply\r\nContent-Type: {media}\r\nContent-Length: {len(data)}\r\n\r\n".encode()+data
            try:
                result=wire.read_reply(io.BytesIO(raw),owner,PublishedModel(model_id,"Fixture"),receipt,lambda *args:None)
            except ValueError as error:
                result=type(error)
            return result,receipt.http_complete,receipt.message_complete
        stream=b"".join(sequence())
        self.assertEqual(run(200,"text/event-stream",stream)[1:],(True,True))
        self.assertEqual(run(200,"text/event-stream",stream,"wrong"),(messages.CompleteReplyMismatch,True,True))
        self.assertEqual(run(200,"text/html",stream),(catalog.CatalogError,False,False))
        self.assertEqual(run(401,"application/json",b'{"error":{"type":"authentication_error"}}'),(catalog.ServiceResponseError,True,True))
        self.assertEqual(run(502,"text/plain",b"upstream"),(catalog.ServiceResponseError,True,False))
        self.assertEqual(run(200,"text/event-stream",b"".join(list(sequence())[:-1])),(messages.MessageError,True,False))

    def test_only_the_published_window_label_is_exposed_to_the_menu(self):
        import local_models
        from workbench.models import Catalogue, Endpoint
        def directory(description):
            raw=json.dumps({"data":[{"id":"unit","type":"model","description":description}]}).encode()
            return Catalogue(Endpoint("C:/test.exe","a"*64,15721),(1,2),catalog.parse_catalog(raw))
        current=directory("本机 · 合成模型 · 272K")
        self.assertEqual([{"id":"unit","label":"unit","window":"272K"}],local_models.items(current))
        self.assertNotEqual(local_models.version(current),local_models.version(directory("本机 · 合成模型 · 1M")))
        for invalid in (None,72,"272K","本机 · 合成模型 · 私有说明"):
            self.assertNotIn("window",local_models.items(directory(invalid))[0])
