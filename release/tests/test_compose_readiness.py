"""Generated services must be both reachable and the selected role before web starts."""
from http.server import BaseHTTPRequestHandler, HTTPServer
from itertools import combinations
import json
from pathlib import Path
import shutil
import subprocess
import sys
from threading import Thread
import unittest

from release.desktop.local_setup import generate_local_compose


ROLES = {
    "paper": ("sciauto-paper-mcp", "SCIAUTO_PAPER_MCP_URL", "8766"),
    "science": ("sciauto-science-runner", "SCIAUTO_SCIENCE_RPC_URL", "8765"),
    "typesetter": ("sciauto-typesetter", "SCIAUTO_TYPESETTER_RPC_URL", "8767"),
}


class ComposeReadiness(unittest.TestCase):
    def test_only_selected_services_are_probed(self):
        for size in range(len(ROLES) + 1):
            for selected in combinations(ROLES, size):
                services = generate_local_compose(selected)["services"]
                web = services["sciauto-web"]
                # Ask the engine for startup probes, without depending on
                # Compose versions that understand a custom start_interval.
                self.assertEqual(web["healthcheck"]["start_period"], "20s")
                self.assertEqual(web["healthcheck"]["interval"], "20s")
                self.assertIn("create_connection", web["healthcheck"]["test"][-1])
                self.assertEqual(set(web["depends_on"]), set(services) - {"sciauto-web"})
                self.assertEqual(web["depends_on"]["sciauto-ipc-init"]["condition"], "service_completed_successfully")
                for role, (name, key, port) in ROLES.items():
                    self.assertEqual(name in services, role in selected)
                    self.assertEqual(web["environment"][key], f"http://{name}:{port}" if role in selected else "")
                    if role in selected:
                        self.assertEqual(web["depends_on"][name]["condition"], "service_healthy")
                        self.assertIn(port, services[name]["command"])
                        self.assertIn(port, services[name]["healthcheck"]["test"])
                        self.assertTrue(services[name]["read_only"])
                        if role != "paper":
                            self.assertEqual(services[name]["networks"], ["sciauto_sandbox"])

    def test_probes_reject_wrong_role_failed_status_and_unsuccessful_body(self):
        class Health(BaseHTTPRequestHandler):
            def do_GET(self):
                self.send_response(self.server.status if self.path == "/healthz" else 404)
                self.end_headers()
                self.wfile.write(json.dumps(self.server.payload).encode())

            def log_message(self, *args):
                pass

        with HTTPServer(("127.0.0.1", 0), Health) as server:
            worker = Thread(target=server.serve_forever, args=(0.02,))
            worker.start()
            try:
                services = generate_local_compose(list(ROLES))["services"]
                for role, (name, _, port) in ROLES.items():
                    cmd = services[name]["healthcheck"]["test"]
                    self.assertEqual(cmd[:2], ["CMD", "python3"])
                    args = [str(server.server_port) if arg == port else arg for arg in cmd[2:]]
                    identity = {"service": "sciauto-research-mcp"} if role == "paper" else {"role": role}
                    for status, body, ready in [(200, dict(identity, ok=True), True),
                                                (503, dict(identity, ok=True), False),
                                                (200, dict(identity, ok=False), False),
                                                (200, {"ok": True, "role": "other"}, False)]:
                        server.status, server.payload = status, body
                        check = subprocess.run([sys.executable, *args], timeout=8, capture_output=True)
                        self.assertEqual(check.returncode == 0, ready, (role, status, body, check.stderr))
            finally:
                server.shutdown()
                worker.join()

    def repository_services(self):
        source = Path(__file__).resolve().parents[2] / "docker-compose.yml"
        try:
            import yaml
        except ImportError:
            if not shutil.which("docker"):
                self.skipTest("Docker Compose or PyYAML is needed to expand YAML anchors")
            config = subprocess.check_output(
                ["docker", "compose", "-f", str(source), "--profile", "gpu", "config", "--format", "json"],
                timeout=60)
            return json.loads(config)["services"]
        return yaml.safe_load(source.read_text(encoding="utf8"))["services"]

    def test_ipc_readonly_and_sandbox_network_isolation_after_expansion(self):
        services = self.repository_services()

        def readonly_ipc(mount):
            if isinstance(mount, str):
                return mount == "sciauto_ipc:/run/sciauto-ipc:ro"
            return (mount.get("source") == "sciauto_ipc" and mount.get("target") == "/run/sciauto-ipc"
                    and mount.get("read_only") is True)

        for name in ("sciauto-paper-mcp", "sciauto-science-runner", "sciauto-typesetter", "sciauto-science-gpu"):
            service = services[name]
            with self.subTest(name=name):
                if name == "sciauto-paper-mcp":
                    self.assertIn("sciauto_mcp_net", service["networks"])
                    self.assertNotIn("sciauto_sandbox", service["networks"])
                else:
                    self.assertEqual(set(service["networks"]), {"sciauto_sandbox"})
                self.assertTrue(any(readonly_ipc(volume) for volume in service["volumes"]))

    def test_repository_and_generated_checks_agree(self):
        repo = self.repository_services()
        local = generate_local_compose(list(ROLES))["services"]
        for name, _, _ in ROLES.values():
            self.assertEqual(repo["sciauto-web"]["depends_on"][name]["condition"], "service_healthy")
            self.assertEqual(repo[name]["healthcheck"], local[name]["healthcheck"])
        self.assertIn("8768", repo["sciauto-science-gpu"]["healthcheck"]["test"])
