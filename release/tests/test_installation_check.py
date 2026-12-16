"""Offline tests for the installed (standalone) desktop verifier."""
import base64
from contextlib import redirect_stderr, redirect_stdout
import io
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, patch

from release.desktop import installation_check as check

ROLES = "workbench,paper,science,typesetter"
ENGINE = "unix:///var/run/docker.sock"
PROJECT = "sciauto-desktop-1001"
ID = "a" * 64
PORT = 57651
CONFIG = {"project": PROJECT, "roles": ROLES, "port": PORT, "docker_host": ENGINE}
SUCCESS = {key: "ok" for key in (
    "pair", "bridge", "workspace", "paper", "python", "r", "plot", "typst",
    "latex", "cleanup", "integrity",
)}


class DesktopVerifier(unittest.TestCase):
    def setUp(self):
        self.receipt = dict(SUCCESS)
        self.container = ID
        self.mapping = f"127.0.0.1:{PORT}"
        self.commands = []
        self.docker = patch.object(subprocess, "run", side_effect=self.command).start()
        self.home = patch.object(check, "_home", return_value=True).start()
        self.addCleanup(patch.stopall)

    def command(self, args, **kwargs):
        self.commands.append(args)
        self.assertEqual(args[:3], ["docker", "--host", ENGINE])
        self.assertFalse(kwargs.get("shell", False))
        self.assertTrue(kwargs["check"])
        self.assertGreater(kwargs["timeout"], 0)
        operation = args[3]
        if operation == "ps":
            self.assertIn(f"label=com.docker.compose.project={PROJECT}", args)
            self.assertIn("label=com.docker.compose.service=sciauto-web", args)
            stdout = self.container
        elif operation == "port":
            self.assertEqual(args[4:], [ID, f"{PORT}/tcp"])
            stdout = self.mapping
        else:
            self.assertEqual(args[3:], ["exec", "-i", "--user", "sciauto", ID, "python3", "-IB", "-"])
            compile(kwargs["input"], "<guest>", "exec")
            stdout = json.dumps(self.receipt)
        return subprocess.CompletedProcess(args, 0, stdout.encode(), b"hidden")

    def test_all_checks_required_even_when_docker_exits_zero(self):
        result = check.run_checks(**CONFIG)
        self.assertEqual(result, {"ok": True, "checks": dict(SUCCESS, docker="ok", workbench="ok")})
        for key in SUCCESS:
            with self.subTest(stage=key):
                self.receipt = {k: v for k, v in SUCCESS.items() if k != key}
                self.assertFalse(check.run_checks(**CONFIG)["ok"])

    def test_pair_opt_out_requires_both_stages_unconfigured(self):
        self.receipt.update(pair="unconfigured", bridge="unconfigured")
        self.assertTrue(check.run_checks(**CONFIG)["ok"])
        self.assertFalse(check.run_checks(**CONFIG, require_pair=True)["ok"])
        self.receipt["pair"] = "unreadable"
        self.assertFalse(check.run_checks(**CONFIG)["ok"])

    def test_wrong_container_or_port_never_receives_code(self):
        for self.container, self.mapping in [
            ("", f"127.0.0.1:{PORT}"), (ID + "\n" + ID, self.mapping), ("--privileged", self.mapping),
            (ID, f"0.0.0.0:{PORT}"), (ID, f"127.0.0.1:{PORT+1}"),
        ]:
            self.assertFalse(check.run_checks(**CONFIG)["ok"])
        self.assertFalse(any("exec" in cmd for cmd in self.commands))
        self.home.assert_not_called()

    def test_no_untrusted_messages_in_failure_output(self):
        self.receipt.update(pair="cleartext-secret", password="secret")
        result = check.run_checks(**CONFIG)
        self.assertFalse(result["ok"])
        self.assertNotIn("secret", str(result))
        for error in [subprocess.CalledProcessError(1, ["secret"]), OSError("secret"),
                      subprocess.TimeoutExpired(["secret"], 20)]:
            self.docker.side_effect = error
            result = check.run_checks(**CONFIG)
            self.assertFalse(result["ok"])
            self.assertNotIn("secret", str(result))

    def test_refuse_remote_or_unrecognized_targets_before_execution(self):
        for kwargs in [dict(port=0), dict(port=70000), dict(project="--bad"), dict(project="x\n"),
                       dict(docker_host="ssh://host"), dict(docker_host="tcp://127.0.0.1"),
                       dict(docker_host="npipe:////server/pipe/remote"), dict(roles="science,unknown")]:
            with self.subTest(kwargs=kwargs):
                self.assertFalse(check.run_checks(**{**CONFIG, **kwargs})["ok"])
        self.docker.assert_not_called()

    def test_docker_only_accepts_nonempty_local_roles_port_and_selected_server(self):
        self.assertEqual(check._engine("npipe:////./pipe/docker_engine"), "npipe:////./pipe/docker_engine")
        self.assertEqual(check._engine(None), "npipe:////./pipe/docker_engine" if os.name == "nt" else ENGINE)
        self.assertFalse(check.run_checks(**{**CONFIG, "roles": []})["ok"])
        self.assertFalse(check.run_checks(**{**CONFIG, "roles": ""})["ok"])
        self.assertFalse(check.run_checks(**{**CONFIG, "port": 1023})["ok"])
        for port in [1024, 65535]:
            with self.subTest(port=port), patch.object(check, "_target", return_value=ID):
                self.assertTrue(check.run_checks(**{**CONFIG, "port": port})["ok"])
        self.receipt = []
        self.assertFalse(check.run_checks(**CONFIG)["ok"])

    def test_cli_requires_explicit_scope(self):
        fields = {"--port":str(PORT), "--project":PROJECT, "--roles":ROLES}
        for missing in fields:
            args = [part for flag, value in fields.items() if flag != missing for part in (flag, value)]
            with self.subTest(missing=missing), redirect_stderr(io.StringIO()), self.assertRaises(SystemExit):
                check.main(args)
        self.docker.assert_not_called()

    def test_nonzero_cli_when_failure(self):
        self.receipt.update(bridge="unreachable")
        out = io.StringIO()
        with redirect_stdout(out):
            code = check.main(["--roles", ROLES, "--project", PROJECT, "--port", str(PORT),
                               "--docker-host", ENGINE])
        self.assertEqual(code, 1)
        self.assertFalse(json.loads(out.getvalue())["ok"])

    def test_wrong_http_body_is_a_failure(self):
        self.home.return_value = False
        result = check.run_checks(**CONFIG)
        self.assertFalse(result["ok"])
        self.assertEqual(result["checks"]["workbench"], "failed")

    def test_workbench_only_cli(self):
        self.receipt = {key: "ok" for key in ("pair", "bridge", "workspace", "cleanup", "integrity")}
        out = io.StringIO()
        with redirect_stdout(out):
            code = check.main(["--roles", "workbench", "--project", PROJECT, "--port", str(PORT),
                               "--docker-host", ENGINE])
        self.assertEqual(code, 0)
        self.assertTrue(json.loads(out.getvalue())["ok"])


