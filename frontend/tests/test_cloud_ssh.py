"""Offline cloud endpoints, compatibility with old profiles and no implicit dispatch."""
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import patch
import json
import subprocess
import sys

import local_ssh as profiles
import local_ssh_transport as ssh
import local_ssh_trust as trust
import local_gui
from local_backend import Library
from local_remote_project import endpoint_key
from local_subagents import InvalidProfile

CLOUD = dict(alias="pod", hostName="2001:db8::2", user="cloud-user", port=33222, note="")
VIA = dict(proxyJump="lab@relay.example:2244", identityName="cloud.pem")


class CloudProfiles(TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(TemporaryDirectory()))
        self.lib = Library(self.root, [])

    def test_old_profile_can_be_upgraded_and_reopened_without_using_keys(self):
        direct = dict(CLOUD, hostName="node.example")
        old = self.lib.put_ssh(None, direct)
        self.assertEqual(endpoint_key(old), '["cloud-user","node.example",33222]')
        via = self.lib.put_ssh(old["version"], CLOUD | VIA)
        lib = Library(self.root, [])
        self.assertEqual([via], lib.ssh_hosts()["items"])
        with lib.profile_scope(None) as (project, _), project.transaction() as db:
            row = profiles.selected(db, via["alias"], via["version"])
        self.assertEqual(row, via)
        self.assertNotEqual(endpoint_key(row), endpoint_key(CLOUD))
        text = lib.ssh_export("pod", via["version"])["text"]
        self.assertIn("ProxyJump lab@relay.example:2244", text)
        self.assertIn("IdentityFile ~/.ssh/cloud.pem", text)
        changed = lib.put_ssh(via["version"], direct)
        self.assertEqual([changed], lib.ssh_hosts()["items"])
        self.assertNotIn("ProxyJump", lib.ssh_export("pod", changed["version"])["text"])

    def test_direct_ipv6_uses_exact_port_and_separate_fingerprint(self):
        saved = self.lib.put_ssh(None, CLOUD)
        self.assertEqual(trust.host_label(saved), "[2001:db8::2]:33222")
        self.assertEqual(trust.host_label(CLOUD | {"port":22}), "2001:db8::2")
        self.assertEqual(profiles.identity_reply(b"pod_77\n"), "pod_77")
        self.assertEqual(profiles.identity_reply(b"2001:db8::2\n"), "2001:db8::2")

    def test_never_scan_private_target_outside_bastion(self):
        row = self.lib.put_ssh(None, CLOUD | VIA)
        with patch.object(ssh, "hostname", side_effect=trust.UnknownHost("ed25519")), \
             patch.object(trust, "read_public_key") as scan, self.assertRaisesRegex(InvalidProfile, "跳板"):
            self.lib.ssh_identity("pod", row["version"])
        scan.assert_not_called()

    def test_jump_endpoint_boundaries(self):
        for jump in ("cloud-user@relay:1","relay:65535","user@[2001:db8::1]:2200","gateway"):
            with self.subTest(jump=jump):
                self.assertEqual(profiles.valid(CLOUD | {"proxyJump":jump})["proxyJump"],jump)
        for jump in ("[127.0.0.1]","relay:65536","relay:0","none","no route","[abc]"):
            with self.subTest(jump=jump),self.assertRaises(InvalidProfile):
                profiles.valid(CLOUD | {"proxyJump":jump})

    def test_endpoint_rejects_invalid_or_executable_options(self):
        direct = dict(CLOUD, hostName="node.example")
        for fields in [dict(proxyJump=j) for j in ("-x", "none", "NONE", "remote:70000", "x:0", "x\nHost evil", "x;id", "y#t", "u:p@x")] + [
            {"hostName":"2001:bad::broken"}, {"hostName":"x%h"}, {"useSshConfig":True},
            {"identityName":"../secret"}, {"identityName":"~/.ssh/name"}, {"identityName":"-x"},
            {"identityName":"bad\nUser foo"}, {"identityName":"abc%h"}]:
            with self.subTest(fields=fields),self.assertRaises(ValueError):
                profiles.valid(direct | fields)

    def test_jump_uses_isolated_client_config_and_port(self):
        with patch.object(ssh, "client", return_value=(Path(sys.executable),["-o","BatchMode=yes"],{})):
            argv,_ = ssh.arguments(CLOUD | VIA, "")
            self.assertEqual(argv[argv.index("-J")+1], VIA["proxyJump"])
            self.assertEqual(argv[-1], CLOUD["hostName"])
            self.assertIn("IdentityFile=~/.ssh/cloud.pem", argv)
            self.assertIn("StrictHostKeyChecking=yes", argv)
            self.assertIn("ClearAllForwardings=yes", argv)
            config = Path(argv[argv.index("-F")+1]).read_text()
            self.assertIn("StrictHostKeyChecking yes", config)
            self.assertIn("BatchMode yes", config)
            self.assertNotIn("cloud.pem", config)

    def test_native_client_parses_hop_and_mapped_ipv6_port_without_connecting(self):
        argv, env = ssh.arguments(CLOUD | VIA, "")
        result = subprocess.run([argv[0],"-G",*argv[1:]], env=env, capture_output=True, timeout=6)
        self.assertEqual(result.returncode, 0, result.stderr)
        config = dict(line.split(" ", 1) for line in result.stdout.decode().splitlines() if " " in line)
        self.assertEqual(config["hostname"], CLOUD["hostName"])
        self.assertEqual(config["port"], str(CLOUD["port"]))
        self.assertEqual(config["proxyjump"], VIA["proxyJump"])
        self.assertEqual(config["identityfile"], "~/.ssh/cloud.pem")
        self.assertIn(config["stricthostkeychecking"], ("true","yes"))
        self.assertEqual(config["forwardagent"], "no")

    def test_desktop_and_compute_can_resolve_python_without_replaying_the_command(self):
        for command in (local_gui.LOADER, ssh.python_command("pass")):
            self.assertIn("command -v python3", command)
            self.assertIn("command -v python ", command)
            self.assertEqual(command.count('exec "$py"'), 1)
        self.assertIn("Python 3",ssh.failure(b"SCIAUTO-NO-PYTHON"))

    def test_login_validates_options_again_before_asking_for_a_password(self):
        with patch.object(ssh, "client") as start:
            for field in [VIA,{"proxyJump":"via:99999"},{"identityName":"../other"}]:
                with self.subTest(field=field),self.assertRaises(InvalidProfile):
                    ssh.arguments(CLOUD | field, "synthetic")
        start.assert_not_called()

    def test_retired_gpu_requests_never_enter_transport(self):
        with patch.object(ssh, "exchange") as send:
            for op in ("gpu-submit","gpu-read","gpu-cancel","reader-gpu-read"):
                with self.subTest(op=op), self.assertRaises(ValueError):
                    ssh.project_request(CLOUD,"",dict(op=op, intent="synthetic"))
        send.assert_not_called()

    def test_packed_remote_request_loads_without_repo_on_python_only_image(self):
        def local_exchange(row, password, command, data, timeout):
            self.assertIn("command -v python3", command)
            self.assertIn("command -v python", command)
            length, payload = data.split(b"\n", 1)
            program = payload[:int(length)]
            self.assertNotIn(b"import gpu_slurm", program)
            self.assertNotIn(b"import slurm_policy", program)
            # Isolate imports from the checkout and run the same loader on an invalid synthetic intent.
            response = subprocess.run([sys.executable, "-I", "-B", "-c",
                "import sys;r=sys.stdin.buffer;exec(compile(r.read(int(r.readline())),'<packed>','exec'))"],
                input=data, capture_output=True, cwd=self.root, timeout=8)
            self.assertEqual(response.returncode, 0, response.stderr)
            self.assertIn("error", json.loads(response.stdout))
            return b'{"ok":{"intent":"invalid"}}'
        with patch.object(ssh,"exchange",side_effect=local_exchange):
            ssh.project_request(CLOUD, "", dict(op="run-command", intent="invalid"))
