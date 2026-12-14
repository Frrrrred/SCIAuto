from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase
import hashlib
import os
from local_backend import Library
from release import worker_port


class WorkerFiles(TestCase):
    def test_only_selected_ordinary_file_is_sent_to_the_worker(self):
        root=Path(self.enterContext(TemporaryDirectory()))
        library=Library(root,[])
        key=library.create("研究")["id"]
        body=(bytes(range(256))*35)+b"\r\n"
        (root/"研究"/"result.bin").write_bytes(body)
        row=next(row for row in library.members(key,"")["items"] if row["name"]=="result.bin")
        class Stub:
            def member(self,project,lease,fd):
                project.check(lease)
                return os.read(fd,1<<20)
        library.host_reader=Stub()
        out=library.worker_member(key,row)
        import base64
        self.assertEqual(body,base64.b64decode(out["base64"],validate=True))
        self.assertEqual(hashlib.sha256(body).hexdigest(),out["sha256"])
        with self.assertRaises(PermissionError):
            library.worker_member(key,row|{"ticket":"stale"})

    def test_selected_handle_uses_the_native_protocol_file_identity(self):
        import ctypes
        from native.build import identity
        root = Path(self.enterContext(TemporaryDirectory()))
        path = root / "spectrum.bin"
        data = bytes(range(256)) * 20
        path.write_bytes(data)
        native = identity(path)
        record = f"DATA {native['volume']} {native['id']} {len(data)} {native['sha256']}"
        buffer = ctypes.create_string_buffer(data)
        with path.open("rb") as stream:
            selected = (worker_port.member_identity(stream.fileno()), ctypes.addressof(buffer))
            request = worker_port.Request(None, "", None, "", selected)
            self.assertEqual(request.selected_result([record]), data)
            for wrong in (record.replace(native["sha256"], "0" * 64),
                          f"DATA {native['volume']} {native['id'] + 1} {len(data)} {native['sha256']}"):
                with self.assertRaises(ValueError):
                    request.selected_result([wrong])

    def test_bounded_anonymous_result_mapping_and_digest(self):
        import ctypes
        with worker_port.result_mapping(5) as (handle,pointer):
            self.assertTrue(handle)
            writer=worker_port.KERNEL.MapViewOfFile(handle,2,0,0,5)
            self.assertTrue(writer)
            try:
                ctypes.memmove(writer,b"ab\x00cd",5)
                self.assertEqual(b"ab\x00cd",ctypes.string_at(pointer,5))
            finally:
                self.assertTrue(worker_port.KERNEL.UnmapViewOfFile(writer))
        with self.assertRaises(ValueError):
            with worker_port.result_mapping(2**30):pass
