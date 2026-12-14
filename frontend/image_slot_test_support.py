"""Disposable credential backends for offline tests of personal image settings."""
from contextlib import contextmanager, ExitStack
import ctypes
import hashlib
import os
from pathlib import Path
from unittest.mock import Mock, patch

from sciauto import image_credentials as credentials


@contextmanager
def isolated_slots(root):
    root = Path(root)
    with ExitStack() as stack:
        stack.enter_context(patch.dict(os.environ, {"SCIAUTO_CREDENTIAL_DIR": str(root/"posix-slots")}))
        if os.name == "nt":
            folder = root / "windows-test-slots"
            folder.mkdir(exist_ok=True)
            refs = {}
            def path(name):
                if not name.startswith("SCIAuto/PersonalImages/v1/personal-images-"):
                    raise AssertionError("fixture refused unrelated target")
                return folder / hashlib.sha256(name.encode()).hexdigest()
            def put(ptr, flags):
                record = ctypes.cast(ptr, ctypes.POINTER(credentials.Credential)).contents
                if record.CredentialBlobSize > 2560:
                    raise AssertionError("generic credential limit")
                path(record.TargetName).write_bytes(ctypes.string_at(record.CredentialBlob,record.CredentialBlobSize))
                return True
            def get(name, kind, flags, output):
                p = path(name)
                if not p.exists():
                    ctypes.set_last_error(1168)
                    return False
                raw = p.read_bytes()
                blob = ctypes.create_string_buffer(raw)
                record = credentials.Credential(CredentialBlobSize=len(raw), CredentialBlob=ctypes.addressof(blob))
                ref = ctypes.pointer(record)
                refs[ctypes.addressof(record)] = (ref, blob)
                ctypes.cast(output, ctypes.POINTER(ctypes.POINTER(credentials.Credential)))[0] = ref
                return True
            def drop(name, kind, flags):
                path(name).unlink(missing_ok=True)
                return True
            api = Mock()
            api.CredWriteW.side_effect = put
            api.CredReadW.side_effect = get
            api.CredDeleteW.side_effect = drop
            api.CredFree.side_effect = lambda ptr: refs.pop(ctypes.addressof(ptr.contents))
            stack.enter_context(patch.object(credentials, "vault", return_value=api))
        yield
