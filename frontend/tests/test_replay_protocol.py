"""Exercise the actual loopback protocol before a real device is granted access."""
import threading
from urllib.error import HTTPError
from local_replay_protocol import Receiver
from replay_client import Subscription
import test_replay

class ProtocolTest(test_replay.unittest.TestCase):
    setUp=test_replay.ReplayTest.setUp
    def test_reconnect(self):
        with Receiver(self.store,self.task) as server:
            thread=threading.Thread(target=server.serve_forever,daemon=True)
            thread.start()
            self.addCleanup(thread.join,2)
            self.store.claim(self.task,server.server_port)
            token=self.store.grant(self.task,"B")
            client=Subscription(server.server_port,self.task,token)
            try:
                self.assertEqual(2,client.events(1,1)["events"][0]["sequence"])
                with self.assertRaises(HTTPError):client.call("ack",sequence=2)
                part=client.events(0,1)
                client.call("ack",sequence=part["events"][-1]["sequence"])
                self.assertEqual(2,client.events(None)["events"][0]["sequence"])
                self.store.publish(self.task,"暂停",{},state="paused")
                with self.assertRaises(HTTPError) as denied:client.call("resume")
                self.assertEqual(403,denied.exception.code)
                with self.store.access(self.task,True) as (db,_):
                    self.assertTrue(self.store.resume(self.task,db)["accepted"])
                    self.assertTrue(self.store.resume(self.task,db)["accepted"])
                self.assertEqual(4,client.events(0)["last"])
                self.store.revoke(self.task)
                with self.assertRaises(HTTPError) as refused:client.events()
                self.assertEqual(403,refused.exception.code)
                refused.exception.close()
                from local_replay_store import sha
                body=b"published after revocation"
                self.store.publish(self.task,"新增产物",{"artifacts":{"file":sha(body)}},[("text/plain",body)])
                for read in (lambda:client.events(4),lambda:client.artifact(sha(body))):
                    with self.assertRaises(HTTPError) as expired:read()
                    self.assertEqual(403,expired.exception.code)
                    expired.exception.close()
            finally:server.shutdown()
