from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import patch
from uuid import uuid4
import json
from local_backend import Library

class Shelf(TestCase):
    def setUp(self):
        self.lib=Library(Path(self.enterContext(TemporaryDirectory())),[])
        self.project=self.lib.create("合成标识")["id"]
        self.chat=self.lib.new_chat(self.project)["id"]
        self.scope=(self.project,self.chat)
        self.base="10.1234/example"

    def test_unrecognized_and_replayed_batch_are_auditable(self):
        intent=str(uuid4())
        first=self.lib.paper_import(*self.scope,"unknown words",intent)
        self.assertEqual([],first["works"])
        self.assertEqual("失败",first["events"][0]["status"])
        self.assertEqual(first,self.lib.paper_import(*self.scope,"unknown words",intent))
        with self.assertRaises(ValueError):
            self.lib.paper_import(*self.scope,"different",intent)
        self.assertEqual(first,self.lib.paper_state(*self.scope))

    def test_interrupted_batch_resumes_only_unfinished_and_preserves_prior_receipts(self):
        from concurrent.futures import ThreadPoolExecutor
        from threading import Barrier
        from local_paper_shelf import PaperShelf
        intent = str(uuid4())
        inputs = [self.base + str(i) for i in range(3)]
        text = "\n".join(inputs)
        def record(kind, value, observe):
            return dict(id="doi:"+value,title=value,label=kind,url="https://doi.org/"+value,related=[],pdf=None)
        original = PaperShelf._import_one
        def cut(shelf, batch, seq, value):
            if seq == 1:
                raise InterruptedError("fixture interruption")
            return original(shelf,batch,seq,value)
        with patch("local_paper_shelf.resolve",side_effect=record), patch.object(PaperShelf,"_import_one",cut):
            with self.assertRaises(InterruptedError):
                self.lib.paper_import(*self.scope,text,intent)
        prior = self.lib.paper_state(*self.scope)["events"][0]
        with self.lib.selected(self.project) as (project,lease,_), project.transaction(write=True) as db:
            db.execute("UPDATE paper_events SET status='已派发，结果待查' WHERE intent=? AND seq=1",(intent,))
        barrier = Barrier(2)
        def resolve(kind,value,observe):
            if value == inputs[1]:
                barrier.wait(timeout=10)
            return record(kind,value,observe)
        with patch("local_paper_shelf.resolve",side_effect=resolve), ThreadPoolExecutor(2) as pool:
            list(pool.map(lambda _: self.lib.paper_import(*self.scope,text,intent), range(2)))
        result = self.lib.paper_state(*self.scope)
        self.assertEqual(prior,result["events"][0])
        self.assertEqual(["新增"]*3,[e["status"] for e in result["events"]])
        self.assertEqual(3,len(result["works"]))
        self.assertEqual(result,self.lib.paper_import(*self.scope,text,intent))

    def test_saved_document_is_bound_to_same_version_and_raw_hash(self):
        from hashlib import sha256
        from local_paper_shelf import transaction
        from local_public_desk import PublicDesk
        doc=b"%PDF-document";sha=sha256(doc).hexdigest()
        key="doi:"+self.base
        record=dict(id=key,title="One paper",label="期刊出版版",url="https://doi.org/"+self.base,related=[],pdf="https://example.invalid/test")
        with patch("local_paper_shelf.resolve",return_value=record):
            self.lib.paper_import(*self.scope,self.base,str(uuid4()))
        with patch("local_paper_shelf.fetch_pdf",return_value=(doc,2,dict(sha256=sha,date="date",doiIdentityVersion=2))) as get:
            a=self.lib.paper_open(*self.scope,key)
            self.assertEqual(a,self.lib.paper_open(*self.scope,key))
            self.assertEqual(1,get.call_count)
        self.assertEqual(sha,self.lib.paper_state(*self.scope)["works"][0]["file"]["sha"])
        with self.lib.selected(self.project) as (project,lease,jobs),project.transaction(write=True) as db:
            db.execute("UPDATE paper_files SET data=? WHERE id=?",(b"other",key))
        with self.assertRaises(ValueError):self.lib.paper_open(*self.scope,key)

    def test_aliases_merge_but_versions_and_equal_titles_remain_separate(self):
        from local_paper_ids import identify
        from local_paper_sources import resolve
        from local_paper_shelf import PaperShelf
        def exact(kind,value,read):
            target=("arxiv:1908.05482v1" if kind=="arxiv" else "doi:"+self.base if kind=="openalex" else "doi:"+value)
            return dict(id=target,title="Same title",label=kind,url="https://doi.org/"+self.base,
                        related=["doi:"+self.base] if kind=="arxiv" else [],pdf=None)
        with patch("local_paper_shelf.resolve",side_effect=exact):
            x=self.lib.paper_import(*self.scope,self.base+"\nW1000000001\narXiv:1908.05482v1\n"+self.base+"2",str(uuid4()))
        self.assertEqual(3,len(x["works"]))
        self.assertEqual(4,len(x["events"]))
        self.assertEqual(["新增","归入已有版本","新增","新增"],[e["status"] for e in x["events"]])
        self.assertEqual(("arxiv","1908.05482v1"),identify("https://arxiv.org/pdf/1908.05482v1"))
        other=self.lib.new_chat(self.project)["id"]
        self.assertEqual([],self.lib.paper_state(self.project,other)["works"])
        with self.assertRaises(KeyError):
            self.lib.paper_open(self.project,other,"doi:"+self.base)

