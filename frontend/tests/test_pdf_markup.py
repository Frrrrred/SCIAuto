from contextlib import closing
from hashlib import sha256
from pathlib import Path
from tempfile import TemporaryDirectory
import sqlite3
import unittest
from unittest.mock import patch
from local_backend import Library

class MarkupDeskTests(unittest.TestCase):
    def setUp(self):
        self.lib=Library(Path(self.enterContext(TemporaryDirectory())),[])
        project=self.lib.create("阅读");self.key=project["id"]
        self.chat=self.lib.new_chat(self.key)["id"]
        data=b"%PDF-preserved";self.sha=sha256(data).hexdigest()
        self.source="local:"+self.sha;self.scope=[self.key,self.chat,self.source,self.sha]
        self.path=Path(project["workdir"])/"source.pdf";self.path.write_bytes(data)
        item=self.lib.members(self.key,"")["items"][0]
        with patch("local_research.engine",return_value=dict(pages=["value"],title="Source",author="")):
            self.lib.index_paper(self.key,self.chat,item)
        self.first=dict(page=1,boxes=[[.2,.4,.4,.5]],color="yellow",note="人工检查",quote="value")
        self.second=self.first|{"color":"cyan","note":"second"}
    def test_write_replay_versions_and_source_scope(self):
        self.assertEqual([],self.lib.markup_state(*self.scope)["versions"])
        with patch("local_pdf_markup.engine",side_effect=[{"pdf":"JVBERi0x"},{"pdf":"JVBERi0y"}]) as job:
            one=self.lib.markup_save(*self.scope,0,self.first);two=self.lib.markup_save(*self.scope,1,self.second)
            self.assertEqual(one,self.lib.markup_save(*self.scope,0,self.first))
            self.assertEqual(2,job.call_count);self.assertEqual([self.first,self.second],job.call_args.args[1]["marks"])
            with self.assertRaises((ValueError,RuntimeError)):self.lib.markup_save(*self.scope,0,self.second)
        state=self.lib.markup_state(*self.scope)["versions"];self.assertEqual([one,two],state)
        self.assertEqual("JVBERi0x",self.lib.markup_open(*self.scope,1)["pdf"])
        self.assertEqual(b"%PDF-preserved",self.path.read_bytes())
        other=self.lib.new_chat(self.key)["id"]
        with self.assertRaises(KeyError):self.lib.markup_open(self.key,other,self.source,self.sha,2)
        with self.assertRaises(ValueError):self.lib.markup_state(self.key,self.chat,self.source,"0"*64)
    def test_invalid_annotation_never_runs(self):
        with patch("local_pdf_markup.engine") as job:
            for change in [dict(color="bad"),dict(note=" "),dict(page=0),dict(page=2),dict(page=True),dict(boxes=[[0,0,0,1]]),dict(boxes=[[0,0,1,0]]),dict(boxes=[[0,0,2,1]]),dict(boxes=[[0,0,float("nan"),1]])]:
                with self.subTest(change=change),self.assertRaises(ValueError):self.lib.markup_save(*self.scope,0,self.first|change)
            job.assert_not_called()

    def test_tampered_copy_and_invalid_versions_refused(self):
        with patch("local_pdf_markup.engine",return_value={"pdf":"JVBERi0x"}):
            self.lib.markup_save(*self.scope,0,self.first)
        for rev in (0,2,True):
            with self.subTest(rev=rev),self.assertRaises(ValueError):self.lib.markup_open(*self.scope,rev)
        with closing(sqlite3.connect(self.path.parent/".sciauto/project.sqlite3")) as db,db:
            db.execute("UPDATE pdf_markup SET pdf=?",(b"%PDF-other",))
        with self.assertRaisesRegex(ValueError,"摘要"):self.lib.markup_open(*self.scope,1)
    def test_reader_cannot_create_copy(self):
        from workbench.project import Project
        orig=Project.authorize
        def read_only(project,db,lease,operation):
            if operation=="write":raise PermissionError("只读")
            return orig(project,db,lease,operation)
        with patch.object(Project,"authorize",read_only),patch("local_pdf_markup.engine") as job:
            self.assertEqual([],self.lib.markup_state(*self.scope)["versions"])
            with self.assertRaises(PermissionError):self.lib.markup_save(*self.scope,0,self.first)
            job.assert_not_called()

    def test_horizontal_and_vertical_axes_are_independent(self):
        from local_pdf_markup import valid_box
        self.assertTrue(valid_box([.8,.1,.9,.2]))
        self.assertFalse(valid_box([.1,.7,.9,.6]))
