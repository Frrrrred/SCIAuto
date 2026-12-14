from contextlib import ExitStack
import hashlib
import io
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
from types import SimpleNamespace
import unittest

if sys.platform != "win32":
    raise unittest.SkipTest("requires Windows volume and process APIs")
from unittest.mock import Mock, patch

sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
from projected_entry import held
import worker_port as port


class InstallContract(unittest.TestCase):
    def setUp(self):
        tmp=tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        root=Path(tmp.name)
        self.file=root/"install.json"
        self.runtime=root/"runtime"
        self.runtime.mkdir()
        self.source={"worker/version.py":"v","worker/reader.cpp":"c","third_party/hacl/source/x.c":"h"}
        self.meta={"protocol":1,"program":"v","assets":{},"native":{"version.py":"v","reader.cpp":"c"},
                   "hacl":{"third_party/hacl/source/x.c":"h"}}
        for name in port.ASSETS:
            (self.runtime/name).write_bytes(name.encode())
            self.meta["assets"][name]=hashlib.sha256(name.encode()).hexdigest()

    def resolve(self,wrong=None):
        raw=json.dumps(self.meta).encode()
        self.file.write_bytes(raw)
        with ExitStack() as stack:
            return port.installation(stack,self.file,wrong or hashlib.sha256(raw).hexdigest(),self.source,held)

    def test_runtime_and_native_inputs_belong_to_frozen_release(self):
        self.assertEqual(self.resolve(),self.runtime/"sciauto-worker.exe")
        with self.assertRaisesRegex(ValueError,"receipt"):
            self.resolve("0"*64)
        self.source["worker/reader.cpp"]="other"
        with self.assertRaisesRegex(ValueError,"native reader"):
            self.resolve()
        self.source["worker/reader.cpp"]="c"
        self.source["third_party/hacl/source/x.c"]="other"
        with self.assertRaisesRegex(ValueError,"hash library"):
            self.resolve()

    def test_changed_runtime_and_missing_assets_stop_before_spawn(self):
        leaf=self.runtime/"encodings.zip"
        leaf.write_bytes(b"wrong")
        with self.assertRaisesRegex(ValueError,"asset differs"):
            self.resolve()
        del self.meta["assets"][leaf.name]
        with self.assertRaisesRegex(ValueError,"installation"):
            self.resolve()

    def test_rejects_unknown_protocol_program_or_empty_source_tables(self):
        original=dict(self.meta)
        for key,value in (("protocol",2),("program","unknown"),("native",{}),("hacl",{})):
            with self.subTest(key=key):
                self.meta={**original,key:value}
                with self.assertRaises(ValueError):
                    self.resolve()

    def test_receipt_at_size_limit_and_one_byte_over(self):
        body=json.dumps(self.meta).encode()
        for length in (16384,16385):
            raw=body.ljust(length,b" ")
            self.file.write_bytes(raw)
            with ExitStack() as stack:
                args=stack,self.file,hashlib.sha256(raw).hexdigest(),self.source,held
                if length==16384:
                    self.assertEqual(port.installation(*args),self.runtime/"sciauto-worker.exe")
                else:
                    with self.assertRaisesRegex(ValueError,"receipt"): port.installation(*args)

    def test_missing_runtime_directory_preserves_windows_open_error(self):
        with patch.object(port,"close_handle",wraps=port.close_handle) as close:
            with ExitStack() as stack,self.assertRaises(FileNotFoundError) as failure:
                port.pin_directory(stack,self.runtime/"absent")
            self.assertNotIn(port.w.HANDLE(-1).value,[entry.args[0] for entry in close.call_args_list])
        self.assertIn(failure.exception.winerror,(2,3))


