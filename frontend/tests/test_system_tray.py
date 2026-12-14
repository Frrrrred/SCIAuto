import tempfile
import unittest
from io import StringIO
from pathlib import Path
from threading import Condition
from unittest.mock import Mock, patch
from local_system_tray import TrayController, session_path


class TrayTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.native = Mock()
        self.native.window.return_value = False
        self.native.enabled = True
        self.open = Mock(return_value=(123, "owned"))
        self.stop = Mock()
        self.tray = TrayController(Path(temp.name), self.native, self.open, self.stop)

    def test_exact_session_and_unloaded_page(self):
        route="/project/"+"a"*32+"/chat/"+"b"*32
        self.assertEqual(session_path(route),route)
        self.assertEqual(self.tray.show(),123)
        self.tray.visit(self.tray.window_key,route)
        self.native.window.return_value=True
        self.tray.hide(self.tray.window_key,route)
        self.tray.show()
        self.assertEqual(self.open.call_count,1)
        self.native.window.return_value=False
        self.tray.show()
        self.assertEqual(self.open.call_args.args[0],route)

    def test_foreign_page_and_path(self):
        self.assertIsNone(session_path("//other.site/home"))
        self.assertIsNone(session_path("/project/../outside"))
        with self.assertRaises(PermissionError): self.tray.hide("foreign","/")
        self.native.window.assert_not_called()
        self.tray.show()
        self.tray.visit(self.tray.window_key,"//other.site")
        self.assertEqual(self.tray.path,"/")
        with self.assertRaises(ValueError): self.tray.change("false")

    def test_exit_uses_page_guard_when_open(self):
        self.tray.show()
        self.native.window.return_value=True
        self.tray.quit()
        self.stop.assert_not_called()
        self.assertEqual(self.tray.wait(self.tray.window_key)["action"],"quit")
        self.native.window.return_value=False
        self.tray.quit()
        self.stop.assert_called_once()

    def test_retries_get_same_exit_until_acknowledged(self):
        self.tray.show()
        self.native.window.return_value=True
        key=self.tray.window_key
        self.tray.quit()
        first=self.tray.wait(key,0)
        self.assertEqual(first,self.tray.wait(key,0))
        self.tray.quit()
        second=self.tray.wait(key,first["id"])
        self.assertGreater(second["id"],first["id"])
        with patch.object(self.tray.exit_pending,"wait"):
            self.assertEqual(self.tray.wait(key,second["id"]),{"action":None})

    def test_toggle_and_disabled_hide(self):
        self.tray.change(False)
        self.native.window.assert_not_called()
        self.native.enable.assert_called_with(False)
        self.assertFalse(self.tray.preference())
        self.tray.show()
        self.native.enabled=False
        with self.assertRaises(ValueError): self.tray.hide(self.tray.window_key,"/")
        self.tray.change(True)
        self.assertTrue(self.tray.preference())

    def test_exit_releases_only_the_space_created_by_this_desktop(self):
        self.tray.close_page=Mock()
        self.tray.close()
        self.tray.close_page.assert_not_called()
        self.tray.show()
        self.tray.close()
        self.tray.close_page.assert_called_once_with(123,"owned")
        self.assertEqual(self.tray.wait(self.tray.window_key),{"action":None})

    def test_window_loss_and_disabled_preference(self):
        self.tray.show()
        old=self.tray.window_key
        self.tray.show()
        with self.assertRaises(PermissionError):self.tray.visit(old,"/")
        with self.assertRaises(ValueError):self.tray.hide(self.tray.window_key,"/")
        self.tray.change(False)
        self.native.window.assert_called_with("owned","show")
        self.assertIsNone(session_path(None))


class WindowsTrayTests(unittest.TestCase):
    def test_unrelated_and_duplicate_windows_are_not_selected(self):
        import local_tray_window as win
        def collect(callback,unused):
            for hwnd in (1,2,3,4):callback(hwnd,unused)
        def text(read,hwnd):
            if read is win.get_title:return "private" if hwnd<4 else "another"
            return "Chrome_WidgetWin_1" if hwnd!=2 else "another"
        with patch.object(win,"enumerate_windows",collect),patch.object(win,"window_text",text),patch.object(win,"ego_process",side_effect=lambda hwnd:hwnd==1):
            target=win.EgoWindow()
            self.assertFalse(target.act("private","show"))
            with self.assertRaises(RuntimeError):target.bind("unknown",set())
            target.bind("private",set())
            self.assertEqual(target.hwnd,1)
            with patch.object(win,"ego_process",return_value=True):
                with self.assertRaises(RuntimeError):target.bind("private",set())
                target.bind("private",{1})
                self.assertEqual(target.hwnd,3)
                self.assertFalse(target.act("other","hide"))

    def test_window_commands_only_touch_the_matched_window(self):
        import local_tray_window as win
        target=win.EgoWindow()
        target.hwnd=998
        with patch.object(win,"matches",return_value=True),patch.object(win,"show") as show,patch.object(win,"focus") as focus,patch.object(win,"is_minimized",return_value=False):
            self.assertTrue(target.act("private","hide"))
            show.assert_called_once_with(998,0)
            focus.assert_not_called()
            target.act("private","show")
            show.assert_called_with(998,5)
            focus.assert_called_once_with(998)
            with patch.object(win,"is_minimized",return_value=True):
                target.act("private","show")
                show.assert_called_with(998,9)

    def test_process_handle_is_verified_and_closed(self):
        import local_tray_window as win
        def exe(handle,flag,path,count):
            path.value="C:/Browser/ego.exe"
            return True
        with patch.object(win,"get_pid"),patch.object(win,"open_process",return_value=0):
            self.assertFalse(win.ego_process(123))
        with patch.object(win,"get_pid"),patch.object(win,"open_process",return_value=33),patch.object(win,"close_handle") as close,patch.object(win,"exe_name",side_effect=exe):
            self.assertTrue(win.ego_process(123))
            with patch.object(win,"exe_name",return_value=False):
                self.assertFalse(win.ego_process(123))
            self.assertEqual(close.call_count,2)

    def test_native_icon_protocol(self):
        from local_tray_icon import WindowsIcon
        child=Mock(stdin=StringIO(),stdout=StringIO("on\nshow\nquit\nignored\n"))
        child.poll.return_value=None
        action=Mock()
        wait_for=Condition.wait_for
        with patch("local_tray_icon.Popen",return_value=child),patch.object(Condition,"wait_for",lambda cond,pred,timeout=None:wait_for(cond,pred,0.1)):
            icon=WindowsIcon(Path("release"),True,action)
            icon.reader.join(1)
            self.assertEqual([call.args[0] for call in action.call_args_list],["show","quit"])
            icon.enable(True)
            self.assertEqual(child.stdin.getvalue(),"on\n")
            child.stdout=StringIO("off\n")
            icon.listen(action)
            self.assertFalse(icon.enabled)
            icon.enable(False)
            self.assertEqual(child.stdin.getvalue(),"on\noff\n")
            child.poll.return_value=3
            with self.assertRaises(RuntimeError):icon.wait(True)
            with patch.object(icon.changed,"wait_for",return_value=False):
                with self.assertRaises(TimeoutError):icon.wait(True)
            icon.close()
            child.wait.assert_called_once()

    def test_icon_error_cleans_child(self):
        from local_tray_icon import WindowsIcon
        child=Mock(stdin=StringIO(),stdout=StringIO(""))
        child.poll.return_value=4
        with patch("local_tray_icon.Popen",return_value=child):
            with self.assertRaises(RuntimeError):WindowsIcon(Path("release"),False,Mock())
        self.assertTrue(child.stdin.closed)

