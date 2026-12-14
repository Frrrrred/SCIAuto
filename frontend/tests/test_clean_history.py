import json
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch
from hashlib import sha256

from local_backend import Library
from local_data_clean import Cleaning
from workbench.project import Busy

RULE=dict(action="recode",field="tag",code="NA",reason="仅显式缺失码")
INTENT="a"*32


class History(unittest.TestCase):
    def setUp(self):
        self.lib=Library(Path(self.enterContext(TemporaryDirectory())),[])
        info=self.lib.create("清洗")
        self.key=info["id"];self.chat=self.lib.new_chat(self.key)["id"]
        self.path=Path(info["workdir"])/"source.csv";self.raw=b"id,tag\n1,01\n2,NA\n3,1\n"
        self.path.write_bytes(self.raw);self.sha=sha256(self.raw).hexdigest()
        self.item=self.lib.members(self.key,"")["items"][0];self.src=self.start()

    def start(self):
        return self.lib.clean_start(self.key,self.chat,self.item,self.sha)["id"]

    def apply(self,n=0,intent=INTENT,rule=RULE):
        return self.lib.clean_apply(self.key,self.chat,self.src,n,intent,rule)

    def view(self,n=None):
        return self.lib.clean_view(self.key,self.chat,self.src,n,0)

    def replay(self,n):
        return self.lib.clean_replay(self.key,self.chat,self.src,n)

    def test_idempotency_fork_guard_and_restore(self):
        self.assertEqual(self.start(),self.src)
        self.assertEqual(self.apply(),self.apply())
        with self.assertRaises(Busy):self.apply(0,"b"*32)
        with self.assertRaises(Busy):self.apply(0,rule=RULE|{"reason":"不同决定"})
        with self.assertRaises(ValueError):self.apply(1,"b"*32,dict(action="restore",target=2,reason="未来"))
        self.assertEqual(self.view()["rows"],[[1,"1","01"],[2,"2",None],[3,"3","1"]])
        self.apply(1,"b"*32,dict(action="restore",target=0,reason="还原"))
        self.assertEqual(self.view()["rows"],self.view(0)["rows"])
        self.assertEqual(self.view()["changed"],[2])
        self.assertEqual(self.path.read_bytes(),self.raw)

    def test_snapshot_replay_after_file_changes_and_scope(self):
        self.apply();self.path.write_bytes(b"id,tag\n4,changed\n")
        self.assertEqual(self.replay(1)["digest"],self.view(1)["versions"][1]["digest"])
        other=self.lib.new_chat(self.key)["id"]
        self.assertEqual(self.lib.clean_list(self.key,other),[])
        with self.assertRaises(KeyError):self.lib.clean_view(self.key,other,self.src,1,0)
        with self.assertRaises((ValueError,Busy,PermissionError,OSError)):self.start()
        with self.assertRaises(ValueError):self.lib.clean_view(self.key,self.chat,self.src,1,-1)
        with self.assertRaises(ValueError):self.apply(1,"bad")

    def alter(self,sql,*args):
        with self.lib.selected(self.key) as scope, Cleaning(scope,self.chat).db(True) as db:
            db.execute(sql,args)

    def test_corrupt_receipts_and_bound_reader_are_rejected(self):
        self.apply()
        self.alter("UPDATE clean_versions SET affected='[]' WHERE n=1")
        with self.assertRaisesRegex(ValueError,"复算"):self.replay(1)
        self.alter("UPDATE clean_versions SET digest='changed' WHERE n=1")
        with self.assertRaisesRegex(ValueError,"摘要"):self.view(1)
        self.alter("UPDATE clean_sources SET raw=?",b"other")
        with self.assertRaisesRegex(ValueError,"源快照"):self.replay(1)
        self.alter("UPDATE clean_sources SET raw=?, fields='[]'",self.raw)
        with self.assertRaisesRegex(ValueError,"字段"):self.replay(1)
        self.alter("UPDATE clean_sources SET profile='other'")
        with self.assertRaisesRegex(ValueError,"规则版本"):self.replay(1)

    def test_rule_validation_and_wrong_source(self):
        for rule in ({},dict(action="impute",field="tag",reason="值缺失"),dict(action="restore",target=-1,reason="越界"),dict(action="recode",reason="无字段")):
            with self.subTest(rule=rule),self.assertRaises(ValueError):self.apply(rule=rule)
        with self.assertRaises(Busy):self.lib.clean_start(self.key,self.chat,self.item,"0"*64)

    def test_concurrent_intents(self):
        from concurrent.futures import ThreadPoolExecutor
        def go(intent):
            try:return self.apply(intent=intent)
            except Busy:return None
        with ThreadPoolExecutor(2) as pool:
            results=list(pool.map(go,["1"*32,"2"*32]))
        self.assertCountEqual(results,[None,{"version":1}]);self.assertEqual(len(self.view()["versions"]),2)
