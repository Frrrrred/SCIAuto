"""Private reading notes are distinct from verified source passages."""
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase
from uuid import uuid4

from local_backend import Library


class ReadingMemoTests(TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(TemporaryDirectory()))
        self.lib = Library(self.root, [])
        self.pid = self.lib.create("笔记测试")["id"]
        self.scope = self.pid, self.lib.new_chat(self.pid)["id"]
        self.intent = uuid4().hex

    def save(self, value="对照组没有盲法", identifier="https://doi.org/10.1038/Example"):
        return self.lib.reading_memo(*self.scope, identifier, value, self.intent)

    def test_private_note_round_trip_is_idempotent_and_scoped(self):
        first = self.save()
        self.assertEqual(first, self.save(identifier="doi:10.1038/example"))
        self.assertEqual(first["identity"], "doi:10.1038/example")
        self.assertEqual(first["value"], "对照组没有盲法")
        restored = Library(self.root, [])
        self.assertEqual(restored.reading_history(*self.scope), {"items": [], "memos": [first]})
        other = restored.new_chat(self.pid)["id"]
        self.assertEqual(restored.reading_history(self.pid, other)["memos"], [])
        with self.assertRaises(ValueError):
            self.save(value="changed")
        with self.assertRaises(ValueError):
            self.save(identifier="arXiv:2401.12345v2")
        self.assertEqual(restored.reading_history(*self.scope)["memos"], [first])

    def test_invalid_inputs_never_create_a_note(self):
        for value, identifier in (("", "10.1038/example"), ("   ", "10.1038/example"),
                                  ("a" * 8193, "10.1038/example"), ("memo", "??")):
            with self.subTest(identifier=identifier), self.assertRaises(ValueError):
                self.save(value, identifier)
        self.intent = "no"
        with self.assertRaises(ValueError):
            self.save()
        self.assertEqual(self.lib.reading_history(*self.scope)["memos"], [])

    def test_desktop_rpc_routes_the_saved_note_back_to_the_same_chat(self):
        from http.client import HTTPConnection
        import json
        from threading import Thread
        from local_server import server_for

        site = self.root / "fixture"
        site.mkdir()
        (site / "index.html").write_text("fixture")
        server, launch = server_for(site, self.lib)
        origin, key = launch.split("/#")
        headers = {"Origin": origin, "Authorization": "Bearer " + key, "Content-Type": "application/json"}
        self.enterContext(server)
        thread = Thread(target=server.serve_forever, kwargs={"poll_interval": 0.01})
        thread.start()
        self.addCleanup(thread.join)
        self.addCleanup(server.shutdown)

        def rpc(action, **params):
            data = dict(project=self.pid, chat=self.scope[1], **params)
            connection = HTTPConnection(*server.server_address, timeout=5)
            try:
                connection.request("POST", "/local/" + action, json.dumps(data), headers)
                response = connection.getresponse()
                body = response.read()
                self.assertEqual(response.status, 200, body[:256])
                return json.loads(body)
            finally:
                connection.close()

        row = rpc("reading-memo", identifier="doi:10.1038/example", value="test", intent=self.intent)
        self.assertEqual(row["id"], self.intent)
        self.assertEqual(rpc("reading-history")["memos"], [row])

    def test_arxiv_revision_is_part_of_the_identity(self):
        self.assertEqual(self.save(identifier="arXiv:2401.12345v3")["identity"], "arxiv:2401.12345v3")
        self.intent = uuid4().hex
        self.save(identifier="PMID:123456")
        self.assertEqual([row["identity"] for row in self.lib.reading_history(*self.scope)["memos"]],
                         ["pmid:123456", "arxiv:2401.12345v3"])
