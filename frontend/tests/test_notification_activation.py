import pathlib as _sciauto_pathlib, sys as _sciauto_sys
_SCIAUTO_REPO_ROOT = _sciauto_pathlib.Path(__file__).resolve().parents[2]
if str(_SCIAUTO_REPO_ROOT) not in _sciauto_sys.path:
    _sciauto_sys.path.insert(0, str(_SCIAUTO_REPO_ROOT))
from frontend.tests._paths import FRONTEND_DIR as _FE_PATH, REPO_ROOT as _REPO_PATH  # noqa: E402
import sqlite3
import sys
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import MagicMock, patch

base = _REPO_PATH
sys.path[:0] = [str(base / "frontend"), str(base)]
from local_notification import NotificationStore, valid_token
from local_notification_desktop import Desktop, for_install
import local_notification_registration as registration

class StoreTests(unittest.TestCase):
    def setUp(self):
        self.tmp = TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.store = NotificationStore(Path(self.tmp.name) / "notices.sqlite")
        self.event = dict(project="a"*32, chat="b"*32, job="c"*32, status="done")
        self.check = MagicMock(return_value="done")
        self.publisher = MagicMock()

    def issue(self):
        return self.store.publish(self.event, self.check, self.publisher)

    def test_publish_once(self):
        token = self.issue()
        self.assertRegex(token, r"^[a-f0-9]{32}$")
        self.assertEqual(token, self.issue())
        self.publisher.assert_called_once_with(token, "done")
        self.assertEqual(self.store.target(token, self.check), self.event)
        self.assertEqual(self.store.target(token, self.check), self.event)

    def test_denial_prevents_publish_and_open(self):
        token = self.issue()
        self.check.side_effect = PermissionError()
        with self.assertRaises(PermissionError): self.store.target(token, self.check)
        with self.assertRaises(PermissionError): self.issue()

    def test_identity_mismatch(self):
        token = self.issue()
        with patch("local_notification.current_sid", return_value="other"):
            with self.assertRaises(PermissionError): self.store.target(token, self.check)

    def test_failed_publish_can_retry_same_token(self):
        self.publisher.side_effect = OSError("test")
        with self.assertRaises(OSError): self.issue()
        first = self.publisher.call_args.args[0]
        self.publisher.side_effect = None
        self.assertEqual(first, self.issue())

    def test_invalid_or_missing_identifier(self):
        for token in ["", "../", "a"*32]:
            with self.subTest(token=token), self.assertRaises((PermissionError, ValueError)):
                self.store.target(token, self.check)

    def test_identifier_format_itself(self):
        for token in [None, False, "../", "g"*32, "a"*31]:
            with self.subTest(token=token), self.assertRaises(ValueError):
                valid_token(token)

    def test_status_changed(self):
        self.check.return_value="failed"
        with self.assertRaises(PermissionError): self.issue()
        self.publisher.assert_not_called()

    def test_listener_and_two_windows(self):
        def during(token, status):
            self.assertEqual(token, self.store.publish(self.event, self.check, MagicMock(side_effect=AssertionError)))
        self.publisher.side_effect=during
        self.issue()
        self.publisher.assert_called_once()

    def test_queue_target_and_refusal(self):
        bridge=Desktop.__new__(Desktop)
        bridge.store=self.store
        bridge.check=self.check
        bridge.acquire=lambda: True
        token=self.issue()
        self.assertTrue(bridge.receive(token))
        row=self.store.next_click()
        with patch("local_server.open_ego", return_value=909) as launch:
            bridge.open_click(row,"http://127.0.0.1:1234/#ephemeral-test")
        self.assertEqual(launch.call_args.args[0],"http://127.0.0.1:1234/project/"+"a"*32+"/chat/"+"b"*32+"#ephemeral-test")
        self.check.side_effect=PermissionError()
        with self.assertRaises(PermissionError): bridge.receive(token)
        with self.store.transaction() as db:
            outcomes=[r[0] for r in db.execute("SELECT outcome FROM clicks ORDER BY id")]
        self.assertEqual(outcomes,["opened:909","rejected"])

    def test_windows_policy_rejection_does_not_mark_notice_delivered(self):
        import subprocess
        bridge=Desktop.__new__(Desktop)
        bridge.store=self.store
        bridge.check=self.check
        bridge.send=MagicMock(side_effect=subprocess.CalledProcessError(3,"SCIAutoNotify"))
        bridge.library=MagicMock()
        bridge.library.preferences.return_value={"notifications":True}
        self.assertEqual(bridge.publish(**self.event),{"submitted":False,"reason":"windows_notifications_disabled"})
        with self.store.transaction() as db:
            self.assertEqual(db.execute("SELECT delivered FROM notices").fetchone()[0],0)

    def test_system_setting_failure_and_idle_desktop(self):
        import subprocess
        bridge=Desktop.__new__(Desktop)
        bridge.store=self.store
        bridge.check=self.check
        bridge.send=MagicMock(side_effect=subprocess.CalledProcessError(1,"SCIAutoNotify"))
        bridge.library=MagicMock()
        bridge.library.preferences.return_value={"notifications":False}
        with self.assertRaises(PermissionError): bridge.publish(**self.event)
        bridge.library.preferences.return_value={"notifications":True}
        self.assertEqual(bridge.publish(**self.event),{"submitted":False})
        ev=(1,"sid",self.event["project"],self.event["chat"],self.event["job"],"done")
        bridge.library.live.completions.return_value=(1,[ev])
        with patch("local_notification_desktop.ego_foreground",return_value=True):
            self.assertEqual(bridge.background_completions(0),1)
        bridge.send.assert_called_once()
        with patch("local_notification_desktop.ego_foreground",return_value=False):
            self.assertEqual(bridge.background_completions(0),1)
        self.assertEqual(bridge.send.call_count,2)

    def test_opt_in_and_existing_install_only(self):
        root=Path(self.tmp.name); product=root/"product"; (product/"release").mkdir(parents=True)
        lib=MagicMock(root=root,explicit=set())
        self.assertIsNone(for_install(root,product,lib,root))
        (product/"release/SCIAutoNotify.exe").touch()
        with patch("local_notification_desktop.active",return_value=False):
            self.assertIsNone(for_install(root,product,lib,root))
        with patch("local_notification_desktop.active",return_value=True), patch("local_notification_desktop.Desktop",return_value=123):
            self.assertEqual(for_install(root,product,lib,root),123)
            self.assertIsNone(for_install(root,product,lib,root/"other"))
            lib.explicit={root}
            self.assertIsNone(for_install(root,product,lib,root))

    def test_registration_round_trip_and_collision(self):
        root=Path(self.tmp.name); link=root/"menu.lnk"; exe=root/"SCIAutoNotify.exe"
        registry={}
        def create(key,values): registry[key]={k:v[1] for k,v in values.items()}
        def remove(hive,key): del registry[key]
        def native(args, **options):
            if args[1]=="--shortcut": Path(args[2]).write_bytes(b"synthetic shell link")
        with patch.object(registration,"shortcut",return_value=link), patch.object(registration,"private_state",return_value=root), patch.object(registration,"read_key",side_effect=registry.get), patch.object(registration,"create_key",side_effect=create), patch.object(registration.winreg,"DeleteKey",side_effect=remove), patch.object(registration.subprocess,"run",side_effect=native):
            registration.install(root,exe)
            with self.assertRaises(FileExistsError): registration.install(root,exe)
            before=link.read_bytes();link.write_bytes(b"changed")
            with self.assertRaises(PermissionError): registration.uninstall(root,exe)
            link.write_bytes(before)
            registration.uninstall(root,exe)
            self.assertEqual(registry,{})
            self.assertFalse(link.exists())

    def test_protected_local_state(self):
        root=Path(self.tmp.name)
        folder=registration.private_state(root)
        self.assertEqual(folder,registration.private_state(root))
        with patch.object(registration,"file_owner",return_value="different"):
            with self.assertRaises(PermissionError): registration.private_state(root)

    def test_exclusive_registration_does_not_write_existing_key(self):
        import ctypes as ct
        from ctypes import wintypes as wt
        api=MagicMock()
        def result(*args):
            ct.cast(args[-1],ct.POINTER(wt.DWORD)).contents.value=disposition
            return status
        api.RegCreateKeyExW.side_effect=result
        with patch.object(registration.ctypes,"WinDLL",return_value=api), patch.object(registration.winreg,"CloseKey"), patch.object(registration.winreg,"SetValueEx") as put:
            status,disposition=0,1
            registration.create_key("synthetic",{"test":(1,"owned")})
            put.assert_called_once()
            disposition=2
            with self.assertRaises(FileExistsError): registration.create_key("synthetic",{})
            status=5
            with self.assertRaises(PermissionError): registration.create_key("synthetic",{})
            put.assert_called_once()

    def test_primary_lock_released(self):
        root=Path(self.tmp.name)
        first=Desktop.__new__(Desktop);second=Desktop.__new__(Desktop)
        for bridge in (first,second):
            bridge.folder=root;bridge.store=self.store;bridge.stop=MagicMock();bridge.worker=None;bridge.lock=None
        self.assertTrue(first.acquire())
        self.assertFalse(second.acquire())
        first.close()
        self.assertTrue(second.acquire())
        second.close()

    def test_background_listener_stops_and_reads_queue(self):
        from local_notification_foreground import ego_foreground
        self.assertIsInstance(ego_foreground(),bool)
        bridge=Desktop.__new__(Desktop)
        bridge.stop=MagicMock()
        bridge.stop.wait.side_effect=[False,True]
        bridge.background_completions=MagicMock(return_value=1)
        bridge.store=self.store
        bridge.open_click=MagicMock()
        self.store.enqueue(self.issue())
        bridge.listen("test")
        bridge.open_click.assert_called_once()

    def test_nonowner_waits_for_the_starting_desktop_to_consume_the_click(self):
        bridge=Desktop.__new__(Desktop)
        bridge.store=self.store
        bridge.check=self.check
        bridge.acquire=MagicMock(side_effect=AssertionError("only the desktop owner may claim notifications"))
        def wait_for_owner(_):
            self.store.finish(self.store.next_click()["id"],"opened:6")
        with patch("local_notification_desktop.time.sleep",side_effect=wait_for_owner):
            self.assertFalse(bridge.receive(self.issue(),may_start=lambda:False))
        bridge.acquire.assert_not_called()

    def test_active_desktop_handles_click_once(self):
        bridge=Desktop.__new__(Desktop);bridge.store=self.store;bridge.check=self.check
        token=self.issue()
        def already_pending():
            self.store.finish(self.store.next_click()["id"],"opened:5")
            return False
        bridge.acquire=already_pending
        with patch('local_notification_desktop.time.sleep'):
            self.assertFalse(bridge.receive(token))
        def failed():
            self.store.finish(self.store.next_click()["id"],"failed")
            return False
        bridge.acquire=failed
        with patch('local_notification_desktop.time.sleep'), self.assertRaises(PermissionError):
            bridge.receive(token)

    def test_verified_job_requires_membership_and_terminal_state(self):
        from contextlib import nullcontext
        from local_notification import verified_status
        lib=MagicMock();project=MagicMock();lease=MagicMock();jobs=MagicMock();db=MagicMock()
        lib.selected.side_effect=lambda key:nullcontext((project,lease,jobs))
        project.transaction.side_effect=lambda:nullcontext(db)
        for row in [None,('sent',)]:
            db.execute.return_value.fetchone.return_value=row
            with self.assertRaises(PermissionError):verified_status(lib,"p","c","j")
        db.execute.return_value.fetchone.return_value=("done",)
        self.assertEqual(verified_status(lib,"p","c","j"),"done")
        project.authorize.assert_called_with(db,lease)
        jobs._chat.assert_called_with(db,lease,"c")

    def test_installer_rolls_back_only_its_own_keys_and_link(self):
        root=Path(self.tmp.name); link=root/"menu.lnk"; marker=root/"shortcut.sha256"
        registry={}
        def create(key,values): registry[key]=values
        def remove(hive,key): del registry[key]
        def create_then_race(args, **options):
            Path(args[2]).write_bytes(b"synthetic")
            marker.write_text("other")
        with patch.object(registration,"shortcut",return_value=link), patch.object(registration,"private_state",return_value=root), patch.object(registration,"read_key",side_effect=registry.get), patch.object(registration,"create_key",side_effect=create), patch.object(registration.winreg,"DeleteKey",side_effect=remove), patch.object(registration.subprocess,"run",side_effect=create_then_race):
            with self.assertRaises(FileExistsError): registration.install(root,root/"test.exe")
        self.assertEqual(marker.read_text(),"other")
        self.assertFalse(link.exists())
        self.assertEqual(registry,{})

if __name__ == "__main__":
    unittest.main()

