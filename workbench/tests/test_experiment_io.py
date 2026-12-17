"""Local synthetic files only. No model, external tool or installed project."""
from hashlib import sha256
from io import BytesIO
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import Mock, patch

from sciauto.contracts import DomainError
from workbench import experiment_io as io


class Limited(BytesIO):
    def read(self, size=-1):
        if not 0 < size <= io.CHUNK_BYTES:
            raise AssertionError("unbounded read")
        return super().read(size)


class Streams(TestCase):
    def test_exact_limit_short_read_growth_corruption_and_cancellation(self):
        data = b"x" * io.CHUNK_BYTES + b"end"
        expected = sha256(data).hexdigest()
        for other in (data[:-1],data+b"1",data[:-1]+b"X"):
            with self.assertRaises(DomainError):
                io.transfer(Limited(other), None, len(data), expected, Mock())
        buf = BytesIO()
        io.transfer(Limited(data),buf,len(data),expected,Mock())
        self.assertEqual(buf.getvalue(),data)
        with self.assertRaises(PermissionError):
            io.transfer(Limited(data),None,len(data),expected,Mock(side_effect=PermissionError))

    def test_input_budget_is_separate_from_paired_outputs(self):
        p = io.describe({"in":io.MAX_INPUT_BYTES,"out":1},{"in"},{"out"})
        self.assertEqual(p["inputBytes"],io.MAX_INPUT_BYTES)
        self.assertEqual(p["originalBytes"],1)
        for a,b in ((io.MAX_INPUT_BYTES+1,0),(1,(32<<20)+1)):
            with self.assertRaises(DomainError):
                io.describe({"a":a,"b":b},{"a"},{"b"})

    def test_insufficient_space_refused_before_opening_any_member(self):
        with patch.object(io.shutil, "disk_usage",return_value=Mock(free=10)):
            with self.assertRaises(DomainError):
                io.require_space(".",512)

    def test_staged_input_changes_do_not_touch_the_source_and_recheck_fails(self):
        root = Path(self.enterContext(TemporaryDirectory()))
        src = root/"中文 输入.dat"
        src.write_bytes(b"original")
        dest = root/"stage.dat"
        digest = sha256(b"original").hexdigest()
        file = io.Source(root,None,src.name,8,digest,Mock())
        file.copy(dest)
        self.assertFalse(src.samefile(dest))
        dest.write_bytes(b"altered!")
        self.assertEqual(src.read_bytes(),b"original")
        with self.assertRaises(DomainError):
            io.verify_staged(root,{dest.name:digest},Mock())
        with self.assertRaises(FileExistsError):
            file.copy(dest)
        src.write_bytes(b"another!")
        with self.assertRaises(DomainError):
            file.verify()
