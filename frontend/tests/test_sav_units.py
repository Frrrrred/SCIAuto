import struct
import unittest
from workbench import sav_dictionary_driver as source


class UnitAttributes(unittest.TestCase):
    def test_multiple_variables_arrays_and_punctuation(self):
        payload="alpha:Unit('mV/s'\n)/num:Unit('a'\n'b'\n)Other('x/('y')'\n)/empty:Remark('unit=x'\n)"
        units=source.unit_attributes(payload)
        self.assertEqual({"alpha":["mV/s"],"num":["a","b"]},units)
        self.assertEqual(("ms","变量标签"),source.choose_unit("t [unit=ms]",[]))
        self.assertEqual(("lx","变量属性"),source.choose_unit("probe_ms",["lx"]))
        self.assertEqual(("mV","变量属性和标签"),source.choose_unit("值（单位：mV）",["mV"]))
        self.assertEqual((None,"声明冲突"),source.choose_unit("t [unit=ms]",["s"]))
        self.assertEqual((None,"未声明"),source.choose_unit("probe_ms",[]))
        self.assertEqual((None,"声明冲突"),source.choose_unit("[unit=s] [unit=kg]",[]))

    def test_extracts_only_dictionary_records_in_either_byte_order(self):
        payload=b"x:Unit('s'\n)"
        for order in "<>":
            pack=lambda *n:struct.pack(order+str(len(n))+"i",*n)
            header=b"$FL2"+bytes(60)+pack(2)+bytes(108)
            record=pack(7,18,1,len(payload))+payload
            end=pack(999,0)
            for present in (False,True):
                data=header+(record if present else b"")+end+record
                self.assertEqual([payload] if present else [],source.attribute_records(data))
            with self.assertRaises(ValueError):source.attribute_records(header+pack(7,18,-2,4))
        for s in ("missing","x:Unit('abc')","x:Unit(zzz)"):
            with self.assertRaises(ValueError):source.unit_attributes(s)


    def test_zero_exact_end_and_out_of_range_reads(self):
        header=b"$FL2"+bytes(60)+struct.pack("<i",2)+bytes(108)
        reader=source.DictionaryBytes(header+b"x")
        self.assertEqual(b"",reader.take(0))
        self.assertEqual(b"x",reader.take(1))
        for size in (-1,1):
            with self.assertRaises(ValueError):reader.take(size)
