"""Login settings and desktop ownership for a single current-user installation."""
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import Mock, patch
import winreg

from local_login_startup import Startup, WindowsRun, registration_command, windows_allows
from local_login_instance import DesktopInstance


class MemoryRun:
    def __init__(self):
        self.value = None
        self.approval = None
        self.writes = []

    def registered(self):
        return self.value

    def approved(self):
        return self.approval

    def set(self, value):
        self.writes.append(value)
        self.value = (value, winreg.REG_SZ) if value is not None else None


class LoginPreferencesTests(TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(TemporaryDirectory()))
        self.launcher = self.root / "tools/local_edition.py"
        self.launcher.parent.mkdir()
        self.launcher.touch()
        self.reg = MemoryRun()
        self.pref = Startup(self.root, self.reg)

    def test_toggle_repeat_reopen_and_restore(self):
        self.assertFalse(self.pref.read()["enabled"])
        self.assertTrue(self.pref.change(True)["enabled"])
        self.pref.change(True)
        self.assertEqual([registration_command(self.root)], self.reg.writes)
        self.assertTrue(Startup(self.root, self.reg).read()["registered"])
        self.assertFalse(self.pref.change(False)["enabled"])
        self.pref.change(False)
        self.assertEqual([registration_command(self.root), None], self.reg.writes)

    def test_system_disabled_and_unknown_approval(self):
        self.pref.change(True)
        for approval in (bytes([3])+bytes(11), b"", bytes([99])+bytes(11)):
            self.reg.approval = (approval, winreg.REG_BINARY)
            self.assertEqual("requires-approval", self.pref.read()["status"])
            self.assertFalse(self.pref.read()["enabled"])
            with self.assertRaises(PermissionError):
                self.pref.change(True)
        self.assertFalse(self.pref.change(False)["registered"])
        self.assertEqual([registration_command(self.root), None], self.reg.writes)

    def test_collision_and_invalid_requests_never_overwrite(self):
        self.reg.value = ("someone else", winreg.REG_SZ)
        self.assertEqual("conflict", self.pref.read()["status"])
        for enabled in (True,False):
            with self.assertRaises(PermissionError):
                self.pref.change(enabled)
        with self.assertRaises(ValueError):
            self.pref.change(1)
        self.assertEqual([], self.reg.writes)

    def test_missing_launcher(self):
        self.launcher.unlink()
        self.assertEqual("unavailable", self.pref.read()["status"])
        with self.assertRaises(ValueError):
            self.pref.change(True)

    def test_only_normal_bound_launches_participate_in_single_instance(self):
        from types import SimpleNamespace
        from local_login_startup import install_integration
        values=dict(root=self.root,project=[],library=None,port=None,managed=False,
                    model_fixture_port=None,no_browser=False,login_startup=False)
        for variant in ({},{"login_startup":True},{"no_browser":True,"login_startup":True}):
            pref,scope=install_integration(SimpleNamespace(**(values|variant)),self.root)
            self.assertIsInstance(scope,DesktopInstance)
            self.assertEqual(self.root,pref.root)
        for variant in ({"port":0},{"managed":True},{"model_fixture_port":5000},{"no_browser":True}):
            pref,scope=install_integration(SimpleNamespace(**(values|variant)),self.root)
            with scope as instance:self.assertIsNone(instance)
        for variant in ({"library":self.root/"other"},{"project":[self.root]}):
            pref,scope=install_integration(SimpleNamespace(**(values|variant)),self.root)
            self.assertIsNone(pref.root)
            with scope as instance:self.assertIsNone(instance)

    def test_approved_states_and_explicitly_unconfigured_install(self):
        for marker in (2,6):
            self.assertTrue(windows_allows((marker.to_bytes(4,"little"),winreg.REG_BINARY)))
        self.assertFalse(windows_allows(("2",winreg.REG_SZ)))
        self.assertEqual({"enabled":False,"registered":False,"status":"unavailable"},Startup().read())
        with patch("local_login_startup.registration_command",return_value="x"*261):
            self.assertEqual("unavailable",self.pref.read()["status"])
        with patch("local_login_startup.registration_command",return_value="🌠"*130):
            self.assertEqual("available",self.pref.read()["status"])

    def test_registry_handles_write_only_the_owned_value_and_round_trip(self):
        from local_login_startup import NAME, RUN, APPROVAL
        registry=WindowsRun()
        with patch("local_login_startup.winreg.OpenKey",side_effect=FileNotFoundError) as reader:
            self.assertIsNone(registry.registered())
            self.assertIsNone(registry.approved())
            self.assertEqual([RUN,APPROVAL],[call.args[1] for call in reader.call_args_list])
        with patch("local_login_startup.winreg.CreateKeyEx") as opener, \
             patch("local_login_startup.winreg.SetValueEx") as writer, \
             patch("local_login_startup.winreg.DeleteValue") as deleter:
            handle=opener.return_value.__enter__.return_value
            registry.set("test")
            writer.assert_called_once_with(handle,NAME,0,winreg.REG_SZ,"test")
            registry.set(None)
            deleter.assert_called_once_with(handle,NAME)


