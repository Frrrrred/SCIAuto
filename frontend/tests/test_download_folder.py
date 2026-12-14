import pathlib as _sciauto_pathlib, sys as _sciauto_sys
_SCIAUTO_REPO_ROOT = _sciauto_pathlib.Path(__file__).resolve().parents[2]
if str(_SCIAUTO_REPO_ROOT) not in _sciauto_sys.path:
    _sciauto_sys.path.insert(0, str(_SCIAUTO_REPO_ROOT))
from frontend.tests._paths import FRONTEND_DIR as _FE_PATH, REPO_ROOT as _REPO_PATH  # noqa: E402
import io
from pathlib import Path
import sys
import tempfile
import unittest
from types import SimpleNamespace
from email.message import Message
from unittest.mock import Mock, patch

ROOT = _REPO_PATH
sys.path[:0] = [str(ROOT / "frontend"), str(ROOT)]
from local_backend import Library
import local_downloads as downloads


class DownloadFolderTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        self.destination = self.root / "output"
        self.destination.mkdir()
        self.library = Library(self.root / "library", [])

    def settings(self, op="read", version=None):
        return downloads.settings(self.library, op, version)

    def choose(self):
        with patch.object(downloads, "pick_directory", return_value=str(self.destination)):
            return self.settings("choose", self.settings()["version"])

    def save(self, version, name="sample.csv", data=b"0\x00\xff", size=3):
        return downloads.save(self.library, version, name, io.BytesIO(data), size)

    def test_select_cancel_restart_and_restore(self):
        self.assertIsNone(self.settings()["path"])
        selected = self.choose()
        self.assertEqual(Path(selected["path"]), self.destination)
        self.library = Library(self.library.root, [])
        self.assertEqual(self.settings(), selected)
        with patch.object(downloads, "pick_directory", return_value=""):
            self.assertEqual(self.settings("choose", selected["version"]), selected)
        reset = self.settings("reset", selected["version"])
        self.assertIsNone(reset["path"])
        with self.assertRaises(downloads.Busy):
            self.save(selected["version"])

    def test_bytes_empty_files_and_collision(self):
        version = self.choose()["version"]
        self.save(version)
        self.save(version, data=b"two")
        self.save(version, name="empty.txt", data=b"", size=0)
        self.assertEqual((self.destination/"sample.csv").read_bytes(), b"0\x00\xff")
        self.assertEqual((self.destination/"sample (1).csv").read_bytes(), b"two")
        self.assertEqual((self.destination/"empty.txt").read_bytes(), b"")

    def test_competing_publications_keep_distinct_complete_bytes(self):
        version = self.choose()["version"]
        def other_writer():
            (self.destination / "sample.csv").write_bytes(b"independent")
            (self.destination / "sample (1).csv").write_bytes(b"existing")
        result = downloads.save(self.library, version, "sample.csv", io.BytesIO(b"mine"), 4, other_writer)
        self.assertEqual(result["name"], "sample (2).csv")
        self.assertEqual({p.name: p.read_bytes() for p in self.destination.iterdir()},
                         {"sample.csv": b"independent", "sample (1).csv": b"existing",
                          "sample (2).csv": b"mine"})

    def test_selection_replaced_during_copy_never_publishes_in_other_directory(self):
        version = self.choose()["version"]
        previous = self.root / "previous"
        def replace_selection():
            try:
                self.destination.rename(previous)
            except PermissionError:
                raise ConnectionAbortedError("directory is held")
            self.destination.mkdir()
        with self.assertRaises((downloads.Busy, ConnectionAbortedError)):
            downloads.save(self.library, version, "sample.csv", io.BytesIO(b"mine"), 4, replace_selection)
        self.assertEqual(list(self.destination.iterdir()), [])
        if previous.exists():
            self.assertEqual(list(previous.iterdir()), [])

    def test_rejects_invalid_filename_and_interrupted_stream(self):
        version = self.choose()["version"]
        for name in ("../other.txt", "x:y", "CON", "folder/file"):
            with self.subTest(name=name), self.assertRaises(ValueError):
                self.save(version, name=name)
        with self.assertRaises(ValueError):
            self.save(version, data=b"x")
        self.assertEqual(list(self.destination.iterdir()), [])

    def test_old_form_cannot_replace_a_newer_selection(self):
        self.choose()
        with self.assertRaises(downloads.Busy):
            self.settings("reset")
        with self.assertRaises(ValueError):
            self.settings("other")

    def test_replaced_directory_requires_reselection(self):
        selected = self.choose()
        self.destination.rename(self.root/"previous")
        self.destination.mkdir()
        with self.assertRaises(downloads.Busy):
            self.save(selected["version"])
        self.assertEqual(list(self.destination.iterdir()), [])


    def test_empty_default_cannot_write_and_empty_picker_does_not_reset(self):
        with self.assertRaises(downloads.Busy):
            self.save(None)
        with patch.object(downloads,"pick_directory",return_value=""):
            self.assertEqual(self.settings("choose"),{"path":None,"version":None})

    def test_http_binary_and_content_type(self):
        selected=self.choose()
        headers=Message()
        headers["Content-Type"]="text/plain"
        handler=SimpleNamespace(headers=headers,connection=Mock(),rfile=io.BytesIO(),connected=lambda:None)
        with self.assertRaises(ValueError):
            downloads.receive(self.library,handler)
        headers.replace_header("Content-Type","application/octet-stream")
        headers["X-SCIAuto-Name"]="test%20data.bin"
        headers["X-SCIAuto-Folder"]=selected["version"]
        headers["Content-Length"]="0"
        self.assertEqual(downloads.receive(self.library,handler),{"name":"test data.bin","size":0})

    def test_cancel_after_bytes_and_negative_length(self):
        selected=self.choose()
        def lost():
            raise ConnectionAbortedError("cancelled")
        with self.assertRaises(ConnectionAbortedError):
            downloads.save(self.library,selected["version"],"cancel.csv",io.BytesIO(b"a"),1,lost)
        with self.assertRaises(ValueError):
            self.save(selected["version"],size=-1)
        self.assertFalse(list(self.destination.iterdir()))

    def test_multichunk_preserves_bytes(self):
        selected=self.choose()
        data=bytes(range(256))*2050
        self.save(selected["version"],data=data,size=len(data))
        self.assertEqual((self.destination/"sample.csv").read_bytes(),data)

    def test_cancel_reads_concurrent_change(self):
        initial = self.choose()
        def cancel(_):
            self.settings("reset", initial["version"])
            return ""
        with patch.object(downloads, "pick_directory", side_effect=cancel):
            cancelled = self.settings("choose", initial["version"])
        self.assertEqual(cancelled, self.settings())
        self.assertIsNone(cancelled["path"])

    def test_numbered_long_name_fits_the_directory(self):
        version = self.choose()["version"]
        name = "样" * 251 + ".csv"
        self.save(version, name)
        result = self.save(version, name, b"two")
        self.assertEqual((self.destination/result["name"]).read_bytes(), b"two")
        self.assertTrue(result["name"].endswith(" (1).csv"))
        self.assertLessEqual(len(result["name"].encode("utf-16-le")), 510)

if __name__ == "__main__":
    unittest.main()
