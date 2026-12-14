import base64
import tempfile
import unittest
from pathlib import Path
from uuid import uuid4
from unittest.mock import patch
from local_backend import Library
from workbench.project import Busy


class RoundPlayback(unittest.TestCase):
    def setUp(self):
        self.lib=Library(Path(self.enterContext(tempfile.TemporaryDirectory())),[])
        p=self.lib.create("station");self.folder=Path(p["workdir"])
        self.scope=p["id"],self.lib.new_chat(p["id"])["id"]
        self.r=uuid4().hex
        self.src={"source":"first","package":{"entry":"paper.typ","folder":"book","files":{"part.typ":"v1"}}}

    def begin(self):return self.lib.round_start(*self.scope,self.r)
    def events(self):return self.lib.round_events(*self.scope,self.r)
    def show(self,row):return self.lib.round_read(*self.scope,self.r,row["id"])

    def test_reads_never_compile_or_substitute_later_attempt(self):
        self.assertEqual([],self.lib.round_list(*self.scope))
        self.begin();self.lib.save_draft(*self.scope,"typ",0,self.src)
        success={"ok":True,"pdf":base64.b64encode(b"%PDF-one").decode()}
        failure={"ok":False,"error":{"line":7,"message":"failed"}}
        with patch('local_research.engine',side_effect=[success,failure]) as engine:
            self.lib.compile_draft(*self.scope,"typ",1);self.lib.compile_draft(*self.scope,"typ",1)
        self.assertEqual(2,engine.call_count)
        self.lib.round_end(*self.scope,self.r)
        self.lib.save_draft(*self.scope,"typ",1,"new version")
        with patch('subprocess.Popen',side_effect=AssertionError("unexpected command")),patch('local_research.engine',side_effect=AssertionError):
            rows=self.events()
            self.assertEqual(["source","build","build"],[r["action"] for r in rows])
            for r in rows:self.assertEqual(["first","v1"],[f["text"] for f in self.show(r)["files"]])
            self.assertEqual(success["pdf"],self.show(rows[1])["build"]["pdf"])
            self.assertEqual(failure["error"],self.show(rows[2])["build"]["error"])
            self.assertNotIn("pdf",self.show(rows[2])["build"])

    def test_lifecycle_ids_and_scope(self):
        self.begin();self.begin()
        with self.assertRaises(Busy):self.lib.round_start(*self.scope,uuid4().hex)
        self.lib.save_draft(*self.scope,"typ",0,"round one");row=self.events()[0]
        other=self.lib.new_chat(self.scope[0])["id"]
        with self.assertRaises(KeyError):self.lib.round_read(self.scope[0],other,self.r,row["id"])
        self.lib.round_end(*self.scope,self.r);self.lib.round_end(*self.scope,self.r)
        second=uuid4().hex;self.lib.round_start(*self.scope,second)
        self.begin()
        self.assertEqual(2,len(self.lib.round_list(*self.scope)))
        with self.assertRaises(KeyError):self.lib.round_read(*self.scope,second,row["id"])
        with self.assertRaises(ValueError):self.lib.round_start(*self.scope,"bad")

    def test_file_versions_survive_later_writes(self):
        path=self.folder/"count.csv";path.write_bytes(b"count\r\n11\r\n")
        self.begin()
        item=next(x for x in self.lib.members(self.scope[0],"")["items"] if x["name"]=="count.csv")
        sha=self.lib.edit_source(*self.scope,item)["sha"]
        self.lib.edit_save(*self.scope,item,sha,"count\n23\n",uuid4().hex)
        path.write_bytes(b"99")
        row,=self.events();data=self.show(row)
        self.assertEqual(["count\r\n11\r\n","count\r\n23\r\n"],[f["text"] for f in data["files"]])

    def test_late_build_does_not_move_to_new_round(self):
        self.begin();self.lib.save_draft(*self.scope,"typ",0,"A")
        second=uuid4().hex
        def late(*args):
            self.lib.round_end(*self.scope,self.r);self.lib.round_start(*self.scope,second)
            return {"ok":False,"error":{"message":"test"}}
        with patch("local_research.engine",side_effect=late):self.lib.compile_draft(*self.scope,"typ",1)
        self.assertFalse(self.show(self.events()[1])["build"]["ok"])
        self.assertEqual([],self.lib.round_events(*self.scope,second))

    def test_resumed_queue_keeps_original_round_and_explicit_rebuild_uses_current(self):
        self.begin();self.lib.save_auto_draft(*self.scope,"typ",0,"A")
        self.lib.round_end(*self.scope,self.r)
        second=uuid4().hex;self.lib.round_start(*self.scope,second)
        out={"ok":False,"error":{"message":"expected"}}
        with patch("local_research.engine",return_value=out):
            self.lib.resume_draft(*self.scope,"typ",1)
            self.lib.compile_draft(*self.scope,"typ",1)
        self.assertEqual(["source","build"],[r["action"] for r in self.events()])
        self.assertEqual(["build"],[r["action"] for r in self.lib.round_events(*self.scope,second)])

    def test_compile_queued_outside_recording_is_not_backfilled(self):
        self.lib.save_auto_draft(*self.scope,"typ",0,"A")
        self.begin()
        with patch("local_research.engine",return_value={"ok":False,"error":{"message":"expected"}}):
            self.lib.resume_draft(*self.scope,"typ",1)
        self.assertEqual([],self.events())
