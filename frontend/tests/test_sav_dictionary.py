import hashlib
import json
import os
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch
from local_backend import Library
from workbench.project import Busy


@unittest.skipUnless(os.environ.get("SCIAUTO_SAV_DICTIONARY"), "requires registered dictionary fixture")
class DictionaryIntegration(unittest.TestCase):
    def setUp(self):
        self.lib=Library(Path(self.enterContext(TemporaryDirectory())),[])
        self.project=self.lib.create("字典")
        self.key=self.project["id"];self.chat=self.lib.new_chat(self.key)["id"]
        self.raw=Path(os.environ["SCIAUTO_SAV_DICTIONARY"]).read_bytes()
        path=Path(self.project["workdir"])/"source.sav";path.write_bytes(self.raw)
        self.sha=hashlib.sha256(self.raw).hexdigest()
        self.item=self.lib.members(self.key,"")["items"][0]

    def inspect(self,sha=None):
        return self.lib.data_dictionary(self.key,self.chat,self.item,self.sha if sha is None else sha)

    def test_read_and_reopen_and_compare_raw_definition(self):
        value=self.inspect();self.assertEqual(self.sha,value["sha256"])
        fields={f["name"]:f for f in value["table"]["fields"]}
        self.assertEqual(value["table"]["encoding"].upper(),"UTF-8")
        self.assertEqual(fields["status"]["values"],[["01","初测"],["1","复测"],["NA","未登记"]])
        self.assertEqual(sorted(fields["light"]["missing"]),[[90,99],[999,999]])
        self.assertEqual(fields["site"]["values"][0],[1,"屋顶"])
        self.assertEqual(fields["light"]["unit"],"mV")
        self.assertIsNone(fields["probe_ms"]["unit"]);self.assertIsNone(fields["bare"]["label"])
        self.assertEqual(fields["day"]["format"],"DATE11")
        with patch("local_sav_dictionary.run",side_effect=AssertionError("re-read saved dictionary")):
            self.assertEqual(value,self.inspect())
        self.assertEqual(self.raw,(Path(self.project["workdir"])/"source.sav").read_bytes())

    def test_digest_and_lease_are_required(self):
        with self.assertRaises(Busy):self.inspect("0"*64)
        another=self.lib.create("另一工程")["id"]
        chat=self.lib.new_chat(another)["id"]
        with self.assertRaises((ValueError,KeyError,OSError)):
            self.lib.data_dictionary(another,chat,self.item,self.sha)
        with self.assertRaises((PermissionError,KeyError)):
            self.lib.data_dictionary(self.key,chat,self.item,self.sha)
