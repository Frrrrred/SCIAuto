"""Credential contracts using isolated synthetic values only."""
import pathlib as _sciauto_pathlib, sys as _sciauto_sys
_SCIAUTO_REPO_ROOT = _sciauto_pathlib.Path(__file__).resolve().parents[2]
if str(_SCIAUTO_REPO_ROOT) not in _sciauto_sys.path:
    _sciauto_sys.path.insert(0, str(_SCIAUTO_REPO_ROOT))
from frontend.tests._paths import FRONTEND_DIR as _FE_PATH, REPO_ROOT as _REPO_PATH  # noqa: E402
import ctypes
import os
from pathlib import Path
import stat
import subprocess
import sys
import tempfile
import threading
import unittest
from unittest.mock import Mock, patch

from sciauto import image_credentials as credentials

FIRST = b"sk-" + b"A" * 32
SECOND = b"sk-" + b"B" * 48


@unittest.skipUnless(os.name == "posix", "POSIX descriptor and permission checks")
class PosixCredentials(unittest.TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.directory = self.root / "credentials"
        self.enterContext(patch.dict(os.environ, {"SCIAUTO_CREDENTIAL_DIR": str(self.directory)}))
        self.path = self.directory / "openai_images.key"

    def test_mode_revision_restart_and_legacy_file(self):
        self.assertIsNone(credentials.read())
        self.assertFalse(self.directory.exists())
        credentials.store(FIRST)
        self.assertEqual(stat.S_IMODE(self.directory.stat().st_mode),0o700)
        self.assertEqual(stat.S_IMODE(self.path.stat().st_mode),0o600)
        old = credentials.revision()
        self.path.write_bytes(FIRST + b"\n")
        self.assertEqual(credentials.read(),FIRST.decode())
        credentials.store(SECOND)
        self.assertNotEqual(credentials.revision(),old)
        result = subprocess.run([sys.executable,"-B","-c",
            "from sciauto.image_credentials import read; assert read() == 'sk-' + 'B'*48"],
            cwd=_REPO_PATH,capture_output=True,timeout=10)
        self.assertEqual((result.returncode,result.stdout,result.stderr),(0,b"",b""))

    def assert_private_refusal(self):
        for action in (credentials.read,credentials.revision,lambda:credentials.store(SECOND)):
            with self.assertRaises((OSError, ValueError)) as caught:
                action()
            self.assertNotIn(FIRST.decode(),str(caught.exception))
            self.assertNotIn(SECOND.decode(),str(caught.exception))

    def test_owner_mode_links_and_directory_redirection(self):
        credentials.store(FIRST)
        self.directory.chmod(0o755)
        self.assert_private_refusal()
        self.assertEqual(stat.S_IMODE(self.directory.stat().st_mode),0o755)
        self.directory.chmod(0o700)
        self.path.chmod(0o644)
        self.assert_private_refusal()
        self.path.chmod(0o600)
        # Simulate an owner mismatch on the open file, leaving directory checks real.
        real = os.fstat
        identity = self.path.stat().st_ino
        def foreign(fd):
            value = real(fd)
            if value.st_ino == identity:
                fields = list(value)
                fields[4] = value.st_uid + 1
                return os.stat_result(fields)
            return value
        with patch.object(os,"fstat",foreign):
            self.assert_private_refusal()
        linked = self.root / "other"
        os.link(self.path,linked)
        self.assert_private_refusal()
        self.path.unlink()
        self.path.symlink_to(linked)
        self.assert_private_refusal()
        self.assertEqual(linked.read_bytes(),FIRST)
        held = self.root / "held"
        self.directory.rename(held)
        self.directory.symlink_to(held, target_is_directory=True)
        self.assert_private_refusal()

    def test_failed_writes_and_sync_on_either_side_of_commit(self):
        credentials.store(FIRST)
        open_fd = os.fdopen
        def partial(fd, mode, *args, **kwargs):
            stream = open_fd(fd, mode, *args, **kwargs)
            if mode == "w+b":
                write = stream.write
                def fail(value):
                    write(value[:3])
                    raise OSError("fixture write")
                stream.write = fail
            return stream
        with patch.object(os, "fdopen", partial), self.assertRaises(OSError):
            credentials.store(SECOND)
        self.assertEqual(credentials.read(),FIRST.decode())
        self.assertEqual(list(self.directory.iterdir()),[self.path])
        with patch.object(os,"replace",side_effect=OSError("fixture")):
            with self.assertRaises(OSError):
                credentials.store(SECOND)
        self.assertEqual(credentials.read(),FIRST.decode())
        for directory_sync, expected in ((False,FIRST),(True,SECOND)):
            real = os.fsync
            def failure(fd):
                if stat.S_ISDIR(os.fstat(fd).st_mode) == directory_sync:
                    raise OSError("fixture sync")
                real(fd)
            with patch.object(os,"fsync",failure), self.assertRaises(OSError):
                credentials.store(SECOND)
            self.assertEqual(credentials.read(),expected.decode())
            self.assertEqual(list(self.directory.iterdir()),[self.path])
        credentials.store(SECOND)

    def test_competing_rotations_and_readers(self):
        credentials.store(FIRST)
        barrier = threading.Barrier(4)
        values, errors = [], []
        def work(value):
            try:
                barrier.wait(5)
                for _ in range(18):
                    if value:
                        credentials.store(value)
                    values.append(credentials.read())
            except BaseException as error:
                errors.append(type(error).__name__)
        workers = [threading.Thread(target=work,args=(key,)) for key in (FIRST,SECOND,None,None)]
        for thread in workers:
            thread.start()
        for thread in workers:
            thread.join(12)
        self.assertFalse(any(t.is_alive() for t in workers))
        self.assertEqual(errors,[])
        self.assertEqual(len(values),72)
        self.assertLessEqual(set(values),{FIRST.decode(), SECOND.decode()})


@unittest.skipUnless(sys.platform == "win32", "Windows Credential API adapter")
class WindowsCredentials(unittest.TestCase):
    def test_public_api_keeps_target_backend_and_timestamp(self):
        api = Mock()
        blob = ctypes.create_string_buffer(FIRST)
        record = credentials.Credential(CredentialBlobSize=len(FIRST), CredentialBlob=ctypes.addressof(blob))
        record.LastWritten.dwLowDateTime = 1234
        ref = ctypes.pointer(record)
        def get(target, kind, flags, ptr):
            self.assertEqual(target, credentials.TARGET)
            ctypes.cast(ptr,ctypes.POINTER(ctypes.POINTER(credentials.Credential)))[0] = ref
            return True
        def put(ptr, flags):
            row = ctypes.cast(ptr,ctypes.POINTER(credentials.Credential)).contents
            self.assertEqual((row.TargetName, row.CredentialBlobSize),(credentials.TARGET,len(FIRST)))
            return True
        api.CredReadW.side_effect = get
        api.CredWriteW.side_effect = put
        with patch.object(credentials, "vault", return_value=api):
            credentials.store(FIRST)
            self.assertEqual(credentials.read(),FIRST.decode())
            self.assertEqual(credentials.revision(),"1234")
        self.assertEqual(api.CredFree.call_count,2)