class WebReadiness(unittest.TestCase):
    @patch.object(check.time, "sleep")
    @patch.object(check.http.client, "HTTPConnection")
    @patch.object(check.time, "monotonic", side_effect=[0, 40, 41])
    def test_wait_for_live_shell_then_validate_body(self, monotonic, connection, sleep):
        client = connection.return_value
        client.request.side_effect = [ConnectionRefusedError, None, None]
        response = client.getresponse.return_value.__enter__.return_value
        response.status = 200
        response.read.side_effect = [b"SCIAuto", b"not workbench"]
        self.assertTrue(check._home(PORT))
        sleep.assert_called_once()
        self.assertFalse(check._home(PORT))
        self.assertEqual(client.close.call_count, 3)
        response.read.assert_called_with(1024 * 1024)
        connection.assert_called_with("127.0.0.1", PORT, timeout=3)

    @patch.object(check.time, "monotonic", side_effect=[0, 41])
    @patch.object(check.http.client, "HTTPConnection")
    def test_refuse_redirect_without_following(self, connection, monotonic):
        reply = connection.return_value.getresponse.return_value.__enter__.return_value
        reply.status = 302
        self.assertFalse(check._home(PORT))
        connection.return_value.request.assert_called_once_with("GET", "/")


class GuestVerifier(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)
        self.existing = self.root / "keep.csv"
        self.existing.write_bytes(b"preserve")
        self.rpc = Mock()
        self.rpc.check_paper_tools.return_value = {"ok": True, "toolCount": 12}
        self.rpc.try_project_sandbox_exec.side_effect = self.exec
        self.pair = Mock()
        self.pair.return_value.check_bridge.return_value = True
        self.page = Mock()
        self.page.images.keys.return_value = ["plot"]
        self.page.extract_text.return_value = "SCIAuto 2468"
        pdf = Mock(return_value=SimpleNamespace(pages=[self.page]))
        modules = {
            "workbench": SimpleNamespace(container_rpc=self.rpc),
            "workbench.host_pair": SimpleNamespace(HostPair=self.pair),
            "pypdf": SimpleNamespace(PdfReader=pdf),
        }
        patch.dict(sys.modules, modules).start()
        patch.dict(os.environ, {
            "SCIAUTO_HOST_PAIR": "/run/sciauto-host-pair",
            "SCIAUTO_PAPER_MCP_URL": "http://sciauto-paper-mcp:8766",
        }).start()
        self.addCleanup(patch.stopall)

    def exec(self, project, *, kind, **opts):
        self.assertEqual(project.parent, self.root)
        self.assertTrue(project.name.startswith(".sciauto-install-"))
        self.assertEqual((project / "sample.csv").read_text().splitlines()[1], "1,6")
        if kind == "typeset":
            self.assertIn("SCIAuto 2468", (project / opts["path"]).read_text())
            raw = base64.b64encode(b"%PDF-1.7\n%%EOF\n").decode()
            return {"ok": True, "role": "typesetter", "pdfBase64": raw}
        if kind == "python":
            compile(opts["code"], "<python>", "exec")
            (project / "fit.png").write_bytes(b"\x89PNG\r\n\x1a\n" + b"\x00\x00\x00\rIHDR"
                                            + b"\x00\x00\x02&\x00\x00\x01J")
        return {"ok": True, "role": "science", "stdout": "2 3 6"}

    def tearDown(self):
        self.assertEqual(list(self.root.iterdir()), [self.existing])
        self.assertEqual(self.existing.read_bytes(), b"preserve")

    def probe(self, roles=ROLES):
        return check._Probe().run(roles.split(","), self.root)

    def test_execute_exact_stdin_payload_with_synthetic_modules(self):
        out = io.StringIO()
        create_scratch = tempfile.TemporaryDirectory

        def docker(*args, source):
            def isolated(*, prefix, dir):
                self.assertEqual(dir, "/data/projects")
                return create_scratch(prefix=prefix, dir=self.root)

            with redirect_stdout(out), patch.object(tempfile, "TemporaryDirectory", side_effect=isolated):
                exec(compile(source, "<isolated>", "exec"), {})
            return out.getvalue()

        self.assertEqual(check._probe(docker, ID, ROLES.split(",")), SUCCESS)

    def test_rpc_role_and_access_failures(self):
        self.pair.return_value.check_bridge.return_value = False
        self.rpc.check_paper_tools.return_value = {"ok": True, "toolCount": 1}
        self.rpc.try_project_sandbox_exec.side_effect = None
        for ok, role in [(True, "typesetter"), (False, "science")]:
            self.rpc.try_project_sandbox_exec.return_value = {"ok": ok, "role": role, "stdout": "2 3 6"}
            stages = self.probe()
            self.assertEqual(stages["python"], "failed")
            self.assertEqual(stages["r"], "failed")
            self.assertEqual(stages["bridge"], "unreachable")
            self.assertEqual(stages["paper"], "ok")

    def test_complete_workflow_uses_generated_files_and_no_account_data(self):
        self.assertEqual(self.probe(), SUCCESS)
        self.assertEqual(self.rpc.try_project_sandbox_exec.call_count, 4)
        self.pair.return_value.check_bridge.assert_called_once_with()
        self.pair.return_value.catalog.assert_not_called()

    def test_no_science_or_provider_dependency_for_standalone_typesetter(self):
        os.environ.pop("SCIAUTO_HOST_PAIR", None)
        self.page.images.keys.return_value = []
        stages = self.probe("workbench,typesetter")
        self.assertEqual(stages["typst"], "ok")
        self.assertEqual(stages["latex"], "ok")
        self.assertEqual(stages["pair"], "unconfigured")
        self.assertNotIn("r", stages)
        self.assertNotIn("paper", stages)

    def test_bridge_error_does_not_hide_other_checks_or_leak(self):
        self.pair.return_value.check_bridge.side_effect = OSError("secret")
        stages = self.probe()
        self.assertEqual(stages["pair"], "ok")
        self.assertEqual(stages["bridge"], "unreachable")
        self.assertEqual(stages["python"], "ok")
        self.assertNotIn("secret", str(stages))

    def test_permission_error_is_distinct_from_invalid_pair(self):
        for error, expected in [(PermissionError("secret"), "unreadable"), (ValueError("secret"), "invalid")]:
            self.pair.side_effect = error
            stages = self.probe("workbench")
            self.assertEqual(stages["pair"], expected)
            self.assertEqual(stages["bridge"], "blocked")
            self.assertNotIn("secret", str(stages))

    def test_pdf_transport_rejects_malformed_base64(self):
        self.rpc.try_project_sandbox_exec.side_effect = None
        self.rpc.try_project_sandbox_exec.return_value = {
            "ok": True, "role": "typesetter", "pdfBase64": "!aGVsbG8=",
        }
        result = self.probe("workbench,typesetter")
        self.assertEqual(result["typst"], "failed")
        self.assertEqual(result["latex"], "failed")

    def test_invalid_documents_missing_images_wrong_results_and_missing_tools_fail(self):
        self.rpc.check_paper_tools.return_value = {"ok": True, "toolCount": 0}
        self.page.images.keys.return_value = []
        stages = self.probe()
        for key in ("paper", "typst", "latex"):
            self.assertEqual(stages[key], "failed")
        self.page.extract_text.return_value = "not the requested paper"
        self.assertEqual(self.probe("workbench,typesetter")["typst"], "failed")
        self.rpc.try_project_sandbox_exec.side_effect = None
        self.rpc.try_project_sandbox_exec.return_value = {"ok": True, "role": "science", "stdout": "1 3 6"}
        stages = self.probe()
        self.assertEqual(stages["python"], "failed")
        self.assertEqual(stages["r"], "failed")

    def test_raw_sample_changes_are_detected_on_failure_and_scratch_cleaned(self):
        def failing(path, **opts):
            (path / "sample.csv").write_bytes(b"altered")
            raise TimeoutError("secret")

        self.rpc.try_project_sandbox_exec.side_effect = failing
        stages = self.probe()
        self.assertEqual(stages["integrity"], "failed")
        self.assertEqual(stages["cleanup"], "ok")
        self.assertNotIn("secret", str(stages))


if __name__ == "__main__":
    unittest.main()
