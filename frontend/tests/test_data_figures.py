import hashlib
import os
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory

from local_backend import Library
from workbench.project import Busy

CSV=b"x,y,id\n1,2,a\n1,4,b\n2,4,c\n2,6,d\n3,6,e\n3,8,f\n"


class DataFigures(unittest.TestCase):
    def setUp(self):
        self.lib=Library(Path(self.enterContext(TemporaryDirectory())),[])
        self.project=self.lib.create("统计图")
        self.key=self.project["id"]
        self.chat=self.lib.new_chat(self.key)["id"]
        self.file=Path(self.project["workdir"])/"test.csv"
        self.file.write_bytes(CSV)
        self.item=self.lib.members(self.key,"")["items"][0]
        self.spec=dict(x="x",y="y",xUnit="s",yUnit="m",method="ols")
        self.digest=hashlib.sha256(CSV).hexdigest()

    def render(self,intent="a"*32,**params):
        return self.lib.data_figure(self.key,self.chat,self.item,self.digest,intent,self.spec|params)

    def test_fields_plot_edit_reopen_and_replay(self):
        info=self.lib.data_fields(self.key,self.chat,self.item)
        self.assertEqual(self.digest,info["sha256"])
        self.assertEqual(["x","y"],[f["name"] for f in info["fields"] if f["numeric"]])
        result=self.render()
        self.assertEqual("2",result["stats"]["slope"])
        self.assertEqual("1",result["stats"]["intercept"])
        self.assertEqual(6,result["stats"]["n"])
        image=self.lib.vector_image(self.key,result["id"])
        changed=image["svg"].replace("#2563a5","#aa1122")
        self.assertNotEqual(changed,image["svg"])
        updated=self.lib.save_vector(self.key,image["id"],image["version"],changed)
        self.assertEqual(result["id"],self.render()["id"])
        self.assertEqual(changed,Library(self.lib.root,[]).vector_image(self.key,result["id"])["svg"])
        self.assertEqual([result["id"]],[f["id"] for f in self.lib.conversation(self.key,self.chat)["dataFigures"]])
        with self.assertRaises(Busy):self.lib.save_vector(self.key,image["id"],image["version"],image["svg"])
        with self.assertRaises(Busy):self.render(yUnit="kg")
        self.assertNotEqual(updated["version"],image["version"])
        self.file.write_bytes(b"replaced")
        replay=self.lib.replay_figure(self.key,self.chat,result["id"])
        self.assertEqual(result["stats"],replay["stats"])
        self.assertEqual(hashlib.sha256(image["svg"].encode()).hexdigest(),replay["svgSha256"])
        self.assertEqual(changed,self.lib.vector_image(self.key,result["id"])["svg"])

    def test_group_error_and_scope(self):
        result=self.render(method="mean-sd")
        self.assertEqual(["3","5","7"],[v["mean"] for v in result["stats"]["groups"]])
        self.assertAlmostEqual(2**.5,float(result["stats"]["groups"][0]["sd"]))
        second=self.lib.create("其他")["id"]
        other=self.lib.new_chat(second)["id"]
        with self.assertRaises((OSError,ValueError,KeyError)):
            self.lib.data_figure(second,other,self.item,self.digest,"b"*32,self.spec)
        with self.assertRaises(KeyError):self.lib.vector_image(second,result["id"])
        with self.assertRaises((PermissionError,KeyError)):
            self.lib.data_figure(self.key,other,self.item,self.digest,"c"*32,self.spec)
        with self.assertRaises(ValueError):self.render("d"*32,y="id")
        self.file.write_bytes(CSV+b"3,8,g\n")
        with self.assertRaises((PermissionError,Busy)):self.render("e"*32)

    @unittest.skipUnless(os.environ.get("SCIAUTO_TEST_SAV"),"requires the offline SPSS Docker image and synthetic fixture")
    def test_sav_fields_and_missing_cases(self):
        from workbench.plot_data import DataError
        sav=self.file.with_suffix(".sav")
        sav.write_bytes(Path(os.environ["SCIAUTO_TEST_SAV"]).read_bytes())
        item=next(r for r in self.lib.members(self.key,"")["items"] if r["name"]==sav.name)
        meta=self.lib.data_fields(self.key,self.chat,item)
        self.assertEqual(["time","signal","partial"],[f["name"] for f in meta["fields"] if f["numeric"]])
        for y,problem in (("partial","第 6 行"),("day","不支持")):
            with self.assertRaisesRegex(DataError,problem):
                self.lib.data_figure(self.key,self.chat,item,meta["sha256"],"b"*32,self.spec|{"x":"time","y":y})
        self.assertEqual([],self.lib.vectors(self.key)["items"])

    def test_typst_chart_candidates_follow_chat_and_rewind(self):
        image=self.render()["id"]
        current=self.lib.vector_image(self.key,image)
        expected={key:current[key] for key in ("id","version","prompt")}
        def choices(chat):
            return self.lib.research_desk(self.key,chat,"typ")["dataFigures"]
        self.assertEqual([expected],choices(self.chat))
        self.assertEqual([],choices(self.lib.new_chat(self.key)["id"]))
        with self.lib.selected(self.key) as (project,lease,_):
            with project.transaction(write=True) as db:
                db.execute("CREATE TABLE IF NOT EXISTS rewound_figures(chat TEXT,image TEXT,PRIMARY KEY(chat,image))")
                db.execute("INSERT INTO rewound_figures VALUES(?,?)",(self.chat,image))
        self.assertEqual([],choices(self.chat))
        self.file.with_name("main.typ").write_text("= Workspace",encoding="utf-8")
        bound=self.lib.research_desk(self.key,self.chat,"typ")
        self.assertEqual("main.typ",bound["workspace"]["path"])
        self.assertNotIn("dataFigures",bound)
