import base64
from unittest import TestCase
from unittest.mock import Mock,patch
import local_replay as api
import local_replay_worker as worker
import test_replay
from local_replay_store import sha
from replay_client import Subscription


class WorkflowTest(TestCase):
    setUp=test_replay.ReplayTest.setUp

    def test_versions_and_duplicate_tool_refusal(self):
        self.store.claim(self.task,24111)
        pdf=b"%PDF-local"
        source={"query":"q","claim":"statement","passage":{"doi":"doi","number":1,"anchor":"anchor","edition":"edition","page":1}}
        pinned={"status":"原文支持","pdf":base64.b64encode(pdf).decode(),"pdfSha":sha(pdf)}
        with patch.object(worker,"PublicDesk") as desk:
            desk.return_value.reopen.side_effect=[source,pinned]
            desk.return_value.cite.return_value={"id":"new"}
            refs=worker.citation(self.store,self.task,{"citation":"c"})
            project, lease, chat_reader = desk.call_args.args[0]
            with project.transaction() as db:
                self.assertEqual(self.store.chat, chat_reader._chat(db, lease, self.store.chat)["id"])
                with self.assertRaises(PermissionError):
                    chat_reader._chat(db, lease, "missing-chat")
        with patch.object(worker,"Panel") as panel:
            panel.return_value.read.return_value={"id":"i","version":"v","model":{"model":"old"},"svg":"<svg/>"}
            panel.return_value.replay.return_value={"svgSha256":sha(b"<svg/>")}
            refs.update(worker.figure(self.store,self.task,{"image":"i","version":"v"}))
        worker.finish(self.store,self.task,refs)
        events=api.owner(self.store,"page",{"task":self.task})
        self.assertEqual("complete",events["state"])
        for name,v in refs.items():
            artifact=api.owner(self.store,"open",{"task":self.task,"version":v})
            self.assertEqual(v,sha(base64.b64decode(artifact["data"])))
        import sqlite3
        with self.assertRaises(sqlite3.IntegrityError):self.store.begin_tool(self.task,"panel_replay")
        self.assertEqual(events,api.owner(self.store,"page",{"task":self.task}))

    def test_owner_archive_grants_do_not_execute_again(self):
        self.store.claim(self.task,24112)
        self.store.publish(self.task,"完成",{},state="complete")
        self.assertTrue(self.store.idle(self.task,0))
        calls=[]
        def archived(store,task,mode):
            calls.append(mode)
            self.assertTrue(store.claim_archive(task,24113))
        with patch.object(api,"launch",side_effect=archived):
            granted=api.owner(self.store,"grant",{"task":self.task,"device":"B"})
        self.assertEqual(["archive"],calls)
        self.assertEqual(24113,granted["port"])
        self.assertFalse(self.store.idle(self.task,0))
        api.owner(self.store,"revoke",{"task":self.task})
        with self.assertRaises(PermissionError),self.store.delegated(self.task,granted["token"]):pass
        with self.assertRaises(ValueError):api.owner(self.store,"invalid",{"task":self.task})
        with self.assertRaises(TimeoutError):worker.wait_until(lambda:False,0)
        worker.wait_until(lambda:True,0)

    def test_archive_receiver_never_calls_calculate(self):
        self.store.claim(self.task,24114)
        self.store.publish(self.task,"已归档",{},state="complete")
        self.store.idle(self.task,0)
        before=self.store.page(self.task,0,100)
        with patch.object(worker,"calculate",side_effect=AssertionError("archive executed work")):
            worker.run(self.project,self.store.chat,self.task,"archive")
        self.assertEqual(before,self.store.page(self.task,0,100))

    def test_submit_after_queued_process_gap(self):
        options={"citations":[{"id":"c"}],"panels":[{"image":"i","version":"v"}]}
        args={"intent":"d"*32,"citation":"c","image":"i","version":"v","afterExit":True}
        with patch.object(api,"choices",return_value=options),patch.object(api,"launch") as launch:
            task=api.owner(self.store,"start",args)["task"]
            self.assertEqual(task,api.owner(self.store,"start",args)["task"])
            self.store.claim(task,24111)
            api.owner(self.store,"start",args)
            self.assertEqual(2,launch.call_count)
            with self.assertRaises(ValueError):api.validate(self.store,args|{"citation":"no"})
            with self.assertRaises(ValueError):api.validate(self.store,args|{"image":"no"})
            with self.assertRaises(ValueError):api.validate(self.store,args|{"afterExit":0})
