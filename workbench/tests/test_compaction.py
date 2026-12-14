import json
import sqlite3
import unittest
from unittest.mock import patch
from types import SimpleNamespace
from workbench import compaction, turns
from workbench.project import Busy

class Compression(unittest.TestCase):
    def setUp(self):
        self.db=sqlite3.connect(":memory:");self.addCleanup(self.db.close)
        self.db.row_factory=sqlite3.Row
        self.db.executescript("""
            CREATE TABLE chats(id PRIMARY KEY,actor);
            INSERT INTO chats VALUES ('chat','owner');
            CREATE TABLE jobs(id,chat,status,actor DEFAULT 'owner');
            CREATE TABLE messages(n INTEGER PRIMARY KEY,job,role,text);
        """)
        self.lease=SimpleNamespace(sid="owner",generation=2)
        self.add("first","units AU, two decimal places","Observations\n"+"unremarkable recording. "*400+"\nMethod calibration.txt#P3")
    def add(self,job,user,assistant):
        self.db.execute("INSERT INTO jobs(id,chat,status) VALUES(?,?,?)",(job,"chat","done"))
        self.db.executemany("INSERT INTO messages(job,role,text) VALUES(?,?,?)",[(job,"user",user),(job,"assistant",assistant)])
    def snap(self):return compaction.save(self.db,self.lease,"chat")
    def history(self):return compaction.history(self.db,self.lease,"chat")
    def test_suffix_sources_and_recompression(self):
        raw=self.history();saved=self.snap()
        self.assertEqual(saved,self.snap())
        self.assertLess(saved["afterBytes"],saved["beforeBytes"])
        self.assertEqual(["first"],saved["turns"])
        self.assertIn("calibration.txt#P3",str(self.history()))
        self.assertIn("units AU, two decimal places",str(self.history()))
        self.assertEqual(raw,turns.history(self.db,"chat",display=False))
        answer = "new observations " * 100
        self.add("second","follow-up",answer)
        self.assertEqual([{"role":"user","content":"follow-up"},{"role":"assistant","content":answer}],self.history()[-2:])
        self.assertEqual(["first","second"],self.snap()["turns"])
    def test_generation_change_and_other_chat_get_no_summary(self):
        self.snap();self.lease.generation+=1
        self.assertEqual(turns.history(self.db,"chat",display=False),self.history())
        self.assertIsNone(compaction.current(self.db,self.lease,"elsewhere"))
    def test_long_user_and_tool_keep_middle_conditions_and_versions(self):
        text = "observation recorded " * 150 + "\nExclude blank wells. Calibration version 841c7131f00cc007 in private_meas/ref-v27.csv.\n" + "station online " * 150
        self.db.execute("UPDATE messages SET text=? WHERE role='user'",(text,))
        expected = ["blank wells","841c7131f00cc007","private_meas/ref-v27.csv"]
        self.snap()
        for content in (str(self.history()),compaction.tool_note({"name":"reader","value":text})["result"]):
            for token in expected:self.assertIn(token,content)
            self.assertLess(len(content),len(text))

    def test_explicit_pointer_restores_original_middle_text_only_in_its_chat(self):
        turn="a"*32
        self.add(turn,"observations","low signal "*100+"opaque-middle-value "+"low signal "*100)
        self.snap()
        self.assertNotIn("opaque-middle-value",str(self.history()))
        prompt="请读回 @turn:"+turn
        self.assertIn("opaque-middle-value",str(compaction.history(self.db,self.lease,"chat",prompt)))
        self.assertEqual([],compaction.history(self.db,self.lease,"sibling",prompt))

    def test_equal_size_creates_no_checkpoint(self):
        with patch.object(compaction, "byte_count", return_value=120), self.assertRaises(ValueError):
            self.snap()
        self.assertIsNone(compaction.current(self.db,self.lease,"chat"))

    def test_inflight_and_no_savings_leave_history_intact(self):
        self.db.execute("UPDATE jobs SET status='unknown'")
        with self.assertRaises(Busy):self.snap()
        self.db.execute("UPDATE jobs SET status='done'")
        self.db.execute("UPDATE messages SET text='tiny'")
        with self.assertRaises(ValueError):self.snap()
        self.assertIsNone(compaction.current(self.db,self.lease,"chat"))
