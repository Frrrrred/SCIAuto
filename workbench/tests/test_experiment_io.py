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
    def test_runtime_must_match_original_facts_before_publication(self):
        from workbench.workflow_recompute import _execution_facts
        node = {"id":"calculate"}
        facts = dict(packageRevision="a"*64,packageProofs=["b"*64],version="3.12.14",timeoutSec=60)
        result = dict(transport="host",exitCode=0,runtime=facts)
        self.assertEqual(_execution_facts(node,result,facts),dict(node="calculate",transport="host",**facts))
        for changed in (dict(transport="staged_docker"),dict(exitCode=1),
                        *(dict(runtime={k:v for k,v in facts.items() if k != field}) for field in facts)):
            with self.subTest(changed=changed), self.assertRaises(DomainError):
                _execution_facts(node,result | changed,facts)

    def test_review_follows_the_receipt_length_and_cancellation(self):
        from workbench import reviewed_tables, table_precision, tool_permissions
        data = b"a,b\n" + b"1,2\n"*20
        def run(size):
            return reviewed_tables._review(BytesIO(data),size,sha256(data).hexdigest(),".csv",set(),
                                            tool_permissions._NUMERIC_RECORD,size)
        with patch.object(io,"CHECK_BYTES",16):
            with io.checked_reads(Mock(side_effect=PermissionError)):
                with self.assertRaises(PermissionError):
                    run(len(data))
                with self.assertRaises(PermissionError):
                    table_precision.streamed(BytesIO(data),len(data),".csv",1)
            self.assertEqual(run(len(data))[0],"a,b\n")
        with self.assertRaises(ValueError):
            run(10)

    def test_oversized_output_stops_a_live_copy(self):
        root = Path(self.enterContext(TemporaryDirectory()))
        with (root/"out").open("xb") as stream:
            stream.truncate((32<<20)+1)
        with self.assertRaises(PermissionError):
            io.check_outputs(root,["out"])

    def test_runtime_guard_checks_outputs_while_running(self):
        from workbench import workflow_recompute as runs
        root = Path(self.enterContext(TemporaryDirectory()))
        guard = Mock()
        watch = runs._watch_outputs(root, ["out"], guard)
        watch()
        with (root/"out").open("xb") as stream:
            stream.truncate(io.MAX_OUTPUT_BYTES)
            watch()
            stream.truncate(io.MAX_OUTPUT_BYTES+1)
            with self.assertRaises(PermissionError):
                watch()
        self.assertEqual(guard.call_count,3)

    def test_temporary_root_must_be_external_and_local_before_copy(self):
        project = Path(self.enterContext(TemporaryDirectory())).resolve()
        with patch.object(io.tempfile,"gettempdir",return_value=str(project)):
            with self.assertRaises(DomainError), io.private_step(project):
                self.fail("created directory under project")
            self.assertEqual(list(project.iterdir()),[])
        with patch.object(io.tempfile,"gettempdir",return_value="//invalid/remote"):
            with self.assertRaises(DomainError), io.private_step(project):
                self.fail("attempted network staging")
        with io.private_step(project) as directory:
            self.assertTrue(directory.is_dir())
        self.assertFalse(directory.exists())

    def test_signature_or_unverified_environment_stops_before_execution(self):
        from workbench import experiment_environment, workflow_recompute as runs
        with patch.object(experiment_environment,"capture",side_effect=OSError):
            with self.assertRaises(DomainError):
                runs.snapshot([])
        for fake in (dict(launcherStamp="other"),dict(launcherStamp="one",condaStatus="unverified")):
            with patch.object(experiment_environment,"capture",return_value=fake):
                with self.assertRaises(DomainError):
                    runs.snapshot([dict(launcherStamp="one")])

    def test_streamed_reader_checks_the_whole_table_under_a_separate_budget(self):
        from workbench import delimited_records, table_precision
        with self.assertRaises(ValueError):
            delimited_records.HashedReader(BytesIO(),(32<<20)+1)
        data = b"a,b\n1,2\n3,4\n"
        with patch.object(io,"MAX_OUTPUT_BYTES",len(data)-1):
            with self.assertRaises(ValueError):
                table_precision.streamed(Limited(data),len(data),".csv",1)
            with io.checked_reads(Mock()):
                self.assertEqual(table_precision.streamed(Limited(data),len(data),".csv",1)["rows"],2)
        table = table_precision.streamed(Limited(data),len(data),".csv",1)
        self.assertEqual(table["sourceSha256"],sha256(data).hexdigest())
        self.assertEqual(table["rows"],2)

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
        exact = io.describe({"out":io.MAX_OUTPUT_BYTES},set(),{"out"})
        self.assertEqual(exact["originalBytes"],io.MAX_OUTPUT_BYTES)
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
