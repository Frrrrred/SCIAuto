"""The two desktop runtimes share one profile and one state-directory lock."""
from contextlib import contextmanager, redirect_stdout
import io
import json
import os
from pathlib import Path
import shutil
import subprocess
import tempfile
import time
import unittest
from unittest.mock import patch

from release.desktop import local_setup as setup


class SetupCoordination(unittest.TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory())).resolve()
        self.profile = self.root / "setup-profile.json"
        self.compose = self.root / "compose.active.json"
        wheel = self.root / "sample.whl"
        wheel.write_bytes(b"fixture")
        self.manifest = dict(version="2",applicationCommit="rev",wheelSHA256=setup.sha256_file(wheel),wheel=wheel.name)
        (self.root / "components.json").write_text(json.dumps(self.manifest),encoding="utf8")
        self.docker = dict(self.manifest,mode="local-docker",roles=["workbench"],port=56781,mirror="official",
                           imagesBuilt=True,projectsDir=str(self.root / "projects"),custom={"preference":1})
        self.python = dict(mode="local-python",basePython=str(self.root/"python"),port=56881)
        self.enterContext(patch.dict(os.environ,SCIAUTO_WEB_PORT=""))
        self.enterContext(patch.object(setup,"ensure_local_renderer_dist",return_value=None))
        self.pair = self.enterContext(patch.object(setup,"ensure_host_pair_daemon",return_value=None))
        self.labels = self.enterContext(patch.object(setup,"_image_labels",return_value="rev"))
        self.port = self.enterContext(patch.object(setup,"_is_port_reachable",return_value=False))
        self.enterContext(patch.object(setup,"default_projects_dir",return_value=self.root/"projects"))
        self.enterContext(patch.object(setup.subprocess,"run",side_effect=AssertionError("unexpected process")))
        self.enterContext(patch.object(setup,"_prepare_venv",side_effect=AssertionError("unexpected venv")))

    def save(self, value):
        self.profile.write_text(json.dumps(value),encoding="utf8")

    def invoke(self, *args):
        command = ["local_setup.py",*args,"--runtime",str(self.root),"--state",str(self.root)]
        with patch.object(setup.sys,"argv",command), redirect_stdout(io.StringIO()) as output:
            self.assertEqual(setup._cli(),0)
        return json.loads(output.getvalue())

    def test_explicit_stop_revokes_recovery_even_if_server_record_is_already_gone(self):
        marker = self.root / "program-stop"
        setup.stop_local_python_workbench(self.root,only_if_inactive=True)
        self.assertFalse(marker.exists())
        with patch.object(setup.sys, "argv", ["setup","stop-python","--state",str(self.root)]):
            self.assertEqual(setup._cli(),0)
            first = marker.read_bytes()
            self.assertEqual(len(first),32)
            setup.stop_local_python_workbench(self.root,only_if_inactive=True)
            self.assertEqual(marker.read_bytes(),first)
            self.assertEqual(setup._cli(),0)
            self.assertNotEqual(marker.read_bytes(),first)

    def start_docker(self, run, *, override="", host="unix:///test-only"):
        command = ["ensure-docker","--apply-project","sciauto-desktop-42",
                   "--docker-host",host,"--docker-bin","fake-docker"]
        with patch.object(setup.subprocess,"run",side_effect=run), \
                patch.object(setup.os,"getuid",return_value=42,create=True), \
                patch.dict(os.environ,SCIAUTO_WEB_PORT=override):
            return self.invoke(*command)

    def test_compose_apply_and_retry_hold_lock_and_only_confirm_success(self):
        self.save(self.docker)
        invoked = []
        def up(command, **opts):
            self.assertEqual(command, ["fake-docker","--host","unix:///test-only","compose","--env-file",
                                       "/dev/null","-f",str(self.compose),"-p","sciauto-desktop-42",
                                       "up","-d","--no-build","--pull","never"])
            self.assertTrue(opts["check"])
            with patch.object(setup.time,"monotonic",side_effect=[0,46]),self.assertRaisesRegex(RuntimeError,"稍后"):
                with setup._local_service_lock(self.root):
                    pass
            invoked.append(opts["env"]["SCIAUTO_WEB_PORT"])
            if len(invoked)==1:
                raise subprocess.CalledProcessError(1,command)
        with self.assertRaises(subprocess.CalledProcessError):
            self.start_docker(up)
        self.assertTrue(json.loads(self.profile.read_bytes())["pendingCompose"])
        self.assertEqual(self.start_docker(up,override="56792"),56792)
        saved = json.loads(self.profile.read_bytes())
        self.assertNotIn("pendingCompose",saved)
        self.assertEqual(saved["port"],self.docker["port"])
        self.assertEqual(saved["custom"],self.docker["custom"])
        self.assertEqual(self.start_docker(up),self.docker["port"])
        self.assertEqual(invoked,["56781","56792","56781"])

    def test_drift_during_apply_never_acknowledges_another_profile_or_compose(self):
        self.save(self.docker)
        def changed(command, **opts):
            self.save(dict(self.docker,port=58761,pendingCompose=True))
        with self.assertRaisesRegex(RuntimeError,"变"):
            self.start_docker(changed)
        self.assertEqual(json.loads(self.profile.read_bytes())["port"],58761)
        def changed_compose(command, **opts):
            self.compose.write_bytes(b'{"custom":true}')
        with self.assertRaisesRegex(RuntimeError,"变"):
            self.start_docker(changed_compose)
        self.assertEqual(json.loads(self.compose.read_bytes()),{"custom":True})
        self.assertTrue(json.loads(self.profile.read_bytes())["pendingCompose"])

    def test_changed_profile_after_prepare_is_not_used_for_compose_up(self):
        self.save(self.docker)
        def ready(**kwargs):
            self.save(dict(self.docker,port=59136))
            return {"profile":self.docker}
        with patch.object(setup,"ensure_local_docker_ready",side_effect=ready), \
                self.assertRaisesRegex(RuntimeError,"配置已更改"):
            self.start_docker(AssertionError("unexpected Compose up"))
        self.assertEqual(json.loads(self.profile.read_bytes())["port"],59136)

    def test_invalid_profile_never_counts_as_an_empty_installation(self):
        self.save(None)
        with self.assertRaisesRegex(RuntimeError,"配置"):
            self.invoke("configure","--mode","local-docker","--defer-build")
        self.assertEqual(self.profile.read_bytes(),b"null")
        self.assertFalse(self.compose.exists())

    def test_apply_requires_local_endpoint_before_daemon_or_image_inspection(self):
        self.save(self.docker)
        with self.assertRaises(ValueError):
            self.start_docker(AssertionError("unexpected process"),host="tcp://invalid")
        self.pair.assert_not_called()
        self.labels.assert_not_called()

    def test_docker_commands_wait_for_python_before_work(self):
        for cmd,handler in [
            (["configure","--mode","local-docker","--defer-build"],"provision_local_docker_env"),
            (["configure","--mode","local-docker"],"provision_local_docker_env"),
            (["ensure-docker"],"ensure_local_docker_ready"),
        ]:
            with self.subTest(command=cmd),setup._local_service_lock(self.root), \
                    patch.object(setup.time,"monotonic",side_effect=[0,46]), \
                    patch.object(setup,handler,return_value={}) as target:
                with self.assertRaisesRegex(RuntimeError,"稍后"):
                    self.invoke(*cmd)
                target.assert_not_called()
        self.assertFalse(self.profile.exists())
        self.assertFalse(self.compose.exists())

    def test_ensure_uses_new_port_and_projects_after_waiting(self):
        self.save(self.docker)
        after = dict(self.docker,port=56882,projectsDir=str(self.root/"revised"))
        lock = setup._local_service_lock

        @contextmanager
        def changed(directory):
            with lock(directory):
                self.save(after)
                yield

        with patch.object(setup,"_local_service_lock",side_effect=changed):
            report = self.invoke("ensure-docker")
        self.assertEqual(report["profile"]["port"],56882)
        self.assertEqual(report["profile"]["projectsDir"],after["projectsDir"])
        self.assertIn("56882",self.compose.read_text(encoding="utf8"))

    def test_stale_ensure_rechecks_the_mode_after_acquiring_the_lock(self):
        self.save(self.docker)
        @contextmanager
        def switched(directory):
            self.assertEqual(directory,self.root)
            self.save(self.python)
            yield
        with patch.object(setup,"_local_service_lock",side_effect=switched):
            with self.assertRaisesRegex(RuntimeError,"模式"):
                self.invoke("ensure-docker")
        self.labels.assert_not_called()
        self.pair.assert_not_called()
        self.assertEqual(json.loads(self.profile.read_bytes()),self.python)
        self.assertFalse(self.compose.exists())

    def test_wrong_mode_and_missing_or_ambiguous_profile_never_invoke_docker(self):
        for profile in [None,self.python,dict(venvPython="old"),{},
                        dict(venvPython="old",roles=["paper"]),dict(mode="future",roles=["paper"])]:
            if profile is not None:
                self.save(profile)
            with self.subTest(profile=profile), self.assertRaisesRegex(RuntimeError,"模式"):
                self.invoke("ensure-docker")
        self.labels.assert_not_called()
        self.pair.assert_not_called()

    def test_python_start_rejects_docker_profiles_including_legacy(self):
        for settings in [self.docker,dict(roles=["workbench"]),dict(mode="other")]:
            self.save(settings)
            with self.subTest(settings=settings), self.assertRaisesRegex(RuntimeError,"模式"):
                self.invoke("start-python")
            self.assertEqual(json.loads(self.profile.read_bytes()),settings)

    def test_live_python_or_docker_cannot_be_switched(self):
        self.save(self.python)
        with patch.object(setup,"_live_record",return_value={"pid":1}), self.assertRaisesRegex(RuntimeError,"停止"):
            self.invoke("configure","--mode","local-docker","--defer-build")
        self.assertEqual(json.loads(self.profile.read_bytes()),self.python)
        self.save(self.docker)
        self.port.return_value = True
        with self.assertRaisesRegex(RuntimeError,"停止"):
            self.invoke("configure","--mode","local-python","--python",str(self.root/"fixture"))
        with self.assertRaisesRegex(RuntimeError,"停止"):
            self.invoke("configure","--mode","local-docker","--port","56981","--defer-build")
        self.assertEqual(json.loads(self.profile.read_bytes()),self.docker)
        self.assertFalse(self.compose.exists())

    def test_existing_docker_port_does_not_block_same_mode_and_port(self):
        self.save(self.docker)
        self.port.return_value = True
        result = self.invoke("configure", "--mode", "local-docker", "--port", "56781", "--defer-build")
        self.assertFalse(result["imagesBuilt"])
        self.assertEqual(result["port"], self.docker["port"])
        self.assertEqual(json.loads(self.profile.read_bytes()),result)
        self.port.assert_not_called()

    def test_explicit_same_mode_reconfiguration_retains_preferences(self):
        self.save(self.docker)
        saved = self.invoke("configure","--mode","local-docker","--defer-build","--port","56839")
        self.assertEqual(saved["port"],56839)
        self.assertEqual(saved.get("custom"),self.docker["custom"])
        binary = self.root / "previous-python"
        binary.touch()
        self.save(dict(self.python,custom={"preferredKernel":"offline"}))
        with patch.object(setup,"_prepare_venv",return_value=(self.root,self.root,self.root)), \
                patch.object(setup,"_install_verified_pure_wheel_into_venv"):
            saved = self.invoke("configure","--mode","local-python","--python",str(binary),"--port","56839")
        self.assertEqual(saved["port"],56839)
        self.assertEqual(saved.get("custom"),{"preferredKernel":"offline"})
        self.assertNotIn("pendingCompose",saved)

    def test_first_python_install_cannot_replace_a_newer_profile(self):
        binary = self.root / "fixture"
        binary.touch()
        def competing_writer(*args,**kwargs):
            self.save(self.docker)
        with patch.object(setup,"_prepare_venv",return_value=(self.root,self.root,self.root)), \
                patch.object(setup,"_install_verified_pure_wheel_into_venv",side_effect=competing_writer), \
                self.assertRaisesRegex(RuntimeError,"配置已更改"):
            self.invoke("configure","--mode","local-python","--python",str(binary))
        self.assertEqual(json.loads(self.profile.read_bytes()),self.docker)

    def test_legacy_python_upgrade_keeps_custom_settings(self):
        binary = self.root / "earlier-python"
        binary.touch()
        legacy = dict(basePython=str(binary), port=56799, projectsDir=str(self.root / "old-projects"),
                      custom={"preferredKernel":"offline"}, wheelSHA256="old")
        self.save(legacy)
        prepared = (self.root / "venv", self.root / "packages", self.root / "scripts")
        with patch.object(setup,"_prepare_venv",return_value=prepared), \
                patch.object(setup,"_install_verified_pure_wheel_into_venv"), \
                patch.object(setup,"_bundled_mac_python",return_value=None):
            updated = setup._python_profile(self.root,self.root,None)
        self.assertEqual(updated["mode"],"local-python")
        self.assertEqual(updated["wheelSHA256"],self.manifest["wheelSHA256"])
        self.assertEqual(json.loads(self.profile.read_bytes()),updated)
        for key in ("basePython","port","projectsDir","custom"):
            self.assertEqual(updated.get(key),legacy[key])

    def test_legacy_docker_upgrade_preserves_preferences_no_recursive_lock(self):
        legacy = dict(self.docker,version="1")
        legacy.pop("mode")
        self.save(legacy)
        self.labels.return_value = "rev|"+self.manifest["wheelSHA256"]
        # Simulate a successful image build with no Docker binary.
        def build(runtime,manifest,mirror,command,pending,save):
            with patch.object(setup.time,"monotonic",side_effect=[0,46]),self.assertRaisesRegex(RuntimeError,"稍后"):
                with setup._local_service_lock(self.root):
                    pass
            save()
        with patch.object(setup,"_build_docker_roles",side_effect=build) as build_call:
            report = self.invoke("ensure-docker")
        build_call.assert_called_once()
        updated = report["profile"]
        self.assertEqual(updated["mode"],"local-docker")
        for field in ("roles","mirror","port","custom","projectsDir"):
            self.assertEqual(updated[field],legacy[field])
        self.assertEqual(json.loads(self.profile.read_bytes()),updated)
        self.assertEqual(updated["version"],"2")
        self.assertTrue(self.compose.is_file())
        with setup._local_service_lock(self.root):
            pass

    def test_interrupted_compose_update_uses_last_committed_preferences(self):
        self.save(self.docker)
        for name in ("pair.json","host.pem"):
            (self.root/name).write_bytes(b"fixture")
        expected = setup.generate_local_compose(["workbench"],version="2",port=self.docker["port"])
        for change in [dict(roles=["paper"]),dict(port=56666),dict(host_pair_dir=self.root)]:
            with self.subTest(change=change):
                fields = dict(roles=["workbench"],port=self.docker["port"]) | change
                other = setup.generate_local_compose(fields.pop("roles"),version="2",**fields)
                self.compose.write_text(json.dumps(other),encoding="utf8")
                self.assertTrue(self.invoke("ensure-docker").get("composeUpdated"))
                self.assertEqual(json.loads(self.compose.read_bytes()),expected)
                self.assertFalse(self.invoke("ensure-docker").get("composeUpdated"))
                self.assertEqual(json.loads(self.profile.read_bytes())["custom"],self.docker["custom"])

    def test_pair_only_change_remains_pending_across_unchanged_ensure(self):
        self.save(self.docker)
        original = setup.generate_local_compose(["workbench"],version="2",port=self.docker["port"])
        self.compose.write_text(json.dumps(original),encoding="utf8")
        for name in ("pair.json", "host.pem"):
            (self.root/name).write_bytes(b"fixture")
        self.pair.return_value = self.root
        update = self.invoke("ensure-docker")
        self.assertTrue(update.get("composeUpdated"))
        self.assertFalse(update["rebuilt"])
        saved = self.profile.read_bytes()
        self.assertTrue(json.loads(saved).get("pendingCompose"))
        self.assertFalse(self.invoke("ensure-docker").get("composeUpdated"))
        self.assertEqual(saved,self.profile.read_bytes())

    def test_hand_edited_compose_is_never_overwritten_by_refresh(self):
        self.save(self.docker)
        custom = setup.generate_local_compose(["paper"],version="2",port=self.docker["port"])
        custom["services"]["sciauto-web"]["labels"] = {"lab":"keep"}
        self.compose.write_text(json.dumps(custom),encoding="utf8")
        with self.assertRaisesRegex(RuntimeError,"Compose"):
            self.invoke("ensure-docker")
        with self.assertRaisesRegex(RuntimeError,"Compose"):
            self.invoke("configure","--mode","local-docker","--port","56781","--defer-build")
        self.assertEqual(json.loads(self.compose.read_bytes()),custom)
        self.assertEqual(json.loads(self.profile.read_bytes()),self.docker)

    def test_upgrade_refuses_profile_changed_during_image_check_or_build(self):
        legacy = dict(self.docker,version="1")
        current = dict(legacy,port=56812,custom={"preferredKernel":"new"})
        def build(runtime,manifest,mirror,command,pending,save):
            if phase == "build":
                self.save(current)
            save()
        def inspect(*args):
            if phase == "inspect":
                self.save(current)
            return "rev"
        for phase in ("inspect","build"):
            self.save(legacy)
            with self.subTest(phase=phase), patch.object(setup,"_image_labels",side_effect=inspect), \
                    patch.object(setup,"_build_docker_roles",side_effect=build):
                with self.assertRaisesRegex(RuntimeError,"配置已更改"):
                    self.invoke("ensure-docker")
                self.assertEqual(json.loads(self.profile.read_bytes()),current)
                self.assertFalse(self.compose.exists())

    def test_refresh_never_overwrites_new_preferences_or_launches_stale_profile(self):
        self.save(self.docker)
        current = dict(self.docker,port=56812)
        self.pair.side_effect = lambda **kwargs:self.save(current)
        with self.assertRaisesRegex(RuntimeError,"配置已更改"):
            self.start_docker(AssertionError("unexpected Compose up"))
        self.assertEqual(json.loads(self.profile.read_bytes()),current)
        self.assertFalse(self.compose.exists())

    def test_rollback_preserves_compose_taken_over_during_failed_publication(self):
        self.save(dict(self.docker,localDistDir="obsolete"))
        replace = os.replace
        def busy(src,dst):
            if dst == self.profile:
                self.compose.write_bytes(b"new owner")
                raise PermissionError("busy")
            replace(src,dst)
        for present in (False,True):
            if present:
                self.compose.write_text(json.dumps(setup.generate_local_compose(["workbench"],version="1")))
            with self.subTest(present=present), patch.object(setup.os,"replace",side_effect=busy):
                with self.assertRaisesRegex(PermissionError,"busy"):
                    self.invoke("ensure-docker")
                self.assertEqual(self.compose.read_bytes(),b"new owner")

    def test_renderer_refresh_failure_preserves_old_pair_then_retries(self):
        self.save(dict(self.docker,localDistDir="obsolete"))
        old_compose = json.dumps(setup.generate_local_compose(["workbench"],version="1")).encode()
        self.compose.write_bytes(old_compose)
        old = self.profile.read_bytes()
        replace = os.replace
        def busy(src,dst):
            if dst == self.profile:
                raise PermissionError("busy")
            replace(src,dst)
        with patch.object(setup.os,"replace",side_effect=busy), self.assertRaisesRegex(PermissionError,"busy"):
            self.invoke("ensure-docker")
        self.assertEqual(self.compose.read_bytes(),old_compose)
        self.assertEqual(self.profile.read_bytes(),old)
        self.assertTrue(self.invoke("ensure-docker")["composeUpdated"])
        self.assertFalse(self.invoke("ensure-docker").get("composeUpdated"))
        self.assertEqual(json.loads(self.profile.read_bytes())["custom"],self.docker["custom"])