class RequestContract(unittest.TestCase):
    def setUp(self):
        self.p=Mock()
        self.p.pid=40
        self.p.returncode=0
        self.p.stdin=io.BytesIO()
        self.p._handle=77
        self.req=port.Request(self.p,"ticket",SimpleNamespace(volume=11,index=22,size=33),"sha")
        self.req.child=16
        self.req.child_pid=41
        self.req.sent=True
        self.out=b"SOURCE 11 22 33 sha\r\nSCIAuto P2.1\r\nCLOSED ticket 41 0\n"
        self.p.communicate.return_value=(self.out,b"")

    def test_confirms_result_and_drains_only_once(self):
        with patch.object(port,"wait",return_value=0) as wait,patch.object(port,"close_handle",return_value=True):
            self.assertEqual(self.req.result(),"SCIAuto P2.1")
            wait.assert_called_once_with(16,0)
            self.req.close()
            self.p.communicate.assert_called_once_with(timeout=12)
            self.assertIsNone(self.req.child)

    def test_inconsistent_output_refused(self):
        for old,new in ((b"SOURCE",b"WRONG"),(b"11",b"10"),(b"22",b"23"),(b"33",b"32"),
                        (b"sha",b"bad"),(b"SCIAuto",b"other"),(b"P2.1",b"2.1"),
                        (b"ticket",b"wrong"),(b"41",b"42"),(b"41 0",b"41 1")):
            with self.subTest(field=old):
                self.req.outcome=self.out.replace(old,new),b""
                with patch.object(port,"wait",return_value=0),self.assertRaises(ValueError):
                    self.req.result()

    def test_armed_worker_requires_a_confirmed_resume(self):
        self.req.sent=False
        with patch.object(self.req,"line",return_value="RESUMED ticket"):
            self.req.grant()
            self.assertEqual(self.p.stdin.getvalue(),b"G")
            with self.assertRaises(ValueError): self.req.grant()
        self.req.sent=False
        with patch.object(self.req,"line",return_value="RESUMED other"),self.assertRaises(ValueError):
            self.req.grant()

    def test_exit_status_error_stream_missing_grant_and_active_child(self):
        with patch.object(port,"wait",return_value=258),self.assertRaises(ValueError):
            self.req.result()
        for status,err,sent in ((1,b"",True),(0,b"problem",True),(0,b"",False)):
            self.p.returncode,self.req.outcome,self.req.sent=status,(self.out,err),sent
            with self.assertRaises(RuntimeError): self.req.result()

    def test_ready_binds_both_original_process_generations(self):
        self.req.child=None
        with patch.object(self.req,"line",return_value="READY ticket 41 556 40 557"), \
             patch.object(port,"creation",side_effect=(557,556)),patch.object(port,"open_process",return_value=10) as opened, \
             patch.object(port,"wait",return_value=258) as wait:
            self.req.ready()
            self.assertEqual((self.req.child,self.req.child_pid,self.req.child_birth,self.req.broker_birth),(10,41,556,557))
            opened.assert_called_once_with(0x101000,False,41)
            wait.assert_called_once_with(10,0)

    def test_wrong_birth_closes_only_the_opened_handle(self):
        self.req.child=None
        with patch.object(self.req,"line",return_value="READY ticket 41 556 40 557"), \
             patch.object(port,"creation",side_effect=(557,555)),patch.object(port,"open_process",return_value=10), \
             patch.object(port,"close_handle") as close,self.assertRaisesRegex(ValueError,"worker identity"):
            self.req.ready()
        close.assert_called_once_with(10)
        self.assertIsNone(self.req.child)

    def test_suspended_child_must_report_cancellation(self):
        self.req.sent=False
        self.req.outcome=b"CLOSED ticket 41 17\n",b""
        with patch.object(port,"wait",return_value=0),patch.object(port,"close_handle",return_value=True):
            self.req.close()
            self.req.child=16
            self.req.outcome=b"CLOSED ticket 41 0\n",b""
            with self.assertRaisesRegex(RuntimeError,"cancellation"): self.req.close()

    def test_suspended_child_rejects_either_broker_error_or_stderr(self):
        self.req.sent=False
        for status,err in ((1,b""),(0,b"error")):
            self.req.child=16
            self.p.returncode=status
            self.req.outcome=b"CLOSED ticket 41 17\n",err
            with patch.object(port,"wait",return_value=0),patch.object(port,"close_handle",return_value=True), \
                 self.assertRaisesRegex(RuntimeError,"cancellation"):
                self.req.close()

    def test_worker_that_exited_before_grant_cannot_bind(self):
        self.req.child=None
        with patch.object(self.req,"line",return_value="READY ticket 41 556 40 557"), \
             patch.object(port,"creation",side_effect=(557,556)),patch.object(port,"open_process",return_value=10), \
             patch.object(port,"close_handle"),patch.object(port,"wait",return_value=0),self.assertRaisesRegex(ValueError,"worker identity"):
            self.req.ready()

    def test_timeout_still_reaps_original_worker(self):
        self.p.communicate.side_effect=(subprocess.TimeoutExpired("broker",12),(b"",b""))
        with patch.object(port,"wait",return_value=0) as wait,patch.object(port,"close_handle",return_value=True), \
             self.assertRaises(TimeoutError):
            self.req.close()
        self.p.kill.assert_called_once()
        wait.assert_called_once_with(16,10000)
        self.assertIsNone(self.req.child)

    def test_unconfirmed_exit_keeps_original_handle(self):
        with patch.object(port,"wait",return_value=258),patch.object(port,"close_handle") as close, \
             self.assertRaisesRegex(RuntimeError,"closure unconfirmed"):
            self.req.close()
        self.assertEqual(self.req.child,16)
        close.assert_not_called()

    def line_pipe(self, data):
        read,write=os.pipe()
        reader=os.fdopen(read,"rb",buffering=0)
        self.addCleanup(reader.close)
        with os.fdopen(write,"wb",buffering=0) as stream:
            stream.write(data)
        self.p.stdout=reader
        self.p.poll.return_value=0
        self.p.stderr=io.BytesIO(b"process diagnostic")

    def test_command_pipe_preserves_the_following_line(self):
        self.line_pipe(b"READY original\r\nRESUMED original\n")
        with patch.object(port,"peek",wraps=port.peek) as peek:
            self.assertEqual(self.req.line(),"READY original")
            # Status-only probes declare zero output capacity for their null buffer.
            self.assertTrue(all(call.args[1:3]==(None,0) for call in peek.call_args_list))
        self.assertEqual(self.req.line(),"RESUMED original")
        with self.assertRaisesRegex(RuntimeError,"process diagnostic"):
            self.req.line()

    def test_command_pipe_rejects_oversized_frame_and_deadline(self):
        self.line_pipe(b"A"*257)
        with self.assertRaisesRegex(RuntimeError,"process diagnostic"):
            self.req.line()
        self.p.poll.return_value=None
        with patch.object(port.time,"monotonic",side_effect=(0,9)),self.assertRaisesRegex(RuntimeError,"timed out"):
            self.req.line()

    def test_full_frame_and_exact_deadline_do_not_read_a_following_byte(self):
        self.line_pipe(b"a"*256+b"\n")
        with self.assertRaisesRegex(RuntimeError,"process diagnostic"):
            self.req.line()
        self.assertEqual(self.req.line(),"")
        self.line_pipe(b"fresh\n")
        with patch.object(port.time,"monotonic",side_effect=(0,8)),self.assertRaisesRegex(RuntimeError,"process diagnostic"):
            self.req.line()
        self.assertEqual(self.req.line(),"fresh")

    def test_process_birth_preserves_all_64_windows_bits(self):
        def times(handle,born,*other):
            born._obj.dwHighDateTime=3
            born._obj.dwLowDateTime=31
            return True
        with patch.object(port,"get_times",side_effect=times):
            self.assertEqual(port.creation(7),3*2**32+31)

    def test_live_process_may_not_publish_before_resume(self):
        self.req.child=None
        self.req.sent=False
        with self.assertRaisesRegex(ValueError,"grant state"): self.req.grant()

    def test_foreign_broker_is_refused_before_child_open(self):
        for record in ("BAD ticket 41 556 40 557","READY other 41 556 40 557","READY ticket 41 556 42 557",
                       "READY ticket 41 556 40 558"):
            with patch.object(self.req,"line",return_value=record),patch.object(port,"creation",return_value=557), \
                 patch.object(port,"open_process") as opened,self.assertRaisesRegex(ValueError,"broker identity"):
                self.req.ready()
            opened.assert_not_called()


