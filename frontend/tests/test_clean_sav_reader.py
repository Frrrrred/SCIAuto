import unittest
from types import SimpleNamespace
from unittest.mock import Mock,patch
from workbench import sav_clean_driver as driver


def inspect(names,columns,count):
    metadata=SimpleNamespace(column_names=names,number_rows=count,readstat_variable_types={n:"double" for n in names},
                             missing_ranges={names[0]:[{"lo":90.0,"hi":99.0}]} if names else {})
    reader=Mock(side_effect=[({},metadata),(columns,metadata)])
    with patch.dict("sys.modules",pyreadstat=SimpleNamespace(read_sav=reader)):
        result=driver.decode(b"fixture")
    return reader,result


class Reader(unittest.TestCase):
    def test_keeps_raw_codes_and_mapping(self):
        reader,result=inspect(["x"],{"x":[90.0,99.0,float("nan"),None,100.0]},5)
        self.assertEqual(result["rows"],[[1,90.0],[2,99.0],[3,None],[4,None],[5,100.0]])
        self.assertEqual(result["fields"][0]["missing"],[[90,99]])
        for call in reader.call_args_list:
            self.assertTrue(call.kwargs["disable_datetime_conversion"])
            self.assertTrue(call.kwargs["user_missing"])
            self.assertFalse(call.kwargs["apply_value_formats"])

    def test_refuses_unrepresentable_table(self):
        with self.assertRaisesRegex(ValueError,"字段"):inspect([],{},0)
        with self.assertRaisesRegex(ValueError,"单元格"):inspect(["x"],{"x":[0]*65537},65537)
        with self.assertRaisesRegex(ValueError,"行数"):inspect(["x"],{"x":[1]},2)
        self.assertEqual(inspect(["x"],{"x":[2]},-1)[1]["rows"],[[1,2]])
