import hashlib
import json
import os
import struct
import sys
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch
import local_sav_dictionary as desk
from workbench import sav_dictionary_driver as driver


class DictionaryChecks(unittest.TestCase):
    def test_payload_integrity_and_metadata_mismatch(self):
        key=("chat","file.sav","sha","profile")
        raw='{"rows":7}'
        good=hashlib.sha256(raw.encode()).hexdigest()
        self.assertEqual({"rows":7},desk.receipt(key,"now",raw,good)["table"])
        with self.assertRaisesRegex(ValueError,"摘要"):desk.receipt(key,"now",'{"rows":9}',good)
        shape={"fields":[{"name":"x"}],"rows":7}
        with patch.object(desk.sav_capacity,"read",return_value=shape),patch.object(desk,"run") as query:
            query.return_value={"fields":[],"rows":7}
            with self.assertRaisesRegex(ValueError,"字段顺序"):desk.extract(b"bytes","x.sav")
            for unknown in (-1,None):
                query.return_value={"fields":[{"name":"x"}],"rows":unknown}
                self.assertEqual(7,json.loads(desk.extract(b"bytes","x.sav")[1])["rows"])
            query.return_value={"fields":[{"name":"x"}],"rows":6}
            with self.assertRaisesRegex(ValueError,"观测数"):desk.extract(b"bytes","x.sav")

    def test_limited_parser_reports_unreadable_attributes(self):
        attrs,warning=driver.checked_units(b"not SAV","utf8")
        self.assertEqual({},attrs);self.assertIn("核实",warning)
        header=b"$FL2"+bytes(60)+struct.pack("<i",2)+bytes(108)
        with self.assertRaises(ValueError):driver.attribute_records(header+struct.pack("<i",10))
        with self.assertRaises(ValueError):driver.DictionaryBytes(bytes(176))
        reader=driver.DictionaryBytes(header)
        for length in (-1,1):
            with self.assertRaises(ValueError):reader.take(length)

    @unittest.skipUnless(os.environ.get("SCIAUTO_SAV_DICTIONARY"), "requires registered source fixtures")
    def test_unit_record_is_scoped_and_underlying_labels_preserved(self):
        root=Path(os.environ["SCIAUTO_SAV_DICTIONARY"]).parent
        raw=(root/"annotated-units.sav").read_bytes();base=(root/"night-dictionary.sav").read_bytes()
        expected={"expo":["ms"],"probe_ms":["lx"],"light":["mV/s"]}
        self.assertEqual(expected,driver.source_units(raw,"UTF-8"))
        self.assertEqual({},driver.source_units(base,"UTF-8"))
        meta=SimpleNamespace(column_names_to_labels={"light":"亮度读数（单位：mV）"},variable_value_labels={},
            missing_ranges={"light":[{"lo":90.0,"hi":99.0},{"lo":999.0,"hi":999.0}]},original_variable_types={"light":"F8.2"},
            readstat_variable_types={"light":"double"},variable_measure={"light":"scale"},column_names=["light"],
            number_rows=7,file_label=None,file_encoding="UTF-8")
        reader=SimpleNamespace(__version__="test",read_sav=lambda *a,**kw:({},meta))
        from base64 import b64encode
        with patch.dict(sys.modules,pyreadstat=reader):
            table=driver.describe({"data":b64encode(raw).decode()})
        field=table["fields"][0]
        self.assertIsNone(table["attributeWarning"]);self.assertIsNone(field["unit"])
        self.assertEqual(["mV/s"],field["attributeUnits"]);self.assertEqual(["mV"],field["labelUnits"])
        self.assertEqual([[90,99],[999,999]],field["missing"])