class SpawnContract(unittest.TestCase):
    def test_passes_only_pinned_source_and_closes_broker_and_streams(self):
        with tempfile.TemporaryDirectory() as tmp:
            source=Path(tmp)/"source"
            source.write_bytes(b"fixed")
            reader=port.Reader(Path(tmp)/"worker.exe",source,"frozen-digest",held)
            process=Mock()
            process.stdin,process.stdout,process.stderr=io.BytesIO(),io.BytesIO(),io.BytesIO()
            process.communicate.return_value=(b"",b"")
            def spawn_native(command,**kwargs):
                self.assertTrue(os.get_handle_inheritable(int(command[2])))
                return process
            with patch.object(port.subprocess,"Popen",side_effect=spawn_native) as spawn,reader.start() as request:
                args,kwargs=spawn.call_args
                command,=args
                handle=int(command[2])
                self.assertEqual(command[:2],[str(reader.exe),"--broker"])
                self.assertEqual(command[3],request.ticket)
                self.assertFalse(request.sent)
                self.assertEqual(kwargs["bufsize"],0)
                self.assertRegex(command[3],r"^[0-9a-f]{32}$")
                self.assertEqual(kwargs["startupinfo"].lpAttributeList,{"handle_list":[handle]})
                self.assertIs(kwargs["close_fds"],True)
                self.assertEqual(kwargs["creationflags"],subprocess.CREATE_NO_WINDOW)
                self.assertEqual(kwargs["env"],{"SystemRoot":os.environ["SystemRoot"]})
                self.assertFalse(os.get_handle_inheritable(handle))
                self.assertEqual((request.stat.size,request.digest),(5,"frozen-digest"))
            process._handle.Close.assert_called_once_with()
            self.assertTrue(all(s.closed for s in (process.stdin,process.stdout,process.stderr)))
