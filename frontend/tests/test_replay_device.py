"""A device can continue only the checkpoint explicitly delegated to it."""
import concurrent.futures
import unittest
from uuid import uuid4

import test_replay


class DeviceResumeTest(unittest.TestCase):
    setUp = test_replay.ReplayTest.setUp

    def pause(self):
        self.store.claim(self.task, 1234)
        self.store.publish(self.task, "暂停", {}, state="paused")

    def test_one_action_one_attributed_event_on_concurrent_retry(self):
        self.pause()
        key = str(uuid4())
        grant = self.store.grant(self.task, " B ", "resume")
        def send(_):
            return self.store.device_resume(self.task, grant, key)
        with concurrent.futures.ThreadPoolExecutor(2) as pool:
            first, retry = pool.map(send, range(2))
        self.assertEqual(first, retry)
        self.assertEqual({"accepted": True, "sequence": 4, "operation": key}, first)
        events = self.store.page(self.task, 0, 10)["events"]
        self.assertEqual(["恢复"], [e["kind"] for e in events[3:]])
        self.assertEqual({"checkpoint": "核对产物", "actor": "device", "device": "B", "operation": key}, events[-1]["detail"])
        self.assertFalse(self.store.device_resume(self.task, grant, str(uuid4()))["accepted"])
        self.store.revoke(self.task)
        with self.assertRaises(PermissionError):
            send(None)

    def test_grant_rotation_and_default_read(self):
        self.pause()
        old = self.store.grant(self.task, "B", "resume")
        reader = self.store.grant(self.task, "B")
        for token in (old, reader):
            with self.assertRaises(PermissionError):
                self.store.device_resume(self.task, token, None)
        self.assertEqual(3, self.store.subscribe(self.task, reader, 0, 10)["last"])
        self.assertEqual(3, self.store.ack(self.task, reader, 3)["cursor"])
        with self.assertRaises(ValueError):
            self.store.grant(self.task, "B", "manage")
        self.assertEqual(3, self.store.subscribe(self.task, reader, 0, 10)["last"])

    def test_wrong_state_intent_and_task(self):
        grant = self.store.grant(self.task, "B", "resume")
        for bad in (None, 42, "", "invalid"):
            with self.assertRaises(ValueError):
                self.store.device_resume(self.task, grant, bad)
        key = str(uuid4())
        self.assertFalse(self.store.device_resume(self.task, grant, key)["accepted"])
        other, _ = self.store.create("b"*32, {})
        with self.assertRaises(PermissionError):
            self.store.device_resume(other, grant, key)
        self.assertEqual(1, self.store.page(self.task, 0, 10)["last"])

    def test_expiry_after_commit_and_wrong_chat(self):
        from local_replay_store import Store
        self.pause()
        grant = self.store.grant(self.task, "B", "resume")
        key = str(uuid4())
        self.assertTrue(self.store.device_resume(self.task, grant, key)["accepted"])
        with self.store.db(True) as db:
            db.execute("INSERT INTO chats VALUES(?,?,?,?)", ("elsewhere", self.store.lease.sid, None, ""))
        other = Store(self.project, self.store.lease, "elsewhere")
        with self.assertRaises(PermissionError):
            other.device_resume(self.task, grant, key)
        with self.store.db(True) as db:
            db.execute("UPDATE replay_grants SET expires=0 WHERE task=?", (self.task,))
        with self.assertRaises(PermissionError):
            self.store.device_resume(self.task, grant, key)

    def test_legacy_without_scope_and_distinct_device(self):
        self.pause()
        grant = self.store.grant(self.task, "legacy")
        with self.assertRaises(PermissionError):
            self.store.device_resume(self.task, grant, None)
        key = str(uuid4())
        first = self.store.grant(self.task, "B", "resume")
        self.store.device_resume(self.task, first, key)
        second = self.store.grant(self.task, "C", "resume")
        self.assertEqual({"accepted": False}, self.store.device_resume(self.task, second, key))

    def test_wire_scope_and_actor(self):
        from threading import Thread
        from urllib.error import HTTPError
        from local_replay import connection
        from local_replay_protocol import Receiver
        from replay_client import Subscription
        with Receiver(self.store, self.task) as listener:
            server = Thread(target=listener.serve_forever)
            server.start()
            try:
                self.store.claim(self.task, listener.server_port)
                self.store.publish(self.task, "暂停", {}, state="paused")
                old = connection(self.store, self.task, {"device":"B"})
                self.assertEqual("read", old["scope"])
                meta = connection(self.store, self.task, {"device":"B", "scope":"resume"})
                client = Subscription(meta["port"], meta["task"], meta["token"])
                denied = Subscription(old["port"], old["task"], old["token"])
                for invoke, status in ((lambda:denied.events(0),403), (lambda:client.resume(None),400),
                                       (lambda:client.call("resume",task="other"),403)):
                    with self.assertRaises(HTTPError) as refusal:
                        invoke()
                    with refusal.exception as response:
                        self.assertEqual(status, response.code)
                key = str(uuid4())
                result = client.call("resume", operation=key, device="spoof", actor="other")
                self.assertEqual({"accepted":True, "operation":key, "sequence":4},result)
                self.assertEqual(result, client.resume(key))
                self.assertEqual("B", client.events(0)["events"][-1]["detail"]["device"])
            finally:
                listener.shutdown()
                server.join()
