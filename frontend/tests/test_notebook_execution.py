import io
import json
from pathlib import Path
from tempfile import TemporaryDirectory
from threading import Event
from concurrent.futures import ThreadPoolExecutor
import unittest
from unittest.mock import patch
from uuid import uuid4

from local_backend import Library
from workbench import interactive_book, interactive_kernel, notebook_bridge
from workbench.project import Busy
from workbench.plot_data import DataError


class Execution(unittest.TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(TemporaryDirectory()))
        self.lib = Library(self.root,[])
        self.project = self.lib.create("内核运行")
        self.key = self.project["id"]
        first = self.command("add",revision=0,code="1+1")
        self.cell = first["cells"][0]["id"]
        self.intent = uuid4().hex
        self.args = dict(revision=1,cell=self.cell,intent=self.intent)

    def command(self, op, **args):
        return self.lib.notebook(self.key,op,args)

    def test_receipts_ownership_and_failed_outcome(self):
        out = dict(status="ok", count=1, truncated=True, outputs=[])
        with patch.object(interactive_kernel.Kernel,"execute",return_value=out) as execute:
            done = self.command("run",**self.args)
            with self.assertRaises(Busy):
                self.command("run",**self.args)
            self.assertEqual(execute.call_count,1)
        self.assertEqual(done["events"][0]["result"],out)
        meta = done["cells"][0]["metadata"]["sciauto"]
        self.assertTrue(meta["truncated"])
        self.assertEqual((meta["intent"],meta["epoch"]),(self.intent,done["epoch"]))
        other = Library(self.root,[])
        with self.assertRaises(Busy):
            other.notebook(self.key,"restart",{"revision":2})
        self.assertEqual(self.command("open")["epoch"],done["epoch"])
        with patch.object(interactive_kernel.Kernel,"execute",side_effect=DataError("连接已结束")):
            failed = self.command("run",revision=2,cell=self.cell,intent=uuid4().hex)
        self.assertEqual(failed["events"][0]["result"]["status"],"unconfirmed")
        self.assertIsNone(failed["cells"][0]["execution_count"])
        self.assertNotIn("sciauto",failed["cells"][0]["metadata"])
        restarted = self.command("restart",revision=3)
        self.assertEqual(restarted["revision"],4)
        self.assertNotEqual(restarted["epoch"],done["epoch"])

    def test_rolled_back_result_is_not_rerun(self):
        out = dict(status="ok", count=1, truncated=False, outputs=[])
        with patch.object(interactive_kernel.Kernel,"execute",return_value=out),patch.object(interactive_book,"finish",side_effect=OSError):
            with self.assertRaises(OSError):
                self.command("run",**self.args)
        self.assertEqual(self.command("open")["events"][0]["result"]["status"],"unconfirmed")
        self.assertEqual(self.command("edit",revision=1,cell=self.cell,code="2*2")["revision"],2)

    def test_live_stop_and_shutdown_guard(self):
        ready, stopped = Event(),Event()
        def execute(kernel,code,guard):
            kernel.executing.set()
            ready.set()
            stopped.wait(10)
            guard()
            raise AssertionError("shutdown should stop execution")
        with patch.object(interactive_kernel.Kernel,"execute",execute),ThreadPoolExecutor() as executor:
            run = executor.submit(self.command,"run",**self.args)
            try:
                self.assertTrue(ready.wait(10))
                self.assertEqual(self.command("open")["active"],self.intent)
                with self.assertRaises(Busy):
                    self.command("stop",intent="other")
                with self.assertRaises(Busy):
                    self.command("restart",revision=1)
                with patch.object(interactive_kernel,"docker") as send:
                    self.command("stop",intent=self.intent)
                    send.assert_called_once_with("kill","--signal=USR1",None)
            finally:
                self.lib.notebooks.closing.set()
                stopped.set()
            self.assertEqual(run.result(10)["events"][0]["result"]["status"],"unconfirmed")

    def test_invalid_cell_code_and_operation(self):
        for values in [dict(self.args,intent="bad"), dict(self.args,cell="missing")]:
            with self.assertRaises(DataError):
                self.command("run",**values)
        with self.assertRaises(DataError):
            self.command("unknown")
        one=self.command("edit",revision=1,cell=self.cell,code="  ")
        with self.assertRaises(DataError):
            self.command("run",**dict(self.args,revision=one["revision"]))


class Capture(unittest.TestCase):
    def test_outputs(self):
        take=notebook_bridge.Outputs()
        def emit(kind,**data):
            take.take({"msg_type":kind,"content":data})
        emit("stream",name="stdout",text="x"*8180)
        emit("stream",name="stdout",text="y"*80)
        self.assertTrue(take.truncated)
        self.assertEqual(take.rows[0]["text"],"x"*8180+"y"*12)
        emit("clear_output")
        emit("execute_result",data={"text/plain":"25"},execution_count=3)
        self.assertEqual(take.rows[0]["execution_count"],3)
        emit("error",ename="UsageError",evalue="?",traceback=["bad line"])
        self.assertEqual(take.rows[-1]["traceback"],["bad line"])
        for _ in range(140):
            emit("display_data",data={"text/plain":"1"})
        self.assertEqual(len(take.rows),128)

    def test_channel_guard_and_disconnect(self):
        kernel=interactive_kernel.Kernel()
        class Process:
            stdout=io.BytesIO(b'{"event":"ready"}\n')
        kernel.process=Process()
        kernel.read()
        import time
        deadline=time.monotonic()+3
        self.assertEqual(kernel.next(deadline,lambda:None),{"event":"ready"})
        with self.assertRaises(DataError):
            kernel.next(deadline,lambda:None)
        with self.assertRaises(DataError):
            kernel.next(0,lambda:None)
        with self.assertRaises(DataError):
            kernel.interrupt()
