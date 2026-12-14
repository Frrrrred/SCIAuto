from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch
from local_backend import Library

class ScanDeskTest(unittest.TestCase):
    def setUp(self):
        self.lib=Library(Path(self.enterContext(TemporaryDirectory())),[])
        self.project=self.lib.create("扫描"); key=self.project["id"]
        self.scope=(key,self.lib.new_chat(key)["id"])
        path=Path(self.project["workdir"])/"scan.pdf";path.write_bytes(b"%PDF-synthetic")
        self.item=self.lib.members(key,"")["items"][0]
        self.native={"pages":["Native trace","", ""],"title":"Scan","author":""}
        self.word={"text":"37.86","start":0,"end":5,"box":[.2,.3,.4,.5],"confidence":54.0}
        self.scan={"page":2,"text":"37.86","words":[self.word],"review":True}
        self.unreadable={"page":3,"text":"","words":[],"review":True}
        self.rec={"engine":"Tesseract 5","language":"eng+chi_sim","threshold":75,"rasterLimit":2200,"pages":[self.scan,self.unreadable]}
    def test_ocr_source_box_review_receipt_and_reopen(self):
        with patch("local_research.engine",side_effect=[self.native,self.rec]) as tool:
            one=self.lib.index_paper(*self.scope,self.item)
            self.lib.index_paper(*self.scope,self.item)
            self.assertEqual(tool.call_count,2)
        hit,=self.lib.paper_search(*self.scope,"37.86")["hits"]
        self.assertEqual((2,self.word["box"],54.0,True),(hit["page"],hit["box"],hit["confidence"],hit["review"]))
        restored=self.lib.research_desk(*self.scope,"tex")["scans"];self.assertEqual(len(restored),1)
        row=restored[0];self.assertEqual(one["sha"],row["sha"])
        self.assertEqual([2,3],[p["page"] for p in row["pages"]]);self.assertTrue(row["at"])
        self.assertNotIn("box",self.lib.paper_search(*self.scope,"native")["hits"][0])
        other=self.lib.new_chat(self.scope[0])["id"];self.assertEqual([],self.lib.research_desk(self.scope[0],other,"tex")["scans"])
        self.assertEqual([],self.lib.paper_search(self.scope[0],other,"37.86")["hits"])
    def test_unreadable_is_not_an_indexed_claim(self):
        with patch("local_research.engine",side_effect=[self.native,self.rec]):
            self.lib.index_paper(*self.scope,self.item)
        self.assertEqual([],self.lib.paper_search(*self.scope,"MASKED")["hits"])
        p=self.lib.research_desk(*self.scope,"tex")["scans"][0]["pages"][1];self.assertEqual((3,0,True),(p["page"],p["count"],p["review"]))

    def test_match_edges_and_threshold(self):
        import local_scan_index as scans
        a=dict(self.word,start=0,end=2,box=[.1,.3,.3,.5],confidence=75)
        b=dict(self.word,start=3,end=4,box=[.4,.2,.6,.7],confidence=74)
        page={"words":[a,b]};r={"threshold":75}
        self.assertEqual({},scans.details(r,page,2,3))
        self.assertEqual(dict(box=a["box"],confidence=75,review=False),scans.details(r,page,1,2))
        self.assertEqual(dict(box=[.1,.2,.6,.7],confidence=74,review=True),scans.details(r,page,1,4))

    def test_older_scan_recipe_reindexes_from_original_and_preserves_receipt(self):
        with patch("local_research.engine",side_effect=[self.native,self.rec]):
            item=self.lib.index_paper(*self.scope,self.item)
        dbpath=Path(self.project["workdir"])/".sciauto/project.sqlite3"
        import sqlite3,json
        from contextlib import closing
        with closing(sqlite3.connect(dbpath)) as db, db:
            row=db.execute("SELECT at,result FROM research_scans").fetchone()
            old=json.loads(row[1]);old["recipe"]="old"
            db.execute("UPDATE research_scans SET result=?",(json.dumps(old),))
        native=dict(self.native,pages=["Native trace","",""])
        with patch("local_research.engine",side_effect=[native,self.rec]) as engine:
            self.assertEqual(item,self.lib.index_paper(*self.scope,self.item));self.assertEqual(["pages","ocr"],[c.args[0] for c in engine.call_args_list])
        with closing(sqlite3.connect(dbpath)) as db, db:
            arch=db.execute("SELECT at,result FROM research_scan_archive").fetchone();self.assertEqual(row[0],arch[0]);self.assertEqual("old",json.loads(arch[1])["recipe"])
        low=self.lib.research_desk(*self.scope,"tex")["scans"][0]["pages"][0]["uncertain"]
        self.assertEqual([self.word],low)
