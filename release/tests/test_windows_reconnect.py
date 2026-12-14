"""Real WebView2 with a rotating, test-only loopback launcher identity."""
import hashlib
import json
import os
from pathlib import Path
import shutil
import subprocess
import socket
import sys
import unittest
import venv

from release.desktop.windows_package import desktop_dependencies
from release.tests.test_local_setup_installer import _InstallerTempDir


@unittest.skipUnless(os.name == "nt", "Native Windows WebView2")
class WindowReconnect(unittest.TestCase):
    def test_draft_survives_background_rotation_and_expired_read(self):
        repo = Path(__file__).resolve().parents[2]
        with _InstallerTempDir() as folder:
            root = Path(folder)
            exe = root / "Reconnect.exe"
            for dll in (repo / "third_party/webview2").glob("*.dll"):
                shutil.copyfile(dll, root / dll.name)
            subprocess.run([
                Path(os.environ["WINDIR"]) / "Microsoft.NET/Framework64/v4.0.30319/csc.exe",
                "/nologo", "/platform:x64", "/codepage:65001", "/main:ReconnectTest",
                "/r:System.Drawing.dll", "/r:System.Windows.Forms.dll", "/r:System.Web.Extensions.dll",
                *["/r:" + str(dll) for dll in root.glob("Microsoft.*.dll")],
                "/out:" + str(exe), *desktop_dependencies(), repo / "release/desktop/Desktop.cs",
                Path(__file__).with_name("WindowReconnect.cs"),
            ], check=True, timeout=30)
            state = root / "state-py"
            state.mkdir()
            app = root / "frontend"
            app.mkdir()
            (app / "__init__.py").touch()
            shutil.copyfile(Path(__file__).with_name("reconnect_server.py"), app / "local_server.py")
            shutil.copyfile(repo / "frontend/open_shell/api/rpc-client.js", root / "rpc.js")
            launcher = root / "local_setup.py"
            shutil.copyfile(repo / "release/desktop/local_setup.py", launcher)
            venv.EnvBuilder(with_pip=False).create(root / "venv")
            python = root / "venv/Scripts/python.exe"
            with socket.socket() as sock:
                sock.bind(("127.0.0.1", 0))
                port = sock.getsockname()[1]
            wheel = root / "fixture.whl"
            wheel.touch()
            components = dict(wheel=wheel.name, wheelSHA256=hashlib.sha256(b"").hexdigest(),
                              applicationCommit="fixture")
            profile = dict(components, mode="local-python", port=port, venvPython=str(python),
                           projectsDir=str(root / "projects"), basePython=sys.executable)
            (root / "components.json").write_text(json.dumps(components))
            (state / "setup-profile.json").write_text(json.dumps(profile))
            env = dict(os.environ, SCIAUTO_WEB_PORT=str(port), PYTHONPATH="")
            args = [python, "-IB", "-X", "utf8", launcher]
            try:
                subprocess.run([*args, "start-python", "--runtime", root, "--state", state],
                               check=True, cwd=root, env=env, capture_output=True, timeout=40)
                result = subprocess.run([exe, f"http://127.0.0.1:{port}/"],
                                        cwd=root, env=env, capture_output=True, timeout=32)
                trace = (state / "desktop-startup.log").read_bytes()
                self.assertEqual(result.returncode, 0, result.stdout + result.stderr + trace)
                self.assertIn(b"PASS heartbeat", result.stdout)
                self.assertIn(b"Attempting recovery", trace)
                self.assertEqual(len(set((root / "launches").read_text().splitlines())), 2)
                self.assertEqual((root / "reads").read_text().splitlines(),
                                 ["/local/ssh-hosts False", "/local/ssh-hosts True"])
            finally:
                if (state / "local-server.json").exists():
                    subprocess.run([*args, "stop-python", "--state", state],
                                   check=True, cwd=root, env=env, capture_output=True, timeout=15)
