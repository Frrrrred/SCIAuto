"""Probe the existing RPC paths with stubbed transports, without starting daemons."""
import json
import subprocess
import unittest
from unittest.mock import Mock, patch

from docker import sandbox_runner as worker
from workbench import container_rpc as rpc


class CapabilityClient(unittest.TestCase):
    def setUp(self):
        self.secret = self.enterContext(patch.object(rpc, "resolve_shared_secret", return_value="test-only"))
        conn = self.enterContext(patch("http.client.HTTPConnection"))
        self.connection = conn.return_value
        self.reply = self.connection.getresponse.return_value.__enter__.return_value
        self.reply.status = 200

    def test_fixed_authenticated_probe_without_a_project_or_redirects(self):
        self.reply.read.return_value = b'{"role":"science","ok":true}'
        response = rpc.check_sandbox_capabilities("http://sandbox:8765/base/")
        self.assertTrue(response["ok"])
        action, path, data, headers = self.connection.request.call_args.args
        self.assertEqual((action, path, data), ("POST", "/base/capabilities", b"{}"))
        self.assertEqual(headers["X-SCIAuto-Internal-Secret"], "test-only")
        self.connection.close.assert_called_once()
        for status, expected in ((403, "unauthorized"), (404, "legacy"), (302, "offline")):
            self.reply.status = status
            self.assertEqual(rpc.check_sandbox_capabilities("http://sandbox")["state"], expected)
        self.assertEqual(self.connection.request.call_count, 4)

    def test_missing_secret_malformed_replies_and_unreachable_service(self):
        self.secret.return_value = ""
        self.assertEqual(rpc.check_sandbox_capabilities("http://sandbox")["state"], "unauthorized")
        self.connection.request.assert_not_called()
        self.secret.return_value = "fixture"
        for payload in (b"bad", b"[]", b"null"):
            self.reply.read.return_value = payload
            self.assertEqual(rpc.check_sandbox_capabilities("http://sandbox"), {"ok": False})
        self.connection.request.side_effect = TimeoutError("private")
        self.assertEqual(rpc.check_sandbox_capabilities("http://sandbox"), {"ok": False})

    def test_malformed_or_duplicate_tool_catalogue_cannot_certify_mcp(self):
        for tools in ([{"name":"one"},None],[{"name":"one"},{"name":"one"}],[{"name":" "}]):
            self.reply.read.return_value=json.dumps({"id":1,"result":{"tools":tools}}).encode()
            self.assertFalse(rpc.check_paper_tools("http://paper")["ok"])

    def test_paper_only_lists_tools_and_drops_response_text(self):
        self.reply.read.return_value = b'{"id":1,"result":{"tools":[{"name":"private"}]}}'
        self.assertEqual(rpc.check_paper_tools("http://paper"), {"ok": True, "toolCount": 1})
        self.assertEqual(json.loads(self.connection.request.call_args.args[2])["method"], "tools/list")
        self.reply.read.return_value = b'{"id":1,"result":{"tools":[]}}'
        self.assertFalse(rpc.check_paper_tools("http://paper")["ok"])


class SandboxTools(unittest.TestCase):
    def setUp(self):
        self.exe = self.enterContext(patch.object(worker.shutil, "which", return_value="fixture"))
        self.run = self.enterContext(patch.object(worker, "_run_child_subprocess"))

    @staticmethod
    def ok(data):
        return subprocess.CompletedProcess([], 0, data)

    def test_science_checks_r_under_the_same_execution_identity(self):
        self.run.side_effect = [self.ok(b'{"pandas":true}'), self.ok(b"4.4.2")]
        reply = worker._sandbox_capabilities("science")
        self.assertEqual(reply["rVersion"], "4.4.2")
        self.assertEqual(reply["tools"], {"python": True, "Rscript": True})
        self.assertEqual(reply["pythonModules"], {"pandas": True})
        self.assertEqual(self.run.call_args.args[0][1], "--vanilla")
        self.assertNotIn("SCIAUTO_INTERNAL_RPC_SECRET", self.run.call_args.kwargs["env"])

    def test_broken_executable_and_timeout_do_not_expose_versions(self):
        self.run.side_effect = [subprocess.TimeoutExpired("private", 1), self.ok(b"private")]
        reply = worker._sandbox_capabilities("science")
        self.assertFalse(reply["tools"]["Rscript"])
        self.assertFalse(reply["tools"]["python"])
        self.assertNotIn("private", json.dumps(reply))

    def test_typesetter_uses_python_module_when_cli_absent(self):
        self.exe.side_effect = lambda name: name if name == "xelatex" else None
        self.run.side_effect = [self.ok(b'{"typst":true}'), self.ok(b"XeTeX"), self.ok(b"ok")]
        self.assertEqual(worker._sandbox_capabilities("typesetter")["tools"],
                         {"python": True, "typst": True, "xelatex": True, "tectonic": False})

    def test_capability_route_never_touches_project_or_accepts_commands(self):
        from pathlib import Path
        with patch.object(worker, "ThreadingHTTPServer") as fake, patch.object(worker, "execute_sandbox_payload") as project:
            worker.create_sandbox_server("unused", 0, "science", Path.cwd(), "x" * 32)
            handler = fake.call_args.args[1]
            req = Mock(path="/capabilities")
            handler.dispatch(req, {"argv": ["python"]})
            req.reject.assert_called_once_with(400, "expected_empty_object")
            self.run.side_effect = [self.ok(b'{"pandas":false}'), FileNotFoundError()]
            handler.dispatch(req, {})
            self.assertEqual(req._send_json.call_args.args[1]["tools"], {"python": True, "Rscript": False})
            project.assert_not_called()
