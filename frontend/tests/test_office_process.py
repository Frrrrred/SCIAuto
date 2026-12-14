import os
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import local_office_process as process


class ConversionJobTests(unittest.TestCase):
    def test_reaching_the_deadline_stops_on_the_first_poll(self):
        calls = []
        times = iter([100.0,102.0])
        with tempfile.TemporaryDirectory() as folder, patch.object(process.time,"monotonic",side_effect=lambda:next(times,103.0)):
            with self.assertRaises(TimeoutError):
                process.run([sys.executable,"-c","import time; time.sleep(5)"],folder,lambda:calls.append(True),2)
        self.assertEqual(calls,[True])

    def test_converter_and_its_children_use_the_requests_temp_folder(self):
        script = ("import os, pathlib, tempfile; "
                  "dest=pathlib.Path.cwd(); "
                  "assert all(pathlib.Path(os.environ[k])==dest for k in ('TMP','TEMP','TMPDIR')); "
                  "assert pathlib.Path(tempfile.gettempdir())==dest; "
                  "assert os.environ['SCIAUTO_OFFICE_TEST']=='inherited'")
        child = "import subprocess,sys; sys.exit(subprocess.call([sys.executable,'-c',sys.argv[1]]))"
        with tempfile.TemporaryDirectory(prefix="Office 只读 ") as folder, patch.dict(os.environ,SCIAUTO_OFFICE_TEST="inherited"):
            original = tuple(os.environ.get(k) for k in ("TMP","TEMP","TMPDIR"))
            self.assertEqual(process.run([sys.executable,"-c",child,script],folder,lambda:None,10),0)
            self.assertEqual(tuple(os.environ.get(k) for k in ("TMP","TEMP","TMPDIR")),original)

    def test_returns_child_exit_code_and_checks_authorization(self):
        calls=[]
        with tempfile.TemporaryDirectory() as folder:
            code=process.run([sys.executable,"-c","raise SystemExit(7)"],folder,lambda:calls.append(True),10)
        self.assertEqual(7,code)
        self.assertTrue(calls)

    def test_deadline_and_cancellation_release_child_file(self):
        for deadline, failure in ((0,TimeoutError),(10,PermissionError)):
            with self.subTest(deadline=deadline),tempfile.TemporaryDirectory() as folder:
                path=Path(folder)/"opened"
                def authorize():
                    if deadline and path.exists():raise PermissionError()
                with self.assertRaises(failure):
                    process.run([sys.executable,"-c","import time; f=open('opened','w'); time.sleep(20)"],folder,authorize,deadline)
                path.unlink(missing_ok=True)

    def test_failure_to_attach_terminates_suspended_process(self):
        with tempfile.TemporaryDirectory() as folder,patch.object(process,"assign",return_value=0):
            with self.assertRaises(OSError):process.run([sys.executable,"-c","open('started','w')"],folder,lambda:None,5)
            self.assertFalse((Path(folder)/"started").exists())
