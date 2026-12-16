"""The default open workbench should not pay for optional legacy renderers."""
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
from tempfile import TemporaryDirectory
from unittest import TestCase, mock, skipUnless
import zipfile

from release.desktop import local_setup as setup


class ColdStart(TestCase):
    def test_windows_pair_uses_the_interpreter_chosen_by_the_wizard(self):
        with mock.patch.object(setup.sys, "platform", "win32"), \
                mock.patch.object(setup, "discover_python_interpreters", return_value=[]) as discover:
            self.assertEqual(setup._pair_python(None), Path(sys.executable))
        discover.assert_not_called()

    def test_reconfigure_preserves_roles_unless_explicitly_changed(self):
        self.assertEqual(setup._configured_roles(None), list(setup.CANONICAL_ROLES))
        self.assertEqual(setup._configured_roles({"mode": "local-python"}), list(setup.CANONICAL_ROLES))
        legacy = {"mode": "local-docker"}
        self.assertEqual(setup._configured_roles(legacy), ["workbench", "paper", "science"])
        selected = {"roles": ["workbench", "typesetter"]}
        self.assertEqual(setup._configured_roles(selected), selected["roles"])
        self.assertEqual(setup._configured_roles(selected, "paper"), ["workbench", "paper"])
        with TemporaryDirectory() as temp:
            cmd = [sys.executable, "-I", "-B", setup.__file__, "launch-profile", "--state", temp, "--docker-roles"]
            self.assertEqual(subprocess.check_output(cmd, text=True).strip(), ",".join(setup.CANONICAL_ROLES))
            (Path(temp) / "setup-profile.json").write_text(json.dumps(selected), "utf-8")
            self.assertEqual(subprocess.check_output(cmd, text=True).strip(), "workbench,typesetter")

    def test_python_wizard_leaves_renderer_selection_to_the_workbench(self):
        desktop = Path(setup.__file__).with_name("Desktop.cs").read_text(encoding="utf-8")
        wizard = desktop.split("static Form CreateStudioWizardForm(", 1)[1].split(
            "static SetupResult ShowSetupWizardDialog(", 1)[0]
        self.assertIn("ConfigureLocalPython(", wizard)
        self.assertNotIn("ResolveStaticDist(", wizard)
        self.assertIn("buildNow ? ResolveStaticDist()", desktop)

    def test_desktop_never_rebuilds_a_renderer_from_a_legacy_workspace(self):
        with TemporaryDirectory() as temp, mock.patch.dict(os.environ, {
            "SCIAUTO_UI_MODE": "", "SCIAUTO_DIST_DIR": "", "SCIAUTO_RENDERER_DIR": temp,
            "CLAWSGO_ASAR": str(Path(temp) / "old.asar"),
        }), mock.patch.object(setup, "discover_python_interpreters", return_value=[]) as probe:
            marker = Path(temp) / "module-index.json"
            for cached in (False, True):
                if cached:
                    marker.write_text("{}", "utf-8")
                self.assertIsNone(setup.ensure_local_renderer_dist())
            probe.assert_not_called()

    def test_explicit_static_site_still_works_unless_open_is_forced(self):
        with TemporaryDirectory() as temp, mock.patch.dict(os.environ, {
            "SCIAUTO_UI_MODE": "", "SCIAUTO_DIST_DIR": temp
        }):
            self.assertIsNone(setup.ensure_local_renderer_dist())
            (Path(temp) / "index.html").write_text("site", "utf-8")
            self.assertEqual(setup.ensure_local_renderer_dist(), Path(temp).resolve())
            os.environ["SCIAUTO_UI_MODE"] = "open"
            self.assertIsNone(setup.ensure_local_renderer_dist())

    def test_upgrade_removes_stale_mount_even_if_profile_was_already_updated(self):
        with TemporaryDirectory() as temp, mock.patch.dict(os.environ, {
            "SCIAUTO_UI_MODE": "open", "SCIAUTO_DIST_DIR": temp
        }), mock.patch.object(setup, "ensure_host_pair_daemon", return_value=None), \
                mock.patch.object(setup.subprocess, "run", return_value=subprocess.CompletedProcess([], 0, "rev")):
            root = Path(temp)
            (root / "index.html").write_text("old", "utf-8")
            manifest = dict(version="1.0.0", applicationCommit="rev", wheelSHA256="same")
            (root / "components.json").write_text(json.dumps(manifest), "utf-8")
            profile = dict(manifest, roles=["workbench"], imagesBuilt=True, localDistDir="", port=57043)
            (root / "setup-profile.json").write_text(json.dumps(profile), "utf-8")
            compose = setup.generate_local_compose(["workbench"], version="1.0.0", port=57043, dist_dir=root)
            file = root / "compose.active.json"
            file.write_text(json.dumps(compose), "utf-8")
            result = setup.ensure_local_docker_ready(runtime_dir=root, state_dir=root)
            self.assertFalse(result["rebuilt"])
            self.assertTrue(result.get("composeUpdated"))
            web = json.loads(file.read_bytes())["services"]["sciauto-web"]
            self.assertNotIn("SCIAUTO_DIST_DIR", web["environment"])
            self.assertFalse(any(":/opt/sciauto-dist:" in v for v in web["volumes"]))
            self.assertFalse(setup.ensure_local_docker_ready(runtime_dir=root, state_dir=root).get("composeUpdated"))
            self.assertEqual((root / "index.html").read_text("utf-8"), "old")

    @skipUnless(shutil.which("sh"), "requires a POSIX shell")
    def test_posix_docker_without_host_python_suppresses_stale_renderer(self):
        with TemporaryDirectory() as temp:
            root = Path(temp)
            shutil.copyfile(Path(setup.__file__).with_name("launch.sh"), root / "launch.sh")
            (root / "architecture").write_text("amd64", "ascii")
            (root / "setup-profile.json").write_text('{"mode":"local-docker"}', "ascii")
            old = setup.generate_local_compose(["workbench"])
            old["services"]["sciauto-web"]["environment"]["SCIAUTO_DIST_DIR"] = "/opt/sciauto-dist"
            compose = root / "compose.active.json"
            compose.write_text(json.dumps(old), "utf-8")
            fake = root / "bin"
            fake.mkdir()
            for name in ("python3", "python3.11", "python3.12", "python3.13"):
                (fake / name).write_bytes(b"#!/bin/sh\nexit 1\n")
            (fake / "docker").write_bytes(b"""#!/bin/sh
case " $* " in
  *" info "*) echo linux/amd64 ;;
  *" compose version "*) exit 0 ;;
  *" up "*) case " $* " in *" -f - "*) cat > override.json ;; esac ;;
  *" exec "*) echo 'http://127.0.0.1:57043/#sample' ;;
  *) exit 1 ;;
esac
""")
            for command in fake.iterdir():
                command.chmod(0o755)
            env = dict(os.environ, SCIAUTO_APP_ROOT=".", SCIAUTO_DESKTOP_STATE=".", SCIAUTO_WEB_PORT="57043",
                       SCIAUTO_PYTHON="", SCIAUTO_UI_MODE="", SCIAUTO_DIST_DIR="", SCIAUTO_RENDERER_DIR="old",
                       CLAWSGO_ASAR="obsolete", DOCKER_CONTEXT="", DOCKER_HOST="unix:///tmp/no-real-engine")
            subprocess.run(["sh", "-c", 'PATH="$PWD/bin:/usr/bin:/bin" sh launch.sh --check'],
                           cwd=temp, env=env, check=True, timeout=12)
            self.assertTrue((root / "override.json").exists(), "Legacy Compose was reused unmodified")
            override = json.loads((root / "override.json").read_bytes())
            web = override["services"]["sciauto-web"]["environment"]
            self.assertEqual(web["SCIAUTO_UI_MODE"], "open")
            self.assertEqual(web["SCIAUTO_DIST_DIR"], "")
            self.assertEqual(json.loads(compose.read_bytes()), old)

    def test_isolated_interpreter_loads_verified_bridge_without_pythonpath(self):
        with TemporaryDirectory() as tmp:
            runtime = Path(tmp).resolve() / "isolated" / "app"
            runtime.mkdir(parents=True)
            script = runtime / "local_setup.py"
            script.write_bytes(Path(setup.__file__).read_bytes())
            # A portable install may be nested under another checkout.
            for relative in ("workbench/host_pair.py", "sciauto/route_policy.py"):
                shadow = runtime.parents[1] / relative
                shadow.parent.mkdir()
                shadow.write_text("raise AssertionError('wrong source')", "ascii")
            wheel = runtime / "sciauto-1.0.0-py3-none-any.whl"
            with zipfile.ZipFile(wheel, "w") as package:
                for name in ("workbench/__init__.py", "sciauto/__init__.py", "sciauto/route_policy.py"):
                    package.writestr(name, "")
                package.writestr("workbench/host_pair.py", "origin = 'verified-test-bridge'")
            manifest = {"wheel": wheel.name, "wheelSHA256": setup.sha256_file(wheel)}
            (runtime / "components.json").write_text(json.dumps(manifest), "utf-8")
            code = ("import sys,runpy; f=runpy.run_path(sys.argv[1]); "
                    "f['_load_host_pair_runtime'](f['Path'](sys.argv[1]).parent,sys.argv[2]); "
                    "from workbench.host_pair import origin; assert origin=='verified-test-bridge'")
            cmd = [sys.executable, "-I", "-S", "-B", "-c", code, str(script), manifest["wheelSHA256"]]
            subprocess.run(cmd, check=True, timeout=10)
            wheel.write_bytes(b"changed")
            self.assertNotEqual(subprocess.run(cmd, capture_output=True, timeout=10).returncode, 0)

    def test_host_pair_uses_verified_wheel_without_unpacking_frontend(self):
        with TemporaryDirectory() as temp:
            root = Path(temp).resolve()
            runtime = root / "app"
            runtime.mkdir()
            wheel = runtime / "sciauto-1.0.0-py3-none-any.whl"
            with zipfile.ZipFile(wheel, "w") as package:
                for name in ("workbench/__init__.py", "workbench/host_pair.py",
                             "sciauto/__init__.py", "sciauto/route_policy.py",
                             "frontend/local_assets.py", "frontend/ui/home.js"):
                    package.writestr(name, "")
            manifest = {"wheel": wheel.name, "wheelSHA256": setup.sha256_file(wheel)}
            (runtime / "components.json").write_text(json.dumps(manifest), "utf-8")
            with mock.patch.object(setup, "__file__", str(runtime / "local_setup.py")):
                result = setup._host_pair_runtime(runtime)
                self.assertEqual(result, (wheel, manifest["wheelSHA256"]))
                subprocess.run([sys.executable, "-I", "-S", "-B", "-c",
                                "import sys; sys.path.insert(0, sys.argv[1]); "
                                "import workbench.host_pair, sciauto.route_policy", str(result[0])],
                               check=True, timeout=10)
                self.assertFalse((root / "runtime-extract").exists())
                wheel.write_bytes(b"modified")
                self.assertIsNone(setup._host_pair_runtime(runtime))

    def test_host_pair_only_reuses_the_matching_runtime_after_upgrade(self):
        with TemporaryDirectory() as temp:
            root = Path(temp).resolve()
            pair = setup._pair_mount_path(root)
            pair.mkdir(parents=True)
            (pair / "host.pem").touch()
            def mark_ready():
                (pair / "pair.json").write_text(json.dumps({"port": 1234, "expires": 4102444800}))

            mark_ready()
            with mock.patch.object(setup, "_host_pair_runtime", return_value=(root / "app.whl", "new")), \
                    mock.patch.object(setup, "_live_record", return_value={"wheelSHA256": "new"}) as live, \
                    mock.patch.object(setup, "_is_port_reachable", return_value=True), \
                    mock.patch.object(setup, "discover_python_interpreters", return_value=[{"path": sys.executable}]), \
                    mock.patch.object(setup, "stop_host_pair_daemon") as stop, \
                    mock.patch.object(setup.subprocess, "Popen") as spawn, \
                    mock.patch.object(setup, "_record_process") as record:
                self.assertEqual(setup.ensure_host_pair_daemon(state_dir=root), pair)
                stop.assert_not_called()
                spawn.assert_not_called()
                spawn.return_value.poll.side_effect = mark_ready
                for previous in ({}, {"wheelSHA256": "old"}):
                    live.return_value = previous | {"pid": 123}
                    self.assertEqual(setup.ensure_host_pair_daemon(state_dir=root), pair)
                    stop.assert_called_once_with(root)
                    record.assert_called_once()
                    self.assertEqual(record.call_args.kwargs["wheelSHA256"], "new")
                    stop.reset_mock()
                    record.reset_mock()

    def test_isolated_interpreter_does_not_fork_to_inspect_itself(self):
        code = """import sys, runpy, json, subprocess
from pathlib import Path
func = runpy.run_path(sys.argv[1])['_python_info']
def fail(*a, **kw): raise AssertionError('redundant interpreter')
subprocess.check_output = fail
print(json.dumps(func(Path(sys.executable))))
"""
        output = subprocess.check_output([sys.executable, "-IB", "-c", code, setup.__file__])
        self.assertEqual(json.loads(output), setup._python_info(Path(sys.executable)))

    def test_web_assets_do_not_scan_host_file_associations(self):
        code = """import mimetypes, sys
sys.path.insert(0,sys.argv[1])
def fail(*a,**k): raise AssertionError('host registry read')
mimetypes.init = fail
import preview
for name, mime in [('test.js','text/javascript'), ('docs/index.html','text/html'),
                   ('a.css','text/css'),('a.map','application/octet-stream'),
                   ('图.SVG','image/svg+xml'), ('a.wasm','application/wasm')]:
    assert preview.asset_mime(name) == mime
"""
        subprocess.check_call([sys.executable, "-IB", "-c", code,
                               str(Path(__file__).resolve().parents[2] / "frontend")])
