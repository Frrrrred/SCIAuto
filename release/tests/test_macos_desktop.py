"""Desktop contracts that can be exercised without a Mac or a live workbench."""
import hashlib
import json
import os
from pathlib import Path
import shutil
import socket
import subprocess
import sys
import tarfile
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from release.desktop import local_setup, mac_builder, package_unix


class MacDesktop(unittest.TestCase):
    @unittest.skipUnless(sys.platform == "darwin", "requires Darwin socket semantics")
    def test_immediate_restart_after_connection_without_sharing_a_live_port(self):
        from frontend.local_server import DesktopServer

        with DesktopServer(("127.0.0.1", 0), None) as server:
            address = server.server_address
            with self.assertRaises(OSError):
                DesktopServer(address, None)
            with socket.create_connection(address, timeout=5) as client:
                peer, _ = server.get_request()
                peer.close()
                self.assertEqual(client.recv(1), b"")
        with DesktopServer(address, None) as reopened:
            self.assertEqual(reopened.server_address, address)

    def test_runtime_verification_precedes_extraction(self):
        with TemporaryDirectory() as tmp:
            archive = Path(tmp) / "python.tar.gz"
            archive.write_bytes(b"untrusted")
            with self.assertRaisesRegex(ValueError, "SHA-256"):
                mac_builder.unpack_python(archive, {"sha256": "0" * 64, "bytes": 9})
            with self.assertRaisesRegex(ValueError, "SHA-256"):
                mac_builder.unpack_python(archive, {"sha256": hashlib.sha256(b"untrusted").hexdigest(), "bytes": 8})
            self.assertFalse((archive.parent / "standalone").exists())

    def test_offline_python_keeps_its_license_and_binaries(self):
        with TemporaryDirectory() as tmp:
            archive = Path(tmp) / "python.tar.gz"
            with tarfile.open(archive, "w:gz") as package:
                for filename in ("python/bin/python3", "python/LICENSE"):
                    package.addfile(tarfile.TarInfo(filename))
            digest = hashlib.sha256(archive.read_bytes()).hexdigest()
            runtime = mac_builder.unpack_python(archive, {"sha256": digest, "bytes": archive.stat().st_size})
            self.assertTrue((runtime / "bin/python3").is_file())
            self.assertTrue((runtime / "LICENSE").is_file())

    def test_profile_lives_below_application_support_and_respects_an_isolated_home(self):
        support = Path.home() / "Library/Application Support/SCIAuto"
        with patch.object(local_setup.sys, "platform", "darwin"):
            self.assertEqual(local_setup.default_venv_dir(support), support / "venv")
            self.assertEqual(local_setup.default_projects_dir(support), support / "projects")
            fixture = support / "隔离验收"
            self.assertEqual(local_setup.default_venv_dir(fixture), fixture / "venv")
            self.assertEqual(local_setup.default_projects_dir(fixture), fixture / "projects")

    def test_mac_staging_preserves_licenses_and_omits_windows_binaries(self):
        with TemporaryDirectory() as tmp:
            root = Path(tmp)
            meta = dict(platform="linux/arm64", installerMode="local-self-configuring",
                        version="1.0.0", wheel="desktop.whl", roles={})
            (root / "components.json").write_text(json.dumps(meta))
            for path in ("LICENSE", "THIRD_PARTY_NOTICES.md", "third_party/hacl/CPython-LICENSE",
                         "local_setup.py", "install_runtime.py", ".dockerignore", "desktop.whl",
                         "third_party/webview2/WebView2Loader.dll"):
                (root / path).parent.mkdir(parents=True, exist_ok=True)
                (root / path).write_bytes(b"test")
            shutil.copyfile(package_unix.HERE / "local_setup.py", root / "local_setup.py")
            with self.assertRaises(ValueError):
                package_unix.stage(root, root / "wrong", "amd64")
            dest = root / "Resources"
            package_unix.stage(root, dest, "arm64")
            self.assertEqual((dest / "architecture").read_text().strip(), "arm64")
            self.assertFalse(list(dest.rglob("*.dll")))
            self.assertTrue((dest / "third_party/hacl/CPython-LICENSE").is_file())

    @unittest.skipUnless(shutil.which("sh"), "requires sh")
    def test_unavailable_engine_is_distinct_and_pair_is_stopped(self):
        with TemporaryDirectory() as tmp:
            root = Path(tmp)
            shutil.copyfile(Path(package_unix.__file__).with_name("launch.sh"), root / "launch.sh")
            state = root / "state"
            state.mkdir()
            (state / "setup-profile.json").write_text('{"mode":"local-docker"}')
            (state / "compose.active.json").write_text("{}")
            (root / "architecture").write_text("arm64")
            python = root / "python/bin/python3"
            python.parent.mkdir(parents=True)
            python.write_text("""#!/bin/sh
case "$3" in
  stop-host-pair) echo stopped >> state/calls ;;
  ensure-docker) echo created > state/host-pair-daemon.json; exit 7 ;;
  *) exit 9 ;;
esac
""", encoding="ascii")
            python.chmod(0o755)
            stub = python.parent / "docker"
            stub.write_text("""#!/bin/sh
case "$*" in
  *" info "*) [ "$ENGINE" != unavailable ] || exit 1; echo linux/arm64 ;;
  *" compose version") exit 0 ;;
  *" down") [ "$ENGINE" = ready ] ;;
  *) exit 9 ;;
esac
""", encoding="ascii")
            stub.chmod(0o755)
            def launch(engine, action):
                env = dict(os.environ, SCIAUTO_DESKTOP_STATE="state", SCIAUTO_APP_ROOT=".",
                           DOCKER_CONTEXT="", DOCKER_HOST="unix:///stub", ENGINE=engine)
                return subprocess.run(["sh", "-c", 'PATH="$PWD/python/bin:$PATH" exec sh launch.sh --quiet "$1"',
                                       "test", action], cwd=root, env=env, capture_output=True, timeout=10)
            self.assertNotEqual(launch("ready", "--check").returncode, 0)
            self.assertEqual((state / "calls").read_text().splitlines(), ["stopped"])
            for engine, status in (("unavailable", 69), ("failed", 1), ("ready", 0)):
                result = launch(engine, "--stop")
                self.assertEqual(result.returncode, status, result.stderr)
            self.assertEqual((state / "calls").read_text().splitlines(), ["stopped"] * 4)

    @unittest.skipUnless(sys.platform == "darwin", "requires macOS permissions")
    def test_mac_python_staging_keeps_caches_out_of_signed_resources(self):
        with TemporaryDirectory() as tmp:
            root = Path(tmp)
            source = root / "source"
            exe = source / "bin/python3"
            exe.parent.mkdir(parents=True)
            shutil.copyfile("/usr/bin/true", exe)
            exe.chmod(0o755)
            lib = source / "lib/python3.13"
            lib.mkdir(parents=True)
            (lib / "module.py").touch()
            (source / "bin/python").symlink_to("python3")
            dest = root / "packaged"
            with patch.object(package_unix.mac_signing, "sign_python", return_value=1):
                package_unix._stage_mac_python(source, dest)
            self.assertEqual((dest / "bin/python").readlink(), Path("python3"))
            self.assertTrue(os.access(dest / "bin/python", os.X_OK))
            self.assertTrue(os.access(lib, os.W_OK))
            self.assertFalse(os.access(dest / "lib/python3.13", os.W_OK))
            with self.assertRaises(PermissionError):
                (dest / "lib/python3.13/__pycache__").mkdir()

    @unittest.skipUnless(shutil.which("sh"), "requires sh")
    def test_native_app_gets_only_its_private_url_and_stop_reports_failures(self):
        with TemporaryDirectory() as tmp:
            root = Path(tmp)
            shutil.copyfile(Path(package_unix.__file__).with_name("launch.sh"), root / "launch.sh")
            python = root / "python/bin/python3"
            python.parent.mkdir(parents=True)
            python.write_text("""#!/bin/sh
case " $* " in
    *" configure "*) echo '{"mode":"local-python"}' > "$SCIAUTO_DESKTOP_STATE/setup-profile.json" ;;
    *" start-python "*) echo 'http://127.0.0.1:56543/#test-only' ;;
    *" stop-python "*) exit 7 ;;
    *) exit 1 ;;
esac
""", encoding="ascii")
            python.chmod(0o755)
            env = dict(os.environ, SCIAUTO_DESKTOP_STATE="isolated state", SCIAUTO_APP_ROOT=".")
            def run(arg):
                return subprocess.run(["sh", "launch.sh", "--quiet", arg], cwd=root, env=env, text=True,
                                      capture_output=True, timeout=10)
            first = run("--native-url")
            self.assertEqual(first.returncode, 0, first.stderr)
            self.assertEqual(first.stdout.strip(), "http://127.0.0.1:56543/#test-only")
            self.assertNotIn("test-only", (root / "isolated state/startup.log").read_text())
            self.assertNotEqual(run("--stop").returncode, 0)
