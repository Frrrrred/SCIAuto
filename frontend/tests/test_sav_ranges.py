import subprocess
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, patch
from workbench import sav_capacity as adapter, sav_table as table
from workbench.plot_data import DataError


class Ranges(unittest.TestCase):
    def test_partition_covers_every_row(self):
        for n in (0,1,255,256):
            self.assertEqual([], table.ranges(n))
            self.assertEqual([1,n],table.selection(n,[],None))
        for n in (257,511,512,513,65535,65536):
            blocks=table.ranges(n)
            self.assertEqual(list(range(1,n+1)),[i for a,b in blocks for i in range(a,b+1)])
            self.assertLessEqual(max(b-a+1 for a,b in blocks),256)
            self.assertEqual(blocks[0],table.selection(n,blocks,1))
            self.assertEqual(blocks[-1],table.selection(n,blocks,len(blocks)))
            for invalid in (None,True,0,len(blocks)+1,1.5):
                with self.assertRaises(ValueError):table.selection(n,blocks,invalid)
        for invalid in (-1,65537):
            with self.assertRaises(ValueError):table.ranges(invalid)

    def test_unknown_count_and_short_payload(self):
        reader=Mock(return_value=({"x":[1,2,3],"y":[2,None,6]},None))
        meta=SimpleNamespace(number_rows=None,column_names=["x"])
        self.assertEqual(3,table.row_count(reader,b"raw",meta))
        self.assertEqual(65537,reader.call_args.kwargs["row_limit"])
        meta.number_rows=256
        self.assertEqual(256,table.row_count(reader,b"raw",meta))
        fields=[dict(name=k,numeric=True) for k in ["x","y"]]
        self.assertEqual([["1","2"],["2",None],["3","6"]],table.extract(reader,b"raw",fields,["x","y"],[4,6],6))
        self.assertEqual(3,reader.call_args.kwargs["row_offset"])
        self.assertEqual(4,reader.call_args.kwargs["row_limit"])
        with self.assertRaisesRegex(ValueError,"实际读取行数"):table.extract(reader,b"raw",fields,["x","y"],[4,7],7)
        with self.assertRaisesRegex(ValueError,"字段"):table.extract(reader,b"raw",fields,["x","z"],[4,6],6)
        self.assertIsNone(table.observation(float("inf")))

    def test_fields_and_reader_in_process(self):
        import sys
        cols=["x","y","label","category"]
        meta=SimpleNamespace(column_names=cols,number_rows=3,original_variable_types={n:"F8.2" for n in cols},
            variable_measure={"category":"nominal"},readstat_variable_types={n:"double" if n!="label" else "string" for n in cols},
            variable_value_labels={},column_names_to_labels={"y":"Signal"})
        reader=Mock(side_effect=[({},meta),({"x":[1,2,3],"y":[1,2,3]},None)])
        with patch.dict(sys.modules,pyreadstat=SimpleNamespace(read_sav=reader,__version__="test")):
            data=table.read(b"original",["x","y"],None)
        self.assertEqual([True,True,False,False],[f["numeric"] for f in data["fields"]])
        self.assertEqual("Signal",data["fields"][1]["label"])
        self.assertEqual(["3","3"],data["pairs"][-1])
        for count in (1,512):
            with patch.object(table,"describe",return_value={"numeric":True}):
                self.assertEqual(count,len(table.variables(SimpleNamespace(column_names=["v"]*count))))
        for count in (0,513):
            with self.assertRaisesRegex(ValueError,"512"):table.variables(SimpleNamespace(column_names=["v"]*count))

    def test_adapter_bounds_and_failures(self):
        for path,n in (("a.SAV",1<<24),("a.csv",1<<23)):
            adapter.check_size(path,1)
            adapter.check_size(path,n)
            for invalid in (0,n+1):
                with self.assertRaises(DataError):adapter.check_size(path,invalid)
        with self.assertRaisesRegex(DataError,"文件头"):adapter.read_sav(b"bad",[],None)
        with self.assertRaisesRegex(DataError,"行范围"):adapter.read(b"x,y\n1,2","a.csv",[],1)
        for code,payload,message in ((125,b"","Docker"),(1,b"","完整"),(0,b'{"failure":"rejected"}',"rejected")):
            with patch.object(adapter.subprocess,"run",return_value=subprocess.CompletedProcess([],code,stdout=payload)), self.assertRaisesRegex(DataError,message):
                adapter.read_sav(b"$FL2",[],None)
        with patch.object(adapter.subprocess,"run",side_effect=[subprocess.TimeoutExpired("docker",35),None]) as runner:
            with self.assertRaisesRegex(DataError,"超时"):adapter.read_sav(b"$FL2",[],None)
            self.assertEqual(2,runner.call_count)


    def test_numeric_errors_refer_to_original_case(self):
        from local_data_figures import calculate
        with self.assertRaisesRegex(DataError,"第 131 行"):
            calculate({"rowRange":[130,132],"pairs":[["130","261"],["131",None],["132","265"]]}, {"method":"ols"})
