"""Personal devices share one manuscript, with versioned writes and revocable catch-up."""
from concurrent.futures import ThreadPoolExecutor
from threading import Barrier
from urllib.error import HTTPError
from uuid import uuid4
import unittest

import test_research_desk
from manuscript_device_client import DocumentClient


class DeviceEditTest(unittest.TestCase):
    setUp = test_research_desk.ResearchDesk.setUp

    def control(self, op, **args):
        return self.lib.document_device(*self.scope, "tex", op, args)

    def issued(self, scope="edit"):
        grant = self.control("grant", device="B", scope=scope)
        self.addCleanup(self.lib.document_devices.close)
        return DocumentClient(grant["port"], grant["document"], grant["token"])

    def test_distinct_proposals_race_and_replay(self):
        self.lib.save_draft(*self.scope, "tex", 0, "v1")
        client = self.issued()
        ready = Barrier(2)
        keys = [str(uuid4()), str(uuid4())]
        def apply(index):
            ready.wait(5)
            if index:
                return client.submit(keys[1], 1, "B")
            return self.control("submit", operation=keys[0], base=1, source="A")
        with ThreadPoolExecutor(2) as pool:
            results = list(pool.map(apply, (0, 1)))
        winner, = [i for i, result in enumerate(results) if result["accepted"]]
        self.assertEqual("AB"[winner], client.read(2)["source"])
        loser = results[1-winner]
        self.assertEqual(("AB"[1-winner], "AB"[winner]), (loser["proposed"], loser["current"]["source"]))
        self.assertEqual(3, client.submit(str(uuid4()), 2, "merged")["rev"])
        self.assertEqual(results[1], client.submit(keys[1], 1, "B"))
        self.assertEqual(results[0], self.control("submit", operation=keys[0], base=1, source="A"))
        self.assertEqual([1,2,3], [e["sequence"] for e in client.events()["events"]])
        self.assertEqual(["owner", ("owner","device")[winner], "device"], [e["actor"] for e in client.events()["events"]])
        with self.assertRaises(HTTPError) as changed:
            client.submit(keys[1], 1, "different")
        with changed.exception as err:self.assertEqual(400, err.code)

    def test_external_workspace_edit_from_device_returns_conflict(self):
        from pathlib import Path
        path=Path(self.project["workdir"])/"main.tex"
        path.write_bytes(b"A")
        state=self.lib.research_desk(*self.scope,"tex")
        self.control("submit",operation=str(uuid4()),base=0,source="B",workspace=state["workspace"])
        client=self.issued()
        path.write_bytes(b"C")
        reply=client.submit(str(uuid4()),1,"D")
        self.assertEqual((reply["accepted"],reply["code"],reply["proposed"]),(False,"file_changed","D"))
        self.assertEqual(path.read_bytes(),b"C")
        self.assertEqual(client.read(1)["source"],"B")

    def test_cursor_reconnect_and_revocation(self):
        self.lib.save_draft(*self.scope, "tex", 0, "one")
        client = self.issued()
        self.assertEqual([1], [e["sequence"] for e in client.events()["events"]])
        self.assertEqual(1, client.ack(1)["cursor"])
        self.lib.save_draft(*self.scope, "tex", 1, "two")
        again = DocumentClient(client.port, client.document, client.token)
        self.assertEqual([2], [e["sequence"] for e in again.events()["events"]])
        self.control("revoke")
        self.lib.save_draft(*self.scope, "tex", 2, "new secret")
        for read in (again.events,lambda:again.read(3),lambda:again.submit(str(uuid4()),3,"forbidden")):
            with self.assertRaises(HTTPError) as denied:read()
            with denied.exception as err:
                self.assertEqual(403,err.code)
                self.assertNotIn(b"new secret",err.read())

    def test_read_only_rotation_and_document_binding(self):
        self.lib.save_draft(*self.scope, "tex", 0, "one")
        reader = self.issued("read")
        self.assertEqual("one", reader.read(1)["source"])
        with self.assertRaises(HTTPError) as denied:reader.submit(str(uuid4()),1,"bad")
        with denied.exception as err:self.assertEqual(403,err.code)
        editor = self.issued()
        unknown = DocumentClient(editor.port, "other", editor.token)
        for fn in (reader.events, unknown.events):
            with self.assertRaises(HTTPError) as denied:fn()
            denied.exception.close()

    def test_forced_winners_and_pinned_conflict(self):
        self.lib.save_draft(*self.scope,"tex",0,"v1")
        client = self.issued()
        def local(op,base,source):
            return self.control("submit",operation=op,base=base,source=source)
        for first, second, base in ((local,client.submit,1),(client.submit,local,2)):
            committed = first(str(uuid4()),base,"v"+str(base+1))
            self.assertTrue(committed["accepted"])
            op = str(uuid4())
            conflict = second(op,base,"unsaved")
            self.assertEqual(committed["rev"],conflict["current"]["rev"])
            self.assertEqual("unsaved",conflict["proposed"])
            self.assertEqual(conflict,second(op,base,"unsaved"))
        self.assertEqual([1,2,3],[e["sequence"] for e in client.events()["events"]])
        self.assertEqual(["owner","owner","device"],[e["actor"] for e in client.events()["events"]])

    def test_empty_invalid_and_expired(self):
        with self.assertRaises(ValueError):self.control("grant",device="B")
        self.lib.save_draft(*self.scope,"tex",0,"one")
        for device,scope in (("", "edit"),("B","execute")):
            with self.assertRaises(ValueError):self.control("grant",device=device,scope=scope)
        client=self.issued()
        self.assertTrue(self.control("status")["active"])
        for call in (lambda:client.ack(2),lambda:client.read(-1),lambda:client.submit("bad",1,"x"),
                     lambda:client.submit(str(uuid4()),None,"x"),lambda:client.read(42)):
            with self.assertRaises(HTTPError) as invalid:call()
            invalid.exception.close()
        self.lib.document_devices.grants[client.document].expires=0
        self.assertFalse(self.control("status")["active"])
        with self.assertRaises(HTTPError) as denied:client.events()
        with denied.exception as err:self.assertEqual(403,err.code)

    def test_owner_views_and_close(self):
        from local_document_versions import version
        self.lib.save_draft(*self.scope,"tex",0,"one")
        client=self.issued()
        self.assertEqual("one",self.control("read",rev=1)["source"])
        self.assertEqual(1,self.control("versions")["events"][0]["rev"])
        for op in ("bogus",):
            with self.assertRaises(ValueError):self.control(op)
            with self.assertRaises(HTTPError) as failure:client.call(op)
            with failure.exception as err:self.assertEqual(404,err.code)
        with self.assertRaises(ValueError):self.lib.document_device(*self.scope,"typ","status",{})
        self.lib.document_devices.close()
        with self.assertRaises(PermissionError):self.control("grant",device="B")

    def test_cursor_boundaries_and_exact_expiry(self):
        from unittest.mock import patch
        self.lib.save_draft(*self.scope,"tex",0,"one")
        client=self.issued()
        self.assertEqual(0,client.ack(0)["cursor"])
        client.events()
        self.assertEqual(1,client.ack(1)["cursor"])
        self.assertEqual(1,client.ack(0)["cursor"])
        grant=self.lib.document_devices.grants[client.document]
        with patch("local_document_devices.time",return_value=grant.expires):
            with self.assertRaises(HTTPError) as refused:client.events()
            with refused.exception as err:self.assertEqual(403,err.code)
        grant.generation+=1
        with self.assertRaises(HTTPError) as outdated:client.events()
        with outdated.exception as err:self.assertEqual(403,err.code)
