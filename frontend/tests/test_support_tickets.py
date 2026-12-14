import base64
from pathlib import Path
import tempfile
import unittest
from concurrent.futures import ThreadPoolExecutor
from unittest.mock import patch

from local_backend import Library
import local_tickets as tickets


class TicketFlow(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.lib = Library(Path(self.tmp.name), [])
        self.a, self.b = [self.lib.create(name)["id"] for name in ("alpha", "beta")]
        self.intent = "a" * 32
        self.body = {"type":"usage","title":"Spectrum","content":"column missing",
                     "attachments":[{"name":"same.bin","data":"AP8="},{"name":"same.bin","data":"Ag=="}]}

    def call(self, project, op, **values):
        return getattr(tickets,op)(self.lib, project, **values)

    def prepare(self):
        return self.call(self.a,"prepare",intent=self.intent,draft=self.body)

    def test_options_follow_validation_and_do_not_create_an_outbox(self):
        with patch.multiple(tickets, MAX_FILES=1, FILE_LIMIT=2, MAX_TITLE=3, MAX_CONTENT=4):
            rules = self.call(self.a, "options")
            self.assertEqual((1,2,3,4), tuple(rules[k] for k in ("maxFiles","maxFileBytes","maxTitle","maxContent")))
            with tickets.queue(self.lib,self.a) as db:
                self.assertIsNone(db.execute("SELECT 1 FROM sqlite_master WHERE name='support_outbox'").fetchone())
            small = dict(self.body,title="abc",content="1234",attachments=self.body["attachments"][:1])
            self.assertEqual({t["id"] for t in rules["types"]},{"usage","feedback","enterprise"})
            for option in rules["types"]:
                self.assertTrue(option["label"].strip())
                tickets.parse(dict(small,type=option["id"]))
            for change in (dict(title="abcd"),dict(content="12345"),dict(attachments=self.body["attachments"])):
                with self.subTest(change=change), self.assertRaises(ValueError):
                    tickets.parse(small | change)

    def test_truncated_or_malformed_drafts_are_validation_errors(self):
        for draft in (None, [], {}, {k:v for k,v in self.body.items() if k!="type"},
                      self.body|{"attachments":[None]}, self.body|{"attachments":[{"name":"notes"}]}):
            with self.subTest(draft=draft), self.assertRaises(ValueError):
                self.call(self.a,"prepare",intent=self.intent,draft=draft)
        self.assertEqual([], self.call(self.a,"listing"))

    def test_corrupt_payload_stays_pending_until_same_draft_is_prepared_again(self):
        self.prepare()
        with tickets.queue(self.lib,self.a,True) as db:
            db.execute("UPDATE support_outbox SET payload=?", ('["AAA=","Ag=="]',))
        with self.assertRaises(ValueError):
            self.call(self.a,"send",intent=self.intent)
        with tickets.receiver.inbox(self.lib) as db:
            self.assertEqual(0,db.execute("SELECT count(*) FROM tickets").fetchone()[0])
        self.assertEqual("pending",self.call(self.a,"listing")[0]["status"])
        self.prepare()
        receipt = self.call(self.a,"send",intent=self.intent)
        self.assertEqual("AP8=",self.call(self.a,"file",receipt=receipt["id"],index=0)["data"])
        self.prepare()
        with tickets.queue(self.lib,self.a) as db:
            self.assertEqual("[]",db.execute("SELECT payload FROM support_outbox").fetchone()[0])

    def test_detect_same_length_damage_to_stored_attachment(self):
        self.prepare()
        receipt = self.call(self.a,"send",intent=self.intent)["id"]
        with tickets.receiver.inbox(self.lib) as db:
            db.execute("UPDATE attachments SET body=? WHERE slot=0", (b"xx",))
        with self.assertRaises(ValueError):
            self.call(self.a,"file",receipt=receipt,index=0)
        self.assertEqual("Ag==",self.call(self.a,"file",receipt=receipt,index=1)["data"])

    def test_lost_reply_restart_and_foreign_project(self):
        self.prepare()
        self.assertEqual("pending",self.call(self.a,"listing")[0]["status"])
        first=self.call(self.a,"send",intent=self.intent)
        self.lib=Library(Path(self.tmp.name),[])
        self.assertEqual(first,self.call(self.a,"send",intent=self.intent))
        self.assertEqual(first["id"],self.call(self.a,"listing")[0]["id"])
        self.assertEqual([],self.call(self.b,"listing"))
        self.assertEqual([b"\0\xff",b"\x02"],[base64.b64decode(self.call(self.a,"file",receipt=first["id"],index=i)["data"]) for i in range(2)])
        with self.assertRaises(KeyError):self.call(self.b,"file",receipt=first["id"],index=0)
        with self.assertRaises(KeyError):self.call(self.b,"send",intent=self.intent)
        with self.assertRaises(KeyError):self.call(self.a,"file",receipt=first["id"],index=-1)
        with self.assertRaises(KeyError):self.call(self.a,"file",receipt=first["id"],index=2)

    def test_idempotent_prepare_rejects_changed_payload(self):
        self.assertEqual(self.prepare(),self.prepare())
        self.body["title"]="changed"
        with self.assertRaises(ValueError):self.prepare()
        self.assertEqual("Spectrum",self.call(self.a,"listing")[0]["title"])

    def test_invalid_records_never_enter_queue(self):
        for field,value in (("type","random"),("title"," "),("content",""),("attachments", [{}]*6),
                            ("attachments",[{"name":"bad/dir","data":"AA=="}]),
                            ("attachments",[{"name":"x","data":"!bad"}])):
            with self.subTest(field=field),self.assertRaises(ValueError):
                self.call(self.a,"prepare",intent=self.intent,draft=self.body|{field:value})
        with self.assertRaises(ValueError):self.call(self.a,"prepare",intent="missing",draft=self.body)
        self.assertEqual([],self.call(self.a,"listing"))

    def test_receiver_commit_before_outbox_ack_is_recoverable(self):
        self.prepare()
        actual=tickets.receiver.receive
        def interrupt(db,*args):
            actual(db,*args)
            db.commit()
            raise ConnectionError("lost receiver acknowledgement")
        with patch.object(tickets.receiver,"receive",interrupt), self.assertRaises(ConnectionError):
            self.call(self.a,"send",intent=self.intent)
        self.assertEqual("pending",self.call(self.a,"listing")[0]["status"])
        with ThreadPoolExecutor(2) as pool:
            results=list(pool.map(lambda _:self.call(self.a,"send",intent=self.intent),range(2)))
        self.assertEqual(results[0],results[1])
        with tickets.receiver.inbox(self.lib) as db:
            self.assertEqual(1,db.execute("select count(*) from tickets").fetchone()[0])
            self.assertEqual(2,db.execute("select count(*) from attachments").fetchone()[0])

    def test_encoded_limit_and_identity_validation(self):
        legal=self.body|{"title":"A","content":"x"*10000,"attachments":[{"name":"same.bin","data":""}]*5}
        self.assertEqual(self.intent,self.call(self.a,"prepare",intent=self.intent,draft=legal)["intent"])
        with self.assertRaises(ValueError):tickets.decode({"name":"x","data":b"AP8="})
        self.intent="b"*32
        with patch.object(tickets,"FILE_LIMIT",2):
            for data in ("AAAA","AAAAAA=="):
                with self.assertRaises(ValueError):tickets.decode({"name":"x","data":data})
            self.assertEqual(2,tickets.decode({"name":"x","data":"AP8="})["size"])
        self.prepare()
        receipt=self.call(self.a,"send",intent=self.intent)
        with self.assertRaises(ValueError):
            self.call(self.a,"file",receipt=receipt["id"],index=True)
        with tickets.receiver.inbox(self.lib) as db, self.assertRaises(ValueError):
            tickets.receiver.receive(db,self.a,self.intent,"changed","{}",[])