class DesktopInstanceTests(TestCase):
    def test_waiter_claims_only_after_owner_exits(self):
        from concurrent.futures import ThreadPoolExecutor
        from threading import Event
        ready,release=Event(),Event()
        with TemporaryDirectory() as folder, ThreadPoolExecutor(1) as pool:
            def wait_and_claim():
                with DesktopInstance(Path(folder)) as waiter:
                    self.assertFalse(waiter.claim())
                    ready.set()
                    self.assertTrue(release.wait(5))
                    self.assertTrue(waiter.claim())
            with DesktopInstance(Path(folder)) as first:
                self.assertTrue(first.claim())
                result=pool.submit(wait_and_claim)
                self.assertTrue(ready.wait(5))
            release.set()
            result.result(5)

    def test_actual_owner_receipt_and_retried_window_failure(self):
        import json
        import os
        from types import SimpleNamespace
        from local_login_instance import watch_desktop
        from local_notification_registration import private_state
        with TemporaryDirectory() as folder:
            root=Path(folder)
            args=SimpleNamespace(root=root,login_startup=True)
            desk=Mock()
            endpoint="http://127.0.0.1:1234/#test-only"
            with patch("local_server.open_ego",side_effect=[OSError("fixture"),38]) as window:
                watch_desktop(desk,args,SimpleNamespace(server_port=1234),endpoint)
                target=private_state(root,"desktop")/"owner.json"
                state=json.loads(target.read_bytes())
                self.assertEqual((os.getpid(),1234,True),(state["pid"],state["port"],state["login"]))
                show=desk.listen.call_args.args[0]
                show()
                self.assertEqual("OSError",json.loads(target.read_bytes())["error"])
                show()
                window.assert_called_with(endpoint,receipt=True)
            final=json.loads(target.read_bytes())
            self.assertNotIn("error",final)
            self.assertNotIn("test-only",target.read_text("utf8"))
            self.assertEqual(38,final["space"])

    def test_later_activation_opens_first_instance(self):
        import threading
        with TemporaryDirectory() as d, DesktopInstance(Path(d)) as owner:
            self.assertTrue(owner.owner)
            opened = threading.Event()
            owner.listen(opened.set)
            # Win32 mutex ownership is per thread; use another thread as a second launcher.
            def second():
                with DesktopInstance(Path(d)) as guest:
                    self.assertFalse(guest.owner)
                    guest.show()
            from concurrent.futures import ThreadPoolExecutor
            with ThreadPoolExecutor(1) as pool:
                pool.submit(second).result(3)
            self.assertTrue(opened.wait(3))
        with DesktopInstance(Path(d)) as reopened:
            self.assertTrue(reopened.owner)

