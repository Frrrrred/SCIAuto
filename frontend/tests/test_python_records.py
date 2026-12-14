import hashlib
import io
import pathlib
import unittest
from concurrent.futures import ThreadPoolExecutor
from tempfile import TemporaryDirectory
from threading import Event
from unittest.mock import patch

from local_backend import Library
from local_python_analysis import Analysis
from workbench.plot_data import DataError
from workbench.project import Busy
from workbench import python_analysis as engine

CODE="print([r['n'] for r in rows])"
ID="1"*32
SUCCESS=dict(status="ok",output={"stdout":"test"},kernelExited=True)


class AnalysisHistory(unittest.TestCase):
    def setUp(self):
        self.lib=Library(pathlib.Path(self.enterContext(TemporaryDirectory())),[])
        project=self.lib.create("人工 Python")
        self.key=project["id"];self.chat=self.lib.new_chat(self.key)["id"]
        raw=b"n\n00\n02\n";pathlib.Path(project["workdir"],"counts.csv").write_bytes(raw)
        item=self.lib.members(self.key,"")["items"][0]
        self.source=self.lib.clean_start(self.key,self.chat,item,hashlib.sha256(raw).hexdigest())["id"]

    def run_cell(self,code=CODE,source=None,n=0,intent=ID):
        return self.lib.python_run(self.key,self.chat,self.source if source is None else source,n,code,intent)

    def test_exact_data_and_persistent_errors(self):
        def calculate(data,code,guard):
            guard();return SUCCESS
        with patch.object(engine,"run",side_effect=calculate) as launch:
            record=self.run_cell()
            data,code,guard=launch.call_args.args
            self.assertEqual(data[:3],[["n"],[1,2],[["00"],["02"]]])
            self.assertEqual(code,CODE)
            with self.assertRaises(PermissionError):guard()
            self.assertEqual(self.run_cell(),record)
            self.assertEqual(self.lib.python_record(self.key,self.chat,ID),record)
            with self.assertRaises(Busy):self.run_cell(CODE+" ")
            self.assertEqual(launch.call_count,1)
        self.assertEqual(record["input"]["rows"],2)
        with patch.object(engine,"run",side_effect=ValueError("内核超时")):
            failed=self.run_cell(source="",n=None,intent="2"*32)
        self.assertEqual(failed["result"],dict(status="unconfirmed",message="内核超时"))
        with patch.object(engine,"run",side_effect=AssertionError):
            self.assertEqual(self.run_cell(source="",n=None,intent="2"*32),failed)

    def test_chat_scope_and_invalid_selection_or_code(self):
        other=self.lib.new_chat(self.key)["id"]
        self.assertEqual(self.lib.python_catalog(self.key,other),{"sources":[],"records":[]})
        with self.assertRaises(KeyError):self.lib.python_record(self.key,other,ID)
        with self.assertRaises(KeyError):self.lib.python_run(self.key,other,self.source,0,CODE,ID)
        for value in (" ","p"*32769,False):
            with self.assertRaises(DataError):self.run_cell(value)
        with self.assertRaises(DataError):self.run_cell(source="",n=0)
        for n in (-1,0.5,False):
            with self.assertRaises(DataError):self.run_cell(n=n)
        with self.assertRaises((ValueError,KeyError)):self.run_cell(n=200)
        self.assertEqual(self.lib.python_catalog(self.key,self.chat)["records"],[])

    def test_revocation_and_pending_duplicate(self):
        with patch.object(engine,"run",side_effect=PermissionError("已撤权")):
            with self.assertRaises(PermissionError):self.run_cell()
        with patch.object(engine,"run",side_effect=AssertionError):
            self.assertIsNone(self.run_cell()["result"])

    def test_two_requests_one_dispatch(self):
        entered=Event();release=Event()
        def calculate(*args):
            entered.set();release.wait(8);return SUCCESS
        with patch.object(engine,"run",side_effect=calculate) as launch,ThreadPoolExecutor(2) as pool:
            first=pool.submit(self.run_cell);self.assertTrue(entered.wait(5))
            try:self.assertIsNone(self.run_cell()["result"])
            finally:release.set()
            result=first.result(timeout=5);self.assertEqual(launch.call_count,1)
        self.assertEqual(self.run_cell(),result)

    def update_db(self,query):
        with self.lib.selected(self.key) as ctx,Analysis(ctx,self.chat).db(True) as db:db.execute(query)

    def test_tampered_input_and_result(self):
        with patch.object(engine,"run",return_value=SUCCESS):self.run_cell()
        self.update_db("UPDATE python_cells SET result_sha='x'")
        with self.assertRaisesRegex(DataError,"结果"):self.lib.python_record(self.key,self.chat,ID)
        self.update_db("UPDATE python_cells SET code='print(123)'")
        with self.assertRaisesRegex(DataError,"代码"):self.lib.python_record(self.key,self.chat,ID)
        self.update_db("UPDATE clean_sources SET sha='x'")
        with self.assertRaisesRegex(DataError,"原始文件"):self.run_cell(intent="2"*32)

    def test_transport_budget(self):
        self.assertEqual(engine.receive(io.BytesIO(b"abc")),b"abc")
        with self.assertRaises(ValueError):engine.receive(io.BytesIO(b"x"*(engine.LIMIT+1)))
