"""Exercise a Finder-like minimal PATH without reading or changing a real user profile."""
from contextlib import closing
import os
from pathlib import Path
import plistlib
import sqlite3
import sys
import tempfile
from unittest import TestCase, mock

from workbench import cc_switch_client as cc, process_monitor, runtime_paths


class MacEnvironment(TestCase):
    def setUp(self):
        self.home = Path(self.enterContext(tempfile.TemporaryDirectory())).resolve()
        self.enterContext(mock.patch.object(Path, "home", return_value=self.home))
        self.enterContext(mock.patch.object(sys, "platform", "darwin"))
        self.enterContext(mock.patch.dict(os.environ, SCIAUTO_CONTAINER_MODE="0", SCIAUTO_CC_SWITCH_HOME="",
                                         SCIAUTO_CC_SWITCH_URL="", SCIAUTO_CC_SWITCH_KEY="", SCIAUTO_CC_SWITCH_EXE=""))
        self.which = self.enterContext(mock.patch.object(runtime_paths.shutil, "which", return_value=None))

    def executable(self, rel):
        path = self.home / rel
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(b"test fixture")
        path.chmod(0o755)
        return path

    def test_only_a_local_desktop_venv_can_offer_a_typst_command(self):
        app = self.home / "Library/Application Support/SCIAuto"
        for root in (app / "venv", app / "venv-abcd0123456789ef", app / "venv-1234", self.home / "venv"):
            with self.subTest(root=root), mock.patch.object(sys, "prefix", str(root)), \
                    mock.patch.object(sys, "executable", str(root / "bin/python")), \
                    mock.patch.object(process_monitor, "_probe_binary", return_value=(False, "missing")), \
                    mock.patch("importlib.util.find_spec", side_effect=lambda name: True if name == "ensurepip" else None):
                component = process_monitor._compiler_check(True, False)["components"][1]
                valid = root.parent == app and root.name in {"venv", "venv-abcd0123456789ef"}
                self.assertEqual(component.get("macVenv"), root.name if valid else None)
                self.assertNotIn("macVenv", process_monitor._compiler_check(True, True)["components"][1])
                with mock.patch.object(sys, "base_prefix", str(root)):
                    self.assertNotIn("macVenv", process_monitor._compiler_check(True, False)["components"][1])
                with mock.patch.object(sys, "executable", "/usr/bin/python3"):
                    self.assertNotIn("macVenv", process_monitor._compiler_check(True, False)["components"][1])

    def test_finder_probe_and_execution_see_the_same_binaries_after_install(self):
        with mock.patch.object(runtime_paths, "_MACOS_ROOT", self.home), \
                mock.patch.object(process_monitor, "_run_version", return_value=(True, "installed")) as run:
            self.assertIsNone(runtime_paths.find_tool("Rscript"))
            r = self.executable("Library/Frameworks/R.framework/Resources/bin/Rscript")
            docker = self.executable("Applications/Docker.app/Contents/Resources/bin/docker")
            tex = self.executable("Library/TeX/texbin/xelatex")
            for exe in (r, docker, tex):
                self.assertEqual(process_monitor._probe_binary((exe.name,), refresh=True), (True, "installed"))
                run.assert_called_with(str(exe), "--version")
            self.assertEqual(runtime_paths.resolve_container_cli(os_name="posix", env={})["cli"], [str(docker)])
            isolated = runtime_paths.resolve_container_cli(os_name="posix", env={"SCIAUTO_CONTAINER_MODE": "1"})
            self.assertEqual(isolated["source"], "missing")
            self.assertEqual(runtime_paths.docker_command(), str(docker))
            env = {"PATH": "/usr/bin"}
            runtime_paths.extend_typesetter_path(env)
            runtime_paths.extend_typesetter_path(env)
            self.assertEqual(env["PATH"].split(os.pathsep).count(str(tex.parent)), 1)

    def test_homebrew_is_a_fallback_and_never_exposed_to_container_probes(self):
        r = self.executable("opt/homebrew/bin/Rscript")
        with mock.patch.object(runtime_paths, "_MACOS_ROOT", self.home):
            self.which.return_value = "/custom/bin/Rscript"
            self.assertEqual(runtime_paths.find_tool("Rscript"), "/custom/bin/Rscript")
            self.which.return_value = None
            self.assertEqual(runtime_paths.find_tool("Rscript"), str(r))
            self.assertFalse(process_monitor._probe_binary(("Rscript",), refresh=True, container_mode=True)[0])
            with mock.patch.dict(os.environ, SCIAUTO_CONTAINER_MODE="1"):
                self.assertIsNone(runtime_paths.find_tool("Rscript"))

    def test_user_tools_in_a_finder_session_must_be_executable(self):
        with mock.patch.object(runtime_paths, "_MACOS_ROOT", self.home / "System"):
            for path in ("Applications/Docker.app/Contents/Resources/bin/docker",
                         "Library/TinyTeX/bin/universal-darwin/xelatex"):
                binary = self.executable(path)
                self.assertEqual(runtime_paths.find_tool(binary.name), str(binary))
                with mock.patch.object(os, "access", return_value=False):
                    self.assertIsNone(runtime_paths.find_tool(binary.name))

    def test_windows_docker_still_falls_back_to_its_desktop_installation(self):
        with mock.patch.object(sys, "platform", "win32"), \
                mock.patch.object(runtime_paths, "_installed_windows_tool", return_value="desktop/docker.exe"):
            cli = runtime_paths.resolve_container_cli(os_name="nt", env={}, pipe_exists_fn=lambda _: False)
            self.assertEqual(cli["cli"], ["desktop/docker.exe"])

    def test_incomplete_cc_switch_bundle_does_not_break_environment_refresh(self):
        info = self.home / "Applications/CC Switch.app/Contents/Info.plist"
        info.parent.mkdir(parents=True)
        info.write_bytes(b'<?xml version="1.0"?><plist><dict>')
        with mock.patch.object(cc, "_MACOS_APPLICATIONS", self.home / "unused"):
            self.assertEqual(cc.detect_cc_switch_binary(), "")
            self.executable("Applications/CC Switch.app/Contents/other")
            for name in ("../other", 42, ""):
                info.write_bytes(plistlib.dumps({"CFBundleExecutable": name}))
                self.assertEqual(cc.detect_cc_switch_binary(), "")

    def test_cc_switch_uses_bundle_executable_then_refreshes_port_from_user_database(self):
        binary = self.executable("Applications/CC Switch.app/Contents/MacOS/cc-switch")
        info = binary.parents[1] / "Info.plist"
        info.write_bytes(plistlib.dumps({"CFBundleExecutable": binary.name}, fmt=plistlib.FMT_BINARY))
        with mock.patch.object(os, "access", return_value=False):
            self.assertEqual(cc.detect_cc_switch_binary(), "")
        self.assertEqual(cc.detect_cc_switch_binary(), str(binary))
        self.assertEqual(cc.resolve_cc_switch_connection().port, cc.DEFAULT_CC_SWITCH_PORT)
        home = self.home / ".cc-switch"
        home.mkdir()
        with closing(sqlite3.connect(home / "cc-switch.db")) as db:
            db.execute("CREATE TABLE proxy_config(app_type,listen_port,enabled,listen_address)")
            db.execute("INSERT INTO proxy_config VALUES('codex',17771,1,'127.0.0.1')")
            db.commit()
            self.assertEqual(cc.resolve_cc_switch_connection().port, 17771)
            db.execute("UPDATE proxy_config SET listen_port=17772")
            db.commit()
            self.assertEqual(cc.resolve_cc_switch_connection().port, 17772)
        with mock.patch.dict(os.environ, SCIAUTO_CONTAINER_MODE="1"):
            self.assertEqual(cc.detect_cc_switch_binary(), "")
