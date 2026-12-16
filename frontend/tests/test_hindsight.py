"""Hindsight's HTTP API, a private loopback double and real SCIAuto projects."""
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from http.client import HTTPConnection
import json
import os
from pathlib import Path
from tempfile import TemporaryDirectory
from threading import Thread
from unittest import TestCase
from unittest.mock import patch

from local_backend import Library
from local_server import server_for
from sciauto.contracts import DomainError
from workbench import memory_fabric, provenance


class Service(BaseHTTPRequestHandler):
    def log_message(self, *args):
        pass

    def handle_request(self):
        payload = json.loads(self.rfile.read(int(self.headers.get("Content-Length", 0))) or b"{}")
        self.server.calls.append((self.path, payload, self.headers.get("Authorization")))
        status, data = self.server.reply(self.path, payload)
        self.send_response(status)
        self.send_header("Content-Type", "application/json")
        self.end_headers()
        self.wfile.write(data if isinstance(data, bytes) else json.dumps(data).encode())

    do_GET = do_POST = handle_request


class Hindsight(TestCase):
    def setUp(self):
        self.lib = Library(Path(self.enterContext(TemporaryDirectory())).resolve(strict=True), [])
        self.key = self.lib.create("private project")["id"]
        self.fields = dict(title="优选方法", description="private annotation", type="reference", body="拟合使用稳健回归")
        self.note = self.lib.save_memory(self.key, None, None, self.fields)
        self.api = self.enterContext(ThreadingHTTPServer(("127.0.0.1", 0), Service))
        self.api.calls = []
        self.api.reply = self.reply
        self.item = {}
        Thread(target=self.api.serve_forever, args=(.02,), daemon=True).start()
        self.addCleanup(self.api.shutdown)
        self.enterContext(patch.dict(os.environ, SCIAUTO_HINDSIGHT_PORT=str(self.api.server_port),
                                     SCIAUTO_HINDSIGHT_API_KEY="synthetic-key"))

    def call(self, action, key=None, **params):
        return self.lib.lab_resources(self.key if key is None else key, "r12-memory-hindsight",
                                      dict(action=action, **params))

    def reply(self, path, payload):
        if path == "/health/ready":
            return 200, {"status": "ok"}
        bank = path.split("/")[4]
        if path.endswith("/stats"):
            return 200, dict(bank_id=bank, total_nodes=7, total_documents=1, pending_operations=2, failed_operations=1)
        if path.endswith("/memories"):
            self.item, = payload["items"]
            return 200, {"success": True, "bank_id": bank, "items_count": 1, "async": False}
        if path.endswith("/memories/recall"):
            result = dict(id="fact", text="untrusted answer", document_id=self.item["document_id"],
                          metadata=self.item["metadata"])
            return 200, {"results": [dict(result, document_id="unknown"), result, result, dict(result, metadata={})]}
        return 404, {}

    def preview(self, note=None):
        note = note or self.note
        return self.call("preview", filename=note["filename"], version=note["version"])

    def retain(self, note=None):
        approval = self.preview(note)["approval"]
        return self.call("retain", approval=approval, confirmed=True)

    def test_default_off_and_each_write_requires_its_own_fresh_approval(self):
        self.assertFalse(self.call("status")["enabled"])
        with self.assertRaises(DomainError):
            self.call("recall", query="synthetic")
        first = self.call("enable")
        self.assertTrue(first["enabled"])
        self.assertFalse(self.call("status", key=self.lib.create("other")["id"])["enabled"])
        with self.assertRaises(DomainError):
            self.call("retain", approval="made-up", confirmed=True)
        preview = self.preview()
        self.assertEqual(preview["content"], "优选方法\n拟合使用稳健回归")
        with self.assertRaises(DomainError):
            self.call("retain", approval=preview["approval"], confirmed="true")
        self.assertTrue(self.api.calls and all(c[:2] == ("/health/ready", {}) for c in self.api.calls))
        token = self.preview()["approval"]
        self.call("retain", approval=token, confirmed=True)
        with self.assertRaises(DomainError):
            self.call("retain", approval=token, confirmed=True)
        self.assertEqual(len(self.api.calls), 2)
        path, payload, auth = self.api.calls[1]
        self.assertEqual(auth, "Bearer synthetic-key")
        self.assertEqual(path, "/v1/default/banks/" + first["bank"] + "/memories")
        self.assertIs(payload["async"], False)
        self.assertEqual(self.item["content"], preview["content"])
        self.assertNotIn("private", json.dumps(self.api.calls))
        self.assertNotIn(self.note["filename"], json.dumps(self.api.calls))
        self.assertFalse(self.call("disable")["enabled"])
        with self.assertRaises(DomainError):
            self.call("monitor")
        self.assertEqual(len(self.api.calls), 2)

    def test_recall_returns_only_matching_current_local_versions_across_restarts(self):
        first = self.call("enable")
        self.retain()
        self.lib = Library(self.lib.root, [])
        self.assertFalse(self.call("status")["enabled"])
        self.assertEqual(first["bank"], self.call("enable")["bank"])
        response = self.call("recall", query="研究分析")
        self.assertEqual(response["hits"], [{"filename": self.note["filename"], "version": self.note["version"]}])
        self.assertNotIn("untrusted", str(response))
        self.assertEqual(self.api.calls[-1][1]["query"], "研究分析")
        self.assertTrue(self.api.calls[-1][0].endswith("/memories/recall"))
        token = self.preview()["approval"]
        fresh = self.lib.save_memory(self.key, self.note["filename"], self.note["version"], self.fields | {"body": "new"})
        with self.assertRaises(ValueError):
            self.call("retain", approval=token, confirmed=True)
        self.assertEqual(self.call("recall", query="new")["hits"], [])
        old_id = self.item["document_id"]
        self.retain(fresh)
        self.assertEqual(old_id, self.item["document_id"])
        self.lib.drop_memory(self.key, fresh["filename"], fresh["version"])
        self.assertEqual(self.call("recall", query="new")["hits"], [])

    def test_bank_binding_safe_mode_and_blind_lock(self):
        first = self.call("enable")
        token = self.preview()["approval"]
        second_key = self.lib.create("different")["id"]
        self.assertNotEqual(first["bank"], self.call("enable", key=second_key)["bank"])
        with self.assertRaises(DomainError):
            self.call("retain", key=second_key, approval=token, confirmed=True)
        self.lib.safe_mode = True
        with self.assertRaises(DomainError):
            self.call("recall", query="test")
        self.lib.safe_mode = False
        with self.lib.selected(self.key) as (project, lease, _):
            (project.path / "protected.txt").write_text("test", encoding="utf8")
            provenance.ProvenanceLedger(project.path).set_blind_lock("protected.txt", reason="test")
        with self.assertRaises(DomainError):
            self.call("retain", approval=token, confirmed=True)
        self.assertTrue(self.api.calls and all(c[:2] == ("/health/ready", {}) for c in self.api.calls))
        self.assertFalse(self.call("disable")["enabled"])

    def test_only_approved_fabric_entries_and_recheck_when_source_changes(self):
        self.call("enable")
        with self.lib.selected(self.key) as (project, lease, _):
            path = project.path / "evidence.txt"
            path.write_text("one", encoding="utf8")
            fabric = memory_fabric.MemoryFabric(project.path)
            item = fabric.propose_memory(title="实验", body="数值", claim_type="verified_observation",
                                         provenance={"file_line": "evidence.txt:L1"})
            with self.assertRaises(ValueError):
                self.preview(dict(filename="fabric:" + item["id"], version=str(item["revision"])))
            fabric.decide_proposal(item["id"], action="approve", expected_revision=item["revision"])
        entry, = [r for r in self.lib.memories(self.key)["entries"] if r.get("sourceKind") == "fabric"]
        self.retain(entry)
        self.assertEqual(len(self.call("recall", query="实验")["hits"]), 1)
        path.write_text("two", encoding="utf8")
        self.assertEqual(self.call("recall", query="实验")["hits"], [])

    def test_monitor_fails_closed_on_invalid_or_unavailable_responses_and_keeps_local_memory(self):
        self.call("enable")
        status = self.call("monitor")
        self.assertEqual(self.api.calls[0][0], "/health/ready")
        self.assertEqual(status["stats"], dict(documents=1, facts=7, pending=2, failed=1))
        for code, reply in [(302, {}), (401, {"detail": "no-leak"}), (503, {}), (200, {"success": False})]:
            self.api.reply = lambda *_: (code, reply)
            with self.assertRaises(ValueError) as exc:
                self.retain()
            self.assertNotIn("no-leak", str(exc.exception))
            self.assertNotIn("synthetic-key", str(exc.exception))
        with patch("http.client.HTTPConnection.request", side_effect=TimeoutError):
            with self.assertRaisesRegex(ValueError, "超时"):
                self.call("monitor")
        self.assertEqual(self.lib.memories(self.key)["entries"], [self.note])
        with patch.dict(os.environ, SCIAUTO_HINDSIGHT_PORT="http://example.invalid"):
            with self.assertRaises(ValueError):
                self.call("enable")

    def test_owner_only_preview_expiry_and_untrusted_address_input(self):
        with patch("workbench.project.current_sid", return_value="synthetic non-owner"):
            with self.assertRaises((PermissionError, KeyError)):
                self.call("enable")
        with self.assertRaises(PermissionError):
            self.call("enable", key=self.lib.personal_id())
        with self.assertRaises(ValueError):
            self.call("enable", url="http://other.invalid", port=8181)
        self.call("enable")
        # A fresh CI host can have less uptime than the 120-second approval window.
        with patch("local_hindsight.time.monotonic", return_value=0) as clock:
            token = self.preview()["approval"]
            clock.return_value = 121
            with self.assertRaises(DomainError):
                self.call("retain", approval=token, confirmed=True)
        self.assertTrue(self.api.calls and all(c[:2] == ("/health/ready", {}) for c in self.api.calls))

    def test_actual_desktop_rpc_preserves_auth_errors_with_no_secret_echo(self):
        site = self.lib.root / "site"
        site.mkdir()
        (site / "index.html").write_text("fixture")
        server, launch = server_for(site.resolve(), self.lib)
        self.enterContext(server)
        Thread(target=server.serve_forever, args=(.02,), daemon=True).start()
        self.addCleanup(server.shutdown)
        origin, key = launch.split("/#")

        def request(action, auth=True, op="r12-memory-hindsight"):
            client = HTTPConnection(*server.server_address, timeout=5)
            try:
                client.request("POST", "/local/lab-resources",
                               json.dumps(dict(project=self.key, op=op, args=dict(action=action))),
                               {"Origin": origin, "Authorization": "Bearer " + key if auth else "",
                                "Content-Type": "application/json"})
                reply = client.getresponse()
                return reply.status, json.loads(reply.read())
            finally:
                client.close()

        self.assertEqual(request("enable", auth=False)[0], 403)
        self.assertTrue(request("snapshot", op="r14-context-rail")[1]["memory"]["canManageHindsight"])
        self.assertTrue(request("enable")[1]["enabled"])
        self.assertTrue(self.api.calls and all(c[:2] == ("/health/ready", {}) for c in self.api.calls))
        self.api.reply = lambda *_: (403, {"detail": "do-not-expose"})
        code, body = request("monitor")
        self.assertEqual(code, 502)
        self.assertIn("SCIAutoMemory", body["error"])
        self.assertNotIn("do-not-expose", str(body))
        self.assertNotIn("synthetic-key", str(body))

    def test_disabled_during_inference_discards_results(self):
        self.call("enable")
        self.retain()

        def disable_and_reply(path, payload):
            self.call("disable")
            return self.reply(path, payload)

        self.api.reply = disable_and_reply
        with self.assertRaises(DomainError):
            self.call("recall", query="synthetic")

    def test_readiness_can_be_plain_text_and_statistics_are_bank_scoped(self):
        self.call("enable")
        self.api.reply = lambda path, payload: ((200, b"ready") if path == "/health/ready"
                                               else self.reply(path, payload))
        self.assertEqual(self.call("monitor")["stats"]["facts"], 7)
        self.api.reply = lambda path, payload: ((200, b"ok") if path == "/health/ready"
                                               else (200, {"bank_id": "foreign"}))
        with self.assertRaises(DomainError):
            self.call("monitor")
        self.api.reply = lambda *_: (200, b"<html>sign in</html>")
        with self.assertRaises(DomainError):
            self.call("monitor")
        self.api.reply = lambda *_: (200, {"status": "unhealthy"})
        with self.assertRaises(DomainError):
            self.call("monitor")
