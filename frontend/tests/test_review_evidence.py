from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import patch
import base64
import hashlib
import json

from local_backend import Library
from local_public_desk import PublicDesk
from local_paper_shelf import transaction
from workbench.project import Busy


class EvidenceTests(TestCase):
    def setUp(self):
        self.library=Library(Path(self.enterContext(TemporaryDirectory())),[])
        self.project=self.library.create("天光")["id"]
        self.chat=self.library.new_chat(self.project)["id"]
        self.origin=self.library.new_chat(self.project)["id"]
        self.scope=(self.project,self.chat)
        self.keys=["doi:10.1000/test-a","doi:10.1000/test-b"]
        self.bodies=[b"%PDF-study-a",b"%PDF-study-b"]
        with self.library.selected(self.project) as scope:
            with transaction(PublicDesk(scope,self.library.member_key,self.origin),True) as db:
                for key,data in zip(self.keys,self.bodies):
                    db.execute("INSERT INTO paper_members VALUES(?,?)",(self.origin,key))
                    db.execute("INSERT INTO paper_versions VALUES(?,?)",(key,json.dumps({"title":key})))
                    db.execute("INSERT INTO paper_files VALUES(?,?,?,?,?)",(key,hashlib.sha256(data).hexdigest(),data,2,json.dumps({"url":"https://example.org/"+key})))
        self.text="Overcast skies were brighter.\nThe maps caused this change.\nUnmeasured outcome."
        self.block={"text":"Light levels were 10 times as high.","top":40.0,"height":24.0}
        self.draft=lambda base,text:self.library.review_draft(*self.scope,base,text)
        self.page=lambda key,page:self.library.review_page(*self.scope,key,page)

    def bind(self,base,index,key,anchor,decision="待判读",reason=""):
        return self.library.review_bind(*self.scope,base,index,key,2,anchor,decision,reason)

    def prepare(self):
        self.draft(0,self.text)
        with patch("local_review_sources.engine",return_value={"blocks":[self.block]}) as run:
            a,b=[self.page(key,2)["blocks"][0]["anchor"] for key in self.keys]
            self.page(self.keys[0],2)
            self.assertEqual(run.call_count,2)
        return a,b

    def test_versions_and_distinct_sources(self):
        a,b=self.prepare()
        self.assertNotEqual(a,b)
        state=self.bind(1,0,self.keys[0],a)
        self.assertEqual("待判读",state["rows"][0]["status"])
        self.assertEqual(2,self.bind(1,0,self.keys[0],a)["rev"])
        self.bind(2,0,self.keys[0],a,"支持","观测条件一致")
        state=self.bind(3,0,self.keys[1],b,"与原文冲突","数值方向相反")
        self.assertEqual(["与原文冲突","缺少来源","缺少来源"],[r["status"] for r in state["rows"]])
        self.assertEqual(2,len(state["rows"][0]["refs"]))
        moved=self.draft(4,"New claim.\nOvercast skies were brighter.")
        self.assertEqual(["缺少来源","与原文冲突"],[r["status"] for r in moved["rows"]])
        self.assertEqual(4,self.library.review_state(*self.scope,4)["rev"])
        opened=self.library.review_open(*self.scope,4,0,a)
        self.assertEqual((self.bodies[0],self.block["text"],2),(base64.b64decode(opened["pdf"]),opened["text"],opened["page"]))
        with self.assertRaises(Busy):self.draft(3,"stale edit")

    def test_scope_source_integrity_and_invalid_selections(self):
        a,b=self.prepare()
        self.bind(1,0,self.keys[0],a,"证据不足","研究没有干预")
        with self.assertRaises((ValueError,KeyError)):self.bind(2,1,self.keys[1],a)
        with self.assertRaises(ValueError):self.bind(2,-1,self.keys[0],a)
        with self.assertRaises(ValueError):self.bind(2,True,self.keys[0],a)
        with self.assertRaises(ValueError):self.bind(2,0,self.keys[0],a,"支持"," ")
        with self.assertRaises(ValueError):self.bind(2,0,self.keys[0],a,"未知","测试")
        with self.assertRaises((ValueError,KeyError)):self.library.review_open(*self.scope,2,1,a)
        with self.assertRaises(ValueError):self.page(self.keys[0],True)
        with self.assertRaises(ValueError):self.page(self.keys[0],3)
        with self.assertRaises(ValueError):self.bind(2,3,self.keys[0],a)
        with patch("local_review_sources.engine") as forbidden:
            for invalid in (0,True,3,1.5):
                with self.subTest(page=invalid), self.assertRaisesRegex(ValueError,"页码"):
                    self.page(self.keys[0],invalid)
            forbidden.assert_not_called()
        with patch("local_review_sources.engine",return_value={"blocks":[self.block]}) as run:
            self.assertEqual(1,self.page(self.keys[0],1)["page"])
            run.assert_called_once()
        other=self.library.create("另一工程")["id"]
        otherchat=self.library.new_chat(other)["id"]
        self.assertEqual([],self.library.review_state(other,otherchat,None)["books"])
        with self.assertRaises(KeyError):self.library.review_page(other,otherchat,self.keys[0],2)
        with self.assertRaises(KeyError):self.library.review_open(self.project,self.origin,2,0,a)
        with self.library.selected(self.project) as (proj,lease,_),proj.transaction(write=True) as db:
            db.execute("UPDATE paper_files SET data=? WHERE id=?",(b"%PDF-replaced",self.keys[0]))
        with self.assertRaisesRegex(ValueError,"摘要"):self.library.review_open(*self.scope,2,0,a)
