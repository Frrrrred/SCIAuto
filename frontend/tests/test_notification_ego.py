import pathlib as _sciauto_pathlib, sys as _sciauto_sys
_SCIAUTO_REPO_ROOT = _sciauto_pathlib.Path(__file__).resolve().parents[2]
if str(_SCIAUTO_REPO_ROOT) not in _sciauto_sys.path:
    _sciauto_sys.path.insert(0, str(_SCIAUTO_REPO_ROOT))
from frontend.tests._paths import FRONTEND_DIR as _FE_PATH, REPO_ROOT as _REPO_PATH  # noqa: E402
import json
import re
import subprocess
import sys
import unittest
from pathlib import Path
from unittest.mock import MagicMock, patch

root = _REPO_PATH
sys.path[:0] = [str(root / "frontend"), str(root)]
import local_server


class NotificationWindowTests(unittest.TestCase):
    url = "http://127.0.0.1:5000/project/p/chat/c#synthetic-key"

    def test_notification_windows_on_the_same_port_have_distinct_names(self):
        spaces = set()

        def open_window(command, *, input, **options):
            script = input.decode("ascii")
            name = json.loads(re.search(r'await taskSpace\(("[^"]+")\)', script)[1])
            self.assertNotIn("synthetic-key", name)
            self.assertIn("await p.goto(" + json.dumps(self.url) + ")", script)
            if name in spaces:
                raise subprocess.CalledProcessError(1, command)
            spaces.add(name)
            output = f"SCIAUTO_SPACE={200 + len(spaces)}\n".encode("ascii")
            return subprocess.CompletedProcess(command, 0, stdout=output)

        with patch.object(local_server.subprocess, "run", side_effect=open_window):
            self.assertEqual(local_server.open_ego(self.url, receipt=True), 201)
            self.assertEqual(local_server.open_ego(self.url, receipt=True), 202)
        self.assertEqual(len(spaces), 2)

    def test_missing_window_receipt_is_reported(self):
        missing = subprocess.CompletedProcess([], 0, stdout=b"")
        with patch.object(local_server.subprocess, "run", return_value=missing):
            with self.assertRaises(RuntimeError):
                local_server.open_ego(self.url, receipt=True)

    def test_normal_launch_keeps_its_existing_space_name(self):
        child = MagicMock()
        with patch.object(local_server.subprocess, "Popen", return_value=child):
            self.assertIs(local_server.open_ego(self.url), child)
        script = child.stdin.write.call_args.args[0].decode("ascii")
        self.assertIn('await taskSpace("SCIAuto 5000")', script)
        self.assertNotIn("SCIAUTO_SPACE=", script)


if __name__ == "__main__":
    unittest.main()
