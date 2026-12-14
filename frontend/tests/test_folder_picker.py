import pathlib as _sciauto_pathlib, sys as _sciauto_sys
_SCIAUTO_REPO_ROOT = _sciauto_pathlib.Path(__file__).resolve().parents[2]
if str(_SCIAUTO_REPO_ROOT) not in _sciauto_sys.path:
    _sciauto_sys.path.insert(0, str(_SCIAUTO_REPO_ROOT))
from frontend.tests._paths import FRONTEND_DIR as _FE_PATH, REPO_ROOT as _REPO_PATH  # noqa: E402
import ctypes as ct
from pathlib import Path
import sys
import unittest
from unittest.mock import patch

sys.path.insert(0, str(_FE_PATH))
import local_folder_picker as picker


class CommonDialogTests(unittest.TestCase):
    def test_cancel_returns_without_requesting_a_file(self):
        calls = []
        def dialog_call(pointer, method, types, args):
            calls.append((method,args))
            return ct.c_int32(picker.CANCELLED).value if method == picker.Method.SHOW else 0
        with patch.object(picker, "call", side_effect=dialog_call):
            self.assertEqual(picker.show(None, None), "")
        self.assertEqual(calls[-1][0], picker.Method.SHOW)
        self.assertEqual(calls[1][1][0] & 0x60, 0x60)

    def test_success_returns_selected_path_and_initializes_folder(self):
        with patch.object(picker,"call",return_value=0), patch.object(picker,"start_folder") as start:
            with patch.object(picker,"result_path",return_value="D:/data"):
                self.assertEqual(picker.show(None, "D:/prior"), "D:/data")
        start.assert_called_once_with(None, "D:/prior")

    def test_failed_status_is_reported(self):
        with self.assertRaisesRegex(OSError,"80004005"):
            picker.check(ct.c_int32(0x80004005).value)
        picker.check(0)

