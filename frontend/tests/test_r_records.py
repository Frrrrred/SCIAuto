from tempfile import TemporaryDirectory
from pathlib import Path
from unittest import TestCase
from unittest.mock import patch
from hashlib import sha256

from local_backend import Library
from workbench import r_analysis,python_analysis

INTENT="5"*32


class Records(TestCase):
    def setUp(self):
        self.lib=Library(Path(self.enterContext(TemporaryDirectory())),[])
        project=self.lib.create("R 分析");self.key=project["id"];self.chat=self.lib.new_chat(self.key)["id"]
        raw=b"tag\n01\n1\n";(Path(project["workdir"])/"rows.csv").write_bytes(raw)
        item=self.lib.members(self.key,"")["items"][0]
        self.src=self.lib.clean_start(self.key,self.chat,item,sha256(raw).hexdigest())["id"]

    def test_language_owns_its_dispatch_and_record(self):
        with patch.object(r_analysis,"run",return_value={"status":"ok","r":"R real-test-double"}) as execute:
            item=self.lib.r_run(self.key,self.chat,self.src,0,"print(rows)",INTENT)
            self.assertEqual(item,self.lib.r_run(self.key,self.chat,self.src,0,"print(rows)",INTENT))
            self.assertEqual(execute.call_count,1)
            data=execute.call_args.args[0]
            self.assertEqual(data[4],["string"]);self.assertEqual(data[2],[["01"],["1"]])
        self.assertEqual(item["image"],r_analysis.IMAGE)
        self.assertEqual(self.lib.python_catalog(self.key,self.chat)["records"],[])
        with patch.object(python_analysis,"run",return_value={"status":"ok","python":"test"}):
            other=self.lib.python_run(self.key,self.chat,self.src,0,"print(rows)",INTENT)
        self.assertNotEqual(item["image"],other["image"])
        self.assertEqual(self.lib.r_record(self.key,self.chat,INTENT),item)
        self.assertEqual(self.lib.python_record(self.key,self.chat,INTENT),other)
        unrelated=self.lib.new_chat(self.key)["id"]
        with self.assertRaises(KeyError):self.lib.r_record(self.key,unrelated,INTENT)

    def test_empty_typed_source(self):
        with patch.object(r_analysis,"run",return_value={"status":"ok"}) as execute:
            self.lib.r_run(self.key,self.chat,"",None,"print(17)",INTENT)
            self.assertEqual(execute.call_args.args[0],[[],[],[],{},[]])
