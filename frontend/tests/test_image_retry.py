"""Project-bound attempt receipts, cancellation and explicit replay-safe retries."""
from concurrent.futures import ThreadPoolExecutor
from threading import Barrier
from unittest.mock import patch
import unittest
import json,base64
import local_images
from sciauto.catalog import ServiceResponseError
from test_project_images import ProjectImageTests as Old
from test_image_references import sample,upload
setup=Old.setUp
del Old


class RetryTests(unittest.TestCase):
    setUp=setup

    def submit(self):
        return self.lib.generate_image_edit(self.project,self.intent,"retry", [upload(sample())])

    def retry(self,num=1):
        return self.lib.retry_image(self.project,self.intent,num)

    def history(self):
        return self.lib.image_attempts(self.project,self.intent)

    def test_concurrent_clicks_and_lost_retry_response(self):
        calls=[]
        def service(owner,body,send,**kwargs):
            send(lambda:None)
            calls.append((body["prompt"],body["size"],body["n"],body["references"][0].sha256))
            if len(calls)==1:raise ServiceResponseError(429,True)
            return json.dumps({"data":[{"b64_json":base64.b64encode(self.png).decode()}]}).encode()
        barrier=Barrier(2)
        def click(_):
            barrier.wait(5)
            return self.retry()
        with patch.object(local_images.local_openai_images,"generate",side_effect=service):
            row=self.submit()
            self.assertTrue(row["canRetry"])
            with ThreadPoolExecutor(2) as pool:list(pool.map(click,range(2)))
            self.assertEqual("ready",self.retry()["state"])
            self.assertEqual("ready",self.submit()["state"])
        self.assertEqual([calls[0],calls[0]],calls)
        self.assertEqual([(1,"failed",True),(2,"ready",True)],[(x["attempt"],x["state"],x["sent"]) for x in self.history()])
        with self.assertRaises(KeyError):self.lib.image_attempts(self.other,self.intent)

    def test_receipt_classification_and_blocked_retry(self):
        cases=[(503,True,"unknown"),(408,True,"unknown"),(429,False,"unknown"),(403,True,"failed")]
        for i,(code,terminal,state) in enumerate(cases):
            self.intent=str(i+2)*32
            def service(owner,body,send,**kwargs):
                send(lambda:None);raise ServiceResponseError(code,terminal)
            with patch.object(local_images.local_openai_images,"generate",side_effect=service) as out:
                row=self.submit();self.assertEqual(state,row["state"]);self.assertEqual(state=="failed",row["canRetry"])
                if state=="unknown":
                    with self.assertRaises(ValueError):self.retry()
                self.assertEqual(1,out.call_count)

    def test_pre_send_cancel_never_writes_and_old_click_does_not_cancel_retry(self):
        def cancel(owner,body,send,**kwargs):
            row=self.lib.cancel_image_attempt(self.project,self.intent,1)
            self.assertIn("未发出",row["detail"])
            send(lambda:self.fail("cancelled before write"))
        with patch.object(local_images.local_openai_images,"generate",side_effect=cancel):
            self.assertEqual("cancelled",self.submit()["state"])
        self.assertFalse(self.history()[0]["sent"])
        with self.assertRaises(ValueError):self.retry()
        with self.assertRaises(ValueError):self.lib.cancel_image_attempt(self.project,self.intent,2)

    def test_preflight_failure_retries_after_repair(self):
        with patch.object(local_images.local_openai_images,"generate",side_effect=OSError("offline")):
            self.assertTrue(self.submit()["canRetry"]);self.assertFalse(self.history()[0]["sent"])
            self.assertEqual(2,self.retry()["attempt"])
            self.assertEqual(2,self.lib.cancel_image_attempt(self.project,self.intent,1)["attempt"])
            for bad in [0,False,1.2,3]:
                with self.assertRaises(ValueError):self.retry(bad)


    def test_legacy_receipts_are_conservative_and_have_no_invented_times(self):
        with self.lib.selected(self.project) as (project,lease,_):
            gallery=local_images.Gallery(project,lease)
            with gallery.access(write=True) as db:
                db.execute(local_images.TABLE)
                for i,detail in enumerate(["图像服务返回 HTTP 429","图像服务返回 HTTP 503","旧错误",local_images.attempts.PREFLIGHT]):
                    db.execute("INSERT INTO image_jobs(actor,id,generation,prompt,model,state,detail) VALUES(?,?,?,?,?,'failed',?)",
                               (lease.sid,str(i+1)*32,lease.generation,"legacy",local_images.MODEL,detail))
            for i,allowed in enumerate([True,False,False,True]):
                key=str(i+1)*32
                self.assertEqual(allowed,next(j for j in gallery.list() if j["id"]==key)["canRetry"])
                old=gallery.history(key)[0]
                self.assertIsNone(old["opened"]);self.assertIsNone(old["sent"])
            self.assertIsNotNone(gallery.reserve_retry("1"*32,1)[1])
            self.assertEqual([1,2],[x["attempt"] for x in gallery.history("1"*32)])
