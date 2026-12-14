import tempfile
import unittest
from pathlib import Path
from local_backend import Library
import local_tickets as tickets
import local_ticket_threads as threads


class ReplyFlow(unittest.TestCase):
    def setUp(self):
        self.tmp=tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.lib=Library(Path(self.tmp.name),[])
        self.a,self.b=[self.lib.create(name)["id"] for name in ("source","other")]
        self.draft={"type":"usage","title":"line","content":"37","attachments":[]}
        self.ra,self.rb=[self.ticket(p) for p in (self.a,self.b)]

    def ticket(self,p):
        intent='a'*32
        tickets.prepare(self.lib,p,intent,self.draft)
        return tickets.send(self.lib,p,intent)['id']

    def update(self,project,ticket,marker,body="ok",role="admin",status="open",files=None):
        return threads.append(self.lib,project,ticket,marker*32,body,files or [],role,status)

    def test_watermark_is_bounded_by_displayed_message(self):
        first=self.update(self.a,self.ra,'a')
        seen=threads.detail(self.lib,self.a,self.ra)["messages"][-1]['id']
        second=self.update(self.a,self.ra,'b',status="closed")
        self.assertEqual(first["id"],seen)
        threads.mark(self.lib,self.a,self.ra,seen)
        row=threads.rows(self.lib,self.a)[0]
        self.assertTrue(row["unread"])
        self.assertEqual("closed",row["status"])
        threads.mark(self.lib,self.a,self.ra,second['id'])
        threads.mark(self.lib,self.a,self.ra,first['id'])
        self.assertFalse(threads.rows(self.lib,self.a)[0]["unread"])
        with self.assertRaises(KeyError):threads.mark(self.lib,self.b,self.rb,seen)

    def test_attachments_only_reply_reopens_and_foreign_ids_are_denied(self):
        msg=self.update(self.a,self.ra,'a',role="admin",status="closed")
        files=[{"name":"same.bin","data":"AP8="}]
        reply=self.update(self.a,self.ra,'b',body="",role="user",files=files)
        self.assertEqual(reply,self.update(self.a,self.ra,'b',body="",role="user",files=files))
        detail=threads.detail(self.lib,self.a,self.ra)
        self.assertEqual(["admin","user"],[v["role"] for v in detail["messages"]])
        self.assertEqual("open",detail["status"])
        self.assertEqual("AP8=",threads.file(self.lib,self.a,self.ra,reply['id'],0)["data"])
        for other in (self.rb,self.ra):
            with self.assertRaises(KeyError):threads.file(self.lib,self.b,other,reply['id'],0)
        with self.assertRaises(KeyError):threads.detail(self.lib,self.b,self.ra)
        with self.assertRaises(ValueError):self.update(self.a,self.ra,'b',body="changed",role="user")
        with self.assertRaises(ValueError):self.update(self.a,self.ra,'d',body="")
        self.assertEqual([],threads.detail(self.lib,self.b,self.rb)["messages"])

    def test_reply_file_is_bound_to_the_recorded_name_and_hash(self):
        key = self.update(self.a,self.ra,'e',files=[{"name":"draft.txt","data":"YWJj"}])["id"]
        with tickets.receiver.inbox(self.lib) as db:
            db.execute("UPDATE support_parts SET body=?", (b"xyz",))
        with self.assertRaises(ValueError):
            threads.file(self.lib,self.a,self.ra,key,0)
        with tickets.receiver.inbox(self.lib) as db:
            db.execute("UPDATE support_parts SET body=?,name=?", (b"abc","wrong.txt"))
        with self.assertRaises(ValueError):
            threads.file(self.lib,self.a,self.ra,key,0)

    def test_reply_limits_and_intent_scope(self):
        self.assertEqual([],threads.rows(self.lib,self.lib.create("empty")["id"]))
        for role,status in (("admin","other"),("user","closed"),("someone","open")):
            with self.assertRaises(ValueError):self.update(self.a,self.ra,'c',role=role,status=status)
        for body,files in ((None,[]),("x"*10001,[]),("ok",{}),("ok",[{}]*6)):
            with self.assertRaises(ValueError):threads.message(body,files)
        files=[{"name":"x","data":""}]*5
        reply=threads.respond(self.lib,self.a,self.ra,"c"*32,"x"*10000,files)
        self.assertEqual("",threads.file(self.lib,self.a,self.ra,reply["id"],4)["data"])
        with self.assertRaises(ValueError):threads.file(self.lib,self.a,self.ra,reply["id"],True)
        second=self.update(self.b,self.rb,'c')
        self.assertNotEqual(second['id'],reply['id'])
        with self.assertRaises(KeyError):self.update(self.b,self.ra,'d')