@unittest.skipUnless(os.name=="nt","Windows C# launcher")
class WindowsSetupCoordination(unittest.TestCase):
    def test_deferred_configuration_respects_the_python_lock(self):
        from release.desktop.windows_package import desktop_dependencies
        from release.tests.test_local_setup_installer import _InstallerTempDir
        repo = Path(__file__).resolve().parents[2]
        with _InstallerTempDir() as home:
            root = Path(home)
            for dll in (repo/"third_party/webview2").glob("*.dll"):
                shutil.copyfile(dll,root/dll.name)
            exe = root/"ProfileProbe.exe"
            csc = Path(os.environ["WINDIR"])/"Microsoft.NET/Framework64/v4.0.30319/csc.exe"
            subprocess.run([csc,"/nologo","/codepage:65001","/platform:x64","/main:ProfileProbe",
                            "/r:System.Drawing.dll","/r:System.Windows.Forms.dll","/r:System.Web.Extensions.dll",
                            *["/r:"+str(dll) for dll in root.glob("Microsoft.*.dll")],
                            "/out:"+str(exe),*desktop_dependencies(),repo/"release/desktop/Desktop.cs",
                            Path(__file__).with_name("TrayLayout.cs"),
                            Path(__file__).with_name("ProfileProbe.cs")],check=True,timeout=45)
            all_roles = setup.generate_local_compose(setup.CANONICAL_ROLES,version="2",port=56543)
            setup._save_docker_config(root/"from-python.json",json.loads(json.dumps(all_roles,sort_keys=True)),
                                      root/"python-profile.json",dict(mode="local-docker",roles=list(setup.CANONICAL_ROLES),
                                                                     version="2",port=56543,imagesBuilt=True))
            wheel = root/"runtime.whl"
            wheel.write_bytes(b"fixture")
            manifest = dict(version="2",applicationCommit="fixture",wheel=wheel.name,
                            wheelSHA256=setup.sha256_file(wheel))
            (root/"components.json").write_text(json.dumps(manifest),encoding="utf8")
            profile = root/"setup-profile.json"
            with setup._local_service_lock(root):
                child = subprocess.Popen([exe,root],stdout=subprocess.PIPE,stderr=subprocess.PIPE)
                deadline = time.monotonic()+10
                while not (root/"ready").is_file() and child.poll() is None and time.monotonic()<deadline:
                    time.sleep(0.02)
                try:
                    child.wait(timeout=4)
                    blocked = False
                except subprocess.TimeoutExpired:
                    blocked = ((root/"ready").exists() and not profile.exists() and
                               not (root/"compose.active.json").exists())
            out,err = child.communicate(timeout=10)
            self.assertEqual(child.returncode,0,(out,err))
            self.assertTrue(blocked,"Windows CLI did not respect the Python service lock")
            self.assertEqual(json.loads(profile.read_bytes())["mode"],"local-docker")
            self.assertTrue(setup._compose_matches(root/"from-windows.json",all_roles,{}))
