import io
import os
import time
import unittest
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import Mock, patch
from uuid import uuid4

from local_backend import Library
from workbench import interactive_kernel, notebook_bridge
from workbench.plot_data import DataError


class DriverProtocol(unittest.TestCase):
    def test_eof_or_idle_ends_command_loop(self):
        stream = io.StringIO('"2 + 2"\n')
        with patch.object(notebook_bridge.sys,"stdin",stream),patch.object(notebook_bridge.select,"select",return_value=([stream],[],[])),patch.object(notebook_bridge,"execute") as execute:
            notebook_bridge.read_commands("client")
            execute.assert_called_once_with("client","2 + 2")
        with patch.object(notebook_bridge.select,"select",return_value=([],[],[])),patch.object(notebook_bridge,"execute") as execute:
            notebook_bridge.read_commands("client")
            execute.assert_not_called()

    def test_auto_removal_requires_same_daemon_confirmation(self):
        with patch.object(interactive_kernel,"docker",side_effect=DataError("已退出")),patch.object(interactive_kernel.subprocess,"run") as check:
            check.return_value=Mock(returncode=0,stdout=b"")
            interactive_kernel.remove_container("id")
            self.assertEqual(check.call_args.args[0][-2:],["--filter","id=id"])
            for rc,rows in [(0,b"id"),(1,b"")]:
                check.return_value=Mock(returncode=rc,stdout=rows)
                with self.assertRaises(DataError):
                    interactive_kernel.remove_container("id")

    def test_invalid_replies(self):
        kernel = interactive_kernel.Kernel()
        kernel.process = Mock()
        kernel.events.put(b'{"event":"wrong"}')
        with self.assertRaises(DataError):
            kernel.execute("1",lambda:None)
        client = Mock()
        client.execute_interactive.return_value={"content":{"status":"aborted"}}
        with self.assertRaises(RuntimeError):
            notebook_bridge.execute(client,"2")

    @unittest.skipUnless(os.getenv("SCIAUTO_VERIFY_INTERACTIVE_NOTEBOOK")=="1","本机断网 Docker")
    def test_real_output_limit_and_close_during_execution(self):
        library = Library(Path(self.enterContext(TemporaryDirectory())),[])
        project = library.create("退出复核")
        def call(op,**args):
            return library.notebook(project["id"],op,args)
        one = call("add",revision=0,code="print('Q' * 9000)")
        cell = one["cells"][0]["id"]
        try:
            done = call("run",revision=1,cell=cell,intent=uuid4().hex)
            info = done["cells"][0]
            self.assertEqual(info["outputs"][0]["text"],"Q"*8192)
            self.assertTrue(info["metadata"]["sciauto"]["truncated"])
            file = call("save",revision=done["revision"])["file"]
            import json
            book=json.loads((Path(project["workdir"])/file).read_bytes())
            self.assertEqual(book["cells"][0],info)
            edit = call("edit",revision=done["revision"],cell=cell,code="import time\ntime.sleep(60)")
            slot=next(iter(library.notebooks.slots.values()))
            with ThreadPoolExecutor() as executor:
                active=executor.submit(call,"run",revision=edit["revision"],cell=cell,intent=uuid4().hex)
                try:
                    self.assertTrue(slot.kernel.executing.wait(15))
                finally:
                    library.notebooks.closing.set()
                start=time.monotonic()
                stopped=active.result(timeout=25)
                self.assertLess(time.monotonic()-start,25)
                self.assertEqual(stopped["events"][0]["result"]["status"],"unconfirmed")
                self.assertIsNone(slot.kernel.identity)
        finally:
            library.notebooks.close_all()
